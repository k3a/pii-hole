from __future__ import annotations

import argparse
import logging

import uvicorn

from .config import Settings
from .proxy import create_app


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="piihole")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("serve", help="start the anonymization proxy")
    args = parser.parse_args(argv)
    if args.command == "serve":
        logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(message)s")
        settings = Settings.from_env()
        uvicorn.run(create_app(settings), host=settings.host, port=settings.port)
