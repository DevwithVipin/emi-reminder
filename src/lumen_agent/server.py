"""Local demo server: serves the browser client and starts one call per WebRTC connection.

    uv run lumen-agent            # then open http://127.0.0.1:7860 in Chrome
"""

from __future__ import annotations

import asyncio
from datetime import date

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from loguru import logger
from pipecat.audio.vad.silero import SileroVADAnalyzer
from pipecat.audio.vad.vad_analyzer import VADParams
from pipecat.transports.base_transport import TransportParams
from pipecat.transports.smallwebrtc.request_handler import SmallWebRTCRequest, SmallWebRTCRequestHandler
from pipecat.transports.smallwebrtc.transport import SmallWebRTCTransport

from lumen_agent.config import PROJECT_ROOT, get_settings, today
from lumen_agent.data import Borrower, BorrowerRepository
from lumen_agent.pipeline import CallSession
from lumen_agent.services.registry import ProviderConfigError, build_stt, build_tts
from lumen_agent.speech.dates import dob_words
from lumen_agent.store import OutcomeStore

CLIENT = PROJECT_ROOT / "client" / "index.html"

app = FastAPI(title="Lumen Finance EMI reminder agent")


@app.on_event("startup")
async def _check_keys() -> None:
    import asyncio

    from lumen_agent.services.registry import probe_llm_keys

    asyncio.get_running_loop().create_task(probe_llm_keys(get_settings()))
webrtc = SmallWebRTCRequestHandler()
repo = BorrowerRepository()
store = OutcomeStore()
active: set[asyncio.Task] = set()


@app.get("/")
async def index():
    return FileResponse(CLIENT)


@app.get("/api/borrowers")
async def borrowers():
    """Mock borrowers for the picker, with what the caller needs to pass verification."""
    t = today()
    out = []
    for b in repo.all():
        snap = b.snapshot(t)
        snap["verify_with"] = (
            f"Date of birth: {dob_words(b.dob, 'en')} ({b.dob.isoformat()})"
            if b.verification_method == "dob"
            else f"Last 4 digits of mobile: {b.phone_last4}"
        )
        out.append(snap)
    return {"today": t.isoformat(), "borrowers": out}


@app.get("/api/calls/{call_id}")
async def call_record(call_id: str):
    """The outcome record, once the call has ended (the client polls this after hang-up)."""
    record = await asyncio.to_thread(store.get, call_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Not finished yet")
    return record.model_dump(mode="json")


@app.post("/api/offer")
async def offer(body: dict):
    borrower_id = body.get("borrower_id")
    try:
        borrower = repo.get(borrower_id)
    except KeyError:
        raise HTTPException(status_code=400, detail=f"Unknown borrower_id {borrower_id!r}")

    request = SmallWebRTCRequest(
        sdp=body["sdp"],
        type=body["type"],
        pc_id=body.get("pc_id"),
        restart_pc=body.get("restart_pc"),
        request_data={"borrower_id": borrower_id},
    )

    async def on_connection(connection):
        task = asyncio.create_task(run_call(connection, borrower))
        active.add(task)
        task.add_done_callback(active.discard)

    answer = await webrtc.handle_web_request(request, on_connection)
    if answer is None:
        raise HTTPException(status_code=500, detail="No SDP answer")
    return answer


async def run_call(connection, borrower: Borrower) -> None:
    settings = get_settings()
    call_day: date = today(settings)
    lang = borrower.preferred_language

    def send(kind: str, data: dict) -> None:
        connection.send_app_message({"type": kind, "data": data})

    try:
        stt = build_stt(settings, lang)
        tts = build_tts(settings, lang)
    except ProviderConfigError as e:
        logger.error(str(e))
        send("error", {"message": str(e)})
        return

    transport = SmallWebRTCTransport(
        webrtc_connection=connection,
        params=TransportParams(audio_in_enabled=True, audio_out_enabled=True),
    )

    async def ui(kind: str, data: dict) -> None:
        send(kind, data)

    session = CallSession(
        borrower=borrower,
        settings=settings,
        today=call_day,
        input_processor=transport.input(),
        output_processor=transport.output(),
        stt=stt,
        tts=tts,
        turn_strategies=stt.turn_strategies,
        # Silero is the only local model: fast speech-start/stop events for barge-in,
        # idle detection and latency measurement. start_secs ignores blips under 200 ms.
        vad_analyzer=SileroVADAnalyzer(params=VADParams(start_secs=0.2, stop_secs=0.3)),
        transport=transport,
        store=store,
        on_ui_event=ui,
        record_audio=settings.record_calls,
    )
    logger.info(f"Call {session.state.call_id} for {borrower.borrower_id}: STT={stt.name} TTS={tts.names} LLM={session.llm_names}")

    @transport.event_handler("on_client_connected")
    async def on_client_connected(transport, client):
        send("providers", {"stt": stt.name, "tts": tts.names, "llm": session.llm_names})
        await session.start()

    @transport.event_handler("on_client_disconnected")
    async def on_client_disconnected(transport, client):
        await session.hang_up()

    @transport.event_handler("on_app_message")
    async def on_app_message(transport, message, sender):
        if isinstance(message, dict) and message.get("type") == "hangup":
            await session.hang_up()

    await session.run()
    if not session.finished.is_set():
        await session.finalize()


def main() -> None:
    settings = get_settings()
    logger.info(f"Open http://{settings.host}:{settings.port} in Chrome")
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="warning")


if __name__ == "__main__":
    main()
