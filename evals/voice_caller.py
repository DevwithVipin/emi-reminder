"""Scripted voice caller, for measuring latency without a person on the line.

Joins the running agent (`make run`) over WebRTC like Chrome does, speaks pre-synthesised
caller lines, waits for each agent reply to finish, then speaks the next. The server records
the call as usual (stereo WAV), so `make latency` measures it exactly like a live call.

    uv run python -m evals.voice_caller en    # Rahul (B001), English
    uv run python -m evals.voice_caller hi    # Irfan (B007), Hindi

Costs real quota: the caller's lines are synthesised (Deepgram for English, Sarvam for Hindi)
and every agent reply uses the live LLM and TTS chains. The lines are fixed, so the agent's
replies may not always fit them; that doesn't matter for timing.
"""
import asyncio, base64, fractions, io, json, sys, time, wave

import av
import httpx
import numpy as np
from aiortc import MediaStreamTrack, RTCPeerConnection, RTCSessionDescription

from lumen_agent.config import get_settings

RATE = 48000
FRAME = 960  # 20 ms
s = get_settings()

CALLS = {
    "en": ("B001", [
        "Yes, speaking.",
        "My date of birth is fourteenth March, nineteen eighty eight.",
        "Okay. I will pay on the due date.",
        "Yes, please send me the payment link.",
        "No, that's all. Thank you.",
    ]),
    "hi": ("B007", [
        "हाँ जी, मैं इरफ़ान बोल रहा हूँ।",
        "मेरी जन्म तिथि तीस जनवरी उन्नीस सौ उन्यासी है।",
        "अभी पैसे थोड़े कम हैं, मैं परसों पेमेंट कर दूँगा।",
        "हाँ, लिंक भेज दीजिए।",
        "नहीं, बस इतना ही। धन्यवाद।",
    ]),
}


def synth(text: str, lang: str) -> np.ndarray:
    if lang == "en":
        r = httpx.post(f"https://api.deepgram.com/v1/speak?model=aura-2-apollo-en&encoding=linear16&sample_rate={RATE}&container=none",
                       headers={"Authorization": f"Token {s.secret('deepgram')}"}, json={"text": text}, timeout=30)
        r.raise_for_status()
        return np.frombuffer(r.content, np.int16)
    r = httpx.post("https://api.sarvam.ai/text-to-speech", headers={"api-subscription-key": s.secret("sarvam")},
                   json={"text": text, "target_language_code": "hi-IN", "speaker": "rohan", "model": "bulbul:v3",
                         "speech_sample_rate": 24000}, timeout=30)
    r.raise_for_status()
    w = wave.open(io.BytesIO(base64.b64decode(r.json()["audios"][0])))
    x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32)
    return np.interp(np.arange(len(x) * 2) / 2, np.arange(len(x)), x).astype(np.int16)


class Caller(MediaStreamTrack):
    kind = "audio"

    def __init__(self):
        super().__init__()
        self.buf = np.zeros(0, np.int16)
        self.t0 = None
        self.n = 0

    def say(self, pcm):
        self.buf = np.concatenate([self.buf, pcm])

    @property
    def talking(self):
        return len(self.buf) > 0

    async def recv(self):
        if self.t0 is None:
            self.t0 = time.monotonic()
        wait = self.t0 + self.n * FRAME / RATE - time.monotonic()
        if wait > 0:
            await asyncio.sleep(wait)
        chunk, self.buf = self.buf[:FRAME], self.buf[FRAME:]
        if len(chunk) < FRAME:
            chunk = np.concatenate([chunk, np.zeros(FRAME - len(chunk), np.int16)])
        f = av.AudioFrame.from_ndarray(chunk.reshape(1, -1), format="s16", layout="mono")
        f.sample_rate, f.pts, f.time_base = RATE, self.n * FRAME, fractions.Fraction(1, RATE)
        self.n += 1
        return f


async def main(lang: str):
    borrower, lines = CALLS[lang]
    audio = [synth(t, lang) for t in lines]
    pc = RTCPeerConnection()
    caller = Caller()
    pc.addTransceiver(caller, direction="sendrecv")
    agent = {"last_voice": 0.0, "spoke": False, "ended": False}
    events = []

    @pc.on("track")
    def on_track(track):
        async def consume():
            try:
                while True:
                    fr = await track.recv()
                    x = fr.to_ndarray().astype(np.float32)
                    if np.sqrt(np.mean(x ** 2)) > 300:
                        agent["last_voice"], agent["spoke"] = time.monotonic(), True
            except Exception:
                agent["ended"] = True
        asyncio.ensure_future(consume())

    dc = pc.createDataChannel("events")

    @dc.on("message")
    def on_msg(m):
        try:
            d = json.loads(m)
        except Exception:
            return
        if d.get("type") in ("latency", "call_ended", "outcome"):
            events.append(d)

    async def ping():
        while True:
            await asyncio.sleep(1)
            if dc.readyState == "open":
                dc.send(f"ping: {int(time.time() * 1000)}")
    pinger = asyncio.ensure_future(ping())

    await pc.setLocalDescription(await pc.createOffer())
    async with httpx.AsyncClient() as c:
        ans = (await c.post(f"http://{s.host}:{s.port}/api/offer", json={"sdp": pc.localDescription.sdp,
               "type": pc.localDescription.type, "borrower_id": borrower}, timeout=30)).json()
    await pc.setRemoteDescription(RTCSessionDescription(sdp=ans["sdp"], type=ans["type"]))

    async def agent_done(quiet=1.3, limit=25):
        start = time.monotonic()
        while time.monotonic() - start < limit:
            await asyncio.sleep(0.05)
            if agent["ended"] or pc.connectionState in ("closed", "failed"):
                return False
            if agent["spoke"] and not caller.talking and time.monotonic() - agent["last_voice"] > quiet:
                return True
        return True

    for i, pcm in enumerate(audio):
        if not await agent_done():
            break
        agent["spoke"] = False
        print(f"caller: {lines[i]}", flush=True)
        caller.say(pcm)
    await agent_done(quiet=2.5)
    await asyncio.sleep(3)
    if dc.readyState == "open":
        dc.send(json.dumps({"type": "hangup"}))
    await asyncio.sleep(3)
    pinger.cancel()
    await pc.close()
    print("ui latency events (ms):", [e.get("data", e).get("ms") if isinstance(e.get("data", e), dict) else e for e in events if e.get("type") == "latency"])


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "en"))
