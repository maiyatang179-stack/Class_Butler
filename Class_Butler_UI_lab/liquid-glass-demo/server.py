import argparse
import http.cookiejar
import json
import mimetypes
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BACKEND = os.environ.get("CLASS_DEMO_BACKEND", "http://127.0.0.1:8010").rstrip("/")
ACCOUNT_FILE = Path(os.environ.get("CLASS_DEMO_ACCOUNT_FILE", str(ROOT.parent / "演示账号.txt")))
PUBLIC_MODE = os.environ.get("CLASS_DEMO_PUBLIC") == "1"
ROLES = {
    "admin": ("admin", "/assistant/"),
    "teacher": ("lin_laoshi", "/assistant/"),
    "monitor": ("chen_xuewei", "/assistant/"),
    "student": ("zhang_yi", "/tasks/"),
}
ASSETS = {
    "/__demo_assets__/liquid-glass.css": ROOT / "liquid-glass.css",
    "/__demo_assets__/studio-controls.css": ROOT / "studio-controls.css",
    "/__demo_assets__/studio-controls.js": ROOT / "studio-controls.js",
    "/__demo_assets__/liquid-glass.js": ROOT / "liquid-glass.js",
    "/__demo_assets__/stable-actions.js": ROOT / "stable-actions.js",
    "/__demo_viewer__/viewer.css": ROOT / "viewer.css",
    "/__demo_viewer__/viewer.js": ROOT / "viewer.js",
}
INJECTION = (
    b'<link rel="stylesheet" href="/__demo_assets__/liquid-glass.css?v=4" data-liquid-glass>'
    b'<link rel="stylesheet" href="/__demo_assets__/studio-controls.css?v=3">'
    b'<script defer src="/__demo_assets__/studio-controls.js?v=3"></script>'
    b'<script defer src="/__demo_assets__/liquid-glass.js?v=3"></script>'
    b'<script defer src="/__demo_assets__/stable-actions.js?v=4"></script>'
)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


PROXY_OPENER = urllib.request.build_opener(NoRedirect())


class LoginInputs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.csrf = ""

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "input" and values.get("name") == "csrfmiddlewaretoken":
            self.csrf = values.get("value", "")


class DemoSessions:
    def __init__(self, account_file):
        self.account_file = account_file
        self.lock = threading.Lock()

    def credentials(self, username):
        try:
            lines = self.account_file.read_text(encoding="utf-8-sig").splitlines()
        except OSError as exc:
            raise RuntimeError("未找到隔离演示账号文件") from exc
        for line in lines[2:]:
            parts = line.split()
            if len(parts) >= 3 and parts[1] == username:
                if parts[2].startswith("（"):
                    break
                return parts[1], parts[2]
        raise RuntimeError("隔离演示账号记录不可用")

    def login(self, role):
        if role not in ROLES:
            raise RuntimeError("未知演示角色")
        username, default_target = ROLES[role]
        with self.lock:
            login_name, password = self.credentials(username)
            jar = http.cookiejar.CookieJar()
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
            try:
                response = opener.open(BACKEND + "/", timeout=12)
                html = response.read().decode("utf-8", errors="replace")
                parser = LoginInputs()
                parser.feed(html)
                if not parser.csrf:
                    raise RuntimeError("原服务登录页尚未就绪")
                body = urllib.parse.urlencode({
                    "username": login_name,
                    "password": password,
                    "csrfmiddlewaretoken": parser.csrf,
                }).encode("utf-8")
                request = urllib.request.Request(
                    BACKEND + "/",
                    data=body,
                    headers={
                        "Content-Type": "application/x-www-form-urlencoded",
                        "Origin": BACKEND,
                        "Referer": BACKEND + "/",
                    },
                    method="POST",
                )
                response = opener.open(request, timeout=18)
                response.read()
                if urllib.parse.urlsplit(response.url).path == "/":
                    raise RuntimeError("演示角色登录未通过")
            except urllib.error.URLError as exc:
                raise RuntimeError("无法连接 8010 隔离班务服务") from exc
            cookies = {cookie.name: cookie.value for cookie in jar}
            if "sessionid" not in cookies:
                raise RuntimeError("原服务未建立演示会话")
            return cookies, default_target


class DemoHandler(BaseHTTPRequestHandler):
    server_version = "ClassButlerLiquidGlass/1.0"
    sessions = DemoSessions(ACCOUNT_FILE)

    def log_message(self, fmt, *args):
        print(f"[{self.log_date_time_string()}] {fmt % args}")

    def send_bytes(self, status, body, content_type, extra_headers=None, head_only=False):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for name, value in (extra_headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if not head_only:
            self.wfile.write(body)

    def serve_file(self, path, head_only=False):
        try:
            body = path.read_bytes()
        except OSError:
            self.send_error(404)
            return
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or path.suffix in {".css", ".js"}:
            content_type += "; charset=utf-8"
        self.send_bytes(200, body, content_type, head_only=head_only)

    def do_HEAD(self):
        self.dispatch(head_only=True)

    def do_GET(self):
        self.dispatch()

    def do_POST(self):
        self.dispatch()

    def dispatch(self, head_only=False):
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.scheme or parsed.netloc:
            self.send_error(400)
            return
        if PUBLIC_MODE and (
            parsed.path == "/__demo__"
            or parsed.path.startswith("/__demo__/")
            or parsed.path.startswith("/__demo_viewer__/")
        ):
            self.send_error(404)
            return
        if parsed.path in {"/__demo__", "/__demo__/"}:
            self.serve_file(ROOT / "viewer.html", head_only)
            return
        if parsed.path in ASSETS:
            self.serve_file(ASSETS[parsed.path], head_only)
            return
        if parsed.path == "/__demo__/switch":
            if self.command != "POST":
                self.send_error(405)
                return
            self.switch_role()
            return
        self.proxy(head_only)

    def switch_role(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length) or b"{}")
            role = payload.get("role", "")
            cookies, target = self.sessions.login(role)
            body = json.dumps({"ok": True, "target": target}, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for name in ("sessionid", "csrftoken"):
                if name not in cookies:
                    continue
                value = cookies[name]
                flags = "Path=/; SameSite=Lax"
                if name == "sessionid":
                    flags += "; HttpOnly"
                self.send_header("Set-Cookie", f"{name}={value}; {flags}")
            self.end_headers()
            self.wfile.write(body)
        except (ValueError, json.JSONDecodeError):
            self.send_error(400)
        except RuntimeError as exc:
            body = json.dumps({"ok": False, "message": str(exc)}, ensure_ascii=False).encode("utf-8")
            self.send_bytes(503, body, "application/json; charset=utf-8")

    def proxy(self, head_only=False):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length) if length else None
        target = BACKEND + self.path
        excluded = {"host", "content-length", "connection", "accept-encoding", "origin", "referer"}
        headers = {
            name: value for name, value in self.headers.items()
            if name.lower() not in excluded
        }
        headers["Host"] = urllib.parse.urlsplit(BACKEND).netloc
        headers["Accept-Encoding"] = "identity"
        if self.headers.get("Origin"):
            headers["Origin"] = BACKEND
        if self.headers.get("Referer"):
            referer = self.headers["Referer"]
            own_origin = f"http://{self.headers.get('Host', '')}"
            if referer.startswith(own_origin):
                referer = BACKEND + referer[len(own_origin):]
            headers["Referer"] = referer
        request = urllib.request.Request(target, data=body, headers=headers, method=self.command)
        try:
            response = PROXY_OPENER.open(request, timeout=45)
        except urllib.error.HTTPError as exc:
            response = exc
        except urllib.error.URLError:
            message = "无法连接 8010 隔离班务服务，请先启动原服务。".encode()
            self.send_bytes(502, message, "text/plain; charset=utf-8", head_only=head_only)
            return
        try:
            content = response.read()
            content_type = response.headers.get("Content-Type", "application/octet-stream")
            is_html = content_type.lower().startswith("text/html")
            if is_html and b"<html" in content[:1024].lower() and re.search(br"</head\s*>", content, re.IGNORECASE):
                content = re.sub(br"</head\s*>", INJECTION + b"</head>", content, count=1, flags=re.IGNORECASE)
            self.send_response(response.status)
            skipped = {"content-length", "connection", "transfer-encoding", "x-frame-options", "set-cookie"}
            for name, value in response.headers.items():
                lower = name.lower()
                if lower in skipped:
                    continue
                if lower == "location":
                    value = value.replace(BACKEND, "", 1) if value.startswith(BACKEND) else value
                self.send_header(name, value)
            for cookie in response.headers.get_all("Set-Cookie", []):
                self.send_header("Set-Cookie", cookie)
            if is_html:
                self.send_header("X-Frame-Options", "SAMEORIGIN")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            if not head_only:
                self.wfile.write(content)
        finally:
            response.close()


def main():
    parser = argparse.ArgumentParser(description="班务助手液态玻璃独立演示查看器")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8020)
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), DemoHandler)
    if PUBLIC_MODE:
        print(f"公开登录模式：http://{args.host}:{args.port}/")
    else:
        print(f"液态玻璃演示：http://{args.host}:{args.port}/__demo__/")
    print(f"实时业务后端：{BACKEND}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()