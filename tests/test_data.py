from datetime import date

import pytest

from lumen_agent.data import BorrowerRepository

TODAY = date(2027, 1, 10)


@pytest.fixture(scope="module")
def repo():
    return BorrowerRepository()


def test_loads_between_5_and_10_borrowers(repo):
    assert 5 <= len(repo.all()) <= 10


def test_ids_unique(repo):
    ids = [b.borrower_id for b in repo.all()]
    assert len(ids) == len(set(ids))


def test_both_languages_and_verification_methods_present(repo):
    assert {b.preferred_language for b in repo.all()} == {"en", "hi"}
    assert {b.verification_method for b in repo.all()} == {"dob", "phone_last4"}


def test_mix_of_upcoming_due_today_and_overdue(repo):
    offsets = [b.due_offset_days for b in repo.all()]
    assert any(o > 0 for o in offsets)
    assert any(o == 0 for o in offsets)
    assert any(o < 0 for o in offsets)


def test_upcoming_borrower(repo):
    b = repo.get("B001")
    assert b.due_date(TODAY) == date(2027, 1, 15)
    assert b.days_overdue(TODAY) == 0
    assert not b.is_overdue(TODAY)
    assert b.amount_to_collect(TODAY) == 12500


def test_overdue_borrower(repo):
    b = repo.get("B004")
    assert b.due_date(TODAY) == date(2026, 12, 6)
    assert b.days_overdue(TODAY) == 35
    assert b.is_overdue(TODAY)
    assert b.amount_to_collect(TODAY) == 12000


def test_due_today_is_not_overdue(repo):
    b = repo.get("B006")
    assert b.due_date(TODAY) == TODAY
    assert not b.is_overdue(TODAY)


def test_overdue_borrowers_have_overdue_amount(repo):
    for b in repo.all():
        if b.is_overdue(TODAY):
            assert b.overdue_amount >= b.emi_amount
        else:
            assert b.overdue_amount == 0


def test_unknown_borrower(repo):
    with pytest.raises(KeyError):
        repo.get("B999")


def test_snapshot(repo):
    snap = repo.get("B002").snapshot(TODAY)
    assert snap["due_date"] == "2026-12-29"
    assert snap["days_overdue"] == 12
    assert snap["overdue_amount"] == 8400
