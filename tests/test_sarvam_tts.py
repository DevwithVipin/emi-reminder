"""SentenceFlushSarvamTTS: each context ends only on the "final" of its own last flush, so a
filler spoken in the middle of a reply neither waits for the reply nor cuts it short."""

import asyncio
import json

from lumen_agent.services.sarvam_tts import SentenceFlushSarvamTTS


class FakeWS:
    def __init__(self, messages=()):
        self.sent, self.messages = [], list(messages)

    async def send(self, m):
        self.sent.append(json.loads(m))

    def __aiter__(self):
        return self._gen()

    async def _gen(self):
        for m in self.messages:
            yield json.dumps(m)


def make(messages=()):
    tts = SentenceFlushSarvamTTS(api_key="x", settings=SentenceFlushSarvamTTS.Settings(voice="priya"))
    ws = FakeWS(messages)
    tts._get_websocket = lambda: ws
    closed = []

    async def close(cid):
        closed.append(cid)

    tts._close = close
    tts.audio_context_available = lambda cid: True
    return tts, ws, closed


def final():
    return {"type": "event", "data": {"event_type": "final"}}


def test_context_closes_on_its_last_final_not_the_first():
    async def run():
        tts, ws, closed = make([final(), final()])
        tts._flushes.extend([("reply", 0), ("reply", 1)])  # two sentences flushed
        await tts.flush_audio("reply")  # all text sent; two finals still due
        assert closed == []
        await tts._receive_messages()
        assert closed == ["reply"]

    asyncio.run(run())


def test_filler_inside_a_reply_closes_on_its_own():
    async def run():
        # reply sentence, then a filler phrase, then the reply's next sentence
        tts, ws, closed = make([final(), final(), final()])
        tts._flushes.extend([("reply", 0), ("filler", 0), ("reply", 1)])
        await tts.flush_audio("filler")
        await tts.flush_audio("reply")
        await tts._receive_messages()
        assert closed == ["filler", "reply"]

    asyncio.run(run())


def test_end_of_context_with_nothing_pending_closes_at_once():
    async def run():
        tts, ws, closed = make()
        await tts.flush_audio("phrase")
        assert closed == ["phrase"]

    asyncio.run(run())


def test_heard_text_uses_each_sentences_real_audio_length():
    from lumen_agent.services.sarvam_tts import heard_from_sentences

    sentences = [["Understood.", 0.8], ["So you'll pay before the due date on Tuesday.", 2.4], ["Shall I send the link now?", 1.6]]
    assert heard_from_sentences(sentences, 0.5) == ""  # still inside the first word... none whole
    assert heard_from_sentences(sentences, 0.8) == "Understood."
    assert heard_from_sentences(sentences, 2.0) == "Understood. So you'll pay before…"  # 1.2 of 2.4 s
    assert heard_from_sentences(sentences, 3.3) == "Understood. So you'll pay before the due date on Tuesday."
    assert heard_from_sentences(sentences, 9.0) == "Understood. So you'll pay before the due date on Tuesday. Shall I send the link now?"
    # A sentence not synthesised yet can't have been heard.
    assert heard_from_sentences([["One.", 0.5], ["Two.", 0.0]], 5.0) == "One."



def audio(seconds=0.5, rate=22050):
    import base64

    return {"type": "audio", "data": {"audio": base64.b64encode(b"\0" * int(2 * rate * seconds)).decode()}}


def test_audio_still_owed_for_an_interrupted_reply_is_dropped():
    """Before: an interruption cleared the flush queue, so Sarvam's remaining audio for the cut
    reply was routed to the active context, which could be the next reply."""

    async def run():
        # Two sentences of the old reply were still owed when the caller cut in; then the new
        # reply's sentence arrives.
        tts, ws, closed = make([audio(), final(), audio(), final(), audio(), final()])
        appended = []

        async def append(cid, frame):
            appended.append(cid)

        tts.append_to_audio_context = append
        tts._flushes.extend([("old", 0), ("old", 1)])
        tts._sentences["old"] = [["One.", 0.0], ["Two.", 0.0]]
        tts._stale += len(tts._flushes)  # what on_audio_context_interrupted does
        tts._clear()
        tts._sentences["new"] = [["Hello again.", 0.0]]
        tts._flushes.append(("new", 0))
        await tts.flush_audio("new")
        await tts._receive_messages()
        assert set(appended) == {"new"}  # nothing of the old reply was played
        assert closed == ["new"] and tts._stale == 0
        assert tts._sentences["new"][0][1] > 0  # its audio length was measured

    asyncio.run(run())


# --- Leading silence (2026-12-18: Sarvam sent 0.15-0.8 s of silence before each sentence) ------


def pcm(silence_s, tone_s, rate=22050):
    import numpy as np

    t = np.arange(int(rate * tone_s)) / rate
    tone = (0.3 * 32767 * np.sin(2 * np.pi * 220 * t)).astype("<i2")
    return np.zeros(int(rate * silence_s), dtype="<i2").tobytes() + tone.tobytes()


def chunks(data, n=4):
    import base64

    size = len(data) // n // 2 * 2
    parts = [data[i:i + size] for i in range(0, len(data), size)]
    return [{"type": "audio", "data": {"audio": base64.b64encode(p).decode()}} for p in parts]


def test_trim_keeps_a_short_lead_before_speech():
    from lumen_agent.services.sarvam_tts import trim_leading_silence

    rate = 22050
    out = trim_leading_silence(pcm(0.6, 0.3), rate, keep_s=0.06)
    lead = len(out) / 2 / rate - 0.3
    assert 0.04 <= lead <= 0.08  # 0.6 s of silence became about 60 ms
    assert trim_leading_silence(pcm(0.4, 0.0), rate, 0.06) is None  # no speech yet: hold


def played(messages, flushes):
    async def run():
        tts, ws, closed = make(messages)
        tts._sample_rate = 22050
        frames = []

        async def append(cid, frame):
            frames.append((cid, frame.audio))

        tts.append_to_audio_context = append
        for cid, i in flushes:
            tts._sentences.setdefault(cid, []).append(["x", 0.0])
            tts._flushes.append((cid, i))
        await tts._receive_messages()
        return tts, frames

    return asyncio.run(run())


def test_first_sentence_starts_almost_at_once_later_ones_keep_a_pause():
    rate = 22050
    msgs = chunks(pcm(0.6, 0.4)) + [final()] + chunks(pcm(0.6, 0.4)) + [final()]
    tts, frames = played(msgs, [("reply", 0), ("reply", 1)])
    first = b"".join(a for _, a in frames[: len(frames) // 2])
    total = sum(len(a) for _, a in frames) / 2 / rate
    # 1.2 s of silence went in; about 0.06 + 0.25 s is left.
    assert 1.0 <= total <= 1.15
    assert len(first) / 2 / rate < 0.6
    # The heard-text bookkeeping counts only the audio actually played.
    assert abs(sum(s for _, s in tts._sentences["reply"]) - total) < 0.01


def test_a_sentence_with_no_speech_still_plays_at_its_final():
    tts, frames = played(chunks(pcm(0.3, 0.0), 2) + [final()], [("reply", 0)])
    assert sum(len(a) for _, a in frames) == len(pcm(0.3, 0.0))
