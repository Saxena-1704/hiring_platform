"""Vercel's ASGI entrypoint for the FastAPI app and built React frontend."""

from app.main import app

# Vercel's Python runtime discovers the module-level ASGI application. The
# frontend is served by app.main so API and documentation routes remain first.
