"""Migrate the local SQLite database and start the loopback-only application."""
import argparse

import uvicorn
from alembic import command
from alembic.config import Config

from app.config import ROOT

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Запустить Adrobot")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    command.upgrade(Config(str(ROOT / "alembic.ini")), "head")
    uvicorn.run("app.main:app", host="127.0.0.1", port=args.port)
