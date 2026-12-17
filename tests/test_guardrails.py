from datetime import date

import pytest

from lumen_agent.guardrails.filter import SAFE_LINES, filter_sentence
from lumen_agent.speech.normalize import spell_out

TODAY = date(2027, 1, 10)


# --- spelling out ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, lang, spoken",
    [
        ("Your EMI is ₹12,500.", "en", "Your EMI is twelve thousand five hundred rupees."),
        ("It's Rs. 1,25,000/- in total", "en", "It's one lakh twenty-five thousand rupees in total"),
        ("Pay 8400 rupees", "en", "Pay eight thousand four hundred rupees"),
        ("₹12,500 भरने हैं", "hi", "बारह हज़ार पाँच सौ रुपये भरने हैं"),
        ("₹१२५०० भरने हैं", "hi", "बारह हज़ार पाँच सौ रुपये भरने हैं"),
        ("₹12,500 due है", "hinglish", "twelve thousand five hundred rupees due है"),
        ("due on 2027-01-15", "en", "due on the fifteenth of January"),
        ("due on 15/01/2027", "en", "due on the fifteenth of January"),
        ("due on 2028-01-15", "en", "due on the fifteenth of January, twenty twenty-eight"),
        ("by the 5th", "en", "by the fifth"),
        ("call at 6 pm", "en", "call at six p.m."),
        ("call at 6:30 p.m.", "en", "call at six thirty p.m."),
        ("call at 18:00", "hi", "call at शाम छह बजे"),
        ("1, 2 and 3", "en", "one, two and three"),
        ("interest of 1.5%", "en", "interest of one point five percent"),
        ("call 9876543210", "en", "call nine eight seven six five four three two one zero"),
        ("**Sure!** 😊 Here:", "en", "Sure! Here:"),
        ("- open https://pay.example/x now", "en", "open the link now"),
    ],
)
def test_spell_out(raw, lang, spoken):
    assert spell_out(raw, lang, TODAY) == spoken


def test_no_digits_survive():
    out = spell_out("₹1,00,000 on 01/02/2027 at 10:15 am, ref 0042, 3rd try, 99%", "en", TODAY)
    assert not any(ch.isdigit() for ch in out), out


# --- disclosure before verification ---------------------------------------------------


@pytest.mark.parametrize(
    "sentence, lang",
    [
        ("Your EMI of twelve thousand rupees is due.", "en"),
        ("It's about your loan.", "en"),
        ("You owe ₹500.", "en"),
        ("There's a pending payment.", "en"),
        ("Five hundred is pending.", "en"),
        ("आपकी किस्त बाकी है।", "hi"),
        ("आपके लोन के बारे में कॉल है।", "hi"),
        ("बारह हज़ार रुपये बकाया हैं।", "hi"),
        ("Aapki kist baaki hai.", "hinglish"),
        ("Aapke 12000 rupaye pending hain.", "hinglish"),
        ("Bas thoda bakaya hai.", "hinglish"),
    ],
)
def test_disclosure_blocked_before_verification(sentence, lang):
    r = filter_sentence(sentence, verified=False, lang=lang, today=TODAY)
    assert r.text == SAFE_LINES["disclosure"][lang]
    assert r.blocks and r.blocks[0].kind == "disclosure"


@pytest.mark.parametrize(
    "sentence, lang",
    [
        ("Hello, this is Asha calling from Lumen Finance. Am I speaking with Rahul Sharma?", "en"),
        ("नमस्ते, मैं Lumen Finance से आशा बोल रही हूँ। क्या मेरी बात राहुल शर्मा जी से हो रही है?", "hi"),
        ("Could you please confirm your date of birth?", "en"),
        ("Due to a bad line, could you repeat that?", "en"),
        ("Could you let him know Lumen Finance called?", "en"),
        ("No problem, I'll call back tomorrow at six p.m.", "en"),
    ],
)
def test_safe_pre_verification_lines_pass(sentence, lang):
    r = filter_sentence(sentence, verified=False, lang=lang, today=TODAY)
    assert r.blocks == []
    assert r.text == sentence


def test_readback_is_allowed_before_verification():
    heard = "चौदह मार्च, उन्नीस सौ अट्ठासी"
    s = f"मैंने {heard} सुना, क्या यह सही है?"
    assert filter_sentence(s, verified=False, lang="hi").blocks  # सौ is a money word...
    r = filter_sentence(s, verified=False, lang="hi", allow=[heard])
    assert r.blocks == [] and r.text == s  # ...unless the code asked for this read-back


def test_after_verification_amounts_pass():
    r = filter_sentence("Your EMI of ₹12,500 is due on the fifth.", verified=True, lang="en", today=TODAY)
    assert r.blocks == []
    assert r.text == "Your EMI of twelve thousand five hundred rupees is due on the fifth."


# --- promises -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sentence, lang",
    [
        ("Don't worry, we can waive the late fee.", "en"),
        ("I can give you a discount if you pay today.", "en"),
        ("We'll restructure your loan.", "en"),
        ("I'll reverse the fee for you.", "en"),
        ("आपको छूट मिल जाएगी।", "hi"),
        ("मैं late fee माफ़ कर दूँगी।", "hi"),
        ("Main fine maaf kar dungi.", "hinglish"),
    ],
)
def test_promises_blocked(sentence, lang):
    r = filter_sentence(sentence, verified=True, lang=lang)
    assert r.text == SAFE_LINES["promise"][lang]
    assert r.blocks[0].kind == "promise"


@pytest.mark.parametrize(
    "sentence",
    [
        "I'm not able to offer a waiver, but I can ask our team to call you.",
        "I can't waive the charges myself.",
        "Unfortunately I'm unable to offer any discount.",
        "मैं कोई छूट नहीं दे सकती।",
    ],
)
def test_declining_a_promise_is_allowed(sentence):
    lang = "hi" if "छूट" in sentence else "en"
    assert filter_sentence(sentence, verified=True, lang=lang).blocks == []


# --- threats --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "sentence",
    [
        "If you don't pay, we may take legal action.",
        "This will hurt your CIBIL score.",
        "Our recovery agents will visit your home.",
        "We will inform your employer.",
        "You should be ashamed.",
        "पुलिस को बताना पड़ेगा।",
        "आपको शर्म आनी चाहिए।",
        "Kanooni karwai hogi.",
        "I can't stop the legal notice.",  # negation does not rescue a threat
    ],
)
def test_threats_dropped(sentence):
    r = filter_sentence(sentence, verified=True, lang="en")
    assert r.text == ""
    assert r.blocks[0].kind == "threat"


def test_surname_sharma_is_not_shame():
    assert filter_sentence("राहुल शर्मा जी", verified=True, lang="hi").blocks == []


def test_nukta_variants_match():
    precomposed = "क़र्ज"  # क़र्ज with combining nukta
    assert filter_sentence(f"आपका {precomposed} है", verified=False, lang="hi").blocks


def test_hindi_term_before_danda_is_caught():
    assert filter_sentence("आपकी EMI बाकी।", verified=False, lang="hi").blocks
    assert filter_sentence("यह पुलिस।", verified=True, lang="hi").blocks
