import argparse
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from twinci.api.webhook import SIGNATURE_HEADER, verify_signature
from twinci.config import Settings
from twinci.errors import TwinCIError


def fixture_name(payload: dict, ci_username: str) -> str:
    model = payload["object_type"].split(".")[-1]
    user = (payload.get("request") or {}).get("user") or payload.get("username")
    name = f"{model}_{payload['event']}"
    if user == ci_username:
        name += "_by_" + ci_username.replace("-", "_")
    return f"{name}.json"


def make_handler(secret: str, ci_username: str, out: Path, done: threading.Semaphore):
    class Recorder(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            if not verify_signature(body, self.headers.get(SIGNATURE_HEADER), secret):
                print(f"rejected  {self.path}: invalid signature", file=sys.stderr)
                self.send_response(401)
                self.end_headers()
                return
            payload = json.loads(body)
            target = out / fixture_name(payload, ci_username)
            target.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            print(f"recorded  {target}")
            self.send_response(200)
            self.end_headers()
            done.release()

        def log_message(self, format: str, *args: object) -> None:
            return

    return Recorder


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Record signed NetBox webhook bodies.")
    parser.add_argument("--out", type=Path, default=Path("fixtures/webhook_payloads"))
    parser.add_argument("--env-file", type=Path, default=Path(".env"))
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=120)
    args = parser.parse_args(argv)
    try:
        settings = Settings(_env_file=args.env_file)
        settings.require_webhook()
    except TwinCIError as exc:
        print(f"record failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    done = threading.Semaphore(0)
    handler = make_handler(
        settings.webhook_secret.get_secret_value(), settings.ci_username, args.out, done
    )
    server = ThreadingHTTPServer(("0.0.0.0", settings.api_port), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"listening on :{settings.api_port}, waiting for {args.count} webhook(s)")
    received = 0
    while received < args.count and done.acquire(timeout=args.timeout):
        received += 1
    server.shutdown()
    print(f"record done: {received}/{args.count}")
    return 0 if received == args.count else 1


if __name__ == "__main__":
    raise SystemExit(main())
