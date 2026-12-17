"""Text-mode pieces: run the real call pipeline with text in place of audio.

- TextInput emits a caller's turn exactly the way Deepgram Flux does (proposed turn start,
  a finalized transcript, proposed turn stop), so turn handling is the voice path's.
- TextSpeech stands where the TTS would: it lets LLM text through to the context, turns
  the code's own spoken lines (greeting, fillers) into the frames a TTS would produce, keeps
  a log of everything "spoken", and knows when the agent has finished its reply.
- ScriptedLLM answers from a Python policy instead of an API, for tests without keys.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from pipecat.frames.frames import (
    EndFrame,
    Frame,
    FunctionCallFromLLM,
    FunctionCallInProgressFrame,
    FunctionCallResultFrame,
    FunctionCallCancelFrame,
    LLMAssistantPushAggregationFrame,
    LLMFullResponseEndFrame,
    LLMFullResponseStartFrame,
    LLMTextFrame,
    ProposedUserStartedSpeakingFrame,
    ProposedUserStoppedSpeakingFrame,
    TranscriptionFrame,
    TTSSpeakFrame,
    TTSTextFrame,
    CancelFrame,
)
from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
from pipecat.services.openai.llm import OpenAILLMService
from pipecat.utils.text.base_text_aggregator import TextType
from pipecat.utils.time import time_now_iso8601


class TextInput(FrameProcessor):
    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        await self.push_frame(frame, direction)

    async def say(self, text: str, language: str | None = None) -> None:
        await self.broadcast_frame(ProposedUserStartedSpeakingFrame)
        await self.push_frame(TranscriptionFrame(text, "caller", time_now_iso8601(), language, finalized=True))
        await self.broadcast_frame(ProposedUserStoppedSpeakingFrame)


@dataclass
class Spoken:
    kind: str  # "llm" (generated reply) or "scripted" (greeting, filler, scripted close)
    text: str
    at: float  # time.monotonic() when it started
    in_context: bool = True
    # Whether the caller was verified when this was generated, judged in stream order the
    # same way the guardrail judges it (None when the driver doesn't track verification).
    verified: bool | None = None


@dataclass
class _Reply:
    parts: list[str] = field(default_factory=list)
    started: float | None = None  # when its first text came out (before any tool it calls)
    verified: bool | None = None


class TextSpeech(FrameProcessor):
    """Stands in for TTS + audio output in text mode."""

    def __init__(self, quiet_s: float = 0.4, verified_fn: Callable[[], bool] | None = None, **kwargs):
        super().__init__(**kwargs)
        self.spoken: list[Spoken] = []
        self.verified_fn = verified_fn  # e.g. lambda: session.state.verified
        self._stream_verified: bool | None = None
        self.quiet_s = quiet_s
        self.ended = asyncio.Event()
        self._reply: _Reply | None = None
        self._in_response = False
        self._calls_in_progress = 0
        self._followup_pending = False
        self._expecting = False
        self._last_activity = time.monotonic()

    def expect_reply(self) -> None:
        """Called by the driver right after the caller speaks."""
        self._expecting = True
        self._last_activity = time.monotonic()

    def busy(self) -> bool:
        return self._expecting or self._in_response or self._calls_in_progress > 0 or self._followup_pending

    async def wait_until_done(self, timeout_s: float = 60.0) -> bool:
        """Wait until the agent has finished replying (or the call ended). False on timeout."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.ended.is_set():
                return True
            if not self.busy() and time.monotonic() - self._last_activity >= self.quiet_s:
                return True
            await asyncio.sleep(0.05)
        return False

    async def process_frame(self, frame: Frame, direction: FrameDirection):
        await super().process_frame(frame, direction)
        if direction == FrameDirection.DOWNSTREAM:
            self._last_activity = time.monotonic()

        if isinstance(frame, TTSSpeakFrame):
            self.spoken.append(Spoken("scripted", frame.text, time.monotonic(), frame.append_to_context, self._verified()))
            text_frame = TTSTextFrame(frame.text, TextType.SENTENCE)
            text_frame.append_to_context = frame.append_to_context
            await self.push_frame(text_frame)
            if frame.append_to_context and not self._in_response:
                await self.push_frame(LLMAssistantPushAggregationFrame())
            return

        if isinstance(frame, LLMFullResponseStartFrame):
            self._in_response = True
            self._expecting = False
            self._followup_pending = False
            self._reply = _Reply(verified=self._verified())
        elif isinstance(frame, LLMTextFrame) and self._reply is not None:
            if self._reply.started is None:
                self._reply.started = time.monotonic()
            self._reply.parts.append(frame.text)
        elif isinstance(frame, LLMFullResponseEndFrame):
            self._in_response = False
            if self._reply and "".join(self._reply.parts).strip():
                self.spoken.append(
                    Spoken("llm", "".join(self._reply.parts).strip(), self._reply.started or time.monotonic(),
                           verified=self._reply.verified)
                )
            self._reply = None
        elif isinstance(frame, FunctionCallInProgressFrame):
            self._calls_in_progress += 1
        elif isinstance(frame, (FunctionCallResultFrame, FunctionCallCancelFrame)):
            self._calls_in_progress = max(0, self._calls_in_progress - 1)
            if self.verified_fn is not None:
                self._stream_verified = self.verified_fn()
            # A reply or node change follows, unless the handler asked for none (NO_RESPONSE:
            # the result says run_llm=False and no transition is pending).
            props = getattr(frame, "properties", None)
            silent = isinstance(frame, FunctionCallResultFrame) and (
                getattr(props, "run_llm", None) is False and getattr(props, "on_context_updated", None) is None
            )
            self._followup_pending = not silent
        elif isinstance(frame, (EndFrame, CancelFrame)):
            self.ended.set()

        await self.push_frame(frame, direction)

    def _verified(self) -> bool | None:
        if self.verified_fn is None:
            return None
        if self._stream_verified is None:
            self._stream_verified = self.verified_fn()
        return self._stream_verified


# --- scripted LLM for tests --------------------------------------------------------------

Step = tuple  # ("say", text) | ("call", name, args)
Policy = Callable[[list[dict], list[str]], list[Step]]


class ScriptedLLM(OpenAILLMService):
    """An OpenAI-compatible LLM service whose replies come from a Python policy.

    The policy sees the context messages and the names of the tools on offer, and returns
    steps: ("say", text) and/or ("call", function_name, args).
    """

    def __init__(self, policy: Policy, **kwargs):
        super().__init__(api_key="scripted", **kwargs)
        self.policy = policy
        self.requests: list[dict] = []

    async def _process_context(self, context):
        messages = context.get_messages()
        tools = []
        if context.tools and getattr(context.tools, "standard_tools", None):
            tools = [t.name for t in context.tools.standard_tools]
        self.requests.append({"messages": messages, "tools": tools})
        steps = self.policy(messages, tools)
        calls = []
        for step in steps:
            if step[0] == "say":
                await self.push_frame(LLMTextFrame(step[1]))
            elif step[0] == "call":
                calls.append(
                    FunctionCallFromLLM(
                        function_name=step[1],
                        tool_call_id=f"call_{uuid.uuid4().hex[:8]}",
                        arguments=step[2] if len(step) > 2 else {},
                        context=context,
                    )
                )
        if calls:
            await self.run_function_calls(calls)


def last_user_text(messages: list[dict]) -> str:
    for m in reversed(messages):
        if m.get("role") == "user":
            content = m.get("content")
            if isinstance(content, list):
                return " ".join(p.get("text", "") for p in content if isinstance(p, dict))
            return content or ""
    return ""


def last_tool_result(messages: list[dict]) -> dict | None:
    for m in reversed(messages):
        if m.get("role") == "tool":
            try:
                return json.loads(m.get("content") or "{}")
            except (TypeError, ValueError):
                return None
        if m.get("role") == "user":
            return None
    return None
