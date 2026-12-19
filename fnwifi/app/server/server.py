#!/usr/bin/env python3
"""Unprivileged web/API process for the fnwifi app.

Listens on a Unix socket for the fnOS unified gateway. All privileged network
operations are forwarded to helper.py over a separate Unix socket.
"""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import signal
import socket
import socketserver
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler
from pathlib import Path

APPNAME = "fnwifi"
GATEWAY_PREFIX = "/app/fnwifi"
STATIC_DIR = Path(os.environ.get("FNWIFI_WWW", Path(__file__).resolve().parent.parent / "www"))
HELPER_SOCKET = Path(os.environ.get("FNWIFI_HELPER_SOCKET", "/var/apps/fnwifi/var/helper.sock"))


def log(message: str):
    sys.stderr.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
    sys.stderr.flush()


def helper_rpc(action: str, params: dict | None = None, timeout: float = 90.0) -> dict:
    payload = {"action": action, "params": params or {}}
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        sock.connect(str(HELPER_SOCKET))
        sock.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        sock.shutdown(socket.SHUT_WR)
        chunks: list[bytes] = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    except FileNotFoundError:
        return {"ok": False, "error": "网络服务尚未就绪，请稍后重试"}
    except socket.timeout:
        return {"ok": False, "error": "网络操作超时，请检查 NAS 网络状态后重试"}
    except OSError as exc:
        return {"ok": False, "error": f"无法连接网络服务：{exc}"}
    finally:
        try:
            sock.close()
        except Exception:
            pass
    if not chunks:
        return {"ok": False, "error": "网络服务没有返回结果"}
    try:
        return json.loads(b"".join(chunks).decode("utf-8"))
    except Exception:
        return {"ok": False, "error": "网络服务返回了无法解析的数据"}


class WebHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "fnwifi"
    sys_version = ""

    def address_string(self) -> str:
        return "unix"

    def log_message(self, fmt: str, *args):
        log((fmt % args).replace(self.path, self.path_path_only()))

    def path_path_only(self) -> str:
        try:
            return urllib.parse.urlsplit(self.path).path
        except Exception:
            return "/"

    def _clean_path(self) -> str:
        path = urllib.parse.urlsplit(self.path).path
        path = urllib.parse.unquote(path)
        if path == GATEWAY_PREFIX:
            return "/"
        if path.startswith(GATEWAY_PREFIX + "/"):
            return path[len(GATEWAY_PREFIX):]
        return path or "/"

    def _is_admin(self) -> bool:
        value = (self.headers.get("X-Trim-Isadmin") or "").strip().lower()
        return value == "true"

    def _send_json(self, status: int, obj: dict):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(body)
        except BrokenPipeError:
            pass

    def _send_static(self, rel_path: str):
        static_root = STATIC_DIR.resolve()
        target = (static_root / rel_path).resolve()
        try:
            target.relative_to(static_root)
        except ValueError:
            self._send_json(403, {"ok": False, "error": "非法路径"})
            return
        if not target.is_file():
            self._send_json(404, {"ok": False, "error": "文件不存在"})
            return
        try:
            data = target.read_bytes()
        except OSError:
            self._send_json(500, {"ok": False, "error": "读取静态文件失败"})
            return
        mime, _ = mimetypes.guess_type(str(target))
        if not mime:
            mime = "application/octet-stream"
        if mime.startswith("text/") or mime in ("application/javascript", "application/json"):
            mime += "; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        try:
            self.wfile.write(data)
        except BrokenPipeError:
            pass

    def _require_admin(self) -> bool:
        if self._is_admin():
            return True
        self._send_json(403, {"ok": False, "error": "仅 NAS 管理员可以使用热点管理功能"})
        return False

    def do_GET(self):
        path = self._clean_path()
        if path == "/api/status":
            if not self._require_admin():
                return
            self._send_json(200, helper_rpc("status"))
            return
        if path.startswith("/api/"):
            self._send_json(404, {"ok": False, "error": "接口不存在"})
            return
        if path in ("/", ""):
            self._send_static("index.html")
            return
        if path.startswith("/assets/"):
            self._send_static(path.lstrip("/"))
            return
        self._send_static(path.lstrip("/"))

    def _read_json_body(self) -> dict | None:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self._send_json(400, {"ok": False, "error": "请求长度无效"})
            return None
        if length > 32768:
            self._send_json(413, {"ok": False, "error": "请求体过大"})
            return None
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_json(400, {"ok": False, "error": "JSON 格式无效"})
            return None
        if not isinstance(body, dict):
            self._send_json(400, {"ok": False, "error": "JSON 必须是对象"})
            return None
        return body

    def do_POST(self):
        path = self._clean_path()
        if not self._require_admin():
            return
        if path not in ("/api/start", "/api/stop", "/api/config"):
            self._send_json(404, {"ok": False, "error": "接口不存在"})
            return
        body = self._read_json_body()
        if body is None:
            return
        if path == "/api/start":
            self._send_json(200, helper_rpc("start", body))
        elif path == "/api/stop":
            self._send_json(200, helper_rpc("stop"))
        else:
            self._send_json(200, helper_rpc("save_config", body))


class ThreadingUnixHTTPServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def main() -> int:
    global STATIC_DIR
    parser = argparse.ArgumentParser(description="fnwifi web server")
    parser.add_argument("--socket", default=os.environ.get("FNWIFI_SOCKET", "/var/apps/fnwifi/target/app.sock"))
    parser.add_argument("--static", default=str(STATIC_DIR))
    parser.add_argument("--uid", type=int, default=None)
    parser.add_argument("--gid", type=int, default=None)
    args = parser.parse_args()

    STATIC_DIR = Path(args.static).resolve()
    socket_path = Path(args.socket)

    if not STATIC_DIR.is_dir():
        log(f"static directory missing: {STATIC_DIR}")
        return 1
    try:
        socket_path.parent.mkdir(parents=True, exist_ok=True)
        if socket_path.exists() or socket_path.is_symlink():
            socket_path.unlink()
    except OSError as exc:
        log(f"cannot prepare socket path {socket_path}: {exc}")
        return 1

    server = ThreadingUnixHTTPServer(str(socket_path), WebHandler)

    # Bind the socket as root (so the expected target path always works), then
    # drop to the package user before serving any request.
    if os.geteuid() == 0 and args.uid is not None and args.gid is not None:
        try:
            os.chown(socket_path, args.uid, args.gid)
            os.chmod(socket_path, 0o660)
            os.setgroups([])
            os.setgid(args.gid)
            os.setuid(args.uid)
            log(f"dropped privileges to uid={args.uid} gid={args.gid}")
        except OSError as exc:
            log(f"failed to drop privileges: {exc}")
            server.server_close()
            try:
                socket_path.unlink()
            except OSError:
                pass
            return 1

    stop_event = threading.Event()

    def request_stop(signum, frame):
        log(f"received signal {signum}, shutting down")
        stop_event.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    thread = threading.Thread(target=server.serve_forever, daemon=True, name="web-server")
    thread.start()
    log(f"web server listening on {socket_path} (static={STATIC_DIR})")

    while not stop_event.wait(0.5):
        pass

    try:
        server.shutdown()
    except Exception:
        pass
    try:
        server.server_close()
    except Exception:
        pass
    try:
        socket_path.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
