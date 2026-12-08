"""FastAPI application: create short links, redirect, and report click stats."""

from __future__ import annotations

import secrets
import string
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field, field_validator

from app.config import Settings
from app.db import AliasTakenError, LinkRepository
from app.ratelimit import SlidingWindowLimiter
from app.validation import ValidationError, validate_alias, validate_target_url

CODE_ALPHABET = string.ascii_letters + string.digits
MAX_CODE_ATTEMPTS = 10
INDEX_HTML = (Path(__file__).parent / "templates" / "index.html").read_text(encoding="utf-8")


def utc_now() -> datetime:
    return datetime.now(UTC)


# ---------- request / response models ----------


class LinkCreate(BaseModel):
    url: str = Field(..., description="Target URL (http or https only).", examples=["https://example.com/a/long/path"])
    alias: str | None = Field(None, description="Optional custom short code (3-32 chars: A-Z a-z 0-9 - _).")
    expires_in_days: int | None = Field(None, ge=1, le=3650, description="Optional lifetime in days.")

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        try:
            return validate_target_url(value)
        except ValidationError as exc:
            raise ValueError(str(exc)) from exc

    @field_validator("alias")
    @classmethod
    def _check_alias(cls, value: str | None) -> str | None:
        if value is None or value == "":
            return None
        try:
            return validate_alias(value)
        except ValidationError as exc:
            raise ValueError(str(exc)) from exc


class LinkOut(BaseModel):
    code: str
    short_url: str
    target_url: str
    created_at: datetime
    expires_at: datetime | None


class DailyCount(BaseModel):
    day: str
    clicks: int


class LinkStats(BaseModel):
    code: str
    target_url: str
    created_at: datetime
    expires_at: datetime | None
    expired: bool
    clicks: int
    daily: list[DailyCount]


# ---------- application factory ----------


def create_app(
    settings: Settings | None = None,
    clock: Callable[[], datetime] = utc_now,
    limiter_clock: Callable[[], float] | None = None,
) -> FastAPI:
    """Build the app. ``clock`` and ``limiter_clock`` are injectable for tests."""
    settings = settings or Settings.from_env()
    repo = LinkRepository(settings.db_path)
    repo.init_schema()
    limiter = (
        SlidingWindowLimiter(settings.rate_limit, settings.rate_window_seconds, limiter_clock)
        if limiter_clock
        else SlidingWindowLimiter(settings.rate_limit, settings.rate_window_seconds)
    )

    app = FastAPI(
        title="URL Shortener",
        version="1.0.0",
        description="Create short links, redirect with HTTP 307, and track daily clicks.",
    )
    app.state.settings = settings
    app.state.repo = repo

    def short_url_for(request: Request, code: str) -> str:
        base = settings.base_url or str(request.base_url).rstrip("/")
        return f"{base}/{code}"

    def new_code() -> str:
        return "".join(secrets.choice(CODE_ALPHABET) for _ in range(settings.code_length))

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def index() -> HTMLResponse:
        return HTMLResponse(INDEX_HTML)

    @app.get("/healthz", tags=["meta"])
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(
        "/api/links",
        response_model=LinkOut,
        status_code=status.HTTP_201_CREATED,
        tags=["links"],
        responses={409: {"description": "Alias already taken"}, 429: {"description": "Rate limit exceeded"}},
    )
    def create_link(payload: LinkCreate, request: Request) -> LinkOut | JSONResponse:
        client = request.client.host if request.client else "unknown"
        allowed, retry_after = limiter.hit(client)
        if not allowed:
            return JSONResponse(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                content={"detail": "Too many links created; try again later."},
                headers={"Retry-After": str(max(1, round(retry_after)))},
            )

        now = clock()
        expires_at = now + timedelta(days=payload.expires_in_days) if payload.expires_in_days else None

        if payload.alias:
            try:
                link = repo.create(payload.alias, payload.url, now, expires_at)
            except AliasTakenError:
                raise HTTPException(status.HTTP_409_CONFLICT, f"Alias '{payload.alias}' is already taken.") from None
        else:
            for _ in range(MAX_CODE_ATTEMPTS):
                try:
                    link = repo.create(new_code(), payload.url, now, expires_at)
                    break
                except AliasTakenError:
                    continue
            else:  # pragma: no cover - astronomically unlikely with 62^7 codes
                raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Could not allocate a code.")

        return LinkOut(
            code=link.code,
            short_url=short_url_for(request, link.code),
            target_url=link.target_url,
            created_at=link.created_at,
            expires_at=link.expires_at,
        )

    @app.get("/api/links/{code}/stats", response_model=LinkStats, tags=["links"])
    def link_stats(code: str) -> LinkStats:
        link = repo.get(code)
        if link is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Short link not found.")
        return LinkStats(
            code=link.code,
            target_url=link.target_url,
            created_at=link.created_at,
            expires_at=link.expires_at,
            expired=link.is_expired(clock()),
            clicks=link.clicks,
            daily=[DailyCount(day=d, clicks=c) for d, c in repo.daily_clicks(code)],
        )

    @app.get(
        "/{code}",
        status_code=status.HTTP_307_TEMPORARY_REDIRECT,
        tags=["redirect"],
        responses={307: {"description": "Redirect to target"}, 404: {}, 410: {"description": "Link expired"}},
    )
    def follow(code: str) -> RedirectResponse:
        link = repo.get(code)
        if link is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Short link not found.")
        now = clock()
        if link.is_expired(now):
            raise HTTPException(status.HTTP_410_GONE, "Short link has expired.")
        repo.record_click(code, now.astimezone(UTC).date().isoformat())
        return RedirectResponse(
            link.target_url,
            status_code=status.HTTP_307_TEMPORARY_REDIRECT,
            headers={"Cache-Control": "no-store"},
        )

    return app

