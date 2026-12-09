"""v73 — 어드민(운영자) 로그인 30일 유지 · 재배포/재시작에도 안 풀림 회귀 테스트.

무엇을 보는가
  1) 로그인: 쿠키 `Max-Age=2592000`(30일) · HttpOnly · SameSite=Lax · expires_in 30일
  2) 영속성: 서버 프로세스를 죽였다 다시 띄워도(= docker compose up -d --build 와 같은 효과)
     같은 쿠키로 /api/admin/session 이 authenticated:true · 보호 API 200
  3) DB 재초기화: `db.init_db()` 를 다시 돌려도(스키마 재적용) 세션 행이 살아 있다
  4) 보안: DB 에는 토큰 원문이 없고 sha256 지문만 · 명시적 로그아웃은 DB 행 삭제 → 즉시 401
  5) sliding renewal: 사용하면 만료가 30일 뒤로 다시 밀리고 쿠키도 다시 내려온다
  6) 만료된 세션은 401 + 행 정리
  7) 화면: app.js 는 401 일 때만 로그인 화면으로 보내고 502/503·네트워크 끊김은 '재연결' 배너로 처리
     · admin/index.html 푸터의 12시간 문구 제거 · 콘솔에 연결 배너 존재

실행:
    python3 -m pytest tests/test_admin_session_persist_v73.py -q          (레포 루트에서)
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

ADMIN_PASSWORD = "session-persist-test-2026"
HUMAN_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")
TTL = 30 * 24 * 3600  # 2592000


def _request(url: str, method: str = "GET", body: dict | None = None, *,
             cookie: str = "", timeout: float = 15.0):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "*/*", "User-Agent": HUMAN_UA, "X-Forwarded-For": "203.0.113.73"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read().decode("utf-8", "replace")


def _json(raw: str) -> dict:
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {"raw": raw[:200]}


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class AdminSessionPersistTest(unittest.TestCase):
    """서버를 실제로 띄웠다 내렸다 하면서 세션이 살아남는지 본다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="claredex-admin-session-"))
        cls.db_path = cls.tmp / "claredex_test.db"
        cls.auth_file = cls.tmp / "admin_auth.json"
        cls.audit_file = cls.tmp / "admin_audit.jsonl"
        cls.totp_file = cls.tmp / "admin_totp.json"
        cls.proc = None
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.ready = cls._start()

    @classmethod
    def _env(cls) -> dict:
        return {
            **os.environ,
            "ADMIN_PASSWORD": ADMIN_PASSWORD,
            "CLAREDEX_ADMIN_AUTH_FILE": str(cls.auth_file),
            "CLAREDEX_ADMIN_AUDIT_FILE": str(cls.audit_file),
            "CLAREDEX_ADMIN_TOTP_FILE": str(cls.totp_file),
            "CLAREDEX_DB_PATH": str(cls.db_path),
            "CLAREDEX_STATS_FETCH": "0",
            "CLAREDEX_EVENT_REMINDERS": "0",
            "CLAREDEX_ALERT_OPS": "0",
        }

    @classmethod
    def _start(cls) -> bool:
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT), env=cls._env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for _ in range(200):
            if cls.proc.poll() is not None:
                return False
            try:
                status, _, _ = _request(cls.base + "/api/health", timeout=1.5)
                if status == 200:
                    return True
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.25)
        return False

    @classmethod
    def _stop(cls) -> None:
        if not cls.proc:
            return
        try:
            cls.proc.terminate()
            cls.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            cls.proc.kill()
        cls.proc = None

    @classmethod
    def tearDownClass(cls) -> None:
        cls._stop()

    def setUp(self) -> None:
        if not getattr(self, "ready", False):
            self.skipTest("서버가 떠 있지 않아 HTTP 확인을 건너뜁니다")

    # helpers -------------------------------------------------------------
    def _login(self, password: str = ADMIN_PASSWORD):
        status, headers, raw = _request(self.base + "/api/admin/login", "POST", {"password": password})
        set_cookie = headers.get("Set-Cookie") or ""
        return status, _json(raw), set_cookie, set_cookie.split(";")[0]

    def _db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _rows(self) -> list[sqlite3.Row]:
        with self._db() as conn:
            return conn.execute("SELECT * FROM admin_sessions").fetchall()

    def _token_of(self, cookie: str) -> str:
        return cookie.split("=", 1)[1] if "=" in cookie else ""

    # 1) 로그인 쿠키 30일 ---------------------------------------------------
    def test_a_login_cookie_is_30_days_and_db_backed(self) -> None:
        status, data, set_cookie, cookie = self._login()
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("authenticated"))
        self.assertEqual(data.get("expires_in"), TTL)
        self.assertTrue(data.get("persistent"), data)
        self.assertIn("Max-Age=2592000", set_cookie, set_cookie)
        self.assertIn("HttpOnly", set_cookie)
        self.assertIn("SameSite=Lax", set_cookie)
        self.assertIn("Path=/", set_cookie)
        self.assertNotIn("Expires=Thu, 01 Jan 1970", set_cookie)

        token = self._token_of(cookie)
        self.assertTrue(token)
        rows = self._rows()
        self.assertTrue(rows, "admin_sessions 에 세션이 저장되어야 한다")
        stored = {row["token_hash"] for row in rows}
        # 원문 토큰은 절대 저장하지 않는다 — sha256 지문만
        self.assertNotIn(token, stored)
        self.assertIn(hashlib.sha256(token.encode("utf-8")).hexdigest(), stored)

        self.__class__.session_cookie = cookie

    # 2) 서버 재시작(= 컨테이너 재빌드) 후에도 유지 --------------------------
    def test_b_session_survives_server_restart(self) -> None:
        cookie = getattr(self.__class__, "session_cookie", "")
        self.assertTrue(cookie, "앞 테스트에서 받은 쿠키가 필요하다")

        type(self)._stop()          # docker compose up -d --build 와 같은 효과(프로세스 교체)
        self.assertTrue(type(self)._start(), "서버 재기동 실패")

        status, _, raw = _request(self.base + "/api/admin/session", cookie=cookie)
        self.assertEqual(status, 200, raw)
        self.assertTrue(_json(raw).get("authenticated"), "재시작 후에도 로그인이 유지되어야 한다")

        status, _, raw = _request(self.base + "/api/admin/overview", cookie=cookie)
        self.assertEqual(status, 200, f"보호 API 가 재시작 후 401 이면 안 된다: {raw[:200]}")

        status, _, raw = _request(self.base + "/admin/", cookie=cookie)
        body = raw
        self.assertEqual(status, 200)
        self.assertIn('id="appView"', body, "재시작 후 /admin/ 이 콘솔 본문을 내려야 한다")
        self.assertNotIn("운영자 로그인", body)

    # 3) DB 재초기화(스키마 재적용)에도 유지 ---------------------------------
    def test_c_session_survives_db_reinit(self) -> None:
        cookie = getattr(self.__class__, "session_cookie", "")
        before = len(self._rows())
        proc = subprocess.run(
            [sys.executable, "-c", "import db; db.init_db(); print('ok')"],
            cwd=str(ROOT), env=self._env(), capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr[-500:])
        self.assertGreaterEqual(len(self._rows()), before, "init_db 가 세션을 지우면 안 된다")
        status, _, raw = _request(self.base + "/api/admin/session", cookie=cookie)
        self.assertTrue(_json(raw).get("authenticated"), raw[:200])

    # 4) sliding renewal ----------------------------------------------------
    def test_d_sliding_renewal_extends_expiry(self) -> None:
        cookie = getattr(self.__class__, "session_cookie", "")
        token_hash = hashlib.sha256(self._token_of(cookie).encode("utf-8")).hexdigest()
        old_exp = time.time() + 3600  # 만료가 1시간 남은 상태로 만들어 둔다
        with self._db() as conn:
            conn.execute("UPDATE admin_sessions SET expires_at = ?, renewed_at = ? WHERE token_hash = ?",
                         (old_exp, time.time() - 7200, token_hash))
            conn.commit()

        status, headers, raw = _request(self.base + "/api/admin/session", cookie=cookie)
        self.assertEqual(status, 200, raw)
        self.assertTrue(_json(raw).get("authenticated"))
        set_cookie = headers.get("Set-Cookie") or ""
        self.assertIn("Max-Age=2592000", set_cookie, "연장되면 쿠키도 30일로 다시 내려와야 한다")

        with self._db() as conn:
            row = conn.execute("SELECT expires_at FROM admin_sessions WHERE token_hash = ?",
                               (token_hash,)).fetchone()
        self.assertIsNotNone(row)
        self.assertGreater(row["expires_at"], time.time() + TTL - 600,
                           "사용하면 만료가 30일 뒤로 밀려야 한다(sliding renewal)")

    # 5) 만료 세션 -----------------------------------------------------------
    def test_e_expired_session_is_rejected_and_purged(self) -> None:
        status, _, _, cookie = self._login()
        self.assertEqual(status, 200)
        token_hash = hashlib.sha256(self._token_of(cookie).encode("utf-8")).hexdigest()
        with self._db() as conn:
            conn.execute("UPDATE admin_sessions SET expires_at = ? WHERE token_hash = ?",
                         (time.time() - 60, token_hash))
            conn.commit()
        status, _, raw = _request(self.base + "/api/admin/session", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertFalse(_json(raw).get("authenticated"), "만료된 세션은 인증되지 않아야 한다")
        status, _, _ = _request(self.base + "/api/admin/overview", cookie=cookie)
        self.assertEqual(status, 401)
        left = [r["token_hash"] for r in self._rows() if r["token_hash"] == token_hash]
        self.assertEqual(left, [], "만료 행은 정리되어야 한다")

    # 6) 로그아웃 → DB 즉시 삭제 ---------------------------------------------
    def test_f_logout_deletes_session_immediately(self) -> None:
        status, _, _, cookie = self._login()
        self.assertEqual(status, 200)
        token_hash = hashlib.sha256(self._token_of(cookie).encode("utf-8")).hexdigest()
        self.assertIn(token_hash, {r["token_hash"] for r in self._rows()})

        status, headers, raw = _request(self.base + "/api/admin/logout", "POST", {}, cookie=cookie)
        self.assertEqual(status, 200, raw)
        self.assertIn("Max-Age=0", headers.get("Set-Cookie") or "")
        self.assertNotIn(token_hash, {r["token_hash"] for r in self._rows()},
                         "로그아웃하면 DB 에서 즉시 사라져야 한다")

        status, _, raw = _request(self.base + "/api/admin/session", cookie=cookie)
        self.assertFalse(_json(raw).get("authenticated"))
        status, _, _ = _request(self.base + "/api/admin/overview", cookie=cookie)
        self.assertEqual(status, 401)

    # 7) 세션 목록/취소 API 가 DB 기반에서도 그대로 ---------------------------
    def test_g_session_list_and_revoke_still_work(self) -> None:
        status, _, _, current = self._login()
        self.assertEqual(status, 200)
        status, _, _, other = self._login()
        self.assertEqual(status, 200)
        status, _, raw = _request(self.base + "/api/admin/security", cookie=current)
        data = _json(raw)
        self.assertEqual(status, 200, data)
        self.assertGreaterEqual(data.get("session_count") or 0, 2, data.get("session_count"))
        sessions = data.get("sessions") or []
        self.assertTrue(any(s.get("current") for s in sessions))
        target = next(s for s in sessions if not s.get("current"))
        self.assertEqual(len(target["id"]), 10)
        status, _, raw = _request(self.base + "/api/admin/sessions/revoke", "POST",
                                  {"id": target["id"]}, cookie=current)
        self.assertTrue(_json(raw).get("revoked"), raw)
        status, _, raw = _request(self.base + "/api/admin/session", cookie=other)
        self.assertFalse(_json(raw).get("authenticated"), "취소한 세션은 즉시 무효여야 한다")


class AdminClientScriptContractTest(unittest.TestCase):
    """화면 스크립트 — 401 에서만 로그인 화면, 502/503 은 재연결 배너."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.js = (ROOT / "public" / "admin" / "app.js").read_text(encoding="utf-8")
        cls.login = (ROOT / "public" / "admin" / "index.html").read_text(encoding="utf-8")
        cls.console = (ROOT / "public" / "admin" / "console.html").read_text(encoding="utf-8")

    def test_only_401_goes_to_login(self) -> None:
        self.assertIn('if (res.status === 401 && path !== "admin/login")', self.js)
        # 502/503/504·네트워크 끊김은 TransientError(로그아웃 아님)로
        self.assertIn("class TransientError extends Error", self.js)
        self.assertIn("res.status >= 500", self.js)
        self.assertIn("noteOffline()", self.js)
        # 부팅 루프: TransientError 면 게이트로 보내지 않고 재시도
        self.assertIn("if (e instanceof TransientError)", self.js)
        self.assertIn("서버에 다시 연결하는 중입니다", self.js)

    def test_reconnect_banner_markup(self) -> None:
        self.assertIn('id="connBanner"', self.console)
        self.assertIn('id="connRetry"', self.console)
        self.assertIn("로그인은 유지됩니다", self.console)

    def test_login_page_says_30_days(self) -> None:
        self.assertIn("30일", self.login)
        self.assertNotIn("12시간", self.login)
        self.assertIn("서버가 잠시 재기동 중입니다", self.login)
        # 재기동·네트워크 오류에서 입력값을 지우지 않는다
        self.assertIn("function fail(message, keepInput)", self.login)

    def test_admin_assets_are_v73(self) -> None:
        self.assertIn("admin.css?v=20261209v79", self.console)
        self.assertIn("app.js?v=20261209v79", self.console)
        self.assertIn("admin.css?v=20261209v79", self.login)


if __name__ == "__main__":
    unittest.main()
