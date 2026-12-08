"""보안 공격 재현 테스트 공용 하네스.

- 임시 DB·임시 어드민 해시 파일로 실제 server.py 를 임시 포트에 띄운다(운영 데이터 무접촉).
- 다른 테스트 파일에서 `sys.path.insert(0, <이 폴더>)` 후 `import harness`.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http(url: str, method: str = "GET", body: dict | None = None,
         headers: dict | None = None, timeout: float = 10.0):
    """(status, headers(닫힌 응답의 헤더 dict), 본문 bytes) — 4xx/5xx 도 예외 없이 돌려준다."""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = {"Accept": "application/json"}
    if body is not None:
        req_headers["Content-Type"] = "application/json"
    req_headers.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def json_body(raw: bytes) -> dict:
    try:
        return json.loads(raw.decode("utf-8") or "{}")
    except Exception:  # noqa: BLE001
        return {}


class Server:
    def __init__(self, proc: subprocess.Popen, base: str, env: dict, workdir: Path):
        self.proc = proc
        self.base = base
        self.env = env
        self.workdir = workdir
        self.log_lines: list[str] = []

    def stop(self) -> None:
        try:
            self.proc.terminate()
            self.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            self.proc.kill()

    def login(self, password: str, extra: dict | None = None):
        payload = {"password": password, **(extra or {})}
        status, headers, raw = http(self.base + "/api/admin/login", "POST", payload)
        cookie = (headers.get("Set-Cookie") or "").split(";")[0]
        return status, json_body(raw), cookie


def start_server(extra_env: dict | None = None, capture_output: bool = False,
                 workdir: Path | None = None) -> Server:
    """운영과 같은 코드를 임시 데이터 경로로 띄운다(workdir 를 주면 재시작 검사에 재사용)."""
    workdir = Path(workdir or tempfile.mkdtemp(prefix="claredex-sec-"))
    env = dict(os.environ)
    # 개발자 셸에 남은 값이 테스트 결과를 흔들지 않게 지운다.
    for key in ("ADMIN_PASSWORD", "CLAREDEX_TEST_ADMIN_PASSWORD",
                "CLAREDEX_TRUSTED_PROXIES", "CLAREDEX_TRUSTED_PROXY_HOPS"):
        env.pop(key, None)
    env.update({
        "CLAREDEX_DB_PATH": str(workdir / "claredex.db"),
        "CLAREDEX_ADMIN_AUTH_FILE": str(workdir / "admin_auth.json"),
        "CLAREDEX_ADMIN_AUDIT_FILE": str(workdir / "admin_audit.jsonl"),
        "CLAREDEX_ADMIN_TOTP_FILE": str(workdir / "admin_totp.json"),
        "CLAREDEX_SESSION_SECRET": "security-test-secret-0123456789abcdef",
        "CLAREDEX_ALERT_OPS": "0",
        "CLAREDEX_STATS_FETCH": "0",
        "CLAREDEX_EVENT_REMINDERS": "0",
        "CLAREDEX_ALLOW_PREVIEW_CODE": "1",
        "PYTHONUNBUFFERED": "1",
    })
    env.update(extra_env or {})
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    out = None if capture_output else subprocess.DEVNULL
    proc = subprocess.Popen(
        [sys.executable, "server.py", "--port", str(port), "--host", "127.0.0.1"],
        cwd=str(ROOT), env=env, stdout=out if out else subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True,
    )
    server = Server(proc, base, env, workdir)
    if capture_output and proc.stdout is not None:
        def _reader() -> None:
            for line in proc.stdout:
                server.log_lines.append(line.rstrip("\n"))
        threading.Thread(target=_reader, name="log-reader", daemon=True).start()
    for _ in range(200):
        if proc.poll() is not None:
            break
        try:
            status, _, _ = http(base + "/api/health", timeout=1.5)
            if status == 200:
                return server
        except Exception:  # noqa: BLE001
            time.sleep(0.2)
    server.stop()
    raise RuntimeError("서버가 뜨지 않았습니다")


def wait_for_log(server: "Server", needle: str, timeout: float = 20.0) -> str:
    """기동 로그에서 한 줄을 찾는다(임의 초기 비밀번호 확인용)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        text = "\n".join(server.log_lines)
        if needle in text:
            return text
        time.sleep(0.1)
    return "\n".join(server.log_lines)
