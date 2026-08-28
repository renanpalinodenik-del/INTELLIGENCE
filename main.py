"""Vitral Intelligence — Vercel native FastAPI entrypoint.

The Vercel service configuration in vercel.json mounts this ASGI app at `/`.
"""
from app.main import app

__all__ = ["app"]
