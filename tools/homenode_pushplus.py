"""Capture the result of an existing scheduled send without copying secrets or message data."""

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError

EVIDENCE = Path(__file__).with_name("homenode-pushplus.json")


def send_with_evidence(http_req, *args, **kwargs):
    now = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    try:
        status, response = http_req(*args, **kwargs)
    except HTTPError as error:
        record(now, f"推送接口返回 HTTP {error.code}")
        raise
    except (URLError, TimeoutError):
        record(now, "推送接口连接失败或超时")
        raise
    except Exception:
        record(now, "推送请求执行失败")
        raise
    try:
        code = json.loads(response).get("code")
    except (ValueError, AttributeError, TypeError):
        code = None
    error = None if status == 200 and code == 200 else (
        f"推送接口返回业务码 {code}" if type(code) is int else "推送接口响应无法验证")
    record(now, error)
    return status, response


def record(now, error):
    pending = None
    try:
        try:
            with EVIDENCE.open(encoding="utf-8") as stream:
                prior = json.load(stream)
        except (OSError, ValueError):
            prior = {}
        if not isinstance(prior, dict):
            prior = {}
        data = {"last_attempt_at": now, "last_result": "failed" if error else "success",
                "last_success_at": prior.get("last_success_at") if error else now,
                "last_error": error or prior.get("last_error"),
                "last_failed_at": now if error else prior.get("last_failed_at")}
        fd, pending = tempfile.mkstemp(prefix=".homenode-push-", dir=EVIDENCE.parent)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(pending, EVIDENCE)
    except OSError:
        pass
    finally:
        if pending and os.path.exists(pending):
            try:
                os.unlink(pending)
            except OSError:
                pass
