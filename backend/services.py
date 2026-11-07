"""Read-only service, automation and external network observations."""

import ipaddress
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from collectors import command, epoch, json_file, key_values, numeric, text, timestamp

PLATFORMS = {
    "aliyun": ("阿里云盘", "阿里云盘"), "tieba": ("百度贴吧", "百度贴吧"),
    "enshan": ("恩山", "恩山论坛"), "v2ex": ("V2EX", "V2EX"), "glados": ("GLaDOS", "GLaDOS"),
}
TELEGRAM_ERROR = re.compile(r"\b(?:getUpdates|long_polling)\b", re.I)
TELEGRAM_SUCCESS = re.compile(r"(?:received (?:telegram )?(?:message|update)|telegram.*(?:message received|update received))", re.I)
CHECKIN_DIR = Path(os.environ.get("HOMENODE_CHECKIN_DIR", "/var/lib/homenode/integrations/checkin"))
PICO_CONFIG = Path(os.environ.get("HOMENODE_PICO_CONFIG", "/var/lib/homenode/integrations/picoclaw.json"))


def systemd(unit, *properties):
    env = {**os.environ, "LC_ALL": "C", "TZ": "UTC"}
    result = command(["systemctl", "show", unit, *["-p" + key for key in properties]], env=env)
    return key_values(result.stdout) if result and result.returncode == 0 else {}


def unit_status(properties):
    return {"active": "running", "inactive": "stopped", "failed": "error"}.get(properties.get("ActiveState"), "unknown")


def timer_time(value):
    try:
        instant = datetime.strptime(value, "%a %Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc)
        return timestamp(instant.timestamp())
    except (TypeError, ValueError):
        return None


def listen_ports(pid):
    if not pid or pid <= 0:
        return []
    try:
        inodes = set()
        with os.scandir(f"/proc/{pid}/fd") as entries:
            for entry in entries:
                try:
                    link = os.readlink(entry.path)
                except OSError:
                    continue
                if link.startswith("socket:["):
                    inodes.add(link[8:-1])
        ports = set()
        for proto in ("tcp", "tcp6"):
            for line in (text(f"/proc/net/{proto}", 256_000) or "").splitlines()[1:]:
                parts = line.split()
                if len(parts) > 9 and parts[3] == "0A" and parts[9] in inodes:
                    ports.add(int(parts[1].split(":")[-1], 16))
        return sorted(ports)
    except (OSError, ValueError):
        return []


def curl(url, timeout=4, body=False, format_value=None):
    args = ["curl", "--noproxy", "*", "--silent", "--show-error", "--max-time", str(timeout),
            "--max-filesize", "262144", "--proto", "=https,http"]
    if not body:
        args += ["--output", "/dev/null"]
    if format_value:
        args += ["--write-out", format_value]
    return command([*args, url], timeout=timeout + 1)


def proxy_health():
    result = curl("http://127.0.0.1:9990/proxies", timeout=2, body=True)
    available = tested = total = 0
    latest = 0
    try:
        proxies = json.loads(result.stdout)["proxies"] if result and result.returncode == 0 else {}
        now = time.time()
        for proxy in proxies.values():
            if "all" in proxy or proxy.get("type", "").lower() in {"direct", "reject", "block", "dns"}:
                continue
            total += 1
            history = proxy.get("history") or []
            if not history:
                continue
            last = history[-1]
            when = epoch(last.get("time"))
            delay = numeric(last.get("delay"))
            if delay is None or not -60 <= now - when <= 1800:
                continue
            tested += 1
            available += int(delay > 0)
            latest = max(when, latest)
    except (ValueError, KeyError, AttributeError, TypeError):
        return {}
    return {"available_nodes": available if tested else None, "tested_nodes": tested if tested else None,
            "total_nodes": total if proxies else None,
            "node_checked_at": timestamp(latest) if latest else None, "node_source": "sing-box 本地测速历史 · 最近 30 分钟"}


def journal(unit, lines):
    result = command(["journalctl", "-u", unit, "-n", str(lines), "--no-pager", "-o", "short-unix"], timeout=2)
    if not result or result.returncode != 0:
        return []
    output = []
    for line in result.stdout.splitlines():
        match = re.match(r"^(\d{9,}\.\d+)\s+\S+\s+[^:]+:\s*(.*)$", line)
        if match:
            output.append((float(match.group(1)), match.group(2)))
    return output


def telegram_evidence():
    success = error = 0
    for at, line in journal("picoclaw", 150):
        if TELEGRAM_ERROR.search(line) and re.search(r"\b(?:err|error|failed)\b", line, re.I):
            error = at
        if "telegram" in line.lower() and TELEGRAM_SUCCESS.search(line):
            success = at
    status = "unknown"
    latest = max(success, error)
    if latest and 0 <= time.time() - latest <= 1800:
        status = "connected" if success > error else "error"
    return {"telegram_status": status, "telegram_success_at": timestamp(success) if success else None,
            "telegram_error_at": timestamp(error) if error else None}


def safe_model(value):
    return value if isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9._/:-]{1,100}", value) and "://" not in value else None


def parse_checkin(lines):
    """Map stable report markers to a bounded public summary. Never return raw logs."""
    history = {}
    start = None
    for observed, line in lines:
        run = re.search(r"\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\].*开始执行每日自动签到", line)
        if not run:
            run = re.search(r"签到时间:\s*(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})", line)
        if run:
            start = epoch(run.group(1))
            continue
        if not start or not line.startswith(("✅", "❌", "⚠", "⏭")):
            continue
        for key, (label, marker) in PLATFORMS.items():
            if not re.match(r"^\S+\s*" + re.escape(marker) + r"(?:\s|[:：]|$)", line):
                continue
            status = "success" if line.startswith("✅") else "failed" if line.startswith("❌") else "unknown"
            failed = re.search(r"失败:\s*([0-9]+)", line)
            if failed and int(failed.group(1)) > 0:
                status = "failed"
            detail = "任务报告成功" if status == "success" else (
                "签到请求超时" if re.search("超时|timed out", line, re.I) else
                "登录状态或凭据失效" if re.search("登录|cookie|token|凭据|未配置", line, re.I) else
                "部分签到失败" if failed else "任务报告签到失败") if status == "failed" else "任务报告状态待确认"
            at = timestamp(start)
            old = history.get((key, at), {})
            history[(key, at)] = {"id": key, "label": label, "status": status, "at": at,
                                  "detail": detail, "observed_at": timestamp(observed) if observed else old.get("observed_at")}
            break
    return sorted(history.values(), key=lambda item: item["at"], reverse=True)


def automation_data(stored_history):
    config = json_file(CHECKIN_DIR / "config.json")
    timer = systemd("dailycheckin.timer", "ActiveState", "NextElapseUSecRealtime")
    runner = systemd("dailycheckin.service", "ActiveState", "Result")
    next_run = timer_time(timer.get("NextElapseUSecRealtime")) if timer.get("ActiveState") == "active" else None
    last_report = text(CHECKIN_DIR / "last_run.log", 32768) or ""
    lines = journal("dailycheckin", 240)
    lines.extend((None, line) for line in last_report.splitlines())
    merged = {(item["id"], item["at"]): item for item in stored_history}
    for item in parse_checkin(lines):
        merged[(item["id"], item["at"])] = item
    history = sorted(merged.values(), key=lambda item: item["at"], reverse=True)[:180]
    latest = {}
    for item in history:
        latest.setdefault(item["id"], item)
    tasks = []
    for key, (label, _) in PLATFORMS.items():
        last = latest.get(key, {})
        enabled = config.get(key, {}).get("enable", True) if config else None
        tasks.append({"id": key, "label": label, "status": "disabled" if enabled is False else last.get("status", "never"),
                      "last_run_at": last.get("at"), "next_run_at": next_run if enabled is True else None})
    notify = config.get("notify", {})
    configured = bool(notify.get("pushplus_token")) if config else None
    push = json_file(CHECKIN_DIR / "homenode-pushplus.json", 4096)
    push_data = {"id": "pushplus", "status": "configured" if configured else "not_configured" if configured is False else "unknown",
                 "configured": configured, "last_result": push.get("last_result"),
                 "last_attempt_at": push.get("last_attempt_at"), "last_success_at": push.get("last_success_at"),
                 "last_error": push.get("last_error")}
    if push_data["last_result"] == "failed" and configured:
        push_data["status"] = "error"
    daily = {"id": "dailycheckin", "status": "running" if runner.get("ActiveState") == "active" else
             "error" if runner.get("ActiveState") == "failed" else "idle" if next_run else unit_status(runner),
             "last_run_at": history[0]["at"] if history else None, "next_run_at": next_run}
    return tasks, history, daily, push_data


def probe_result(label, target, result, threshold):
    fields = result.stdout.rsplit("\n", 1)[-1].strip().split() if result else []
    status = "unreachable" if result else "unknown"
    latency = None
    if result and result.returncode == 0 and len(fields) == 2:
        try:
            http_status = int(fields[0])
            latency = round(float(fields[1]) * 1000, 1)
            status = "slow" if latency >= threshold else "connected"
            if not 100 <= http_status <= 599:
                status, latency = "unreachable", None
        except ValueError:
            pass
    return {"label": label, "target": target, "method": "HTTPS 首字节", "status": status, "latency_ms": latency}


def internet_data(geo_enabled):
    baidu = curl("https://www.baidu.com/", format_value="\n%{http_code} %{time_starttransfer}")
    cloudflare = curl("https://www.cloudflare.com/cdn-cgi/trace", body=True, format_value="\n%{http_code} %{time_starttransfer}")
    ip = region = operator = asn = None
    if cloudflare and cloudflare.returncode == 0:
        ip_text = key_values(cloudflare.stdout).get("ip")
        try:
            ip = str(ipaddress.ip_address(ip_text))
        except ValueError:
            pass
    if geo_enabled and ip:
        result = curl("https://ipinfo.io/json", body=True)
        try:
            location = json.loads(result.stdout) if result and result.returncode == 0 else {}
            if location.get("ip") == ip:
                region = " / ".join(str(location[key])[:60] for key in ("country", "region") if location.get(key)) or None
                organization = location.get("org", "")
                match = re.fullmatch(r"(AS\d{1,12})\s+(.{1,100})", organization)
                if match:
                    asn, operator = match.groups()
        except (ValueError, TypeError, AttributeError):
            pass
    return {"checked_at": timestamp(), "path": "节点系统路由 · 未配置应用代理", "ip": ip, "region": region, "operator": operator,
            "asn": asn, "probes": [probe_result("国内", "www.baidu.com", baidu, 500),
                                    probe_result("国外", "www.cloudflare.com", cloudflare, 1500)]}


class ServiceSampler:
    def __init__(self, events, *, external=True, geo=True):
        self.events = events
        self.external = external
        self.geo = geo
        self.services = []
        self.tasks = []
        self.history = []
        self.internet = None
        self.checked_at = None
        self.stopping = threading.Event()
        self.thread = None
        self.last_services = {}
        self.last_internet = None
        self.details_sampled = 0
        self.cached_details = None

    def start(self):
        self.thread = threading.Thread(target=self._loop, name="service-sampler", daemon=True)
        self.thread.start()

    def _loop(self):
        next_internet = 0
        while not self.stopping.is_set():
            start = time.monotonic()
            try:
                self._services()
            except Exception as exc:
                print(f"[!] HomeNode 服务采集失败 ({type(exc).__name__})", flush=True)
            if self.external and start >= next_internet:
                next_internet = start + 600
                try:
                    self._internet()
                except Exception as exc:
                    print(f"[!] HomeNode 外网采集失败 ({type(exc).__name__})", flush=True)
            self.stopping.wait(max(1, 60 - (time.monotonic() - start)))

    def _services(self):
        sing = systemd("sing-box", "ActiveState", "MainPID")
        pico = systemd("picoclaw", "ActiveState")
        now = time.monotonic()
        if self.cached_details is None or now - self.details_sampled >= 180:
            self.cached_details = (automation_data(self.events.automation_history()), telegram_evidence())
            self.details_sampled = now
        (task_data, history, daily, push), telegram = self.cached_details
        checked = timestamp()
        config = json_file(PICO_CONFIG, 131072)
        model = safe_model(config.get("agents", {}).get("defaults", {}).get("model_name"))
        sing_status = unit_status(sing)
        services = [
            {"id": "singbox", "status": sing_status, "ports": listen_ports(numeric(sing.get("MainPID"))),
             **(proxy_health() if sing_status == "running" else {})},
            {"id": "picoclaw", "status": unit_status(pico), "model": model, **telegram},
            daily, push,
        ]
        new_events = []
        for item in reversed(history):
            new_events.append({"type": "automation", "title": item["label"] + "签到", "detail": item["detail"],
                               "at": item["at"], "source_key": item["id"] + item["at"], "automation": item})
        for service in services:
            service["checked_at"] = checked
            name = {"singbox": "sing-box", "picoclaw": "PicoClaw", "dailycheckin": "每日签到", "pushplus": "PushPlus"}[service["id"]]
            monitored = [("status", name)]
            if service["id"] == "picoclaw":
                monitored.append(("telegram_status", "PicoClaw · Telegram"))
            for field, label in monitored:
                key = (service["id"], field)
                previous = self.last_services.get(key)
                current = service.get(field)
                if previous and previous != current and current != "unknown":
                    detail = {"running": "运行中", "stopped": "已停止", "error": "检测到异常", "connected": "恢复连接",
                              "configured": "已配置", "not_configured": "未配置", "idle": "等待计划"}.get(current, "状态已变化")
                    new_events.append({"type": "service", "title": label, "detail": detail})
                self.last_services[key] = current
        self.events.record_many(new_events)
        self.services, self.tasks, self.history, self.checked_at = services, task_data, history, checked

    def _internet(self):
        data = internet_data(self.geo)
        summary = tuple(item["status"] for item in data["probes"])
        if self.last_internet and self.last_internet != summary:
            self.events.record("network", "外网连通性变化", "节点 HTTPS 探测状态已更新")
        self.last_internet = summary
        self.internet = data
