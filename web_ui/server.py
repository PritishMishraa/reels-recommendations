"""Minimal dev server for the recommendation browser.

Serves web_ui/index.html at / and repo-root files for everything else.
"""

import http.server
import socketserver
from pathlib import Path

PORT = 8000
REPO_ROOT = Path(__file__).resolve().parent.parent
INDEX_PATH = Path(__file__).resolve().parent / "index.html"


class Handler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/":
            self.serve_file(INDEX_PATH, "text/html")
            return

        # Prevent directory traversal
        safe_path = (REPO_ROOT / self.path.lstrip("/")).resolve()
        try:
            safe_path.relative_to(REPO_ROOT)
        except ValueError:
            self.send_error(403, "Forbidden")
            return

        if safe_path.is_file():
            # Guess content type
            ext = safe_path.suffix.lower()
            ctype = {
                ".html": "text/html",
                ".js": "application/javascript",
                ".css": "text/css",
                ".json": "application/json",
                ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg",
                ".png": "image/png",
                ".gif": "image/gif",
                ".txt": "text/plain",
                ".md": "text/markdown",
                ".svg": "image/svg+xml",
            }.get(ext, "application/octet-stream")
            self.serve_file(safe_path, ctype)
            return

        self.send_error(404, "Not Found")

    def serve_file(self, path, content_type):
        try:
            with open(path, "rb") as f:
                data = f.read()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except Exception as e:
            self.send_error(500, str(e))

    def log_message(self, format, *args):
        # Quieter logs
        pass


if __name__ == "__main__":
    with socketserver.TCPServer(("", PORT), Handler) as httpd:
        print(f"Serving at http://localhost:{PORT}")
        print(f"Repo root: {REPO_ROOT}")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down.")
