"""CLI, local review server and daily scan. Run with --help for modes."""

import argparse
import getpass
import json
import os
import secrets
import threading
import tempfile
import webbrowser
from pathlib import Path

from bs4 import BeautifulSoup
from flask import Flask, abort, jsonify, render_template, request

from crm import CRM
from demo import MemoryCRM, fixtures
from match import digest
from source import ROOT, census
from workflow import Review

HERE = Path(__file__).resolve().parent


def build(review, port):
    app = Flask(__name__)
    mutex = threading.Lock()
    csrf = secrets.token_urlsafe(32)
    host = f"127.0.0.1:{port}"

    @app.before_request
    def local():
        if request.host != host:
            abort(403)
        if request.method == "POST" and (
            request.headers.get("Origin") != "http://" + host
            or not secrets.compare_digest(request.headers.get("X-Review", ""), csrf)
            or not request.is_json
        ):
            abort(403)

    @app.after_request
    def private(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        )
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.get("/")
    def index():
        return render_template("review.html", csrf=csrf)

    @app.get("/state")
    def state():
        return jsonify(review.view())

    @app.post("/action")
    def act():
        data = request.get_json()
        try:
            with mutex:
                if data["action"] == "scan":
                    return jsonify(review.scan())
                if data["action"] == "recover":
                    review.recover(data["key"])
                else:
                    review.decide(data["key"], data["action"], str(data.get("reason", ""))[:500])
                return jsonify(review.view())
        except Exception as exc:
            return jsonify(error=str(exc)[:500]), 409

    return app


def read_token(workspace):
    """Extract the credential from an explicitly selected exercise export. No scripts run."""
    if workspace:
        doc = BeautifulSoup(workspace.expanduser().read_bytes(), "html.parser")
        tokens = doc.select(".tokenbox")
        if len(tokens) != 1 or ROOT + "/api/v1" not in doc.get_text(" ", strip=True):
            raise ValueError("Expected the original Exercise Workspace HTML for this sandbox.")
        return tokens[0].get_text(strip=True)
    token = os.getenv("BELLHAVEN_TOKEN", "").strip()
    if not token:
        if not os.isatty(0):
            raise SystemExit("Supply --workspace or BELLHAVEN_TOKEN.")
        token = getpass.getpass("Paste sandbox token (hidden), then press Return: ").strip()
    return token


def main():
    parser = argparse.ArgumentParser(description="Bellhaven account review")
    parser.add_argument(
        "mode", choices=["demo", "practice", "scan", "review", "live"], nargs="?", default="demo"
    )
    parser.add_argument("--port", default=8787, type=int)
    parser.add_argument("--open", action="store_true")
    parser.add_argument("--workspace", type=Path, help="Private HTML export with your CRM token")
    args = parser.parse_args()
    os.umask(0o077)
    state = Path(os.environ.get("BELLHAVEN_STATE", HERE / ".state")).expanduser()
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    if args.mode == "demo":
        storage = state / "demo.json"
        locs, rows = fixtures()
        if storage.exists():
            rows = json.loads(storage.read_text(encoding="utf-8"))
        service = Review(
            state / "demo.sqlite", MemoryCRM(rows, storage), lambda: locs, "Demo", False
        )
    elif args.mode == "practice":
        # Keep a read-only client only while copying. The reviewer has no remote writer.
        locs = census()
        rows = CRM(read_token(args.workspace)).all()
        temp = tempfile.TemporaryDirectory(prefix="practice-", dir=state)
        service = Review(
            Path(temp.name) / "copy.sqlite", MemoryCRM(rows), lambda: locs, "Practice", False
        )
    else:
        token = read_token(args.workspace)
        client = CRM(token, writable=args.mode == "live")
        service = Review(
            state / (digest(token)[:20] + ".sqlite"),
            client,
            census,
            "Live" if args.mode == "live" else "Read only",
        )
    print("Reading source and checking coverage...", flush=True)
    data = service.scan()
    print({k: len(data[k]) if isinstance(data[k], list) else data[k] for k in data})
    if args.mode == "practice":
        print("Local simulation. Restart to reset the copy. No remote writes.", flush=True)
    if args.mode == "scan":
        return
    if args.open:
        threading.Timer(1, lambda: webbrowser.open(f"http://127.0.0.1:{args.port}")).start()
    build(service, args.port).run("127.0.0.1", args.port, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()
