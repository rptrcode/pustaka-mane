from __future__ import annotations

import os
import secrets
import shutil
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field

REPO_ROOT = Path(__file__).resolve().parents[2]


class ServerConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8765
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
        ]
    )


class PathsConfig(BaseModel):
    library_dirs: list[str] = Field(default_factory=list)
    upload_dir: str = "./data/uploads"
    data_dir: str = "./data"


class AuthConfig(BaseModel):
    enabled: bool = False
    password_hash: str = ""
    session_secret: str = Field(default_factory=lambda: secrets.token_urlsafe(32))
    session_ttl_days: int = 30


class ScannerConfig(BaseModel):
    scan_on_startup: bool = True
    watch_filesystem: bool = False
    cover_max_width: int = 480


class AppConfig(BaseModel):
    server: ServerConfig = Field(default_factory=ServerConfig)
    paths: PathsConfig = Field(default_factory=PathsConfig)
    auth: AuthConfig = Field(default_factory=AuthConfig)
    scanner: ScannerConfig = Field(default_factory=ScannerConfig)
    base_dir: Path = Field(default=REPO_ROOT)

    def resolve_path(self, raw_path: str) -> Path:
        p = Path(raw_path).expanduser()
        if not p.is_absolute():
            p = (self.base_dir / p).resolve()
        return p

    @property
    def data_path(self) -> Path:
        return self.resolve_path(self.paths.data_dir)

    @property
    def upload_path(self) -> Path:
        return self.resolve_path(self.paths.upload_dir)

    @property
    def db_path(self) -> Path:
        return self.data_path / "pustaka_mane.db"

    @property
    def library_paths(self) -> list[Path]:
        return [self.resolve_path(d) for d in self.paths.library_dirs if d.strip()]


def detect_cbr_tool() -> str | None:
    for tool in ("unrar", "unar", "bsdtar"):
        found = shutil.which(tool)
        if found:
            return tool
    return None


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def load_config(config_path: Path | str | None = None) -> AppConfig:
    env_path = os.environ.get("PUSTAKA_CONFIG")
    resolved_file: Path | None = None
    if config_path is not None:
        resolved_file = Path(config_path).expanduser().resolve()
    elif env_path:
        resolved_file = Path(env_path).expanduser().resolve()
    else:
        default_file = REPO_ROOT / "config.yaml"
        if default_file.is_file():
            resolved_file = default_file

    raw_data: dict[str, Any] = {}
    base_dir = REPO_ROOT
    if resolved_file and resolved_file.is_file():
        with resolved_file.open("r", encoding="utf-8") as fh:
            loaded = yaml.safe_load(fh) or {}
            if isinstance(loaded, dict):
                raw_data = loaded
        base_dir = resolved_file.parent

    # Environment variable overrides (useful for tests & systemd)
    env_overrides: dict[str, Any] = {}
    if host := os.environ.get("PUSTAKA_HOST"):
        env_overrides.setdefault("server", {})["host"] = host
    if port := os.environ.get("PUSTAKA_PORT"):
        env_overrides.setdefault("server", {})["port"] = int(port)
    if data_dir := os.environ.get("PUSTAKA_DATA_DIR"):
        env_overrides.setdefault("paths", {})["data_dir"] = data_dir
    if upload_dir := os.environ.get("PUSTAKA_UPLOAD_DIR"):
        env_overrides.setdefault("paths", {})["upload_dir"] = upload_dir
    if lib_dirs := os.environ.get("PUSTAKA_LIBRARY_DIRS"):
        env_overrides.setdefault("paths", {})["library_dirs"] = [
            d.strip() for d in lib_dirs.split(os.pathsep) if d.strip()
        ]
    if auth_enabled := os.environ.get("PUSTAKA_AUTH_ENABLED"):
        env_overrides.setdefault("auth", {})["enabled"] = auth_enabled.lower() in (
            "1",
            "true",
            "yes",
        )
    if auth_hash := os.environ.get("PUSTAKA_AUTH_PASSWORD_HASH"):
        env_overrides.setdefault("auth", {})["password_hash"] = auth_hash
    if auth_secret := os.environ.get("PUSTAKA_AUTH_SESSION_SECRET"):
        env_overrides.setdefault("auth", {})["session_secret"] = auth_secret

    merged = _deep_merge(raw_data, env_overrides)
    if not merged.get("auth", {}).get("session_secret"):
        merged.setdefault("auth", {})["session_secret"] = secrets.token_urlsafe(32)

    merged["base_dir"] = base_dir
    return AppConfig.model_validate(merged)
