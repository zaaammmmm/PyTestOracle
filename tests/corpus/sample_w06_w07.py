"""Synthetic labeled corpus for rules W06-W07, deduplication, and PRD manual OWI cases.

Not executed by pytest; parsed statically by PyTestOracle.
"""

from contextlib import suppress
from unittest.mock import MagicMock, patch

from tests.corpus import prod_sample
from tests.corpus.prod_sample import Cart, discount


# --- W06a: Uncalled mock.assert_called* attribute ---
def test_w06a_pos_uncalled_attr():
    mock_db = MagicMock()
    mock_db.save()
    mock_db.save.assert_called_once


def test_w06a_neg_called_attr():
    mock_mailer = MagicMock()
    mock_mailer.send("a@b.com")
    mock_mailer.send.assert_called_once_with("a@b.com")


# --- W06b: Mocking the changed production target itself ---
@patch("tests.corpus.prod_sample.discount", return_value=90)
def test_w06b_pos_patch_decorator(mock_disc):
    assert discount(100) == 90


def test_w06b_pos_monkeypatch_target(monkeypatch):
    monkeypatch.setattr(prod_sample, "discount", lambda p: 90)
    assert prod_sample.discount(100) == 90


def test_w06b_neg_patch_external_dep():
    with patch("smtplib.SMTP") as mock_smtp:
        mock_smtp.return_value.send()
        mock_smtp.return_value.send.assert_called_once()


def test_w06b_unk_dynamic_patch():
    pkg = "tests.corpus.prod_sample"
    with patch(f"{pkg}.discount"):
        assert discount(100) == 90


# --- W06c: Mock-only assertions on non-void target ---
def test_w06c_pos_mock_only_non_void():
    mock_logger = MagicMock()
    discount(100)
    mock_logger.info.assert_called_once()


def test_w06c_neg_mock_only_void_target():
    mock_db = MagicMock()
    cart = Cart()
    cart.save()
    mock_db.commit.assert_called_once()


# --- W07: Swallowed Oracle ---
def test_w07_pos_except_exception_pass():
    try:
        assert discount(100) == 90
    except Exception:
        pass


def test_w07_pos_bare_except():
    try:
        assert discount(100) == 90
    except:
        pass


def test_w07_pos_except_assertion_error_no_raise():
    try:
        assert discount(100) == 90
    except AssertionError:
        log = "ignored"
        _ = log


def test_w07_pos_contextlib_suppress():
    with suppress(Exception):
        assert discount(100) == 90


def test_w07_neg_reraises_assertion_error():
    try:
        assert discount(100) == 90
    except AssertionError:
        raise


# --- Deduplication & PRD Section 4.4 Manual OWI Cases ---
def test_manual_case1a_w02_plus_w03():
    res = discount(100)
    assert (res == 90, "wrong")
    assert res is not None


def test_manual_case1b_single_w02():
    res = discount(100)
    assert (res == 90, "wrong")


def test_dedup_w07_beats_w02_same_node():
    try:
        assert True
    except Exception:
        pass


def test_w06_cap_multiple_subrules(monkeypatch):
    mock_log = MagicMock()
    monkeypatch.setattr(prod_sample, "discount", lambda p: 90)
    prod_sample.discount(100)
    mock_log.info.assert_called_once
    mock_log.info.assert_called_once()
