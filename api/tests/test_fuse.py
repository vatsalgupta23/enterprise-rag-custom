from uuid import uuid4

import pytest

from app.search.fuse import fuse


def test_fuse_rewards_agreement():
    a, b, c = (uuid4() for _ in range(3))
    result = fuse([[a, b], [b, c]])
    assert result[0] == (b, pytest.approx(1 / 62 + 1 / 61))
    assert [item for item, _ in result] == [b, a, c]


def test_nothing_to_fuse():
    assert fuse([]) == fuse([[], []]) == []


def test_ties_have_a_steady_order():
    a, b = sorted(uuid4() for _ in range(2))
    assert [i for i, _ in fuse([[b], [a]])] == [i for i, _ in fuse([[a], [b]])] == [a, b]
