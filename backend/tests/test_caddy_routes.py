"""Verify deploy/oci/Pustaka.Caddyfile covers every registered FastAPI route."""

from __future__ import annotations

import re
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

from backend.app.main import app

CADDYFILE_PATH = Path(__file__).resolve().parents[2] / "deploy" / "oci" / "Pustaka.Caddyfile"
PATH_PARAM_PATTERN = re.compile(r"\{[^/]+\}")


def _extract_caddy_allowlist(caddyfile: Path) -> list[str]:
    text = caddyfile.read_text(encoding="utf-8")
    match = re.search(r"@pustaka\s*\{[^}]*?\bpath\s+([^\n}]+)", text, re.DOTALL)
    assert match is not None, "Could not find @pustaka path matcher in Pustaka.Caddyfile"
    return match.group(1).split()


def _iter_registered_paths() -> set[str]:
    schema = app.openapi()
    return {p for p in schema.get("paths", {}) if p.startswith("/api/")}


def _matches_allowlist(request_path: str, patterns: list[str]) -> bool:
    return any(fnmatchcase(request_path, pattern) for pattern in patterns)


def test_caddy_allowlist_covers_every_registered_api_route() -> None:
    patterns = _extract_caddy_allowlist(CADDYFILE_PATH)
    registered_paths = _iter_registered_paths()
    assert registered_paths, "Expected registered FastAPI /api/* routes"

    missing = []
    for route_path in sorted(registered_paths):
        concrete = PATH_PARAM_PATTERN.sub("sample-id", route_path)
        if not _matches_allowlist(concrete, patterns):
            missing.append(route_path)

    assert not missing, f"Routes missing from deploy/oci/Pustaka.Caddyfile: {missing}"


@pytest.mark.parametrize(
    "allowed_web_path",
    [
        "/",
        "/icon.svg",
        "/manifest.webmanifest",
        "/sw.js",
        "/workbox-1234abcd.js",
        "/assets/index-abc123.js",
        "/assets/index-abc123.css",
    ],
)
def test_caddy_allowlist_permits_web_shell_and_static_assets(allowed_web_path: str) -> None:
    patterns = _extract_caddy_allowlist(CADDYFILE_PATH)
    assert _matches_allowlist(allowed_web_path, patterns)


@pytest.mark.parametrize(
    "blocked_path",
    [
        "/docs",
        "/redoc",
        "/openapi.json",
        "/admin",
        "/api/unknown",
    ],
)
def test_caddy_allowlist_blocks_docs_and_unexpected_paths(blocked_path: str) -> None:
    patterns = _extract_caddy_allowlist(CADDYFILE_PATH)
    assert not _matches_allowlist(blocked_path, patterns)
