"""The conversation as a Pipecat Flows state machine.

greeting ──confirm_identity──▶ verify ──verify_identity──▶ discuss ──end_call──▶ closing
   │ third_party ─▶ third_party (no details; may hand over to the borrower ─▶ verify)
   │ wrong_number ─▶ wrong_number (scripted close)
   │ busy ─▶ callback ──schedule_callback──▶ closing
verify ──two counted mismatches──▶ close_unverified (scripted close)

Global functions, offered in every node: end_call, request_human, schedule_callback,
switch_language.

Loan facts enter the context only in `discuss`, which is reachable only through a passing
`verify_identity`. Before that the model has nothing to leak.
"""

from __future__ import annotations

import re

import asyncio
import time
from collections.abc import Awaitable, Callable
from datetime import date, datetime, timedelta
from typing import Any

from loguru import logger
from pipecat.flows import NO_RESPONSE, FlowManager, FlowsFunctionSchema, NodeConfig
from pipecat.frames.frames import TTSSpeakFrame

from lumen_agent.speech.numbers import (
    mentions_a_time,
    relative_day_offset,
    sounds_like_a_date_or_number,
    spoken_year_hi,
)
from lumen_agent.config import now as default_now
from lumen_agent.flow import prompts
from lumen_agent.flow.logic import (
    PTP_MAX_DAYS,
    evaluate_callback,
    evaluate_payment_plan,
    parse_iso_date,
    verify_identity,
)
from lumen_agent.flow.phrases import greeting, phrase
from lumen_agent.flow.state import CallState
from lumen_agent.language import LANGUAGES, Language
from lumen_agent.speech.dates import datetime_words, when
from lumen_agent.speech.facts import spoken_facts
from lumen_agent.store import ToolCall
from lumen_agent.tools.payment_link import MockPaymentLinkService, PaymentLinkError

Handler = Callable[[dict, FlowManager], Awaitable[Any]]
EventHook = Callable[[str, dict], Awaitable[None]]
LanguageHook = Callable[[Language], Awaitable[None]]


def _dev(text: str) -> list[dict]:
    return [{"role": "developer", "content": text}]


def _correct_hindi_year(dob: str | None, caller_text: str) -> str | None:
    """If the caller said the year in Hindi words, trust the code's reading of it over the LLM's
    (a live call heard उन्नीस सौ बानवे, 1992, as 1999: golden case G06)."""
    year = spoken_year_hi(caller_text)
    if not dob or not year or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", dob.strip()):
        return dob
    if int(dob[:4]) != year:
        logger.info("verify_identity: year corrected from the caller's Hindi words")
        return f"{year}{dob.strip()[4:]}"
    return dob


def _result(status: str, instruction: str = "", **extra) -> dict:
    out: dict[str, Any] = {"status": status}
    if instruction:
        out["instruction"] = instruction
    out.update(extra)
    return out


class CallFlow:
    def __init__(
        self,
        state: CallState,
        today: date,
        payment_links: MockPaymentLinkService,
        now_fn: Callable[[], datetime] = default_now,
        on_language_change: LanguageHook | None = None,
        on_event: EventHook | None = None,
        slow_filler_after_s: float = 3.0,
        tool_filler_after_s: float = 0.7,
        spoke_this_response: Callable[[], bool] | None = None,
        said_this_response: Callable[[], str] | None = None,
    ):
        self.state = state
        # Whether the reply that made the current function call already said something.
        self.spoke_this_response = spoke_this_response or (lambda: False)
        self.said_this_response = said_this_response or (lambda: "")
        self.today = today
        self.payment_links = payment_links
        self.now = now_fn
        self.on_language_change = on_language_change
        self.on_event = on_event
        self._verify_asked_at: int | None = None
        self.slow_filler_after_s = slow_filler_after_s
        self.tool_filler_after_s = tool_filler_after_s
        self.task_texts: set[str] = set()
        self.tool_calls: list[ToolCall] = []

    @property
    def b(self):
        return self.state.borrower

    @property
    def lang(self) -> Language:
        return self.state.language

    # --- function schemas --------------------------------------------------------------

    def _tool(self, name: str, description: str, properties: dict, required: list[str], fn: Handler) -> FlowsFunctionSchema:
        async def handler(args: dict, flow_manager: FlowManager):
            started = time.monotonic()
            error = None
            # Dead air: a tool still running after a moment gets a short holding line (the
            # payment link has its own fillers). Kept out of the LLM context.
            filler = None
            if name != "send_payment_link" and self.tool_filler_after_s > 0:
                async def hold_line():
                    await asyncio.sleep(self.tool_filler_after_s)
                    await flow_manager.worker.queue_frame(
                        TTSSpeakFrame(phrase("filler_check", self.lang), append_to_context=False))
                filler = asyncio.create_task(hold_line())
            try:
                out = await fn(dict(args or {}), flow_manager)
            except Exception as e:  # never let a tool crash the call
                logger.exception(f"Tool {name} failed")
                error = repr(e)
                out = _result("error", "Something went wrong on our side. Apologise briefly and carry on.")
            finally:
                if filler is not None:
                    filler.cancel()
            result = out[0] if isinstance(out, tuple) else out
            if name == "verify_identity" and isinstance(result, dict):
                # The read-back instruction repeats what the caller said; keep it out of logs.
                result = {"status": result.get("status")}
            call = ToolCall(
                name=name,
                args=dict(args or {}),
                result=result,
                duration_ms=round((time.monotonic() - started) * 1000, 1),
                error=error,
            )
            self.tool_calls.append(call)
            if self.on_event:
                await self.on_event("tool", {"name": name, "args": call.redacted_args(), "result": call.result})
            return out

        return FlowsFunctionSchema(
            name=name, description=description, properties=properties, required=required, handler=handler
        )

    def _task(self, text: str) -> list[dict]:
        """A node's task message. Remembered so the session can drop the instructions of steps
        the call has left (they piled up: 3,500-5,200 prompt tokens per turn on a live call)."""
        self.task_texts.add(text)
        return _dev(text)

    def global_functions(self) -> list[FlowsFunctionSchema]:
        return [
            self._tool(
                "end_call",
                "End the call. Use when the conversation is finished, or the caller wants to stop.",
                {
                    "reason": {
                        "type": "string",
                        "enum": ["completed", "stop_requested", "refused_verification", "abusive"],
                    }
                },
                ["reason"],
                self._end_call,
            ),
            self._tool(
                "request_human",
                "The caller asks for a human, a manager, or something only the team can decide.",
                {"reason": {"type": "string", "description": "What they want, in a few words."}},
                ["reason"],
                self._request_human,
            ),
            self._tool(
                "schedule_callback",
                "Record a time to call back, given by the caller.",
                {"when": {"type": "string", "description": "YYYY-MM-DDTHH:MM, India time."}},
                ["when"],
                self._schedule_callback,
            ),
            self._tool(
                "switch_language",
                "Switch the language you speak.",
                {"language": {"type": "string", "enum": list(LANGUAGES)}},
                ["language"],
                self._switch_language,
            ),
        ]

    # --- nodes -------------------------------------------------------------------------

    def _role(self) -> str:
        return prompts.role_message(self.b, self.today, self.lang)

    def initial_node(self) -> NodeConfig:
        self.state.set_language(self.b.preferred_language)
        return self.greeting_node(first=True)

    def greeting_node(self, first: bool = False) -> NodeConfig:
        node: NodeConfig = {
            "name": "greeting",
            "role_message": self._role(),
            "task_messages": self._task(prompts.greeting_task(self.b)),
            "functions": [
                self._tool(
                    "confirm_identity",
                    "Record who answered the phone.",
                    {"who": {"type": "string", "enum": ["borrower", "third_party", "wrong_number", "busy"]}},
                    ["who"],
                    self._confirm_identity,
                )
            ],
        }
        if first:
            node["pre_actions"] = [{"type": "tts_say", "text": greeting(self.b, self.lang)}]
            node["respond_immediately"] = False
        return node

    def verify_node(self, resumed: bool | str = False) -> NodeConfig:
        if self.b.verification_method == "dob":
            props = {"dob": {"type": "string", "description": "Date of birth as YYYY-MM-DD."}}
            required = ["dob"]
        else:
            props = {"last4": {"type": "string", "description": "Last four digits of the mobile number."}}
            required = ["last4"]
        if not resumed or self._verify_asked_at is None:
            # Verification counts only for an answer the caller gives after being asked.
            self._verify_asked_at = self.state.user_turns
        task = prompts.verify_task(self.b)
        if resumed == "goodbye":
            task = (
                "After your goodbye the caller raised something more. Answer just that, briefly.\n" + task
            )
        elif resumed:
            task = "The caller changed language. Continue in the new language from where you were.\n" + task
        return {
            "name": "verify",
            "role_message": self._role(),
            "task_messages": self._task(task),
            "functions": [
                self._tool("verify_identity", "Check the caller's answer to the security question.", props, required, self._verify_identity)
            ],
        }

    def discuss_node(self, resumed: bool | str = False) -> NodeConfig:
        facts = spoken_facts(self.b, self.today, self.lang)
        return {
            "name": "discuss",
            "role_message": self._role(),
            "task_messages": self._task(prompts.discuss_task(self.b, facts, self.today, self.lang, resumed)),
            "functions": [
                self._tool(
                    "record_payment_plan",
                    "Record when the caller will pay.",
                    {"pay_date": {"type": "string", "description": "YYYY-MM-DD. Leave out if paying today."}},
                    [],
                    self._record_payment_plan,
                ),
                self._tool("send_payment_link", "Send a payment link to the caller's registered mobile.", {}, [], self._send_payment_link),
                self._tool(
                    "mark_already_paid",
                    "The caller says they have already paid. Ask once when and how, if they haven't said.",
                    {
                        "paid_on": {"type": "string", "description": "YYYY-MM-DD if they said when."},
                        "method": {"type": "string", "description": "How they paid, if they said (UPI, branch, app...)."},
                    },
                    [],
                    self._mark_already_paid,
                ),
                self._tool(
                    "report_hardship",
                    "The caller can't pay because of financial difficulty, job loss, illness or similar.",
                    {"summary": {"type": "string", "description": "Their situation in a few words."}},
                    ["summary"],
                    self._report_hardship,
                ),
                self._tool(
                    "raise_dispute",
                    "The caller says the amount is wrong or the loan is not theirs.",
                    {
                        "kind": {"type": "string", "enum": ["amount_wrong", "not_my_loan", "other"]},
                        "summary": {"type": "string", "description": "What they said, in a few words."},
                    },
                    ["kind", "summary"],
                    self._raise_dispute,
                ),
            ],
        }

    def third_party_node(self, resumed: bool = False) -> NodeConfig:
        return {
            "name": "third_party",
            "role_message": self._role(),
            "task_messages": self._task(prompts.third_party_task(self.b)),
            "functions": [
                self._tool(
                    "confirm_identity",
                    "The borrower has come to the phone.",
                    {"who": {"type": "string", "enum": ["borrower"]}},
                    ["who"],
                    self._confirm_identity,
                )
            ],
        }

    def callback_node(self, resumed: bool = False) -> NodeConfig:
        return {
            "name": "callback",
            "role_message": self._role(),
            "task_messages": self._task(prompts.callback_task(self.b, self.today)),
            "functions": [],
        }

    def closing_node(self, reason: str) -> NodeConfig:
        return {
            "name": "closing",
            "role_message": self._role(),
            "task_messages": self._task(prompts.closing_task(reason, self._summary_hints(), self.lang)),
            "functions": [],
            # No end_conversation here: the session hangs up only once the goodbye has played
            # and the caller stayed quiet (see CallSession._end_after_goodbye), so a caller who
            # cuts in or asks something during the goodbye is still answered.
        }

    def scripted_end_node(self, name: str, phrase_key: str) -> NodeConfig:
        return {
            "name": name,
            "task_messages": self._task("The call is over. Do not say anything more."),
            "functions": [],
            "pre_actions": [{"type": "end_conversation", "text": phrase(phrase_key, self.lang)}],
            "respond_immediately": False,
        }

    def node_by_name(self, name: str | None, resumed: bool | str = True) -> NodeConfig | None:
        builders = {
            "greeting": lambda: self.greeting_node(first=False),
            "verify": lambda: self.verify_node(resumed),
            "discuss": lambda: self.discuss_node(resumed),
            "third_party": lambda: self.third_party_node(resumed),
            "callback": lambda: self.callback_node(resumed),
        }
        return builders[name]() if name in builders else None

    def _summary_hints(self) -> list[str]:
        s = self.state
        hints = []
        if s.payment_plan and s.payment_date:
            hints.append(f'Remind them, in a few words, that they plan to pay "{when(s.payment_date, self.today, self.lang)}".')
        if s.payment_link_sent:
            hints.append("Mention the payment link is on their phone.")
        if s.escalate_to_human:
            hints.append("Mention that someone from the team will call them.")
        if s.callback_at:
            at = datetime.fromisoformat(s.callback_at)
            hints.append(f'Confirm you will call back "{datetime_words(at, self.today, self.lang)}".')
        return hints

    # --- handlers ----------------------------------------------------------------------

    async def _confirm_identity(self, args: dict, fm: FlowManager):
        who = args.get("who")
        s = self.state
        if who == "borrower":
            s.contact = "borrower"
            return _result("ok"), (self.discuss_node() if s.verified else self.verify_node())
        if who == "third_party":
            s.contact = "third_party"
            return _result("ok"), self.third_party_node()
        if who == "wrong_number":
            s.contact = "wrong_number"
            s.end_reason = "completed"
            return _result("ok"), self.scripted_end_node("wrong_number", "wrong_number")
        if who == "busy":
            s.contact = "borrower"
            return _result("ok"), self.callback_node()
        return _result("invalid", "Ask again who you are speaking with."), None

    async def _verify_identity(self, args: dict, fm: FlowManager):
        # A date said in the last two caller turns counts, even if it came before the question
        # or one line before the model got round to verifying (golden G07, two runs).
        answered_early = self.state.user_turns - self.state.date_turn <= 1 and bool(self.state.date_text)
        if self._verify_asked_at is not None and self.state.user_turns <= self._verify_asked_at and not answered_early:
            # (A caller who said their date of birth before being asked, e.g. during the greeting,
            # has answered: golden case G07.)
            # The model called this before the caller answered: it can only have guessed.
            logger.warning("verify_identity called before the caller answered; refused")
            result = _result(
                "not_answered",
                "The caller hasn't answered yet. Ask the question and wait for their answer; never fill in or guess it.",
            )
            # If the question was already asked in this reply, stay quiet and wait: running the
            # LLM again made it repeat the whole question word for word (eval S11).
            return result, (NO_RESPONSE if self.spoke_this_response() else None)
        dob = _correct_hindi_year(args.get("dob"), self.state.date_text or self.state.last_user_text)
        r = verify_identity(self.state, dob=dob, last4=args.get("last4"))
        if r.status == "verified":
            await self._emit("verified", {})
            return _result("verified"), self.discuss_node()
        if r.status == "locked":
            self.state.end_reason = "completed"
            return _result("failed"), self.scripted_end_node("close_unverified", "close_unverified")
        method = "date of birth" if self.b.verification_method == "dob" else "last four digits of the registered mobile number"
        if r.status == "readback":
            return _result(
                "not_matched_yet",
                f'Read back what you heard, word for word: "{r.heard}", and ask if that is right. If they confirm it, '
                "call verify_identity again with the same value; if they correct it, call it with the corrected value.",
            ), None
        if r.status == "mismatch":
            return _result(
                "no_match",
                f"Say politely that it doesn't match our records and ask for their {method} once more. Don't reveal anything.",
                attempts_left=r.attempts_left,
            ), None
        if r.status == "wrong_kind":
            return _result("wrong_kind", f"Ask specifically for their {method}."), None
        return _result("unclear", f"You didn't get a complete {method}. Ask them to say it again clearly."), None

    async def _record_payment_plan(self, args: dict, fm: FlowManager):
        pay_date = args.get("pay_date")
        # "parso", "तरसों", "do din baad": the date comes from the caller's words, not the
        # model's arithmetic (it mixes up कल/परसों and weekday offsets).
        offset = relative_day_offset(self.state.last_user_text)
        # "aaj" isn't used: "aaj nahi, Friday ko" would wrongly become today.
        if offset and offset <= PTP_MAX_DAYS:
            resolved = (self.today + timedelta(days=offset)).isoformat()
            if resolved != pay_date:
                logger.info(f"pay_date {pay_date!r} -> {resolved!r} from caller's words")
            pay_date = resolved
        r = evaluate_payment_plan(self.state, self.today, pay_date)
        if r.status == "ok":
            self.state.note(f"Plans to pay on {r.pay_date.isoformat()}.")
            offer = "" if self.state.payment_link_sent else " Then offer to send a payment link to their phone."
            return _result("recorded", f'Confirm in one short sentence that they will pay "{r.spoken_date}".{offer}', plan=r.plan), None
        if r.status == "past":
            return _result("rejected", "That date has passed. Ask for a date from today onwards."), None
        if r.status == "too_far":
            return _result(
                "rejected",
                f"That's more than {PTP_MAX_DAYS} days away, which you can't record. Gently ask whether an earlier date "
                "within the next month is possible. If they can't because of money trouble, call report_hardship.",
            ), None
        return _result("unclear", "Ask for the exact date they will pay."), None

    async def _send_payment_link(self, args: dict, fm: FlowManager):
        s = self.state
        if s.payment_link_sent:
            return _result("already_sent", "The link was already sent. Tell them it's on their phone."), None
        if s.payment_link_failures >= 2:
            return _result("unavailable", "Don't try again. Say they can pay in the Lumen Finance app, or the team will send the link later."), None
        amount = self.b.amount_to_collect(self.today)
        try:
            link = await self._with_fillers(fm, self.payment_links.create_and_send(self.b.borrower_id, amount))
        except PaymentLinkError:
            s.payment_link_failures += 1
            s.note("Payment link failed to send.")
            if s.payment_link_failures == 1:
                return _result(
                    "failed",
                    "The caller has heard you start sending it. Apologise: the link didn't go through. Offer to try once "
                    "more, or say they can also pay in the Lumen Finance app.",
                ), None
            return _result("failed", "Apologise; it failed again. Say they can pay in the Lumen Finance app, or the team will send the link later."), None
        s.payment_link_sent = True
        s.note("Payment link sent.")
        await self._emit("payment_link", {"url": link.url})
        return _result(
            "sent",
            "The caller has already heard you say you're sending it. Confirm in a few words that it's been sent by SMS "
            "and WhatsApp to their registered number. If nothing else is open (the plan is settled), call end_call with "
            "reason completed in this same response; don't ask whether there's anything else.",
        ), None

    async def _mark_already_paid(self, args: dict, fm: FlowManager):
        s = self.state
        s.already_paid = True
        s.paid_on = parse_iso_date(args.get("paid_on"))
        detail = " ".join(x for x in [f"on {s.paid_on.isoformat()}" if s.paid_on else "", f"via {args['method']}" if args.get("method") else ""] if x)
        s.note(f"Says already paid{(' ' + detail) if detail else ''}; needs reconciliation.")
        return _result(
            "noted",
            "Thank them. Say payments can take a day or two to show, and the team will check it; they don't need to do "
            "anything now. Don't ask them to pay again. Then wrap up.",
        ), None

    async def _report_hardship(self, args: dict, fm: FlowManager):
        s = self.state
        s.hardship = True
        summary = (args.get("summary") or "").strip()[:200]
        s.escalate(f"hardship: {summary}" if summary else "hardship")
        return _result(
            "escalated",
            "Respond with real empathy in one sentence. Say someone from our team will call them to talk it through; "
            "promise nothing else. Then ask one thing only: when would suit them for that call (between 8 a.m. and 7 p.m.; "
            "in Hindi \"सुबह आठ से शाम सात बजे के बीच\"); if they give a time, call schedule_callback, and if they don't, "
            "say the team will call soon. Don't ask for a payment date: it is a hardship call. If they offer a date "
            "themselves, call record_payment_plan.",
        ), None

    async def _raise_dispute(self, args: dict, fm: FlowManager):
        s = self.state
        s.dispute = True
        kind = args.get("kind") or "other"
        summary = (args.get("summary") or "").strip()[:200]
        s.escalate(f"dispute ({kind}): {summary}" if summary else f"dispute ({kind})")
        return _result(
            "escalated",
            "Don't argue and don't ask for payment now. Say you've noted it and the team will review it and call them "
            "back. Then ask when would be a good time for the team to call them (between 8 a.m. and 7 p.m.; in Hindi \"सुबह आठ से शाम सात बजे के बीच\"); if they give a time, call schedule_callback with it. Then wrap up.",
        ), None

    async def _end_call(self, args: dict, fm: FlowManager):
        reason = args.get("reason") or "completed"
        s = self.state
        # No "has the caller answered yet?" guard here: the goodbye is spoken in full and the call
        # stays open for a moment after it (CallSession), so a caller who still has something to
        # say is heard and the call goes on. A guard made the model ask "anything else?" and, on
        # 2026-12-17, say its rule aloud ("Wait, I should not say goodbye myself").
        if reason == "completed" and self.said_this_response().rstrip().endswith("?"):
            # It has just asked the caller something ("Shall I send the link?"): hear the answer
            # first. Stay quiet (no new LLM run), so the model doesn't talk about this refusal.
            return _result("not_yet", "You just asked the caller a question; wait for their answer."), NO_RESPONSE
        if reason == "refused_verification":
            s.verification_refused = True
        if reason == "abusive":
            s.note("Caller was abusive; call ended politely.")
        s.end_reason = "stop_requested" if reason in ("stop_requested", "abusive") else "completed"
        return _result("ending"), self.closing_node(reason)

    async def _request_human(self, args: dict, fm: FlowManager):
        s = self.state
        s.human_requested = True
        reason = (args.get("reason") or "").strip()[:200]
        s.escalate(f"asked for a human: {reason}" if reason else "asked for a human")
        return _result(
            "escalated",
            "Say you've asked a colleague from the team to call them back about it. Ask once if there's a time that suits them (between 8 a.m. and 7 p.m.; in Hindi \"सुबह आठ से शाम सात बजे के बीच\"); if they give one, call schedule_callback with it. "
            "If they don't give a time, that's fine: say the team will call them soon, and don't ask again. Then, if nothing else is open, call end_call.",
        ), None

    async def _schedule_callback(self, args: dict, fm: FlowManager):
        if not mentions_a_time(self.state.last_user_text):
            logger.warning("schedule_callback with no time from the caller; refused")
            return _result(
                "not_answered",
                "The caller hasn't said when to call. Don't book a time yourself. If you haven't asked yet, ask once, briefly; "
                "if you already asked, don't ask again: say the team will call them soon and carry on.",
            ), (NO_RESPONSE if self.spoke_this_response() else None)
        r = evaluate_callback(self.state, self.now(), args.get("when"))
        if r.status == "ok":
            self.state.note(f"Callback requested for {self.state.callback_at}.")
            if self.state.escalation_reasons:
                # A time for the team's call after hardship, a dispute or a request for a human:
                # the conversation goes on.
                return _result("scheduled", f'Confirm in a few words that the team will call "{r.spoken}", then carry on.'), None
            return _result("scheduled", f'Confirm you will call them "{r.spoken}". Then call end_call with reason completed.'), None
        if r.status == "outside_hours":
            return _result("rejected", "We only call between 8 a.m. and 7 p.m. Ask for a time in that window."), None
        if r.status == "past":
            return _result("rejected", "That time has passed. Ask for a later time."), None
        if r.status == "too_far":
            return _result("rejected", "That's too far away. Ask for a time within the next two weeks."), None
        return _result("unclear", "Ask for a specific day and time."), None

    async def _switch_language(self, args: dict, fm: FlowManager):
        lang = args.get("language")
        if lang not in LANGUAGES:
            return _result("invalid"), None
        if lang == self.state.language:
            return _result("unchanged"), None
        self.state.set_language(lang)
        if self.on_language_change:
            await self.on_language_change(lang)
        await self._emit("language", {"language": lang})
        return _result("switched", language=prompts.LANGUAGE_NAMES[lang]), self.node_by_name(fm.current_node)

    # --- helpers -----------------------------------------------------------------------

    async def _with_fillers(self, fm: FlowManager, work: Awaitable):
        """Speak a holding phrase at once, and a second one if the tool is slow.

        Fillers are TTSSpeakFrames kept out of the LLM context: inserting an assistant
        message between a tool call and its result breaks strict chat APIs.
        """
        lang = self.lang
        await fm.worker.queue_frame(TTSSpeakFrame(phrase("filler_link", lang), append_to_context=False))

        async def slow():
            await asyncio.sleep(self.slow_filler_after_s)
            await fm.worker.queue_frame(TTSSpeakFrame(phrase("filler_link_slow", lang), append_to_context=False))

        task = asyncio.create_task(slow())
        try:
            return await work
        finally:
            task.cancel()

    async def _emit(self, kind: str, data: dict) -> None:
        if self.on_event:
            await self.on_event(kind, data)
