from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from tests.conftest import FakeClock, FakeMonotonic


def create(client: TestClient, **body: object):
    return client.post("/api/links", json=body)


# ---------- create ----------


def test_create_random_code(client: TestClient) -> None:
    resp = create(client, url="https://example.com/a/very/long/path?q=1")
    assert resp.status_code == 201
    data = resp.json()
    assert re.fullmatch(r"[A-Za-z0-9]{7}", data["code"])
    assert data["short_url"] == f"https://sho.rt/{data['code']}"
    assert data["target_url"] == "https://example.com/a/very/long/path?q=1"
    assert data["expires_at"] is None


def test_random_codes_are_unique(client: TestClient) -> None:
    codes = {create(client, url="https://example.com").json()["code"] for _ in range(5)}
    assert len(codes) == 5


def test_create_custom_alias(client: TestClient) -> None:
    resp = create(client, url="https://example.com", alias="my-link_1")
    assert resp.status_code == 201
    assert resp.json()["code"] == "my-link_1"


def test_empty_alias_falls_back_to_random(client: TestClient) -> None:
    resp = create(client, url="https://example.com", alias="")
    assert resp.status_code == 201
    assert len(resp.json()["code"]) == 7


def test_custom_alias_clash_returns_409(client: TestClient) -> None:
    assert create(client, url="https://a.example", alias="taken").status_code == 201
    resp = create(client, url="https://b.example", alias="taken")
    assert resp.status_code == 409
    assert "already taken" in resp.json()["detail"]
    # the original link is untouched
    assert client.get("/taken").headers["location"] == "https://a.example"


@pytest.mark.parametrize("alias", ["ab", "x" * 33, "has space", "slash/no", "dot.no", "emoji-\u2603"])
def test_invalid_alias_rejected(client: TestClient, alias: str) -> None:
    assert create(client, url="https://example.com", alias=alias).status_code == 422


@pytest.mark.parametrize("alias", ["api", "docs", "DOCS", "healthz", "redoc"])
def test_reserved_alias_rejected(client: TestClient, alias: str) -> None:
    resp = create(client, url="https://example.com", alias=alias)
    assert resp.status_code == 422
    assert "reserved" in resp.text


# ---------- invalid URLs ----------


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "JavaScript:alert(document.cookie)",
        "data:text/html;base64,PHNjcmlwdD4=",
        "vbscript:msgbox(1)",
        "file:///C:/Windows/win.ini",
        "ftp://example.com/file",
        "example.com",  # no scheme
        "http://",  # no host
        "https:///path-only",
        "https://user:pass@example.com",  # embedded credentials
        "https://exa mple.com",  # whitespace
        "https://example.com/\x00",  # control character
        "https://example.com:99999/",  # invalid port
        "",
        "https://example.com/" + "a" * 2100,  # too long
    ],
)
def test_invalid_urls_rejected(client: TestClient, url: str) -> None:
    assert create(client, url=url).status_code == 422


def test_missing_url_rejected(client: TestClient) -> None:
    assert client.post("/api/links", json={}).status_code == 422


def test_url_is_trimmed(client: TestClient) -> None:
    resp = create(client, url="  https://example.com/x  ")
    assert resp.json()["target_url"] == "https://example.com/x"


# ---------- redirect ----------


def test_redirect_is_307_and_counts_click(client: TestClient) -> None:
    code = create(client, url="https://example.com/target").json()["code"]
    resp = client.get(f"/{code}")
    assert resp.status_code == 307
    assert resp.headers["location"] == "https://example.com/target"
    assert resp.headers["cache-control"] == "no-store"
    assert client.get(f"/api/links/{code}/stats").json()["clicks"] == 1


def test_unknown_code_is_404(client: TestClient) -> None:
    assert client.get("/doesnotexist").status_code == 404


# ---------- expiry ----------


def test_expired_link_returns_410(client: TestClient, clock: FakeClock) -> None:
    data = create(client, url="https://example.com", alias="soon", expires_in_days=1).json()
    assert data["expires_at"] == "2026-01-16T12:00:00Z"

    clock.advance(hours=23, minutes=59)
    assert client.get("/soon").status_code == 307

    clock.advance(minutes=1)  # exactly at expires_at -> expired
    resp = client.get("/soon")
    assert resp.status_code == 410

    stats = client.get("/api/links/soon/stats").json()
    assert stats["expired"] is True
    assert stats["clicks"] == 1  # the 410 is not counted


@pytest.mark.parametrize("days", [0, -1, 3651])
def test_invalid_expiry_rejected(client: TestClient, days: int) -> None:
    assert create(client, url="https://example.com", expires_in_days=days).status_code == 422


# ---------- stats ----------


def test_stats_per_day(client: TestClient, clock: FakeClock) -> None:
    create(client, url="https://example.com", alias="daily")
    client.get("/daily")
    client.get("/daily")
    clock.advance(days=1)
    client.get("/daily")
    clock.advance(days=2)
    client.get("/daily")

    stats = client.get("/api/links/daily/stats").json()
    assert stats["clicks"] == 4
    assert stats["daily"] == [
        {"day": "2026-01-15", "clicks": 2},
        {"day": "2026-01-16", "clicks": 1},
        {"day": "2026-01-18", "clicks": 1},
    ]
    assert stats["expired"] is False


def test_stats_for_new_link_are_empty(client: TestClient) -> None:
    create(client, url="https://example.com", alias="fresh")
    stats = client.get("/api/links/fresh/stats").json()
    assert stats["clicks"] == 0
    assert stats["daily"] == []


def test_stats_unknown_code_404(client: TestClient) -> None:
    assert client.get("/api/links/nope/stats").status_code == 404


# ---------- rate limit ----------


def test_rate_limit_on_create(client: TestClient, mono: FakeMonotonic) -> None:
    codes = []
    for _ in range(5):
        resp = create(client, url="https://example.com")
        assert resp.status_code == 201
        codes.append(resp.json()["code"])
    resp = create(client, url="https://example.com")
    assert resp.status_code == 429
    assert resp.headers["retry-after"] == "60"

    # redirects are not rate limited
    for _ in range(10):
        assert client.get(f"/{codes[0]}").status_code == 307

    mono.t = 30.0  # still inside the window
    assert create(client, url="https://example.com").status_code == 429

    mono.t = 60.0  # window has passed
    assert create(client, url="https://example.com").status_code == 201


# ---------- pages ----------


def test_index_page_served(client: TestClient) -> None:
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert '<form id="form"' in resp.text


def test_docs_and_openapi_available(client: TestClient) -> None:
    assert client.get("/docs").status_code == 200
    schema = client.get("/openapi.json").json()
    assert "/api/links" in schema["paths"]


def test_link_persists_across_app_instances(settings, clock) -> None:
    from app.main import create_app

    with TestClient(create_app(settings, clock=clock), follow_redirects=False) as c1:
        c1.post("/api/links", json={"url": "https://example.com/p", "alias": "keep"})
    with TestClient(create_app(settings, clock=clock), follow_redirects=False) as c2:
        assert c2.get("/keep").headers["location"] == "https://example.com/p"
