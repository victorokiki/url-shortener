"""Runtime settings, read from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    """Application settings.

    Attributes:
        db_path: Path to the SQLite database file.
        base_url: Public origin used to build short links, e.g. ``https://sho.rt``.
            When empty, the origin of the incoming request is used.
        rate_limit: Maximum number of link creations per client per window.
        rate_window_seconds: Length of the rate-limit window in seconds.
        code_length: Length of randomly generated short codes.
    """

    db_path: str = "shortener.db"
    base_url: str = ""
    rate_limit: int = 10
    rate_window_seconds: float = 60.0
    code_length: int = 7

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            db_path=os.environ.get("SHORTENER_DB", cls.db_path),
            base_url=os.environ.get("SHORTENER_BASE_URL", cls.base_url).rstrip("/"),
            rate_limit=int(os.environ.get("SHORTENER_RATE_LIMIT", cls.rate_limit)),
            rate_window_seconds=float(
                os.environ.get("SHORTENER_RATE_WINDOW", cls.rate_window_seconds)
            ),
            code_length=int(os.environ.get("SHORTENER_CODE_LENGTH", cls.code_length)),
        )
