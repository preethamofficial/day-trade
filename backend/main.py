"""Run the platform locally: python -m backend.main (binds 127.0.0.1 only)."""

from __future__ import annotations

import os

import uvicorn

from backend.app import create_app

app = create_app()


def main() -> None:
    host = os.environ.get("TRADER_HOST", "127.0.0.1")
    port = int(os.environ.get("TRADER_PORT", "8000"))
    uvicorn.run("backend.main:app", host=host, port=port, log_level=os.environ.get("TRADER_LOG_LEVEL", "info"))


if __name__ == "__main__":
    main()
