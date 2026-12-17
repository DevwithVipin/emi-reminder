from datetime import date

import pytest

from lumen_agent.data import BorrowerRepository
from lumen_agent.speech.dates import calendar_hint, date_words, dob_words, when
from lumen_agent.speech.facts import spoken_facts
from lumen_agent.speech.numbers import (
    count_words,
    digits,
    number_en,
    number_hi,
    ordinal_en,
    rupees,
    year_words,
)

TODAY = date(2027, 1, 10)  # a Sunday


@pytest.mark.parametrize(
    "n, words",
    [
        (0, "zero"),
        (7, "seven"),
        (15, "fifteen"),
        (21, "twenty-one"),
        (100, "one hundred"),
        (101, "one hundred one"),
        (1000, "one thousand"),
        (3250, "three thousand two hundred fifty"),
        (12500, "twelve thousand five hundred"),
        (15999, "fifteen thousand nine hundred ninety-nine"),
        (42750, "forty-two thousand seven hundred fifty"),
        (100000, "one lakh"),
        (125000, "one lakh twenty-five thousand"),
        (999999, "nine lakh ninety-nine thousand nine hundred ninety-nine"),
        (10000000, "one crore"),
        (12345678, "one crore twenty-three lakh forty-five thousand six hundred seventy-eight"),
        (1500000000, "one hundred fifty crore"),
    ],
)
def test_number_en(n, words):
    assert number_en(n) == words


def test_number_en_has_no_and():
    assert all(" and " not in number_en(n) for n in range(0, 200_000, 97))


@pytest.mark.parametrize(
    "n, words",
    [
        (0, "शून्य"),
        (5, "पाँच"),
        (29, "उनतीस"),
        (35, "पैंतीस"),
        (49, "उनचास"),
        (59, "उनसठ"),
        (69, "उनहत्तर"),
        (79, "उन्यासी"),
        (89, "नवासी"),
        (99, "निन्यानवे"),
        (100, "एक सौ"),
        (3250, "तीन हज़ार दो सौ पचास"),
        (12500, "बारह हज़ार पाँच सौ"),
        (15999, "पंद्रह हज़ार नौ सौ निन्यानवे"),
        (125000, "एक लाख पच्चीस हज़ार"),
        (1000000, "दस लाख"),
        (25000000, "दो करोड़ पचास लाख"),
    ],
)
def test_number_hi(n, words):
    assert number_hi(n) == words


def test_hindi_table_has_no_duplicates():
    assert len({number_hi(n) for n in range(100)}) == 100


def test_rupees():
    assert rupees(12500, "en") == "twelve thousand five hundred rupees"
    assert rupees(1, "en") == "one rupee"
    assert rupees(12500, "hi") == "बारह हज़ार पाँच सौ रुपये"
    assert rupees(1, "hi") == "एक रुपया"
    # Hinglish says amounts in English.
    assert rupees(125000, "hinglish") == "one lakh twenty-five thousand rupees"


def test_ordinals():
    assert [ordinal_en(n) for n in (1, 2, 3, 5, 12, 20, 21, 22, 23, 30, 31)] == [
        "first", "second", "third", "fifth", "twelfth", "twentieth",
        "twenty-first", "twenty-second", "twenty-third", "thirtieth", "thirty-first",
    ]


def test_counts_and_digits():
    assert count_words(1, "day", "दिन", "en") == "one day"
    assert count_words(12, "day", "दिन", "en") == "twelve days"
    assert count_words(12, "day", "दिन", "hi") == "बारह दिन"
    assert digits("4217", "en") == "four two one seven"
    assert digits("0846", "hi") == "शून्य आठ चार छह"


@pytest.mark.parametrize(
    "y, en, hi",
    [
        (1988, "nineteen eighty-eight", "उन्नीस सौ अट्ठासी"),
        (1900, "nineteen hundred", "उन्नीस सौ"),
        (1905, "nineteen oh five", "उन्नीस सौ पाँच"),
        (2000, "two thousand", "दो हज़ार"),
        (2005, "two thousand five", "दो हज़ार पाँच"),
        (2027, "twenty twenty-seven", "दो हज़ार सत्ताईस"),
    ],
)
def test_years(y, en, hi):
    assert year_words(y, "en") == en
    assert year_words(y, "hi") == hi


def test_date_words():
    d = date(2027, 1, 5)
    assert date_words(d, "en") == "the fifth of January"
    assert date_words(d, "hi") == "पाँच जनवरी"
    assert date_words(d, "hinglish") == "fifth January"
    assert date_words(d, "en", with_year=True) == "the fifth of January, twenty twenty-seven"


@pytest.mark.parametrize(
    "offset, en, hi, hinglish",
    [
        (0, "today", "आज", "आज"),
        (1, "tomorrow", "कल", "कल"),
        (-1, "yesterday", "कल", "कल"),
        (5, "on Friday, the fifteenth", "शुक्रवार, पंद्रह जनवरी को", "Friday, fifteenth January को"),
        (10, "on the twentieth of January", "बीस जनवरी को", "twentieth January को"),
        (-12, "on the twenty-ninth of December", "उनतीस दिसंबर को", "twenty-ninth December को"),
    ],
)
def test_when(offset, en, hi, hinglish):
    from datetime import timedelta

    d = TODAY + timedelta(days=offset)
    assert when(d, TODAY, "en") == en
    assert when(d, TODAY, "hi") == hi
    assert when(d, TODAY, "hinglish") == hinglish


def test_when_says_year_when_far():
    assert when(date(2027, 9, 1), TODAY, "en") == "on the first of September, twenty twenty-seven"


def test_dob_words():
    d = date(1988, 3, 14)
    assert dob_words(d, "en") == "the fourteenth of March, nineteen eighty-eight"
    assert dob_words(d, "hi") == "चौदह मार्च, उन्नीस सौ अट्ठासी"


def test_calendar_hint():
    lines = calendar_hint(TODAY).splitlines()
    assert lines[0].startswith("2027-01: 10 Sun (today, aaj), 11 Mon (tomorrow, kal), 12 Tue (day after tomorrow, parso)")
    assert lines[1].startswith("2027-02: 1 Mon")
    import re

    assert sum(len(re.findall(r"\b\d{1,2} [A-Z][a-z]{2}\b", l)) for l in lines) == 32  # today + 31 days


@pytest.fixture(scope="module")
def repo():
    return BorrowerRepository()


def test_facts_upcoming_en(repo):
    f = spoken_facts(repo.get("B001"), TODAY, "en")
    assert f.reminder == (
        "Your two-wheeler loan EMI of twelve thousand five hundred rupees is due on Friday, "
        "the fifteenth."
    )
    assert f.days_overdue == ""
    assert f.loan_ref == "ending in seven seven eight one"


def test_facts_overdue_multiple_emis_hi(repo):
    f = spoken_facts(repo.get("B004"), TODAY, "hi")
    assert f.amount_due == "बारह हज़ार रुपये"
    assert f.reminder == (
        "आपके गोल्ड लोन की छह हज़ार रुपये की EMI छह दिसंबर को भरनी थी, जो अब पैंतीस दिन से बाकी है। "
        "कुल बकाया राशि बारह हज़ार रुपये है।"
    )


def test_facts_overdue_hinglish(repo):
    f = spoken_facts(repo.get("B002"), TODAY, "hinglish")
    assert "eight thousand four hundred rupees" in f.reminder
    assert "twelve days overdue" in f.reminder


def test_no_digits_in_any_spoken_fact(repo):
    for b in repo.all():
        for lang in ("en", "hi", "hinglish"):
            for value in spoken_facts(b, TODAY, lang).as_dict().values():
                assert not any(ch.isdigit() for ch in value), (b.borrower_id, lang, value)
