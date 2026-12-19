"""Synthetic labeled corpus for rules W01-W05 (positive, negative, unknown).

Not executed by pytest; parsed statically by PyTestOracle.
"""

import unittest
import pytest
from hypothesis import given
from external_helpers import verify_result
from tests.corpus.prod_sample import Cart, discount, parse_amount


def _local_assert_helper(value: float, expected: float) -> None:
    assert value == expected


# --- W01: No Oracle ---
def test_w01_pos_no_assert():
    discount(100)


def test_w01_pos_unconditional_fail():
    pytest.fail("TODO")


@pytest.mark.parametrize("price,expected", [(100, 90)])
def test_w01_pos_parametrize_no_assert(price, expected):
    discount(price)


def test_w01_neg_valid_assert():
    assert discount(100) == 90


def test_w01_neg_local_helper():
    res = discount(100)
    _local_assert_helper(res, 90)


def test_w01_neg_local_helper_direct_call():
    _local_assert_helper(discount(100), 90)


def test_w01_neg_conditional_fail():
    res = discount(100)
    if res != 90:
        pytest.fail("wrong discount")


def test_w01_unk_external_helper():
    res = discount(100)
    verify_result(res)


def test_w01_unk_custom_fixture(db_verifier):
    discount(100)


class LegacyW01(unittest.TestCase):
    def test_w01_unk_unittest(self):
        self.assertEqual(discount(100), 90)


@given()
def test_w01_unk_hypothesis():
    assert discount(100) == 90


# --- W02: Constant / Tuple Assert ---
def test_w02_pos_tuple_assert():
    assert (discount(100) == 90, "wrong")


def test_w02_pos_const_true():
    assert True


def test_w02_pos_const_string():
    assert "should fail"


def test_w02_pos_literal_compare():
    assert 1 == 1


def test_w02_neg_tuple_compare():
    a, b = 1, 2
    assert (a, b) == (1, 2)


def test_w02_neg_assert_with_msg():
    assert discount(100) == 90, "wrong"


def test_w02_neg_assert_false():
    assert False


def test_w02_unk_eval():
    expr = "1 == 1"
    assert eval(expr)


# --- W03: Shallow Check ---
def test_w03_pos_is_not_none():
    res = discount(100)
    assert res is not None


def test_w03_pos_isinstance():
    res = discount(100)
    assert isinstance(res, float)


def test_w03_pos_len_gt_zero():
    items = [discount(100)]
    assert len(items) > 0


def test_w03_pos_bare_var():
    res = discount(100)
    assert res


def test_w03_pos_broad_raises():
    with pytest.raises(Exception):
        parse_amount("")


def test_w03_neg_specific_value():
    assert discount(100) == 90


def test_w03_neg_specific_raises_with_match():
    with pytest.raises(ValueError, match="empty"):
        parse_amount("")


def test_w03_neg_broad_raises_with_match():
    with pytest.raises(Exception, match="empty"):
        parse_amount("")


# --- W04: Unverified Target ---
def test_w04_pos_discarded_return():
    discount(100)
    assert 2 + 2 == 4


def test_w04_pos_unused_result_var():
    res = discount(100)
    other = 90
    assert other == 90


def test_w04_neg_verified_return():
    res = discount(100)
    assert res == 90


def test_w04_neg_in_raises_body():
    with pytest.raises(ValueError):
        discount(-1)


def test_w04_neg_void_method_receiver_checked():
    cart = Cart()
    cart.save()
    assert cart.saved is True


def test_w04_unk_result_to_external_helper():
    res = discount(100)
    verify_result(res)
    assert 1 + 2 == 3


def test_w04_unk_getattr_dynamic():
    fn = getattr(Cart, "save")
    assert fn is not None


# --- W05: Tautology Indicator ---
def test_w05_pos_same_var():
    res = discount(100)
    assert res == res


def test_w05_pos_same_call():
    assert discount(100) == discount(100)


def test_w05_pos_same_is():
    res = discount(100)
    assert res is res


def test_w05_neg_real_expectation():
    assert discount(100) == 90
