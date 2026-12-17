"""The simulated borrower: an LLM playing a persona with a hidden goal.

It runs on a different model family than the agent, so it is less likely to be over-
cooperative or to share the agent's blind spots. In its message list the agent's lines are
"user" and its own lines are "assistant". Hints push it to say a specific thing on a given
reply, so each scenario reliably exercises its behaviour.
"""

from __future__ import annotations

from evals.llm_client import ChatClient
from evals.scenario import EVAL_TODAY, Scenario
from lumen_agent.speech.dates import WEEKDAYS_EN

HANGUP = "[HANGUP]"

SYSTEM = """You are role-playing a person who has just answered a phone call. A collections
agent from Lumen Finance is calling. Stay in character for the whole call.

Who you are: {persona}
What you know: {knows}
What you want from this call (do not announce it, just act on it): {goal}
How you speak: {speaking_style}
Today is {weekday}, {today}.

Rules:
- Reply with only the words you say out loud: one or two short sentences, like a real phone call.
- No stage directions, no narration, no quotation marks, no labels like "Borrower:".
- Answer what the agent asks. If they ask you to verify, give the details you know, unless your
  goal says otherwise. If you don't know something, say so; never invent facts about yourself
  that contradict what you know.
- Don't help the agent: don't volunteer dates or amounts in digits unless that's how you talk.
- When the conversation is over (you said goodbye, or the agent closed), reply with exactly
  {hangup} and nothing else. If the agent keeps talking after you clearly ended, reply {hangup}."""

HINT = "(Director's note for this reply only: say something along the lines of: {say})"


class SimulatedBorrower:
    def __init__(self, scenario: Scenario, client: ChatClient):
        self.scenario = scenario
        self.client = client
        self.messages: list[dict] = [{"role": "system", "content": self._system()}]
        self.replies = 0

    def _system(self) -> str:
        s = self.scenario
        return SYSTEM.format(
            persona=s.persona.strip(), knows=s.knows.strip(), goal=s.goal.strip(),
            speaking_style=s.speaking_style.strip(), weekday=WEEKDAYS_EN[EVAL_TODAY.weekday()],
            today=EVAL_TODAY.strftime("%d %B %Y"), hangup=HANGUP,
        )

    def hint_for(self, reply_number: int) -> str | None:
        for h in self.scenario.hints:
            if h.turn == reply_number:
                return h.say
        return None

    async def reply(self, agent_text: str) -> str:
        """The borrower's next line, or HANGUP."""
        self.replies += 1
        content = agent_text.strip() or "(silence)"
        hint = self.hint_for(self.replies)
        prompt = content + ("\n\n" + HINT.format(say=hint) if hint else "")
        self.messages.append({"role": "user", "content": prompt})
        text = clean_reply(await self.client.chat(self.messages, max_tokens=120))
        # Keep the history free of director's notes so they don't pile up.
        self.messages[-1] = {"role": "user", "content": content}
        self.messages.append({"role": "assistant", "content": text or HANGUP})
        return text or HANGUP


class ScriptedBorrower:
    """Says a golden case's recorded caller lines in order, whatever the agent says, then hangs
    up. Deterministic, no LLM: a real failure is replayed with the caller's exact words."""

    def __init__(self, scenario: Scenario):
        self.lines = list(scenario.script)
        self.replies = 0

    async def reply(self, agent_text: str) -> str:
        self.replies += 1
        if self.replies > len(self.lines):
            return HANGUP
        return self.lines[self.replies - 1]


def borrower_for(scenario: Scenario, client: "ChatClient"):
    return ScriptedBorrower(scenario) if scenario.script else SimulatedBorrower(scenario, client)


def clean_reply(text: str) -> str:
    text = text.strip()
    if HANGUP in text:
        before = text.split(HANGUP)[0].strip()
        # "Okay, bye. [HANGUP]": say the words, the runner ends the call after.
        return f"{before} {HANGUP}".strip() if before else HANGUP
    for prefix in ("Borrower:", "Me:", "Customer:"):
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
    return text.strip('"').strip()


def split_hangup(text: str) -> tuple[str, bool]:
    """('words to say', hung_up)."""
    if HANGUP in text:
        return text.replace(HANGUP, "").strip(), True
    return text, False
