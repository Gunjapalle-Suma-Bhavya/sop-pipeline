"""FastAPI + SSE backend serving the AegisCampus React web application."""

from .server import app, create_app

__all__ = ["app", "create_app"]
