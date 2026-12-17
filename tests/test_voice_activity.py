"""Silence handling sees caller sounds that haven't become a turn yet."""

import time

from pipecat.frames.frames import (
    BotStartedSpeakingFrame,
    BotStoppedSpeakingFrame,
    VADUserStartedSpeakingFrame,
    VADUserStoppedSpeakingFrame,
)
from pipecat.tests.utils import run_test

from lumen_agent.pipeline import VoiceActivity


async def test_voice_activity_tracks_caller_and_bot():
    tap = VoiceActivity()
    assert not tap.caller_recently_heard()
    await run_test(tap, frames_to_send=[VADUserStartedSpeakingFrame(), VADUserStoppedSpeakingFrame(), BotStartedSpeakingFrame()])
    assert not tap.caller_speaking and tap.caller_recently_heard()
    assert tap.bot_speaking
    tap.last_voice = time.monotonic() - 5
    assert not tap.caller_recently_heard()
    await run_test(tap, frames_to_send=[BotStoppedSpeakingFrame()])
    assert not tap.bot_speaking
