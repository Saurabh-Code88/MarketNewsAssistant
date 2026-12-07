"""News feed your service reads from. Standard library only. DO NOT EDIT.

    python feed/server.py                 # http://localhost:9000

Like real providers, it is not always well behaved.
"""
import argparse
import json
import pathlib
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PAGE_SIZE = 6
LIMIT, WINDOW = 4, 2.0
recent, seen = deque(), set()
DATA = {}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(self.command, self.path, "->", args[1] if len(args) > 1 else "")

    def send(self, code, body, headers=None, raw=False):
        payload = body.encode() if raw else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def first_time(self, key):
        if key in seen:
            return False
        seen.add(key)
        return True

    def do_GET(self):
        url = urlparse(self.path)
        if self.headers.get("X-Api-Key") != "demo-key":
            return self.send(401, {"error": "missing or wrong X-Api-Key"})
        now = time.monotonic()
        while recent and now - recent[0] > WINDOW:
            recent.popleft()
        if len(recent) >= LIMIT:
            return self.send(429, {"error": "rate limit"}, {"Retry-After": "1"})
        recent.append(now)
        if url.path == "/v1/companies":
            return self.send(200, {"companies": DATA["companies"]})
        if url.path != "/v1/news":
            return self.send(404, {"error": "not found"})
        try:
            page = int(parse_qs(url.query).get("cursor", ["0"])[0])
        except ValueError:
            return self.send(400, {"error": "bad cursor"})
        if page == 0:
            seen.clear()
        if page == 1 and self.first_time("error"):
            return self.send(500, {"error": "temporary failure"})
        if page == 2 and self.first_time("slow"):
            time.sleep(8)
        if page == 3 and self.first_time("truncated"):
            return self.send(200, '{"articles": [{"id": "n0', raw=True)
        rows = DATA["articles"]
        start = page * PAGE_SIZE
        items = rows[max(start - 1, 0):start + PAGE_SIZE]
        following = page + 1 if start + PAGE_SIZE < len(rows) else None
        self.send(200, {"articles": items, "next_cursor": None if following is None else str(following)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9000)
    parser.add_argument("--data", default=str(pathlib.Path(__file__).parent / "data.json"))
    args = parser.parse_args()
    DATA.update(json.loads(pathlib.Path(args.data).read_text()))
    ThreadingHTTPServer(("0.0.0.0", args.port), Handler).serve_forever()
