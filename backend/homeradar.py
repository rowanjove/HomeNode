#!/usr/bin/env python3
"""HomeNode server. Keeps the HomeRadar API and its systemd process."""

import argparse
import ipaddress
import json
import os
import re
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from collectors import SystemSampler, WifiScan, json_file, link_ipv4, text, timestamp
from events import Events, TYPES
from lan import LAN, MAC, default_gateway, local_target
from router import RouterBinding, RouterError
from services import CHECKIN_DIR, ServiceSampler

BASE_DIR = str(Path(__file__).resolve().parents[1] / "state")
PORT = 8848
INTERFACE = "wlan0"
ENABLE_PUSH_ALERT = False
WATCH_MACS = []
STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/legacy/": ("legacy/index.html", "text/html; charset=utf-8"),
    "/legacy/index.html": ("legacy/index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/mark.svg": ("mark.svg", "image/svg+xml"),
    **{f"/js/{name}.js": (f"js/{name}.js", "text/javascript; charset=utf-8")
       for name in ("app", "activity", "api", "devices", "monitor", "ui")},
}
POSTS = {"/api/scan", "/api/device/update", "/api/device/delete", "/api/device/acknowledge",
         "/api/device/acknowledge-all", "/api/network/wifi/scan", "/api/auth", "/api/router/bind",
         "/api/router/sync", "/api/router/unbind", "/api/activity-settings"}
LEGACY_CORS = {
    "/api/devices": "GET", "/api/ping": "GET", "/api/system/status": "GET",
    "/api/scan": "POST", "/api/device/update": "POST", "/api/device/delete": "POST",
}


def setting(name, default=True):
    return os.environ.get("HOMENODE_" + name, "1" if default else "0") == "1"


def send_legacy_alert(ip, mac, name, vendor, when):
    if not (ENABLE_PUSH_ALERT or mac in {value.lower() for value in WATCH_MACS}):
        return
    import urllib.request
    token = json_file(CHECKIN_DIR / "config.json").get("notify", {}).get("pushplus_token")
    if not token:
        return
    payload = {"token": token, "title": "🚨 [家庭网络雷达] 发现新设备接入",
               "content": f"【新设备上线提醒】\n设备名称: {name}\nIP 地址: {ip}\nMAC 地址: {mac}\n设备厂商: {vendor}\n发现时间: {when}",
               "template": "txt"}
    request = urllib.request.Request("https://www.pushplus.plus/send", json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=5):
            pass
    except OSError:
        print("[!] HomeNode 设备提醒发送失败", flush=True)


class Node:
    def __init__(self, args):
        self.web = Path(args.web or Path(__file__).resolve().parents[1] / "dist")
        self.interface = args.interface
        self.port = args.port
        self.hostname = {item.lower() for item in os.environ.get("HOMENODE_HOSTS", "").split(",") if item}
        self.hostname.update({"localhost", "127.0.0.1", "homenode"})
        self.cors_origins = {value.strip().lower() for value in os.environ.get("HOMENODE_CORS_ORIGINS", "").split(",") if value.strip()}
        self.key = None
        if args.management_key_file:
            self.key = (text(args.management_key_file, 513) or "").strip()
            if not 24 <= len(self.key) <= 512 or not self.key.isascii():
                raise RuntimeError("HomeNode 管理密钥不可读取或长度无效")
        self.sessions = {}
        self.auth_lock = threading.Lock()
        self.last_auth = -10
        self.events = Events(Path(args.directory) / "homenode-events.jsonl")
        self.lan = LAN(self.interface, Path(args.directory) / "devices.json", self.events, send_legacy_alert)
        self.system = SystemSampler(self.interface)
        self.services = ServiceSampler(self.events, external=setting("INTERNET", False), geo=setting("IP_GEO", False))
        self.wifi = WifiScan(self.interface, setting("WIFI_SCAN"), self.events.record)
        self.router = RouterBinding(self.interface)
        self.scan_enabled = setting("AUTO_SCAN")
        self.services_enabled = setting("SERVICES")
        self.scan_thread = None

    def start(self):
        self.system.sample()
        if self.services_enabled:
            self.services.start()
        if self.scan_enabled:
            self.scan_thread = threading.Thread(target=self.lan.background, name="arp-sampler", daemon=True)
            self.scan_thread.start()

    def stop(self):
        self.lan.stopping.set()
        self.services.stopping.set()
        self.lan.flush()
        self.events.flush()

    def devices_status(self):
        data = self.lan.snapshot()
        local_mac = (text(f"/sys/class/net/{self.interface}/address", 64) or "").strip().lower()
        sampled_at, connections = self.router.connection_snapshot()
        data["router_sampled_at"] = sampled_at
        if connections and sampled_at:
            if self.lan.sync_router_data(connections, sampled_at) > 0:
                data = self.lan.snapshot()
                data["router_sampled_at"] = sampled_at
        wifi = self.system.data.get("network", {}).get("wifi") or {}
        freq = wifi.get("frequency_mhz")
        gateway = default_gateway(self.interface)
        for device in data["devices"]:
            mac = str(device.get("mac") or "").lower()
            user_link = device.get("connection") if device.get("connection_source") == "user" else None
            link = user_link or connections.get(mac, {}).get("connection") or device.get("connection")
            if local_mac and mac == local_mac:
                device["is_local"] = True
                if not user_link and wifi.get("connected"):
                    link = ("wifi24" if isinstance(freq, int) and 2400 <= freq < 2500 else
                            "wifi5" if isinstance(freq, int) and 4900 <= freq < 5925 else "wifi")
            if gateway and not device.get("is_local") and device.get("ip") == gateway:
                device["is_gateway"] = True
            if user_link:
                link = user_link
            if link:
                device["connection"] = link
            r_name = connections.get(mac, {}).get("name")
            if r_name and not MAC.fullmatch(r_name):
                device["router_name"] = r_name
        return data

    def trusted(self, client, host):
        try:
            peer = ipaddress.IPv4Address(client)
            parsed = urlsplit("//" + host)
            name = parsed.hostname
            if parsed.port not in (None, self.port) or parsed.path or parsed.username or not name:
                return False
            address = link_ipv4(self.interface)
            return (peer.is_loopback or local_target(self.interface, client)) and (
                name.lower() in self.hostname or (address and name == str(address.ip)))
        except (ValueError, TypeError):
            return False

    def cors_origin(self, origin):
        if not origin:
            return None
        try:
            parsed = urlsplit(origin)
            hostname = parsed.hostname
            if (parsed.scheme not in {"http", "https"} or not hostname or parsed.username or parsed.password or
                    parsed.path or parsed.query or parsed.fragment or parsed.port == 0):
                return None
            if (origin.lower() in self.cors_origins or hostname in self.hostname or
                    local_target(self.interface, hostname)):
                return origin
        except (ValueError, TypeError):
            pass
        return None

    def authorize(self, headers):
        if self.key is None:
            return True
        from hmac import compare_digest
        bearer = headers.get("Authorization", "")
        if bearer.startswith("Bearer ") and compare_digest(bearer[7:].encode("utf-8"), self.key.encode("ascii")):
            return True
        for part in headers.get("Cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == "homenode_session":
                with self.auth_lock:
                    return self.sessions.get(value, 0) > time.monotonic()
        return False

    def login(self, candidate):
        if self.key is None:
            return 200, None
        from hmac import compare_digest
        with self.auth_lock:
            now = time.monotonic()
            if now - self.last_auth < 1:
                return 429, None
            self.last_auth = now
            if not isinstance(candidate, str) or not candidate.isascii() or not compare_digest(candidate.encode("ascii"), self.key.encode("ascii")):
                return 401, None
            self.sessions = {key: end for key, end in self.sessions.items() if end > now}
            if len(self.sessions) >= 16:
                del self.sessions[next(iter(self.sessions))]
            token = os.urandom(32).hex()
            self.sessions[token] = now + 8 * 3600
            return 200, token

    def system_status(self):
        sample = self.system.sample()
        services = {item["id"]: item for item in self.services.services}
        def active(name, statuses):
            value = services.get(name, {}).get("status")
            return value in statuses if value and value != "unknown" else None
        return {**sample, "services": {
            "singbox": active("singbox", {"running"}), "picoclaw": active("picoclaw", {"running"}),
            "dailycheckin": active("dailycheckin", {"running", "idle"}),
            "pushplus": services.get("pushplus", {}).get("configured"),
        }}


def accepts_gzip(value):
    for item in value.split(","):
        name, *parameters = item.lower().strip().split(";")
        if name.strip() != "gzip":
            continue
        try:
            return all(not param.strip().startswith("q=") or float(param.split("=", 1)[1]) > 0 for param in parameters)
        except ValueError:
            return False
    return False


class Handler(BaseHTTPRequestHandler):
    server_version = "HomeNode/1.0"
    sys_version = ""

    @property
    def node(self):
        return self.server.node

    def log_message(self, *_):
        pass

    def payload(self, data, code=200, cookie=None):
        body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_cors()
        if cookie:
            self.send_header("Set-Cookie", f"homenode_session={cookie}; Path=/; Max-Age=28800; HttpOnly; SameSite=Strict")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def failure(self, code, message):
        self.payload({"status": "error", "error": message}, code)

    def data(self, data, sampled_at=None):
        self.payload({"status": "ok", "sampled_at": sampled_at or timestamp(), "data": data})

    def same_origin(self):
        origin = self.headers.get("Origin")
        fetch_site = self.headers.get("Sec-Fetch-Site")
        host = self.headers.get("Host", "")
        return fetch_site != "cross-site" and (not origin or origin.lower() == "http://" + host.lower())

    def trusted_peer(self):
        return self.node.trusted(self.client_address[0], self.headers.get("Host", ""))

    def trusted(self, path):
        if not self.trusted_peer():
            return False
        if self.same_origin():
            return True
        return path in LEGACY_CORS and self.node.cors_origin(self.headers.get("Origin")) is not None

    def send_cors(self):
        if origin := getattr(self, "allowed_origin", None):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")

    def do_HEAD(self):
        self.do_GET()

    def do_OPTIONS(self):
        try:
            path = urlsplit(self.path).path
        except ValueError:
            return self.failure(400, "请求路径无效")
        if not self.trusted(path):
            return self.failure(403, "HomeNode API 仅接受受信任来源")
        origin = self.node.cors_origin(self.headers.get("Origin")) if path in LEGACY_CORS else None
        if origin:
            method = self.headers.get("Access-Control-Request-Method", LEGACY_CORS[path]).upper()
            headers = {value.strip().lower() for value in self.headers.get("Access-Control-Request-Headers", "").split(",") if value.strip()}
            if method not in {LEGACY_CORS[path], "OPTIONS"} or not headers <= {"content-type", "authorization"}:
                return self.failure(403, "跨域请求方法或请求头未授权")
            self.allowed_origin = origin
        self.send_response(204)
        self.send_header("Allow", "GET, HEAD, POST, OPTIONS")
        self.send_cors()
        if origin:
            self.send_header("Access-Control-Allow-Methods", LEGACY_CORS[path] + ", OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
            self.send_header("Access-Control-Max-Age", "300")
        self.end_headers()

    def static(self, route):
        name, content_type = STATIC[route]
        path = self.node.web / name
        compressed = Path(str(path) + ".gz")
        use_gzip = accepts_gzip(self.headers.get("Accept-Encoding", "")) and compressed.is_file()
        try:
            body = (compressed if use_gzip else path).read_bytes()
        except OSError:
            return self.failure(404, "静态资源不存在")
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache" if name.endswith(".html") else "max-age=300, must-revalidate")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Vary", "Accept-Encoding")
        if use_gzip:
            self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):
        try:
            route = urlsplit(self.path)
        except ValueError:
            return self.failure(400, "请求路径无效")
        path = route.path
        if path in STATIC:
            return self.static(path)
        if path.startswith("/api/"):
            if not self.trusted(path):
                return self.failure(403, "HomeNode API 仅接受当前局域网受信任来源")
            if path in LEGACY_CORS:
                self.allowed_origin = self.node.cors_origin(self.headers.get("Origin"))
        try:
            query = parse_qs(route.query, max_num_fields=10)
        except ValueError:
            return self.failure(400, "请求参数过多")
        node = self.node
        if path == "/api/devices":
            return self.payload(node.devices_status())
        if path == "/api/ping":
            if self.command == "HEAD":
                return self.failure(405, "请使用 GET 发起 Ping")
            code, data = node.lan.ping(query.get("ip", [""])[0])
            return self.payload(data, code)
        if path == "/api/system/status":
            return self.payload(node.system_status())
        if path == "/api/network/status":
            sample = node.system.sample()["network"]
            return self.data({**sample, "internet": node.services.internet}, sample["sampled_at"])
        if path == "/api/network/wifi/nearby":
            return self.data(node.wifi.snapshot())
        if path == "/api/router/status":
            return self.data({**node.router.status(), "can_manage": self.router_admin()})
        if path == "/api/router/device":
            mac = query.get("mac", [""])[0]
            if not MAC.fullmatch(mac):
                return self.failure(400, "MAC 地址格式不正确")
            return self.data(node.router.device(mac.lower()))
        if path == "/api/services":
            return self.data({"services": node.services.services}, node.services.checked_at)
        if path == "/api/automations":
            return self.data({"tasks": node.services.tasks}, node.services.checked_at)
        if path == "/api/automations/history":
            limit = parse_limit(query, 50)
            if limit is None:
                return self.failure(400, "历史记录数量无效")
            return self.data({"items": node.services.history[:limit]}, node.services.checked_at)
        if path == "/api/events":
            limit = parse_limit(query, 50)
            event_type = query.get("type", ["all"])[0]
            cursor = query.get("before", [None])[0]
            device = query.get("device", [None])[0]
            if limit is None or event_type not in TYPES | {"all"} or (cursor and not re.fullmatch(r"[0-9]{1,16}-[0-9]{1,16}", cursor)):
                return self.failure(400, "活动查询参数无效")
            device_mac = device.lower() if device else None
            include = None if device_mac else node.lan.activity_filter()
            return self.data(node.events.page(limit, event_type, cursor, device_mac, include))
        if path == "/api/activity-settings":
            return self.data(node.lan.activity_view())
        if path == "/api/health":
            return self.data({"version": "1.0", "mode": "node", "management_auth": node.key is not None,
                              "management_unlocked": node.authorize(self.headers), "router_binding": True})
        return self.failure(404, "接口不存在")

    def do_POST(self):
        try:
            path = urlsplit(self.path).path
        except ValueError:
            return self.failure(400, "请求路径无效")
        if path not in POSTS:
            return self.failure(404, "接口不存在")
        if not self.trusted(path):
            return self.failure(403, "管理请求必须来自当前局域网受信任来源")
        if path in LEGACY_CORS:
            self.allowed_origin = self.node.cors_origin(self.headers.get("Origin"))
        if path != "/api/auth" and not self.node.authorize(self.headers):
            return self.failure(401, "管理操作已锁定，请在设置中解锁")
        if path in {"/api/router/bind", "/api/router/unbind"} and not self.router_admin():
            return self.failure(403, "绑定和解绑须从 SSH 转发的本机页面操作")
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 <= size <= 4096 or self.headers.get("Transfer-Encoding"):
                return self.failure(413, "请求体超出限制")
            if size and self.headers.get_content_type() != "application/json":
                return self.failure(415, "请求体必须使用 JSON")
            body = json.loads(self.rfile.read(size)) if size else {}
            if not isinstance(body, dict):
                return self.failure(400, "请求体必须是 JSON 对象")
        except (ValueError, UnicodeError):
            return self.failure(400, "请求体格式错误")
        if path == "/api/auth":
            code, token = self.node.login(body.get("key"))
            return self.payload({"status": "ok"}, cookie=token) if code == 200 else self.failure(code, "管理密钥验证失败")
        if path.startswith("/api/router/"):
            try:
                status = self.node.router.run(path.rsplit("/", 1)[1], body)
            except RouterError as error:
                return self.failure(error.status, str(error))
            if path in {"/api/router/bind", "/api/router/sync"}:
                sampled_at, connections = self.node.router.connection_snapshot()
                self.node.lan.sync_router_data(connections, sampled_at)
            return self.data({**status, "can_manage": self.router_admin()})
        if path == "/api/activity-settings":
            code, result = self.node.lan.set_activity_categories(body.get("categories"))
            return self.payload(result, code) if code != 200 else self.data(result)
        if path == "/api/device/acknowledge-all":
            code, result = self.node.lan.acknowledge_all()
            return self.payload(result, code)
        if path == "/api/scan":
            code, result = self.node.lan.start_scan(True)
        elif path == "/api/network/wifi/scan":
            code, error = self.node.wifi.start()
            result = {"error": error} if error else {"status": "scan_started"}
        else:
            if path == "/api/device/acknowledge":
                body = {"mac": body.get("mac"), "clear_new": True}
            code, result = self.node.lan.update(body, path == "/api/device/delete")
        self.payload(result, code)

    def router_admin(self):
        host = self.headers.get("Host", "").split(":", 1)[0].lower()
        return self.client_address[0] == "127.0.0.1" and host in {"127.0.0.1", "localhost"}


def parse_limit(query, default):
    value = query.get("limit", [str(default)])[0]
    return int(value) if re.fullmatch(r"[0-9]{1,2}", value) and 1 <= int(value) <= 50 else None


class BoundedServer(ThreadingHTTPServer):
    request_queue_size = 24
    daemon_threads = True

    def __init__(self, addr, node):
        self.node = node
        self.slots = threading.BoundedSemaphore(12)
        super().__init__(addr, Handler)

    def get_request(self):
        connection, peer = super().get_request()
        connection.settimeout(6)
        return connection, peer

    def process_request(self, request, client_address):
        if self.slots.acquire(blocking=False):
            try:
                super().process_request(request, client_address)
            except Exception:
                self.slots.release()
                raise
        else:
            self.shutdown_request(request)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        import sys
        error = sys.exc_info()[1]
        if not isinstance(error, (BrokenPipeError, ConnectionResetError, TimeoutError)):
            print(f"[!] HomeNode 请求失败 ({type(error).__name__})", flush=True)


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", default=os.environ.get("HOMENODE_DIR", BASE_DIR))
    parser.add_argument("--web", default=os.environ.get("HOMENODE_WEB"))
    parser.add_argument("--bind", default=os.environ.get("HOMENODE_BIND", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=os.environ.get("HOMENODE_PORT", PORT))
    parser.add_argument("--interface", default=os.environ.get("HOMENODE_INTERFACE", INTERFACE))
    parser.add_argument("--management-key-file", default=os.environ.get("HOMENODE_MANAGEMENT_KEY_FILE"))
    return parser.parse_args()


def main():
    args = arguments()
    Path(args.directory).mkdir(parents=True, exist_ok=True)
    node = Node(args)
    def terminate(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, terminate)
    with BoundedServer((args.bind, args.port), node) as server:
        node.start()
        node.events.record("system", "HomeNode 已启动")
        print(f"[*] HomeNode listening on {args.bind}:{args.port}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            node.stop()


if __name__ == "__main__":
    main()
