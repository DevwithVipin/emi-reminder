"""After the goodbye: does the caller open something new, or is the call done?

Once the agent has said goodbye, every caller turn is judged here, in code, instead of
trusting the conversation model to remember to end the call. A live call (2026-12-17) showed
why: a misheard noise ("Oscar.") reopened the call, and the model then answered "no more
questions" with "I won't disturb you" and never ended it, while silence check-ins kept it going.

A short classification call (any key of the LLM chain, ~0.3-0.6 s) decides; when no LLM
answers in time, a conservative heuristic does.
"""

from __future__ import annotations

import re

import httpx
from loguru import logger

from lumen_agent.config import Settings
from lumen_agent.services import rate_limit
from lumen_agent.services.registry import bench_key, key_is_benched, nvidia_extra

ENDPOINTS = {
    "groq": ("https://api.groq.com/openai/v1/chat/completions", "groq_model"),
    "mistral": ("https://api.mistral.ai/v1/chat/completions", "mistral_model"),
    "nvidia": ("https://integrate.api.nvidia.com/v1/chat/completions", "nvidia_model"),
}

PROMPT = """A customer-care agent has already said goodbye at the end of a phone call. Then the caller said something.

Agent's last words: "{agent}"
Caller (speech recognition, may be garbled): "{caller}"

Reply with one word:
CONTINUE - the caller asks something, raises a new need, disagrees, or corrects something, so the agent must answer.
CLOSE - the caller is only acknowledging, thanking, agreeing, saying goodbye, repeating a commitment already made, saying they have no more questions, or it is noise / a fragment with no request."""

_ASKS = re.compile(
    r"\?|\b(what|when|where|why|how|which|who|can|could|will|would|is|are|do|does|wait|one more|question|"
    r"but|actually|sorry|problem|issue|wrong|link|amount|kya|kab|kaise|kyun|kahan|lekin|par|ruko)\b|"
    r"क्या|कब|कैसे|क्यों|कहाँ|कहां|लेकिन|पर |रुको|रुकिए|सवाल|गलत|ग़लत|समस्या",
    re.IGNORECASE,
)


_DONE = re.compile(
    r"\bno (more )?questions?\b|that'?s all|nothing (else|more)|no,? (that'?s )?(fine|ok|okay)|"
    r"(कोई )?सवाल नहीं|बस इतना|और कुछ नहीं|कुछ नहीं|कोई बात नहीं",
    re.IGNORECASE,
)


def heuristic(caller: str) -> str:
    """Fallback without an LLM: "nothing more" closes; a question or a "but/wait" continues;
    otherwise short lines (acknowledgements, repeated commitments, noise) close."""
    if _DONE.search(caller) and "?" not in caller:
        return "close"
    if _ASKS.search(caller):
        return "continue"
    return "close" if len(caller.split()) <= 10 else "continue"


async def after_goodbye(settings: Settings, agent_said: str, caller_said: str, timeout_s: float = 2.5) -> str:
    """"close" or "continue"."""
    from lumen_agent.pipeline import is_farewell

    if is_farewell(caller_said):
        return "close"
    prompt = PROMPT.format(agent=agent_said.strip()[-300:], caller=caller_said.strip()[:300])
    for name in settings.llm_providers:
        if name not in ENDPOINTS:
            continue
        url, model_field = ENDPOINTS[name]
        model = getattr(settings, model_field)
        for i, key in enumerate(settings.keys(name)):
            entry = name if i == 0 else f"{name}#{i + 1}"
            if key_is_benched(key):
                continue  # rate-limited earlier in this process: don't spend the wait on it
            try:
                await rate_limit.acquire(entry)
                async with httpx.AsyncClient(timeout=timeout_s) as client:
                    r = await client.post(
                        url,
                        headers={"Authorization": f"Bearer {key}"},
                        json={
                            "model": model,
                            "messages": [{"role": "user", "content": prompt}],
                            "temperature": 0,
                            "max_tokens": 5,
                            **(nvidia_extra(model).get("extra_body", {}) if name == "nvidia" else {}),
                        },
                    )
                if r.status_code in (402, 429):
                    bench_key(key)
                r.raise_for_status()
                word = (r.json()["choices"][0]["message"]["content"] or "").strip().upper()
                if "CLOSE" in word:
                    return "close"
                if "CONTINUE" in word:
                    return "continue"
            except Exception as e:
                logger.warning(f"After-goodbye intent via {entry} failed: {type(e).__name__}")
    return heuristic(caller_said)



_YES = set(
    "yes yeah yep yup ya yah haan haa ha han hanji ji jee speaking correct right sure ok okay "
    "हां हाँ हा जी हांजी यस ओके".split()
)
_FILLER = set(
    "hello hi hey this is it's its it me i am i'm here sir madam ma'am the one speaking bol raha rahi hoon hun hu "
    "main mai haan ji हैलो हेलो मैं बोल रहा रही हूँ हूं हु ही यही".split()
)


def is_plain_yes(text: str, names: list[str]) -> bool:
    """"Yes" / "haan ji" / "speaking" / "yes, this is Rahul" in answer to "Am I speaking with
    Rahul Sharma?": confirmed without an LLM round. On live calls the model often answered a bare
    "Yes." with something odd ("I'm not sure how that relates...") or wrote its tool call as text.
    Anything else (a question, "no", a date, another name) goes to the model."""
    words = re.findall(r"[a-z']+|[\u0900-\u0963\u0966-\u097F]+", text.lower())
    if not words or len(words) > 8:
        return False
    allowed = _YES | _FILLER | {w for n in names for w in n.lower().split()}
    return all(w in allowed for w in words) and any(w in _YES or w == "speaking" or w in {"बोल"} for w in words)
