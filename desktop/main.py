"""Entry point for FluxDM Desktop Download Manager."""

from __future__ import annotations

import argparse
import multiprocessing
import sys

from app.bootstrap import run_application


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="FluxDM Desktop Download Manager")
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Run the DownloadService and Local IPC Bridge without the Tkinter GUI window.",
    )
    args = parser.parse_args(argv)
    try:
        return run_application(headless=args.headless)
    except Exception as exc:
        if args.headless:
            sys.stderr.write(f"FluxDM fatal error: {exc}\n")
        return 1


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
