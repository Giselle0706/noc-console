"""Small web server (standard library only):  python server.py"""
import argparse
import gzip
import json
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from pipeline.config import load_config

ROOT = Path(__file__).resolve().parent


class Api:
    """Every JSON document goes through wrap(), so none can miss handover_ref."""

    def __init__(self, results, handover_ref):
        self.results = results
        self.ref = handover_ref
        self.by_id = {c["cell"]: c for c in results["cells"]}

    def wrap(self, **body):
        return {"handover_ref": self.ref, **body}

    def get(self, path):
        """Return (status, document)."""
        r = self.results
        if path == "/api/summary":
            return 200, self.wrap(summary=r["summary"])
        if path == "/api/incidents":
            return 200, self.wrap(incidents=r["incidents"])
        if path == "/api/sleeping":
            return 200, self.wrap(sleeping=r["sleeping"])
        if path == "/api/traffic":
            return 200, self.wrap(**r["traffic"])
        if path == "/api/map":
            keys = ("cell", "site", "vendor", "status", "bytes", "prb_avg", "state", "volume")
            return 200, self.wrap(cells=[{k: c[k] for k in keys} for c in r["cells"]])
        if path.startswith("/api/cells/"):
            cell = self.by_id.get(path.removeprefix("/api/cells/"))
            if cell:
                return 200, self.wrap(cell=cell)
        return 404, self.wrap(error="not found")


def make_handler(api):
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(ROOT / "web"), **kwargs)

        def do_GET(self):
            path = unquote(urlparse(self.path).path)
            if not path.startswith("/api/"):
                return super().do_GET()
            status, document = api.get(path)
            self.send_json(status, document)

        def send_json(self, status, document):
            body = json.dumps(document, separators=(",", ":")).encode()
            zipped = "gzip" in self.headers.get("Accept-Encoding", "")
            if zipped:
                body = gzip.compress(body, 5)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            if zipped:
                self.send_header("Content-Encoding", "gzip")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results", default="out/results.json")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not Path(args.results).exists():
        raise SystemExit("No results yet. Run:  python -m pipeline --data data")
    with open(args.results, encoding="utf-8") as f:
        results = json.load(f)
    api = Api(results, load_config()["handover_ref"])
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(api))
    print(f"Console: http://localhost:{args.port}   (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
