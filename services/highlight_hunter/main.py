from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
import time

from .config import load_config
from .engine import Engine
from .questlog import QuestLogClient
from .review import ReviewServer, ensure_review_token
from .state import State
from .worker import Worker


def build(config_path):
    config = load_config(config_path)
    state = State(config.state_path)
    questlog = QuestLogClient(config.questlog_url, config.questlog_token) if config.questlog_token else None
    engine = Engine(state, config, questlog)
    worker = Worker(state, config, questlog) if questlog else None
    return config, state, engine, worker


def parser():
    value = argparse.ArgumentParser(description="QuestLog Highlight Hunter local service")
    value.add_argument("--config", required=True, help="Path to local JSON configuration")
    commands = value.add_subparsers(dest="command", required=True)
    start = commands.add_parser("start-session")
    start.add_argument("title")
    start.add_argument("--session-id")
    commands.add_parser("end-session")
    event = commands.add_parser("signal")
    event.add_argument("--source", default="manual")
    event.add_argument("--kind", default="streamer_marker")
    event.add_argument("--title", default="")
    event.add_argument("--text", default="")
    event.add_argument("--strength", type=float, default=1.0)
    commands.add_parser("run-once")
    cleanup = commands.add_parser("cleanup")
    cleanup.add_argument("--execute", action="store_true")
    commands.add_parser("serve")
    commands.add_parser("review-url")
    commands.add_parser("daemon")
    return value


def main(argv=None):
    args = parser().parse_args(argv)
    config, state, engine, worker = build(args.config)
    try:
        if args.command == "start-session":
            print(engine.start_session(args.title, args.session_id))
        elif args.command == "end-session":
            engine.complete_session()
            print("session completed")
        elif args.command == "signal":
            candidate, captured = engine.ingest_signal({
                "source": args.source, "kind": args.kind, "title": args.title,
                "text": args.text, "strength": args.strength,
            })
            print(json.dumps({"candidate": candidate, "capture_requested": captured}))
        elif args.command == "run-once":
            result = {"capture": engine.run_once()}
            if worker:
                result["publication"] = worker.run_once()
            print(json.dumps(result, indent=2))
        elif args.command == "cleanup":
            if not worker:
                raise RuntimeError("QuestLog token is required for cleanup validation.")
            print(json.dumps(worker.cleanup(execute=args.execute), indent=2))
        elif args.command == "serve":
            ensure_review_token(state)
            print(f"Review server listening on http://{config.review_host}:{config.review_port}/")
            ReviewServer(state, config, engine).serve_forever()
        elif args.command == "review-url":
            token = ensure_review_token(state)
            print(f"http://{config.review_host}:{config.review_port}/?token={token}")
        elif args.command == "daemon":
            ensure_review_token(state)
            print(json.dumps({
                "event": "review_server_started", "host": config.review_host,
                "port": config.review_port,
            }))
            threading.Thread(target=ReviewServer(state, config, engine).serve_forever,
                             daemon=True, name="highlight-review").start()
            stopping = threading.Event()
            for name in ("SIGINT", "SIGTERM"):
                if hasattr(signal, name):
                    signal.signal(getattr(signal, name), lambda *_: stopping.set())
            while not stopping.is_set():
                try:
                    engine.run_once()
                    if worker:
                        worker.run_once()
                except Exception as exc:
                    print(json.dumps({
                        "event": "highlight_worker_error",
                        "error_type": type(exc).__name__, "message": str(exc)[:500],
                    }), file=sys.stderr)
                stopping.wait(5)
    finally:
        state.close()


if __name__ == "__main__":
    main()
