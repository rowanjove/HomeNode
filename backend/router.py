"""Read-only snapshots from the node's Xiaomi RA74 default gateway."""

import json
import re
import threading
import time

from collectors import timestamp
from lan import MAC, default_gateway, local_target


class RouterError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def fetch(host, path, fingerprint=None, form=None):
    # Lazy imports keep the unbound service's footprint close to its baseline.
    import hashlib
    import http.client
    import ssl
    from urllib.parse import urlencode

    connection = http.client.HTTPSConnection(host, timeout=8 if form is not None else 4,
                                             context=ssl._create_unverified_context())
    try:
        connection.connect()
        identity = hashlib.sha256(connection.sock.getpeercert(binary_form=True)).digest()
        if fingerprint is not None and fingerprint != identity:
            raise RouterError(409, "主路由的 HTTPS 证书已变化，请重新绑定")
        headers = {"Content-Type": "application/x-www-form-urlencoded"} if form is not None else {}
        connection.request("POST" if form is not None else "GET", path,
                           body=urlencode(form).encode() if form is not None else None, headers=headers)
        with connection.getresponse() as response:
            if response.status in (301, 302, 303, 307, 308, 401, 403) and ";stok=" in path:
                raise RouterError(409, "主路由会话已失效，请重新绑定")
            if response.status != 200:
                raise RouterError(502, "主路由接口未返回正常响应")
            data = response.read(262145)
        if len(data) > 262144:
            raise RouterError(502, "主路由响应超出大小限制")
        return data.decode("utf-8"), identity
    except (OSError, http.client.HTTPException, ValueError):
        message = "主路由登录接口未及时响应" if form is not None else "暂时无法读取主路由"
        raise RouterError(502, message) from None
    finally:
        connection.close()


def object_response(body):
    try:
        data = json.loads(body)
    except ValueError:
        raise RouterError(502, "主路由返回了无效数据") from None
    if not isinstance(data, dict):
        raise RouterError(502, "主路由返回了无效数据")
    return data


def authenticate(host, username, password):
    import hashlib
    import secrets

    html, identity = fetch(host, "/cgi-bin/luci/web")
    model = re.search(r"hardwareVersion:\s*'([^']+)'", html)
    key = re.search(r"key:\s*'([a-f0-9]{32})'", html)
    device = re.search(r"var deviceId\s*=\s*'([a-f0-9:]{17})'", html, re.I)
    if not model or model[1].upper() != "RA74" or not key or not device:
        raise RouterError(422, "当前主路由型号未适配，目前支持小米 RA74")
    nonce = f"0_{device[1]}_{int(time.time())}_{secrets.randbelow(10000)}"
    intermediate = hashlib.sha1((password + key[1]).encode()).hexdigest()
    proof = hashlib.sha1((nonce + intermediate).encode()).hexdigest()
    body, _ = fetch(host, "/cgi-bin/luci/api/xqsystem/login", identity,
                    {"username": username, "password": proof, "logtype": 2, "nonce": nonce})
    result = object_response(body)
    token = result.get("token")
    if result.get("code") != 0 or not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{16,128}", token, re.I):
        raise RouterError(422, "主路由登录失败，请检查用户名和密码")
    return identity, token


def nonnegative(value):
    if isinstance(value, bool):
        return None
    try:
        text = str(value)
        if re.fullmatch(r"[0-9]{1,18}(?:\.[0-9]{1,4})?", text):
            number = int(text) if "." not in text else float(text)
            return number if number <= 9007199254740991 else None
    except (TypeError, ValueError):
        pass
    return None


def mac_index(rows):
    if not isinstance(rows, list):
        raise RouterError(502, "主路由设备数据格式异常")
    return {row["mac"].lower(): row for row in rows[:512] if isinstance(row, dict) and
            isinstance(row.get("mac"), str) and MAC.fullmatch(row["mac"])}


def make_snapshot(devices, status):
    identity = mac_index(devices.get("list"))
    traffic = mac_index(status.get("dev"))
    result = {}
    for mac in identity.keys() | traffic.keys():
        item = identity.get(mac, {})
        name = item.get("name") or item.get("oname")
        online = str(item.get("online", ""))
        row = traffic.get(mac)
        result[mac] = {"name": name[:80] if isinstance(name, str) else None,
                       "online": online == "1" if online in {"0", "1"} else None,
                       "connection": {"0": "wired", "1": "wifi24", "2": "wifi5", "3": "wifi"}.get(str(item.get("type"))),
                       "traffic": {key: nonnegative(row.get(field)) for key, field in (
                           ("rx_bytes", "download"), ("tx_bytes", "upload"),
                           ("rx_bytes_per_sec", "downspeed"), ("tx_bytes_per_sec", "upspeed"))} if row is not None else None}
    return {"sampled_at": timestamp(), "device_count": len(identity), "traffic_count": len(traffic), "devices": result}


def collect(host, identity, token):
    prefix = "/cgi-bin/luci/;stok=" + token + "/api/misystem/"
    datasets = []
    for name in ("devicelist", "status"):
        body, _ = fetch(host, prefix + name, identity)
        data = object_response(body)
        if data.get("code") in (401, 403):
            raise RouterError(409, "主路由会话已失效，请重新绑定")
        if data.get("code") != 0:
            raise RouterError(502, "主路由暂未返回设备数据")
        datasets.append(data)
    return make_snapshot(*datasets)


class RouterBinding:
    def __init__(self, interface):
        self.interface = interface
        self.lock = threading.Lock()
        self.binding = None
        self.last_attempt = float("-inf")
        self.error = None

    def gateway(self):
        host = default_gateway(self.interface)
        return host if host and local_target(self.interface, host) else None

    def gateway_changed(self, binding=None):
        binding = self.binding if binding is None else binding
        return bool(binding and binding[0] != self.gateway())

    def status(self):
        binding = self.binding
        changed = self.gateway_changed(binding)
        snapshot = binding[3] if binding and not changed else None
        return {"gateway": self.gateway(), "bound": binding is not None,
                "gateway_changed": changed,
                "router": binding[0] if binding else None, "model": "小米 RA74" if binding else None,
                "sampled_at": snapshot["sampled_at"] if snapshot else None,
                "device_count": snapshot["device_count"] if snapshot else None,
                "traffic_count": snapshot["traffic_count"] if snapshot else None, "error": self.error}

    def device(self, mac):
        binding = self.binding
        if not binding:
            return {"bound": False}
        if self.gateway_changed(binding):
            return {"bound": False, "gateway_changed": True, "error": "当前网关已变化，请重新绑定主路由"}
        snapshot = binding[3]
        return {"bound": True, "sampled_at": snapshot["sampled_at"], "device": snapshot["devices"].get(mac),
                "error": self.error}

    def connection_snapshot(self):
        binding = self.binding
        if not binding or self.gateway_changed(binding):
            return None, {}
        snapshot = binding[3]
        return snapshot["sampled_at"], snapshot["devices"]

    def run(self, action, data):
        if not self.lock.acquire(blocking=False):
            raise RouterError(409, "主路由操作正在进行")
        try:
            if action == "unbind":
                self.binding, self.error = None, None
                return self.status()
            now = time.monotonic()
            if now - self.last_attempt < 6:
                raise RouterError(429, "请间隔 6 秒再操作主路由")
            host = self.gateway()
            if not host:
                raise RouterError(503, "未找到当前网卡的局域网网关")
            if action == "bind":
                username, password = data.get("username", ""), data.get("password")
                if (not isinstance(username, str) or len(username) > 80 or
                        not isinstance(password, str) or not 1 <= len(password) <= 256):
                    raise RouterError(400, "请输入有效的路由器登录信息")
                self.last_attempt = now
                identity, token = authenticate(host, username.strip() or "admin", password)
            else:
                if not self.binding or self.binding[0] != host:
                    raise RouterError(409, "当前网关需要先绑定")
                self.last_attempt = now
                _, identity, token, _ = self.binding
            snapshot = collect(host, identity, token)
            self.binding, self.error = (host, identity, token, snapshot), None
            return self.status()
        except RouterError as error:
            if action == "sync":
                self.error = str(error)
            raise
        finally:
            self.lock.release()
