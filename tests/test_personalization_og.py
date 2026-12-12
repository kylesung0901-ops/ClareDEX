"""PR #23 개인화 · 공유 카드 · 중복 정리 테스트.

- db 계층: 내 알림 이력(list_alert_logs_by_phone) · 중복 글 묶음(post_title_key·duplicate_post_groups)
- server 계층: GET /api/me/alerts (401 미로그인 · 200 회원 · 최신순 10건 상한 · 빈 상태 문구)
               GET /api/admin/posts/duplicates (401 미로그인 · 200 운영자)
- 화면: OpenGraph·Twitter summary_large_image 메타태그 · 실제로 존재하는 1200x630 og:image
        ★ 내 관심종목 배지 · '내 알림 설정' 모달의 최근 알림 목록

실행:
    python3 tests/test_personalization_og.py
    python3 -m pytest tests/test_personalization_og.py -q      (레포 루트에서)

HTTP 테스트는 임시 포트로 server.py 를 띄우고, 만든 회원·이력은 끝나면 지운다.
"""
from __future__ import annotations

import http.cookiejar
import json
import os
import re
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
os.environ.setdefault("CLAREDEX_ALLOW_PREVIEW_CODE", "1")  # 테스트: 발송 채널 미설정 시에만
import db  # noqa: E402

KST = timezone(timedelta(hours=9))
ADMIN_PASSWORD = "personalization-admin-2026"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _http(url: str, method: str = "GET", body: dict | None = None, timeout: int = 15,
          cookie: str | None = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "*/*"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def _json(raw: bytes) -> dict:
    try:
        return json.loads(raw or b"{}")
    except json.JSONDecodeError:
        return {}


# ---------------------------------------------------------------- DB 계층
class AlertLogDbTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-alerts-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "test.db")
        self._patch.start()
        db.init_db()
        self.phone = "010-5555-1004"

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def _log(self, conn, metric: str, value: float, status: str, when: str) -> int:
        return db.log_alert_delivery(conn, None, self.phone, metric, value,
                                     f"{metric} {value} 알림", status, when)

    def test_recent_logs_newest_first_and_limited(self) -> None:
        start = datetime(2026, 12, 1, 0, 0, tzinfo=KST)
        with db.session() as conn:
            for i in range(12):
                self._log(conn, "kimp_pct", round(3.0 + i / 100, 2), "sent",
                          (start + timedelta(minutes=i)).isoformat())
            logs = db.list_alert_logs_by_phone(conn, self.phone)
            self.assertEqual(len(logs), db.MY_ALERT_LIMIT)
            self.assertEqual(logs[0]["id"], 12)                  # 최신이 맨 앞
            self.assertEqual([r["id"] for r in logs], list(range(12, 2, -1)))
            only_three = db.list_alert_logs_by_phone(conn, self.phone, limit=3)
            self.assertEqual(len(only_three), 3)

    def test_other_phone_not_mixed(self) -> None:
        with db.session() as conn:
            self._log(conn, "fng", 12, "test_mode", "2026-12-01T09:00:00+09:00")
            conn.execute("INSERT INTO alert_logs (phone, metric, observed_value, message, status, created_at)"
                         " VALUES (?,?,?,?,?,?)",
                         ("010-0000-0000", "fng", 80, "남의 알림", "sent", "2026-12-01T09:01:00+09:00"))
            conn.commit()
            mine = db.list_alert_logs_by_phone(conn, self.phone)
            self.assertEqual(len(mine), 1)
            self.assertEqual(mine[0]["metric"], "fng")
            self.assertEqual(db.list_alert_logs_by_phone(conn, "010-0000-0000")[0]["message"], "남의 알림")

    def test_status_labels_cover_engine_states(self) -> None:
        for status in ("sent", "test_mode", "failed", "quiet_hours"):
            self.assertIn(status, db.ALERT_STATUS_LABELS)
        self.assertIn("아직 발송된 알림이 없습니다", db.ALERT_EMPTY_TEXT)


class DuplicateGroupsDbTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-dup-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "test.db")
        self._patch.start()
        db.init_db()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def _post(self, conn, title: str, when: str, status: str = "published") -> int:
        cur = conn.execute(
            """INSERT INTO posts (title, category, source_name, source_grade, source_url,
                                  source_hash, verified_at, published_at, summary_lines,
                                  market_impact, tags, created_at, importance, status)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (title, "macro", "미 연방준비제도(Fed)", "1차 공식",
             f"https://www.federalreserve.gov/newsevents.htm#{when}",
             f"hash-{title}-{when}", when, when,
             json.dumps(["요약 1", "요약 2"], ensure_ascii=False), "금리 민감 자산 변동",
             json.dumps(["공포탐욕지수", "코인"], ensure_ascii=False), when, "A", status),
        )
        conn.commit()
        return int(cur.lastrowid)

    def test_title_key_ignores_date_and_numbers(self) -> None:
        self.assertEqual(db.post_title_key("공포탐욕지수 27 — 15 이하 진입"),
                         db.post_title_key("공포탐욕지수 21 — 15 이하 진입"))
        self.assertEqual(db.post_title_key("엔비디아(NVDA), 8-K 수시공시 제출 (2026-11-23)"),
                         db.post_title_key("엔비디아(NVDA), 8-K 수시공시 제출 (2026-11-17)"))
        self.assertNotEqual(db.post_title_key("공포탐욕지수 27 — 15 이하 진입"),
                            db.post_title_key("김프 3.42% — 김치프리미엄 확대"))

    def test_groups_keep_newest_and_offer_older_for_hiding(self) -> None:
        with db.session() as conn:
            old = self._post(conn, "공포탐욕지수 21 — 15 이하 진입", "2026-11-29T09:05:00+09:00")
            new = self._post(conn, "공포탐욕지수 12 — 15 이하 진입", "2026-11-30T09:05:00+09:00")
            already = self._post(conn, "공포탐욕지수 30 — 15 이하 진입", "2026-11-28T09:05:00+09:00",
                                status="hidden")
            self._post(conn, "연준, 지역연준 할인율 회의 의사록 공개", "2026-11-30T10:00:00+09:00")
            groups = db.duplicate_post_groups(conn)
        self.assertEqual(len(groups), 1, groups)
        group = groups[0]
        self.assertEqual(group["keep_id"], new)
        self.assertEqual(group["hide_ids"], [old])          # 최신 1건 유지 · 오래된 1건만 후보
        self.assertNotIn(already, group["hide_ids"])        # 이미 숨긴 글은 후보가 아니다
        self.assertEqual(group["count"], 2)
        self.assertEqual(group["hidden"], 1)

    def test_no_groups_when_titles_differ(self) -> None:
        with db.session() as conn:
            self._post(conn, "연준, 소액 대출 감정평가 면제 기준 발표", "2026-11-30T10:00:00+09:00")
            self._post(conn, "엔비디아(NVDA), 8-K 수시공시 제출 (2026-11-23)", "2026-11-30T11:00:00+09:00")
            self.assertEqual(db.duplicate_post_groups(conn), [])


# ---------------------------------------------------------------- HTTP 계층
class PersonalizationApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls._tmp = tempfile.mkdtemp(prefix="claredex-personalization-")
        env = dict(os.environ)
        env["ADMIN_PASSWORD"] = ADMIN_PASSWORD
        env["CLAREDEX_ADMIN_AUTH_FILE"] = str(Path(cls._tmp) / "admin_auth.json")
        env["CLAREDEX_ADMIN_AUDIT_FILE"] = str(Path(cls._tmp) / "admin_audit.jsonl")
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.ready = False
        for _ in range(160):
            if cls.proc.poll() is not None:
                break
            try:
                status, _, _ = _http(cls.base + "/api/health", timeout=1.5)
                if status == 200:
                    cls.ready = True
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        cls.phone = "010-7777-2323"
        cls.password = "alerts-pass-2026"
        cls.admin_cookie = ""
        if cls.ready:
            status, headers, _ = _http(cls.base + "/api/admin/login", "POST",
                                       {"password": ADMIN_PASSWORD})
            if status == 200:
                cls.admin_cookie = (headers.get("Set-Cookie") or "").split(";")[0]

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.proc.terminate()
            cls.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            try:
                cls.proc.kill()
            except Exception:  # noqa: BLE001
                pass
        try:
            conn = sqlite3.connect(config.DB_PATH)
            for table, col in (("users", "phone"), ("alert_rules", "phone"), ("alert_logs", "phone"),
                               ("phone_auth_state", "phone"), ("auth_otp", "target")):
                conn.execute(f"DELETE FROM {table} WHERE {col} = ?", (cls.phone,))
            conn.commit()
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    def setUp(self) -> None:
        if not getattr(self, "ready", False):
            self.skipTest("서버가 떠 있지 않아 HTTP 확인을 건너뜁니다")

    # --- 도우미 ---------------------------------------------------------
    def _client(self):
        jar = http.cookiejar.CookieJar()
        return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def _req(self, opener, path: str, method: str = "GET", body: dict | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with opener.open(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def _signed_in(self):
        opener = self._client()
        status, sms = self._req(opener, "/api/auth/send-sms-otp", "POST", {"phone": self.phone})
        code = (sms or {}).get("preview_code")
        if code:
            self._req(opener, "/api/auth/verify-sms-otp", "POST", {"phone": self.phone, "code": code})
            status, signed = self._req(opener, "/api/signup", "POST",
                                       {"phone": self.phone, "name": "이력회원",
                                        "password": self.password, "watchlist": ["NVDA", "ETH"],
                                        "marketing_agreed": True})
            self.assertIn(status, (201, 200), signed)
            return opener
        status, logged = self._req(opener, "/api/login", "POST",
                                   {"phone": self.phone, "password": self.password})
        if status != 200:
            self.skipTest("가입·로그인을 진행할 수 없어 HTTP 확인을 건너뜁니다")
        return opener

    def _insert_logs(self, rows: list[tuple[str, float, str, str]]) -> None:
        conn = sqlite3.connect(config.DB_PATH)
        try:
            conn.execute("DELETE FROM alert_logs WHERE phone = ?", (self.phone,))
            for metric, value, status, when in rows:
                conn.execute(
                    "INSERT INTO alert_logs (phone, metric, observed_value, message, status, created_at)"
                    " VALUES (?,?,?,?,?,?)",
                    (self.phone, metric, value, f"{metric} {value} 조건 도달", status, when),
                )
            conn.commit()
        finally:
            conn.close()

    # --- 테스트 ---------------------------------------------------------
    def test_alerts_require_login(self) -> None:
        anon = self._client()
        status, data = self._req(anon, "/api/me/alerts")
        self.assertEqual(status, 401)
        self.assertEqual(data.get("code"), "login_required")
        self.assertIn("로그인", data.get("error") or "")

    def test_duplicates_require_admin(self) -> None:
        anon = self._client()
        status, data = self._req(anon, "/api/admin/posts/duplicates")
        self.assertEqual(status, 401)
        self.assertFalse(data.get("ok"))

    def test_recent_alerts_newest_first(self) -> None:
        opener = self._signed_in()
        self._insert_logs([
            ("fng", 12.0, "test_mode", "2026-11-30T09:05:00+09:00"),
            ("kimp_pct", 3.42, "sent", "2026-11-30T21:10:00+09:00"),
        ])
        status, data = self._req(opener, "/api/me/alerts")
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("ok"))
        self.assertEqual(data.get("count"), 2)
        alerts = data["alerts"]
        self.assertEqual([a["status"] for a in alerts], ["sent", "test_mode"])   # 최신이 먼저
        self.assertEqual(alerts[0]["metric_label"], "김치프리미엄")
        self.assertEqual(alerts[0]["value_display"], "+3.42%")
        self.assertEqual(alerts[0]["status_label"], "발송 완료")
        self.assertEqual(alerts[1]["status_label"], "테스트 발송")
        self.assertEqual(alerts[1]["value_display"], "12")
        self.assertIn("created_at", alerts[0])

    def test_recent_alerts_cap_at_ten(self) -> None:
        opener = self._signed_in()
        rows = [("long_pct", 60.0 + i / 10, "sent", f"2026-11-30T{10 + i}:00:00+09:00")
                for i in range(11)]
        self._insert_logs(rows)
        status, data = self._req(opener, "/api/me/alerts")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["count"], 10)
        self.assertEqual(data["limit"], db.MY_ALERT_LIMIT)
        self.assertEqual(data["alerts"][0]["value_display"], "61.0%")           # 11번째가 가장 최신

    def test_empty_state(self) -> None:
        opener = self._signed_in()
        self._insert_logs([])
        status, data = self._req(opener, "/api/me/alerts")
        self.assertEqual(status, 200, data)
        self.assertEqual(data["alerts"], [])
        self.assertEqual(data["count"], 0)
        self.assertEqual(data["empty_text"], db.ALERT_EMPTY_TEXT)

    def test_duplicates_for_admin(self) -> None:
        self.assertTrue(self.admin_cookie, "운영자 로그인 실패")
        status, _, raw = _http(self.base + "/api/admin/posts/duplicates", cookie=self.admin_cookie)
        data = _json(raw)
        self.assertEqual(status, 200, data)
        self.assertIn("groups", data)
        self.assertEqual(data["duplicate_count"], sum(len(g["hide_ids"]) for g in data["groups"]))
        for group in data["groups"]:
            self.assertGreaterEqual(len(group["hide_ids"]), 1)      # 숴길 후보가 있는 묶음만
            self.assertNotIn(group["keep_id"], group["hide_ids"])  # 최신 1건은 남긴다
        conn = db.connect()
        try:
            expected = db.duplicate_post_groups(conn, limit=20)
        finally:
            conn.close()
        self.assertEqual(data["groups"], expected)
        status, _, _ = _http(self.base + "/api/admin/posts/duplicates")
        self.assertEqual(status, 401)


# ---------------------------------------------------------------- 화면·자산
class PersonalizationMarkupTest(unittest.TestCase):
    def setUp(self) -> None:
        self.index_html = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        self.signup_html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        self.css = (config.PUBLIC_DIR / "assets" / "style.css").read_text(encoding="utf-8")

    def _meta(self, html: str, attr: str, name: str) -> str | None:
        pattern = rf'<meta {attr}="{re.escape(name)}" content="([^"]*)"'
        found = re.search(pattern, html)
        return found.group(1) if found else None

    def test_opengraph_tags(self) -> None:
        for html, label in ((self.index_html, "메인"), (self.signup_html, "가입")):
            for prop in ("og:title", "og:description", "og:type", "og:url", "og:site_name", "og:image"):
                self.assertTrue(self._meta(html, "property", prop), f"{label}: {prop} 없음")
            self.assertEqual(self._meta(html, "property", "og:image"),
                             "https://www.claredex.com/assets/og-claredex.png?v=20261212v89")
            self.assertEqual(self._meta(html, "property", "og:image:width"), "1200")
            self.assertEqual(self._meta(html, "property", "og:image:height"), "630")
            self.assertEqual(self._meta(html, "name", "twitter:card"), "summary_large_image")
            self.assertTrue(self._meta(html, "name", "twitter:image"), f"{label}: twitter:image 없음")

    def test_og_image_asset_is_real_1200x630(self) -> None:
        path = config.PUBLIC_DIR / "assets" / "og-claredex.png"
        self.assertTrue(path.exists(), "public/assets/og-claredex.png 가 없습니다")
        head = path.read_bytes()[:24]
        self.assertEqual(head[:8], b"\x89PNG\r\n\x1a\n")
        width, height = struct.unpack(">II", head[16:24])
        self.assertEqual((width, height), (1200, 630))
        self.assertGreater(path.stat().st_size, 20_000)      # 빈 이미지가 아님

    def test_watchlist_badge_markup(self) -> None:
        self.assertIn('id="prefsAlertList"', self.index_html)
        self.assertIn("/api/me/alerts", self.index_html)
        self.assertIn("아직 발송된 알림이 없습니다", self.index_html)
        self.assertIn("fav-pill", self.index_html)
        self.assertIn("내 관심종목", self.index_html)
        self.assertIn("function favBadge", self.index_html)
        self.assertIn("claredex_watchlist", self.index_html)          # 이 기기 목록
        self.assertIn("info.assets", self.index_html)                  # 계정 관심종목
        self.assertIn(".fav-pill", self.css)
        self.assertIn(".prefs-alert-list", self.css)


if __name__ == "__main__":
    unittest.main(verbosity=2)
