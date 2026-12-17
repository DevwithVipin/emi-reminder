"""Sarvam TTS that starts speaking each sentence as soon as it arrives.

Sarvam's streaming API buffers text until it holds `min_buffer_size` characters (at least 30)
or receives a flush. Pipecat flushes only at the end of a reply, so a short first sentence
("बढ़िया Rahul जी।") waited for the next one: measured 1.24 s to first audio, against 0.22 s
when flushed at once. The guardrail already releases whole sentences, so this service flushes
after every one.

Sarvam answers each flush, in order, with its audio and then a "final" event. Pipecat's handler
treats the first "final" as the end of the reply and closes its audio context, which would drop
every later sentence. Here each flush is queued with the context it belongs to, so audio and
"final" events are matched to the right context, and a context is closed only on the "final"
of its last flush. That matters for fixed phrases (fillers, silence check-ins): Pipecat speaks
them as contexts of their own, even in the middle of an LLM reply.

Interruptions. When the caller cuts in, Sarvam still owes audio and a "final" for every flush
already sent. All of it is discarded (counted as stale), so nothing of the interrupted reply
plays later or is attributed to the next reply. Sarvam gives no word timestamps, so each
sentence's audio length is recorded as it arrives: `heard_text` then says how much of a reply
was actually played (whole sentences by their real audio length, the cut sentence in proportion).

Leading silence. Sarvam starts each sentence's audio with 0.15-0.8 s of silence (measured on the
calls of 2026-12-18, Pipecat's TTFA metric). Played as is, that silence is added to every reply's
latency. Each sentence's audio is held until speech starts, then sent from just before it: the
first sentence of a reply keeps 60 ms, later sentences keep up to 250 ms as a natural pause.
"""

from __future__ import annotations

import base64
import json
from collections import OrderedDict, deque
from collections.abc import AsyncGenerator

from loguru import logger
from pipecat.audio.utils import detect_speech_onset
from pipecat.frames.frames import Frame, TTSAudioRawFrame, TTSStoppedFrame
from pipecat.services.sarvam.tts import SarvamTTSService

_KEEP_CONTEXTS = 8  # recent replies remembered for heard_text
LEAD_KEEP_FIRST_S = 0.06  # silence kept before the first word of a reply
LEAD_KEEP_LATER_S = 0.25  # silence kept before a later sentence (a natural pause)
LEAD_MAX_HOLD_S = 1.5  # never hold more audio than this while looking for speech


def trim_leading_silence(pcm: bytes, sample_rate: int, keep_s: float) -> bytes | None:
    """`pcm` from just before its first speech, or None if no speech has started yet."""
    onset = detect_speech_onset(pcm, sample_rate)
    if onset is None:
        return None
    start = max(0, onset - int(keep_s * sample_rate))
    return pcm[2 * start:]


class SentenceFlushSarvamTTS(SarvamTTSService):
    def __init__(self, *args, trim_silence: bool = True, **kwargs):
        super().__init__(*args, **kwargs)
        self._trim_silence = trim_silence
        self._clear()
        self._stale = 0  # flushes of interrupted replies whose audio and "final" must be dropped
        # context -> [[sentence text, seconds of audio received], ...]
        self._sentences: OrderedDict[str, list[list]] = OrderedDict()

    def _clear(self) -> None:
        self._flushes: deque[tuple[str, int]] = deque()  # (context, sentence index) per pending flush
        self._done: set[str] = set()  # contexts whose text has all been sent
        self._lead_key: tuple[str, int] | None = None  # flush whose leading silence is being cut
        self._lead_buf = bytearray()  # its audio held until speech starts
        self._lead_open = False  # speech has started for that flush: pass audio straight through

    def _pending(self, context_id: str) -> bool:
        return any(c == context_id for c, _ in self._flushes)

    async def on_audio_context_interrupted(self, context_id: str):
        # Everything Sarvam still owes for flushes already sent belongs to the interrupted reply.
        self._stale += len(self._flushes)
        if self._flushes:
            logger.debug(f"Sarvam: interrupted with {len(self._flushes)} sentence(s) pending; dropping their audio")
        self._clear()
        await super().on_audio_context_interrupted(context_id)

    async def run_tts(self, text: str, context_id: str) -> AsyncGenerator[Frame | None, None]:
        async for frame in super().run_tts(text, context_id):
            yield frame
        try:
            await self._get_websocket().send(json.dumps({"type": "flush"}))
            sentences = self._sentences.setdefault(context_id, [])
            self._sentences.move_to_end(context_id)
            while len(self._sentences) > _KEEP_CONTEXTS:
                self._sentences.popitem(last=False)
            sentences.append([text, 0.0])
            self._flushes.append((context_id, len(sentences) - 1))
        except Exception as e:
            logger.warning(f"Sarvam sentence flush failed ({e!r})")

    async def flush_audio(self, context_id: str | None = None):
        """End of a reply (or of a fixed phrase): close it once its last "final" has arrived."""
        if context_id is None:
            return
        if self._pending(context_id):
            self._done.add(context_id)
        else:
            await self._close(context_id)

    async def _close(self, context_id: str) -> None:
        self._done.discard(context_id)
        if self.audio_context_available(context_id):
            await self.append_to_audio_context(context_id, TTSStoppedFrame(context_id=context_id))
            await self.remove_audio_context(context_id)

    def heard_text(self, reply: str, played_s: float) -> str | None:
        """The part of `reply` that `played_s` seconds of its audio covered, or None if this
        service didn't speak it. Whole sentences count by their real audio length; the sentence
        playing when the caller cut in counts in proportion to how much of it played."""
        wanted = " ".join(reply.split())
        for context_id in reversed(self._sentences):
            sentences = self._sentences[context_id]
            joined = " ".join(" ".join(t.split()) for t, _ in sentences)
            if not sentences or (joined not in wanted and wanted not in joined):
                continue
            return heard_from_sentences(sentences, played_s)
        return None

    async def _receive_messages(self):
        async for message in self._get_websocket():
            if not isinstance(message, str):
                continue
            msg = json.loads(message)
            kind = msg.get("type")
            is_final = kind == "event" and msg.get("data", {}).get("event_type") == "final"
            if self._stale and kind == "audio":
                continue  # audio of an interrupted reply: never play it
            if self._stale and is_final:
                self._stale -= 1
                continue
            # Sarvam answers flushes in order, so the oldest pending flush owns this message.
            owner = self._flushes[0] if self._flushes else None
            context_id = owner[0] if owner else self.get_active_audio_context_id()
            if kind == "audio":
                await self.stop_ttfb_metrics()
                if context_id and self.audio_context_available(context_id):
                    audio = self._cut_lead(owner, base64.b64decode(msg["data"]["audio"]))
                    if audio:
                        await self._emit(owner, context_id, audio)
            elif is_final:
                if self._lead_buf and context_id and self.audio_context_available(context_id):
                    # The sentence ended before speech was found: play what was held, unchanged.
                    await self._emit(owner, context_id, bytes(self._lead_buf))
                self._lead_buf = bytearray()
                self._lead_key = None
                if self._flushes:
                    finished, _ = self._flushes.popleft()
                    if finished in self._done and not self._pending(finished):
                        await self._close(finished)
            elif kind == "error":
                await self.stop_all_metrics()
                error = f"TTS Error: {msg['data'].get('message')}"
                if request_id := msg["data"].get("request_id"):
                    error += f" (request ID: {request_id})"
                await self.push_error(error_msg=error)
                stuck = {c for c, _ in self._flushes} | self._done
                self._clear()
                self._stale = 0
                for cid in stuck:
                    await self._close(cid)


    def _cut_lead(self, owner: tuple[str, int] | None, audio: bytes) -> bytes:
        """Audio to play now for this chunk: held back while the sentence is still silent."""
        if not self._trim_silence:
            return audio
        key = owner or ("", -1)
        if key != self._lead_key:
            self._lead_key, self._lead_buf, self._lead_open = key, bytearray(), False
        if self._lead_open:
            return audio
        self._lead_buf += audio
        rate = self.sample_rate or 22050
        keep = LEAD_KEEP_FIRST_S if key[1] <= 0 else LEAD_KEEP_LATER_S
        trimmed = trim_leading_silence(bytes(self._lead_buf), rate, keep)
        if trimmed is None and len(self._lead_buf) < LEAD_MAX_HOLD_S * rate * 2:
            return b""
        out = trimmed if trimmed is not None else bytes(self._lead_buf)
        self._lead_buf, self._lead_open = bytearray(), True
        return out

    async def _emit(self, owner: tuple[str, int] | None, context_id: str, audio: bytes) -> None:
        if owner and owner[0] in self._sentences and owner[1] < len(self._sentences[owner[0]]):
            self._sentences[owner[0]][owner[1]][1] += len(audio) / (2 * (self.sample_rate or 22050))
        frame = TTSAudioRawFrame(audio, self.sample_rate, 1, context_id=context_id)
        await self.append_to_audio_context(context_id, frame)


def heard_from_sentences(sentences: list[list], played_s: float) -> str:
    """[[text, audio seconds], ...] and seconds played -> the words heard ("" if none)."""
    heard: list[str] = []
    left = played_s
    for text, secs in sentences:
        if secs <= 0:
            break  # not synthesised yet, so not played
        if left >= secs - 0.05:
            heard.append(text.strip())
            left -= secs
            continue
        words = text.split()
        n = int(len(words) * max(left, 0.0) / secs)
        if n:
            heard.append(" ".join(words[:n]) + "…")
        break
    return " ".join(heard)
