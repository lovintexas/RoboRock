"""HTTPS configuration and diagnostics; no account credentials in web responses."""
import hmac
import json
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading
import time
import sys
import ssl
from urllib.parse import urlsplit
from web_security import WebAuth, init_password, tls_context
from core import UserError

BASE = Path(__file__).resolve().parent
DATA = BASE / "persist"
PORT = 8781
COOKIE = "roborockcontrol_session"

def start_web(runtime, *, host="0.0.0.0", port=PORT, directory=DATA, logger=None,
              auth=None, on_setup_complete=None, on_restart=None):
    auth = auth or WebAuth(directory)
    restart_lock = threading.Lock()
    last_restart = -1e9

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"
        server_version = "RoborockControl"
        sys_version = ""
        def setup(self):
            self.request.settimeout(15)
            super().setup()
        def finish(self):
            try:
                super().finish()
            finally:
                self.request.close()
        def log_message(self, format, *args):
            pass
        def send_bytes(self, status, content, mime, extra=None):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy",
                "default-src 'self'; script-src 'self'; style-src 'self'; "
                "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            try:
                self.wfile.write(content)
            except (BrokenPipeError, ConnectionResetError):
                pass
        def json(self, status, value, extra=None):
            self.send_bytes(status, json.dumps(value, ensure_ascii=False, allow_nan=False).encode(),
                            "application/json; charset=utf-8", extra)
        def static(self, name, mime):
            self.send_bytes(200, (BASE / "web" / name).read_bytes(), mime)
        def session(self):
            try:
                jar = SimpleCookie(self.headers.get("Cookie", ""))
                item = jar.get(COOKIE)
                return item.value if item else ""
            except CookieError:
                return ""
        def same_origin(self):
            origin = self.headers.get("Origin")
            if origin:
                return origin == "https://" + self.headers.get("Host", "")
            # Non-browser clients may omit Origin but still require the CSRF token.
            return self.headers.get("Sec-Fetch-Site") not in ("cross-site", "same-site")
        def body(self):
            if self.headers.get("Content-Type", "").split(";")[0].strip().lower() != "application/json":
                raise ValueError("Expected JSON request")
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 262144:
                raise ValueError("Invalid request size")
            value = json.loads(self.rfile.read(length))
            if not isinstance(value, dict):
                raise ValueError("Expected JSON object")
            return value
        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/style.css":
                return self.static("style.css", "text/css; charset=utf-8")
            if path == "/login.js":
                return self.static("login.js", "application/javascript; charset=utf-8")
            if path == "/setup.js":
                return self.static("setup.js", "application/javascript; charset=utf-8")
            csrf = auth.validate(self.session())
            if path == "/":
                page = "dashboard.html" if csrf else "login.html" if auth.credentials() else "setup.html"
                return self.static(page, "text/html; charset=utf-8")
            if not csrf:
                return self.json(401, {"error": "Login required"})
            if path == "/app.js":
                return self.static("app.js", "application/javascript; charset=utf-8")
            if path == "/api/status":
                return self.json(200, {**runtime.status(), "csrf": csrf,
                                       "restart_supported":on_restart is not None})
            return self.json(404, {"error": "Not found"})
        def do_POST(self):
            nonlocal last_restart
            try:
                # Read the bounded request body before rejecting an origin so
                # the TLS connection can deliver the error response cleanly.
                body = self.body()
                if not self.same_origin():
                    return self.json(403, {"error": "Origin rejected"})
                path = urlsplit(self.path).path
                if path == "/api/setup":
                    auth.complete_setup(self.client_address[0], body.get("code"),
                                        body.get("password"), body.get("confirm"))
                    if on_setup_complete:
                        try:
                            on_setup_complete()
                        except Exception:
                            if logger:
                                logger.warning("Unable to refresh password setup documentation")
                    return self.json(200, {"ok": True})
                if path == "/api/login":
                    token, error = auth.login(self.client_address[0], body.get("username"), body.get("password"))
                    if error:
                        return self.json(401, {"error": error})
                    return self.json(200, {"ok": True}, {"Set-Cookie":
                        f"{COOKIE}={token}; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=28800"})
                token = self.session()
                csrf = auth.validate(token)
                if not csrf:
                    return self.json(401, {"error": "Login required"})
                if not hmac.compare_digest(csrf, self.headers.get("X-CSRF-Token", "")):
                    return self.json(403, {"error": "CSRF token rejected"})
                if path == "/api/restart":
                    if on_restart is None:
                        return self.json(503, {"error":"Restart from the plugin Overview page."})
                    with restart_lock:
                        now = time.monotonic()
                        if now-last_restart < 15:
                            return self.json(429, {"error":"Restart already requested. Wait for the plugin to reconnect."})
                        try:
                            on_restart()
                        except Exception as exc:
                            if logger:
                                logger.warning("Manager restart request failed (%s)",type(exc).__name__)
                            return self.json(503, {"error":"Unable to request restart. Use Restart on the plugin Overview page."})
                        last_restart = now
                    return self.json(202, {"ok":True})
                operations = {"/api/request-code":"request_code", "/api/verify":"verify",
                              "/api/discover":"discover", "/api/command":"command"}
                if path in operations:
                    return self.json(200, runtime.submit(operations[path], body))
                if path == "/api/refresh":
                    runtime.request_refresh()
                    return self.json(202, {"ok": True})
                if path == "/api/logout":
                    auth.logout(token)
                    return self.json(200, {"ok": True}, {"Set-Cookie":
                        f"{COOKIE}=; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=0"})
                if path == "/api/password":
                    if not auth.check_password(body.get("current"), auth.credentials()):
                        return self.json(403, {"error": "Incorrect current password"})
                    auth.set_password(body.get("new"))
                    return self.json(200, {"ok": True}, {"Set-Cookie":
                        f"{COOKIE}=; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age=0"})
                return self.json(404, {"error": "Not found"})
            except UserError as exc:
                return self.json(400, {"error": str(exc)})
            except (ValueError, TypeError, UnicodeError) as exc:
                # Validation errors generated by our code are safe; avoid echoing malformed JSON.
                message = "Invalid JSON request" if isinstance(exc, json.JSONDecodeError) else str(exc)
                return self.json(400, {"error": message[:300]})
            except Exception as exc:
                if logger:
                    logger.warning("Web request failed (%s)", type(exc).__name__)
                return self.json(500, {"error": "Operation failed; check plugin log"})
    context = tls_context(directory)
    class HTTPS(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            # Untrusted certificates and abandoned handshakes are normal client
            # failures; avoid a traceback every time a browser rejects the cert.
            if isinstance(sys.exc_info()[1], (ssl.SSLError, TimeoutError, ConnectionResetError, BrokenPipeError)):
                return
            super().handle_error(request, client_address)
    httpd = HTTPS((host, port), Handler)
    httpd.daemon_threads = True
    # TLS negotiation within each handler thread, not the main accept loop.
    original_setup = Handler.setup
    def tls_setup(self):
        self.request.settimeout(15)
        self.request = context.wrap_socket(self.request, server_side=True)
        try:
            original_setup(self)
        except Exception:
            self.request.close()
            raise
    Handler.setup = tls_setup
    thread = threading.Thread(target=httpd.serve_forever, name="RoborockHTTPS", daemon=True)
    thread.start()
    return httpd, thread

if __name__ == "__main__":
    if sys.argv[1:] == ["set-password"]:
        init_password(DATA)
    else:
        raise SystemExit("Usage: python3.12 roborock_web.py set-password")
