"""Fixed lines the code speaks itself (not the LLM), per language.

Scripted where the wording matters more than flexibility: the greeting (nothing may be
disclosed), fillers during tool calls (must be instant), and closes that end the call.
Hindi and Hinglish verbs agree with the agent's gender: lines are written with
`{female|male}` alternatives and rendered by persona.py (AGENT_GENDER, default female: Asha).
"""

from __future__ import annotations

from lumen_agent.data import Borrower
from lumen_agent.language import Language
from lumen_agent.persona import Gendered, name, render


def greeting(b: Borrower, lang: Language) -> str:
    if lang == "en":
        return f"Hello, this is {name('en')} calling from Lumen Finance. Am I speaking with {b.full_name}?"
    return render(f"नमस्ते, मैं Lumen Finance से {name('hi')} बोल {{रही|रहा}} हूँ। क्या मेरी बात {b.full_name_hi} जी से हो रही है?")


PHRASES: dict[str, dict[str, str]] = {
    "filler_link": Gendered({
        "en": "Sure, I'm sending that to your phone now.",
        "hi": "जी, मैं अभी आपके फ़ोन पर link भेज {रही|रहा} हूँ।",
        "hinglish": "Sure, मैं अभी आपके phone पर link भेज {रही|रहा} हूँ।",
    }),
    "filler_link_slow": Gendered({
        "en": "It's just going through, one moment please.",
        "hi": "बस एक पल, भेजा जा रहा है।",
        "hinglish": "बस एक moment, link जा रहा है।",
    }),
    "wrong_number": Gendered({
        "en": "I'm sorry for the trouble, I must have the wrong number. Have a good day.",
        "hi": "माफ़ कीजिए, शायद गलत नंबर लग गया। आपका दिन शुभ हो।",
        "hinglish": "Sorry, शायद wrong number लग गया। आपका दिन अच्छा हो।",
    }),
    "close_unverified": Gendered({
        "en": (
            "I'm sorry, I wasn't able to verify your details, so I can't continue on this call. "
            "You can reach us anytime through the Lumen Finance app. Thank you for your time."
        ),
        "hi": (
            "माफ़ कीजिए, मैं आपकी जानकारी verify नहीं कर {पाई|पाया}, इसलिए इस call पर आगे बात नहीं कर {सकती|सकता}। "
            "आप Lumen Finance app से कभी भी हमसे संपर्क कर सकते हैं। धन्यवाद।"
        ),
        "hinglish": (
            "Sorry, मैं आपकी details verify नहीं कर {पाई|पाया}, इसलिए इस call पर आगे बात नहीं कर {सकती|सकता}। "
            "आप Lumen Finance app से कभी भी contact कर सकते हैं। Thank you।"
        ),
    }),
    "idle_checkin": Gendered({
        "en": "Hello, are you still there?",
        "hi": "हैलो, क्या आप लाइन पर हैं?",
        "hinglish": "Hello, क्या आप line पर हैं?",
    }),
    # While the caller is looking something up (e.g. during verification): no pressure.
    "idle_checkin_soft": Gendered({
        "en": "No rush, take your time. I'm here.",
        "hi": "कोई जल्दी नहीं, आराम से बताइए। मैं लाइन पर हूँ।",
        "hinglish": "कोई जल्दी नहीं, आराम से बताइए। मैं line पर हूँ।",
    }),
    "idle_close": Gendered({
        "en": "I'm not able to hear you, so I'll try again later. Thank you, goodbye.",
        "hi": "मुझे आपकी आवाज़ नहीं आ रही, मैं बाद में फिर कॉल {करूँगी|करूँगा}। धन्यवाद।",
        "hinglish": "मुझे आपकी आवाज़ नहीं आ रही, मैं बाद में फिर call {करूँगी|करूँगा}। Thank you।",
    }),
    # Said when the caller's "okay / thanks / bye" cut the agent's goodbye short: they should
    # still hear a goodbye before the line goes quiet.
    "goodbye_short": Gendered({
        "en": "Thank you, goodbye!",
        "hi": "धन्यवाद, नमस्ते!",
        "hinglish": "Thank you, bye!",
    }),
    # Dead-air cover: a tool still running after a moment, and a reply slow to start.
    "filler_check": Gendered({
        "en": "One moment, please.",
        "hi": "जी, बस एक पल।",
        "hinglish": "जी, बस एक second।",
    }),
    "thinking": Gendered({
        "en": "Okay, one second.",
        "hi": "जी, एक सेकंड।",
        "hinglish": "जी, एक second।",
    }),
    "thinking_slow": Gendered({
        "en": "Sorry, just a moment more.",
        "hi": "माफ़ कीजिए, बस एक पल और।",
        "hinglish": "Sorry, बस एक moment और।",
    }),
    "hold": Gendered({
        "en": "Sorry, one moment please.",
        "hi": "माफ़ कीजिए, बस एक पल।",
        "hinglish": "Sorry, बस एक second।",
    }),
    # Said when the voice would have to change mid-call (a TTS failover to a voice that isn't
    # the persona's): the agent ends rather than continue as a different-sounding person.
    "voice_failover": Gendered({
        "en": "I'm sorry, I'm facing a technical issue. I'll call you back shortly.",
        "hi": "माफ़ कीजिए, मुझे कुछ तकनीकी दिक्कत आ रही है। मैं आपको थोड़ी देर में वापस कॉल {करूँगी|करूँगा}।",
        "hinglish": "Sorry, मुझे कुछ technical issue आ रहा है। मैं आपको थोड़ी देर में वापस call {करूँगी|करूँगा}।",
    }),
    "technical_failure": Gendered({
        "en": "I'm sorry, we're having a technical problem. We'll call you back shortly. Goodbye.",
        "hi": "माफ़ कीजिए, कुछ तकनीकी दिक्कत आ गई है। हम आपको थोड़ी देर में फिर कॉल करेंगे।",
        "hinglish": "Sorry, कुछ technical problem आ गई है। हम आपको थोड़ी देर में फिर call करेंगे।",
    }),
}


def phrase(key: str, lang: Language) -> str:
    return PHRASES[key][lang]
