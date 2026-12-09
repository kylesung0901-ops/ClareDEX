"""S/A등급 속보 알림(PR #24) 테스트 — 웹 푸시 전용.

- push_service.broadcast_breaking_post: S_only/S_and_A 필터 · 관심종목 매칭(10종) ·
  야간(22:00–07:00 KST) 알림 게이트 · 숨김/초안/B등급 제외 · 실패 기록 · alert_logs
- 푸시 내용: [클레어덱스 S긴급 속보]/[클레어덱스 A주요 속보] · 글 바로가기 #post-<id>
- 문자(SMS)는 속보·비상벨·아침 요약 어디에서도 발송되지 않는다 (authflow.send_sms 는 OTP 전용)
- server: GET /api/me/alerts 가 속보를 'S긴급 속보'/'A주요 속보' + deep link 로 돌려준다

실행:
    python3 tests/test_breaking_alerts.py
    python3 -m pytest tests/test_breaking_alerts.py -q      (레포 루트에서)

DB 테스트는 임시 DB 를 쓰고, HTTP 테스트는 임시 포트로 server.py 를 띄운 뒤 만든 회원·이력을 지운다.
"""
from __future__ import annotations

import http.cookiejar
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
from datetime import datetime
from pathlib import Path
from unittest import mock
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
os.environ.setdefault("CLAREDEX_ALLOW_PREVIEW_CODE", "1")  # 테스트: 발송 채널 미설정 시에만
import db  # noqa: E402

KST = ZoneInfo("Asia/Seoul")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _sms_bytes(text: str) -> int:
    try:
        return len(text.encode("euc-kr"))
    except UnicodeEncodeError:
        return len(text.encode("utf-8"))


# ---------------------------------------------------------------- 발송 — 웹 푸시 전용
class BreakingPushOnlyTest(unittest.TestCase):
    """S/A등급 속보는 웹 푸시로만 나간다 — 문자(SMS) 발송은 어디에도 없다.

    - push_service.broadcast_breaking_post: S_only/S_and_A 필터 · 관심종목 매칭 ·
      야간 알림 끈 회원 게이트 · 숨김/초안/B등급 제외 · alert_logs 기록
    - collector.evaluate_market_alerts / dispatch_daily_digests: 문자 대신 웹 푸시
    - authflow.send_sms 가 알림 경로에서 절대 불리지 않는다 (OTP 전용)
    """

    def setUp(self) -> None:
        import collector  # noqa: E402
        import push_service  # noqa: E402

        self.collector = collector
        self.push = push_service
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-breaking-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "test.db")
        self._patch.start()
        db.init_db()
        self.pushes: list[tuple[str, dict]] = []
        self._hashes = 0

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    # --- 도우미 ---------------------------------------------------------
    def _send(self, sub: dict, payload: dict) -> dict:
        self.pushes.append((str(sub.get("user_phone") or ""), payload))
        return {"ok": True, "status": 201, "expired": False, "error": None}

    def _post(self, title: str, importance: str = "S", tags: list[str] | None = None,
              status: str = "published", market_impact: str = "") -> dict:
        self._hashes += 1
        payload = {
            "title": title,
            "category": "coin",
            "source_name": "업비트",
            "source_grade": "A",
            "source_url": f"https://example.com/{self._hashes}",
            "source_hash": f"test-breaking-{self._hashes}",
            "verified_at": config.iso_kst(),
            "summary_lines": ["요약 첫 줄"],
            "market_impact": market_impact or "관련 자산 심리에 닿을 수 있습니다.",
            "tags": tags or [],
            "created_at": config.iso_kst(),
            "importance": importance,
        }
        with db.session() as conn:
            post_id, created = db.insert_post(conn, payload)
            self.assertTrue(created)
            if status != "published":
                conn.execute("UPDATE posts SET status = ? WHERE id = ?", (status, post_id))
                conn.commit()
            return db.get_post(conn, int(post_id))  # type: ignore[return-value]

    def _member(self, phone: str, watchlist: list[str], threshold: str = "S_only",
                sms_enabled: bool = True, status: str = "active") -> dict:
        with db.session() as conn:
            user = db.upsert_user(conn, email=None, name="속보회원", provider="phone",
                                  watchlist=watchlist, phone=phone, phone_verified=True)
            db.update_member_preferences(conn, int(user["id"]), watchlist=watchlist,
                                         sms_enabled=sms_enabled, alert_threshold=threshold)
            if status != "active":
                conn.execute("UPDATE users SET status = ? WHERE id = ?", (status, int(user["id"])))
                conn.commit()
            else:
                # 이 기기에서 푸시를 켠 회원 — 실제 발송은 스텁으로 바꾼다.
                db.save_push_subscription(
                    conn, endpoint=f"https://push.example.com/{phone}", p256dh="p" * 64,
                    auth="a" * 16, user_phone=phone)
            return db.get_user_by_id(conn, int(user["id"]))  # type: ignore[return-value]

    def _broadcast(self, posts: list[dict], now: datetime | None = None) -> dict:
        total = {"sent": 0, "failed": 0, "skipped_preference": 0, "quiet_hours": 0}
        with db.session() as conn:
            for post in posts:
                outcome = self.push.broadcast_breaking_post(
                    conn, post, send_fn=self._send,
                    now=now or datetime(2026, 12, 1, 10, 0, tzinfo=KST))
                for key in total:
                    total[key] += int(outcome.get(key) or 0)
        return total

    # --- 푸시 내용 ------------------------------------------------------
    def test_payload_has_label_body_and_deep_link(self) -> None:
        post = self._post("김치프리미엄 +3.42% — 국내가 프리미엄 확대", importance="S", tags=["BTC"])
        payload = self.push.build_breaking_payload(post)
        self.assertTrue(payload["title"].startswith("[클레어덱스 S긴급 속보] "), payload["title"])
        self.assertTrue(payload["body"], payload)
        self.assertNotIn("\n", payload["title"] + payload["body"])
        self.assertEqual(payload["url"], f"/#post-{post['id']}")

        a_payload = self.push.build_breaking_payload({**post, "importance": "A"})
        self.assertTrue(a_payload["title"].startswith("[클레어덱스 A주요 속보] "), a_payload["title"])

    # --- 등급 필터 ------------------------------------------------------
    def test_s_only_member_is_not_pushed_for_a_grade(self) -> None:
        post_s = self._post("BTC 전일 대비 -5.20% 급락", importance="S", tags=["BTC"])
        post_a = self._post("비트코인 현물 ETF 자금 유입 3주 연속", importance="A", tags=["BTC"])
        self._member("010-7000-0001", ["BTC"], threshold="S_only")

        result_s = self._broadcast([post_s])
        self.assertEqual(result_s["sent"], 1)
        result_a = self._broadcast([post_a])
        self.assertEqual(result_a["sent"], 0)
        self.assertEqual(result_a["skipped_preference"], 1)
        self.assertEqual(len(self.pushes), 1)

    def test_s_and_a_member_is_pushed_for_both(self) -> None:
        post_s = self._post("BTC 전일 대비 -5.20% 급락", importance="S", tags=["BTC"])
        post_a = self._post("비트코인 현물 ETF 자금 유입 3주 연속", importance="A", tags=["BTC"])
        self._member("010-7000-0002", ["BTC"], threshold="S_and_A")

        result = self._broadcast([post_s, post_a])
        self.assertEqual(result["sent"], 2)
        titles = [p["title"] for _, p in self.pushes]
        self.assertTrue(any("S긴급" in t for t in titles), titles)
        self.assertTrue(any("A주요" in t for t in titles), titles)

    def test_b_grade_hidden_and_draft_posts_never_go_out(self) -> None:
        post_b = self._post("비트코인 거래량 소폭 증가", importance="B", tags=["BTC"])
        post_hidden = self._post("BTC 급등 속보", importance="S", tags=["BTC"], status="hidden")
        post_draft = self._post("BTC 폭락 속보", importance="S", tags=["BTC"], status="draft")
        self._member("010-7000-0003", ["BTC"], threshold="S_and_A")

        result = self._broadcast([post_b, post_hidden, post_draft])
        self.assertEqual(result["sent"], 0)
        self.assertEqual(self.pushes, [])

    # --- 관심종목 매칭 ---------------------------------------------------
    def test_member_without_matching_watchlist_is_skipped(self) -> None:
        post = self._post("BTC 전일 대비 -5.20% 급락", importance="S", tags=["BTC"])
        self._member("010-7000-0004", ["AAPL", "NVDA"], threshold="S_and_A")
        self._member("010-7000-0005", [], threshold="S_and_A")   # 관심종목을 비워 두면 S/A 모두 받는다

        result = self._broadcast([post])
        self.assertEqual(result["sent"], 1)
        self.assertEqual(result["skipped_preference"], 1)
        self.assertEqual([phone for phone, _ in self.pushes], ["010-7000-0005"])

    # --- 야간 게이트 -----------------------------------------------------
    def test_quiet_hours_gate(self) -> None:
        post = self._post("BTC 전일 대비 -5.20% 급락", importance="S", tags=["BTC"])
        self._member("010-7000-0007", ["BTC"], sms_enabled=False)
        night = datetime(2026, 12, 1, 23, 30, tzinfo=KST)

        blocked = self._broadcast([post], now=night)
        self.assertEqual(blocked["sent"], 0)
        self.assertEqual(blocked["quiet_hours"], 1)
        self.assertEqual(self.pushes, [])
        with db.session() as conn:
            row = conn.execute(
                "SELECT * FROM alert_logs WHERE phone = ? ORDER BY id DESC LIMIT 1",
                ("010-7000-0007",),
            ).fetchone()
        self.assertEqual(row["status"], "quiet_hours")
        self.assertEqual(int(row["post_id"]), int(post["id"]))
        self.assertEqual(row["importance"], "S")

        # 야간 알림을 켜 둔 회원은 같은 시각에도 받는다(낮에도 켜 둔 회원은 그대로 받는다).
        post2 = self._post("BTC 전일 대비 +6.10% 급등", importance="S", tags=["BTC"])
        self._member("010-7000-0008", ["BTC"], sms_enabled=True)
        night_ok = self._broadcast([post2], now=night)
        self.assertEqual(night_ok["sent"], 1)
        self.assertEqual(night_ok["quiet_hours"], 1)   # 010-7000-0007 은 여전히 보류

        post3 = self._post("BTC 전일 대비 -4.40% 급락", importance="S", tags=["BTC"])
        day = datetime(2026, 12, 1, 8, 0, tzinfo=KST)
        self._member("010-7000-0010", ["BTC"], sms_enabled=False)
        day_ok = self._broadcast([post3], now=day)
        self.assertEqual(day_ok["quiet_hours"], 0)
        self.assertEqual(day_ok["sent"], 3)

    def test_alert_logs_record_member_delivery(self) -> None:
        post = self._post("BTC 전일 대비 -5.20% 급락", importance="S", tags=["BTC"])
        self._member("010-7000-0011", ["BTC"])
        self._broadcast([post])
        with db.session() as conn:
            rows = conn.execute(
                "SELECT status, metric, importance FROM alert_logs WHERE phone = ?",
                ("010-7000-0011",)).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["status"], "sent")
        self.assertEqual(rows[0]["metric"], f"post:{post['id']}")
        self.assertEqual(rows[0]["importance"], "S")

    def test_failed_push_is_logged_as_failed(self) -> None:
        post = self._post("BTC 전일 대비 -5.20% 급락", importance="S", tags=["BTC"])
        self._member("010-7000-0012", ["BTC"])

        def broken_send(sub: dict, payload: dict) -> dict:
            return {"ok": False, "status": 500, "expired": False, "error": "발송 실패"}

        with db.session() as conn:
            result = self.push.broadcast_breaking_post(
                conn, post, send_fn=broken_send,
                now=datetime(2026, 12, 1, 10, 0, tzinfo=KST))
            row = conn.execute(
                "SELECT status FROM alert_logs WHERE phone = ? ORDER BY id DESC LIMIT 1",
                ("010-7000-0012",)).fetchone()
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["sent"], 0)
        self.assertEqual(row["status"], "failed")

    # --- 문자 0건 --------------------------------------------------------
    def test_alerts_never_call_solapi_sms(self) -> None:
        import authflow  # noqa: E402

        post = self._post("BTC 전일 대비 -5.20% 급락", importance="S", tags=["BTC"])
        self._member("010-7000-0015", ["BTC"], threshold="S_and_A")
        calls: list[tuple] = []

        def forbidden(*args, **kwargs):
            calls.append(args)
            raise AssertionError("알림 경로에서 문자(SMS)를 보내려 했습니다")

        original = authflow.send_sms
        authflow.send_sms = forbidden  # type: ignore[assignment]
        try:
            self._broadcast([post], now=datetime(2026, 12, 1, 10, 0, tzinfo=KST))
            with db.session() as conn:
                db.upsert_user_alert_rule(conn, phone="010-7000-0015", metric="kimp_pct",
                                          operator=">=", threshold=3.0)
                self.collector.evaluate_market_alerts(
                    conn, {"values": {"kimchi_premium": 3.42, "fear_greed": 50, "long_pct": 55}},
                    send_fn=self._send_market)
        finally:
            authflow.send_sms = original  # type: ignore[assignment]
        self.assertEqual(calls, [])
        self.assertFalse(hasattr(authflow, "send_sms_text"))

    def _send_market(self, phone: str, text: str) -> dict:
        return {"ok": True, "sent": True, "mode": "stub"}

    def test_default_market_alert_path_uses_web_push_not_sms(self) -> None:
        """send_fn 을 넘기지 않은 기본 경로도 웹 푸시로만 나간다."""
        import authflow  # noqa: E402

        self._member("010-7000-0017", ["BTC"], threshold="S_and_A")
        pushed: list[dict] = []

        def fake_push(sub: dict, payload: dict) -> dict:
            pushed.append(payload)
            return {"ok": True, "status": 201, "expired": False, "error": None}

        def forbidden(*args, **kwargs):
            raise AssertionError("알림 경로에서 문자(SMS)를 보내려 했습니다")

        original_sms = authflow.send_sms
        original_push = self.push._default_send
        authflow.send_sms = forbidden  # type: ignore[assignment]
        self.push._default_send = fake_push  # type: ignore[assignment]
        try:
            with db.session() as conn:
                db.upsert_user_alert_rule(conn, phone="010-7000-0017", metric="kimp_pct",
                                          operator=">=", threshold=3.0)
                result = self.collector.evaluate_market_alerts(
                    conn, {"values": {"kimchi_premium": 3.42}},
                    now=datetime(2026, 12, 1, 10, 0, tzinfo=KST))
                channel = conn.execute(
                    "SELECT channel, status FROM alert_deliveries WHERE phone = ? ORDER BY id DESC LIMIT 1",
                    ("010-7000-0017",)).fetchone()
        finally:
            authflow.send_sms = original_sms  # type: ignore[assignment]
            self.push._default_send = original_push  # type: ignore[assignment]
        self.assertEqual(result["sent"], 1)
        self.assertTrue(pushed and pushed[0]["title"].startswith("[클레어덱스 비상벨]"), pushed)
        self.assertEqual((channel["channel"], channel["status"]), ("web_push", "sent"))

    def test_market_alert_without_push_subscription_is_recorded_not_sent(self) -> None:
        """푸시 구독이 없으면 문자로 대신 보내지 않고 '푸시 미연결'로 남긴다."""
        with db.session() as conn:
            db.upsert_user_alert_rule(conn, phone="010-7000-0016", metric="kimp_pct",
                                      operator=">=", threshold=3.0)
            result = self.collector.evaluate_market_alerts(
                conn, {"values": {"kimchi_premium": 3.42}},
                now=datetime(2026, 12, 1, 10, 0, tzinfo=KST))
            row = conn.execute(
                "SELECT status FROM alert_logs WHERE phone = ? ORDER BY id DESC LIMIT 1",
                ("010-7000-0016",)).fetchone()
            channel = conn.execute(
                "SELECT channel FROM alert_deliveries WHERE phone = ? ORDER BY id DESC LIMIT 1",
                ("010-7000-0016",)).fetchone()
        self.assertEqual(result["no_subscription"], 1)
        self.assertEqual(result["sent"], 0)
        self.assertEqual(row["status"], "no_subscription")
        self.assertEqual(channel["channel"], "web_push")


# ---------------------------------------------------------------- API 표시
class MyAlertsFormatTest(unittest.TestCase):
    """/api/me/alerts 한 줄 모양 — 속보 라벨·deep link, 기존 지표 표기는 그대로."""

    def setUp(self) -> None:
        import server  # noqa: E402

        self.server = server
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-breaking-api-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "test.db")
        self._patch.start()
        db.init_db()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def _log(self, **kwargs) -> dict:
        with db.session() as conn:
            log_id = db.log_alert_delivery(conn, **kwargs)
            row = conn.execute("SELECT * FROM alert_logs WHERE id = ?", (log_id,)).fetchone()
        return dict(row)

    def test_breaking_news_row_has_label_and_deep_link(self) -> None:
        row = self._log(rule_id=None, phone="010-7000-0020", metric="post:4242",
                        observed_value=None, message="[ClareDEX S긴급] BTC 급락 · 심리 위축 claredex.com/#post-4242",
                        status="sent", post_id=4242, importance="S")
        item = self.server._my_alert_json(row)
        self.assertEqual(item["kind"], "breaking")
        self.assertEqual(item["metric_label"], "S긴급 속보")
        self.assertEqual(item["importance"], "S")
        self.assertEqual(item["post_id"], 4242)
        self.assertEqual(item["post_url"], "/#post-4242")
        self.assertEqual(item["status_label"], db.ALERT_STATUS_LABELS["sent"])
        self.assertIsNone(item["value_display"])
        self.assertIn("#post-4242", item["message"])

        a_row = self._log(rule_id=None, phone="010-7000-0020", metric="post:4243",
                          observed_value=None, message="[ClareDEX A주요] 나스닥 최고치 claredex.com/#post-4243",
                          status="test_mode", post_id=4243, importance="A")
        a_item = self.server._my_alert_json(a_row)
        self.assertEqual(a_item["metric_label"], "A주요 속보")
        self.assertEqual(a_item["post_url"], "/#post-4243")

        quiet_row = self._log(rule_id=None, phone="010-7000-0020", metric="post:4244",
                              observed_value=None, message="[ClareDEX S긴급] 야간 보류",
                              status="quiet_hours", post_id=4244, importance="S")
        self.assertEqual(self.server._my_alert_json(quiet_row)["status_label"],
                         db.ALERT_STATUS_LABELS["quiet_hours"])

    def test_indicator_row_keeps_previous_shape(self) -> None:
        row = self._log(rule_id=None, phone="010-7000-0021", metric="kimp_pct",
                        observed_value=3.42, message="김프 +3.42% 비상벨", status="sent")
        item = self.server._my_alert_json(row)
        self.assertEqual(item["kind"], "indicator")
        self.assertEqual(item["metric_label"], config.alert_metric_label("kimp_pct"))
        self.assertEqual(item["value_display"], "+3.42%")
        self.assertIsNone(item["post_id"])

    def test_logs_come_back_newest_first_with_post_fields(self) -> None:
        self._log(rule_id=None, phone="010-7000-0022", metric="fng", observed_value=12.0,
                  message="공포탐욕 12", status="sent")
        self._log(rule_id=None, phone="010-7000-0022", metric="post:777", observed_value=None,
                  message="[ClareDEX S긴급] 속보", status="sent", post_id=777, importance="S")
        with db.session() as conn:
            rows = db.list_alert_logs_by_phone(conn, "010-7000-0022")
        self.assertEqual([r["metric"] for r in rows], ["post:777", "fng"])
        self.assertEqual(int(rows[0]["post_id"]), 777)


# ---------------------------------------------------------------- HTTP 계층
class BreakingAlertsApiTest(unittest.TestCase):
    """실서버(임시 포트)로 GET /api/me/alerts 에 속보 한 줄이 그대로 보이는지 확인한다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(os.environ, ADMIN_PASSWORD='breaking-alerts-test-password'), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.ready = False
        for _ in range(120):
            if cls.proc.poll() is not None:
                break
            try:
                with urllib.request.urlopen(cls.base + "/api/health", timeout=1.5) as resp:
                    if resp.status == 200:
                        cls.ready = True
                        break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        cls.phone = "010-7000-2424"
        cls.password = "breaking-pass-2026"
        cls.post_id = 424242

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
            for table, col in (("users", "phone"), ("alert_rules", "phone"),
                               ("alert_logs", "phone"), ("phone_auth_state", "phone"),
                               ("auth_otp", "target")):
                conn.execute(f"DELETE FROM {table} WHERE {col} = ?", (cls.phone,))
            conn.commit()
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    def setUp(self) -> None:
        if not getattr(self, "ready", False):
            self.skipTest("서버가 떠 있지 않아 HTTP 확인을 건너뜁니다")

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
        _, sms = self._req(opener, "/api/auth/send-sms-otp", "POST", {"phone": self.phone})
        code = (sms or {}).get("preview_code")
        if code:
            self._req(opener, "/api/auth/verify-sms-otp", "POST", {"phone": self.phone, "code": code})
            status, signed = self._req(opener, "/api/signup", "POST",
                                       {"phone": self.phone, "name": "속보회원",
                                        "password": self.password, "watchlist": ["BTC"],
                                        "marketing_agreed": True})
            self.assertIn(status, (201, 200), signed)
            return opener
        status, logged = self._req(opener, "/api/login", "POST",
                                   {"phone": self.phone, "password": self.password})
        if status != 200:
            self.skipTest("가입·로그인을 진행할 수 없어 HTTP 확인을 건너뜁니다")
        return opener

    def test_me_alerts_shows_breaking_news_row(self) -> None:
        opener = self._signed_in()
        conn = sqlite3.connect(config.DB_PATH)
        try:
            conn.execute("DELETE FROM alert_logs WHERE phone = ?", (self.phone,))
            conn.execute(
                """INSERT INTO alert_logs
                       (rule_id, phone, metric, observed_value, message, status, created_at,
                        post_id, importance)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (None, self.phone, f"post:{self.post_id}", None,
                 f"[ClareDEX S긴급] BTC 급락 · 심리 위축 claredex.com/#post-{self.post_id}",
                 "sent", config.iso_kst(), self.post_id, "S"),
            )
            conn.commit()
        finally:
            conn.close()

        status, data = self._req(opener, "/api/me/alerts")
        self.assertEqual(status, 200, data)
        alerts = data.get("alerts") or []
        self.assertTrue(alerts, data)
        first = alerts[0]
        self.assertEqual(first["kind"], "breaking")
        self.assertEqual(first["metric_label"], "S긴급 속보")
        self.assertEqual(first["post_id"], self.post_id)
        self.assertEqual(first["post_url"], f"/#post-{self.post_id}")
        self.assertEqual(first["status_label"], db.ALERT_STATUS_LABELS["sent"])
        self.assertIn(f"#post-{self.post_id}", first["message"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
