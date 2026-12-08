"""Unit tests for the framework-free modules."""

from __future__ import annotations

import pytest

from app.ratelimit import SlidingWindowLimiter
from app.validation import ValidationError, validate_alias, validate_target_url


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com",
        "https://example.com/path?x=1#frag",
        "HTTPS://EXAMPLE.COM",
        "https://sub.domain.example.co.uk:8443/a",
        "http://127.0.0.1:8000/",
        "https://[2001:db8::1]/",
    ],
)
def test_valid_urls(url: str) -> None:
    assert validate_target_url(url) == url


def test_javascript_scheme_message() -> None:
    with pytest.raises(ValidationError, match="'javascript' is not allowed"):
        validate_target_url("javascript:alert(1)")


def test_alias_ok() -> None:
    assert validate_alias("Abc-123_x") == "Abc-123_x"


def test_limiter_sliding_window() -> None:
    t = [0.0]
    limiter = SlidingWindowLimiter(limit=2, window_seconds=10, clock=lambda: t[0])
    assert limiter.hit("a") == (True, 0.0)
    t[0] = 4.0
    assert limiter.hit("a") == (True, 0.0)
    t[0] = 5.0
    allowed, retry = limiter.hit("a")
    assert not allowed and retry == pytest.approx(5.0)
    assert limiter.hit("b")[0]  # keys are independent
    t[0] = 10.0  # first hit has aged out
    assert limiter.hit("a")[0]
    assert not limiter.hit("a")[0]


@pytest.mark.parametrize("limit,window", [(0, 1), (1, 0)])
def test_limiter_rejects_bad_config(limit: int, window: float) -> None:
    with pytest.raises(ValueError):
        SlidingWindowLimiter(limit, window)
