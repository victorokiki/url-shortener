"""Validation of target URLs and custom aliases.

Kept free of FastAPI so it can be unit-tested on its own.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

MAX_URL_LENGTH = 2048
ALLOWED_SCHEMES = frozenset({"http", "https"})

ALIAS_PATTERN = re.compile(r"^[A-Za-z0-9_-]{3,32}$")

# Paths the app itself serves; an alias must never shadow them.
RESERVED_ALIASES = frozenset(
    {"api", "docs", "redoc", "openapi.json", "healthz", "static", "favicon.ico"}
)

_CONTROL_OR_SPACE = re.compile(r"[\x00-\x20\x7f]")


class ValidationError(ValueError):
    """Raised when user input is rejected."""


def validate_target_url(raw: str) -> str:
    """Return a cleaned URL or raise :class:`ValidationError`.

    Rules:
      * only ``http`` and ``https`` schemes (rejects ``javascript:``, ``data:``,
        ``file:``, ``vbscript:`` and anything else);
      * a hostname is required;
      * no embedded credentials (``user:pass@host`` is a common phishing trick);
      * no whitespace or control characters;
      * at most 2048 characters.
    """
    url = raw.strip()
    if not url:
        raise ValidationError("URL must not be empty.")
    if len(url) > MAX_URL_LENGTH:
        raise ValidationError(f"URL must be at most {MAX_URL_LENGTH} characters.")
    if _CONTROL_OR_SPACE.search(url):
        raise ValidationError("URL must not contain whitespace or control characters.")

    try:
        parts = urlsplit(url)
        hostname = parts.hostname
        _ = parts.port  # raises ValueError on a non-numeric or out-of-range port
    except ValueError as exc:
        raise ValidationError(f"URL could not be parsed: {exc}") from exc

    scheme = parts.scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        shown = scheme or "(none)"
        raise ValidationError(f"Scheme '{shown}' is not allowed; use http or https.")
    if not hostname:
        raise ValidationError("URL must include a hostname.")
    if parts.username is not None or parts.password is not None:
        raise ValidationError("URLs with embedded credentials are not allowed.")
    return url


def validate_alias(alias: str) -> str:
    """Return the alias unchanged or raise :class:`ValidationError`."""
    if not ALIAS_PATTERN.fullmatch(alias):
        raise ValidationError(
            "Alias must be 3-32 characters: letters, digits, '-' or '_'."
        )
    if alias.lower() in RESERVED_ALIASES:
        raise ValidationError(f"Alias '{alias}' is reserved.")
    return alias
