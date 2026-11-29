"""Command line: ``python -m app`` with ``serve``, ``run-due-jobs``, ``list-feedback`` or
``mark-reviewed``."""

from __future__ import annotations

import argparse
from collections.abc import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="run the HTTP server")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=8080)
    serve.add_argument("--reload", action="store_true")
    commands.add_parser("run-due-jobs", help="run the scheduled jobs that are due, then exit")
    commands.add_parser("list-feedback", help="show the messages not yet reviewed (read-only)")
    mark = commands.add_parser("mark-reviewed", help="mark one message reviewed")
    mark.add_argument("id", help="the message id that list-feedback shows")

    args = parser.parse_args(argv)
    if args.command == "serve":
        # Imported here so `run-due-jobs` never loads the web server; run by import string so
        # this command line does not load the web application either.
        import uvicorn

        uvicorn.run("app.main:app", host=args.host, port=args.port, reload=args.reload)
        return 0
    # Imported here so `serve` never loads the job runner's root.
    from app.worker import list_feedback, mark_reviewed, run_due_jobs

    if args.command == "list-feedback":
        return list_feedback()
    if args.command == "mark-reviewed":
        return mark_reviewed(args.id)
    return run_due_jobs()


if __name__ == "__main__":
    raise SystemExit(main())
