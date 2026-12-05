"""ASGI 入口：uvicorn app.asgi:app"""

from __future__ import annotations

from app.config import Settings
from app.main import create_app

app = create_app(Settings.from_env())
