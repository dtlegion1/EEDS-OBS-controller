"""Launch the EEDS OBS + PTZ Controller."""

from __future__ import annotations

import argparse
import os

import uvicorn

from eeds_controller.config import load_settings


def main() -> None:
    parser = argparse.ArgumentParser(description="EEDS OBS + PTZ Controller")
    parser.add_argument("--host", default=None, help="Bind address (default 0.0.0.0)")
    parser.add_argument("--port", type=int, default=None, help="HTTP port (default 8090)")
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Run against a built-in mock OBS for UI rehearsal",
    )
    args = parser.parse_args()

    if args.demo:
        os.environ["EEDS_DEMO"] = "1"

    settings = load_settings()
    host = args.host or settings.controller_host
    port = args.port or settings.controller_port
    uvicorn.run(
        "eeds_controller.main:app",
        host=host,
        port=port,
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
