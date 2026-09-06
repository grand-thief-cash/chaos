from __future__ import annotations

import argparse

import uvicorn

from aegis.api import create_app
from aegis.config import load_config


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Start Aegis risk HTTP service.")
    parser.add_argument("-c", "--config", default=None)
    parser.add_argument("-e", "--env", default=None)
    return parser


if __name__ == "__main__":
    args = build_arg_parser().parse_args()
    config = load_config(args.config, args.env)
    uvicorn.run(
        create_app(config),
        host=config.server.host,
        port=config.server.port,
        access_log=config.server.access_log,
    )
