"""Private local browser entry for Leto Windows project conversations."""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import subprocess
from urllib.parse import urlsplit

LOCAL = "127.0.0.1:18183"
SSH = Path(os.environ["SystemRoot"]) / "System32" / "OpenSSH" / "ssh.exe"
HOST = "machine@192.168.31.72"
STATE = Path(os.environ["LOCALAPPDATA"]) / "LetoProject"
OPERATOR = STATE / "operator.key"
API_PREFIX = "/leto-agent-api/"
API_FORWARD = 28190
WEB_FORWARD = 28183


class Proxy(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def proxy(self):
        origin = self.headers.get("Origin")
        target = urlsplit(self.path)
        api = target.path.startswith(API_PREFIX)
        if (self.headers.get("Host") != LOCAL or target.scheme or target.netloc or
                (origin and origin != "http://" + LOCAL) or
                (api and self.headers.get("Sec-Fetch-Site") == "cross-site")):
            self.send_error(403)
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = -1
        if self.headers.get("Transfer-Encoding") or not 0 <= length <= 131072:
            self.send_error(413)
            return
        path = self.path
        if api:
            path = "/workbench/" + self.path[len(API_PREFIX):]
        forwarded = {name: self.headers[name] for name in (
            "Content-Type", "Accept", "If-Modified-Since", "If-None-Match", "Range"
        ) if name in self.headers}
        forwarded["Host"] = "192.168.31.72"
        if api:
            forwarded["Authorization"] = "Bearer " + self.server.token
        body = self.rfile.read(length) if length else None
        client = http.client.HTTPConnection("127.0.0.1", API_FORWARD if api else WEB_FORWARD, timeout=60)
        responding = False
        try:
            client.request(self.command, path, body, forwarded)
            response = client.getresponse()
            self.send_response(response.status)
            for name, value in response.getheaders():
                if name.lower() not in {
                    "connection", "transfer-encoding", "server", "date", "access-control-allow-origin",
                    "set-cookie", "keep-alive",
                }:
                    self.send_header(name, value)
            if api:
                self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            responding = True
            if self.command != "HEAD":
                while data := response.read1(16384):
                    self.wfile.write(data)
                    self.wfile.flush()
        except (ConnectionError, TimeoutError, http.client.HTTPException):
            if not responding:
                self.send_error(502, "The private Leto connection is unavailable")
        finally:
            client.close()

    do_GET = do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = proxy


def main():
    token = OPERATOR.read_text(encoding="ascii").strip()
    if len(token) < 40:
        raise ValueError("Missing private Leto operator credential")
    with ThreadingHTTPServer(("127.0.0.1", 18183), Proxy) as server:
        server.token = token
        server.timeout = 1
        forwards = [
            str(SSH), "-N", "-T", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
            "-o", "IdentitiesOnly=yes", "-o", "ExitOnForwardFailure=yes",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=2",
            "-i", str(STATE / "access"),
            "-L", f"127.0.0.1:{API_FORWARD}:127.0.0.1:8090",
            "-L", f"127.0.0.1:{WEB_FORWARD}:127.0.0.1:8083", HOST,
        ]
        tunnel = None
        delay = 0
        try:
            while True:
                if tunnel is None or tunnel.poll() is not None:
                    if delay == 0:
                        tunnel = subprocess.Popen(forwards, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                  stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
                        delay = 3
                    else:
                        delay -= 1
                server.handle_request()
        finally:
            if tunnel and tunnel.poll() is None:
                tunnel.terminate()
                tunnel.wait(timeout=5)


if __name__ == "__main__":
    main()
