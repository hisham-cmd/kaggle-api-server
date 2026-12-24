# -*- coding: utf-8 -*-
"""إعدادات خادم التحكم.

تقرأ المتغيرات من البيئة أولاً، ثم من control/.env، ثم من .env في جذر المشروع.
لا تُطبع أي مفاتيح في السجلات.
"""
from __future__ import annotations

import hmac
import os
from dataclasses import dataclass, field
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
CONTROL_DIR = APP_DIR.parent
REPO_DIR = CONTROL_DIR.parent


def _load_dotenv(path: Path) -> None:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(CONTROL_DIR / ".env")
_load_dotenv(REPO_DIR / ".env")


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name)
    if not raw:
        return default
    return raw.lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int) -> int:
    try:
        return int(_env(name) or default)
    except ValueError:
        return default


@dataclass
class Account:
    key: str
    username: str
    token: str
    slug: str
    agent_token: str
    notebook_url: str
    order: int

    def public_dict(self) -> dict:
        return {
            "key": self.key,
            "username": self.username,
            "slug": self.slug,
            "notebook_url": self.notebook_url,
            "order": self.order,
        }


def _load_accounts() -> list[Account]:
    accounts: list[Account] = []
    for i in range(1, 9):
        username = _env(f"KAGGLE_ACC{i}_USERNAME")
        token = _env(f"KAGGLE_ACC{i}_TOKEN")
        if not username or not token:
            continue
        slug = _env(f"KAGGLE_ACC{i}_SLUG", "kaggle-api-server-kaggle")
        agent_token = _env(f"KAGGLE_ACC{i}_AGENT_TOKEN")
        notebook_url = _env(
            f"KAGGLE_ACC{i}_NOTEBOOK_URL",
            f"https://www.kaggle.com/code/{username}/{slug}",
        )
        accounts.append(
            Account(
                key=username,
                username=username,
                token=token,
                slug=slug,
                agent_token=agent_token,
                notebook_url=notebook_url,
                order=i,
            )
        )
    return accounts


@dataclass
class Settings:
    accounts: list[Account] = field(default_factory=_load_accounts)
    api_key: str = field(default_factory=lambda: _env("API_KEY"))
    dashboard_token: str = field(default_factory=lambda: _env("DASHBOARD_TOKEN"))
    public_url: str = field(default_factory=lambda: _env("PUBLIC_URL", "https://armful-spew-poking.ngrok-free.dev").rstrip("/"))
    port: int = field(default_factory=lambda: _env_int("CONTROL_PORT", 8787))
    data_dir: Path = field(default_factory=lambda: Path(_env("DATA_DIR") or (CONTROL_DIR / "data")).expanduser())
    keeper_autostart: bool = field(default_factory=lambda: _env_bool("KEEPER_AUTOSTART", False))
    kaggle_poll_seconds: int = field(default_factory=lambda: _env_int("KAGGLE_POLL_SECONDS", 20))
    agent_stale_seconds: int = field(default_factory=lambda: _env_int("AGENT_STALE_SECONDS", 45))
    keeper_interval_seconds: int = field(default_factory=lambda: _env_int("KEEPER_INTERVAL_SECONDS", 8))
    default_policy: str = field(default_factory=lambda: _env("PREFERRED_ACCOUNT", "auto"))

    def account(self, key: str) -> Account | None:
        for acc in self.accounts:
            if acc.key == key:
                return acc
        return None

    def account_by_agent_token(self, token: str) -> Account | None:
        if not token:
            return None
        for acc in self.accounts:
            if acc.agent_token and hmac.compare_digest(acc.agent_token, token):
                return acc
        return None

    @property
    def agent_ws_url(self) -> str:
        base = self.public_url
        if base.startswith("https://"):
            base = "wss://" + base[len("https://"):]
        elif base.startswith("http://"):
            base = "ws://" + base[len("http://"):]
        return base.rstrip("/") + "/agent/ws"


settings = Settings()
