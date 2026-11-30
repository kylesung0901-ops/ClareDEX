"""S/A등급 속보 자동 발송 엔진(PR #24) 테스트.

- collector: dispatch_breaking_news_alerts — S_only/S_and_A 필터 · 관심종목 매칭(10종) ·
  야간(22:00–07:00 KST) 문자 게이트 · (번호, 글) 중복 차단 · 숨김/초안/B등급 제외 · 실패 기록
- 문자 본문: [ClareDEX S긴급]/[ClareDEX A주요] · 한 통(SMS 90바이트) · 글 바로가기 #post-<id>
- server: GET /api/me/alerts 가 속보를 'S긴급 속보'/'A주요 속보' + deep link 로 돌려준다

실행:
    python3 tests/test_breaking_alerts.py
    python3 -m pytest tests/test_breaking_alerts.py -q      (레포 루트에서)

DB 테스트는 임시 DB 를 쓰고, HTTP 테스트는 임시 포트로 server.py 를 띄운 뒤 만든 회원·이력을 지운다.
"""
from __future__ import annotations

import http.cookiejar
import json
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


# ---------------------------------------------------------------- 발송 엔진
class BreakingDispatchTest(unittest.TestCase):
    def setUp(self) -> None:
        import collector  # noqa: E402

        self.collector = collector
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-breaking-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "test.db")
        self._patch.start()
        db.init_db()
        self.sent: list[tuple[str, str]] = []
        self._hashes = 0

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    # --- 도우미 ---------------------------------------------------------
    def _send(self, phone: str, text: str) -> dict:
        self.sent.append((phone, text))
        return {"ok": True, "sent": True, "mode": "stub", "test_mode": False}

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
            return db.get_user_by_id(conn, int(user["id"]))  # type: ignore[return-value]

    def _dispatch(self, posts: list[dict], now: datetime | None = None) -> dict:
        with db.session() as conn:
            return self.collector.dispatch_breaking_news_alerts(
                conn, posts, send_fn=self._send,
                now=now or datetime(2026, 12, 1, 10, 0, tzinfo=KST),
            )

    # --- 문자 본문 ------------------------------------------------------
    def test_message_fits_one_sms_with_deep_link(self) -> None:
        post = self._post("김치프리미엄 +3.42% — 국내가 프리미엄 확대 (업비트 BTC 1억 4,285만원)",
                          importance="S", tags=["BTC"])
        text = self.collector.format_breaking_alert(post)
        self.assertTrue(text.startswith("[ClareDEX S긴급] "), text)
        self.assertIn(" · ", text)
        self.assertTrue(text.endswith(f"claredex.com/#post-{post['id']}"), text)
        self.assertNotIn("\n", text)
        self.assertLessEqual(_sms_bytes(text), config.BREAKING_ALERT_MAX_BYTES, text)

        a_text = self.collector.format_breaking_alert({**post, "importance": "A"})
        self.assertTrue(a_text.startswith("[ClareDEX A주요] "), a_text)
        self.assertLessEqual(_sms_bytes(a_text), config.BREAKING_ALERT_MAX_BYTES, a_text)

    def test_message_without_conclusion_still_short(self) -> None:
        post = self._post("나스닥 사상 최고치 경신", importance="A", tags=["나스닥"],
                          market_impact="")
        post = {**post, "market_impact": "", "summary_lines": []}
        text = self.collector.format_breaking_alert(post)
        self.assertTrue(text.startswith("[ClareDEX A주요] 나스닥"), text)
        self.assertLessEqual(_sms_bytes(text), config.BREAKING_ALERT_MAX_BYTES, text)

    # --- 등급 필터 ------------------------------------------------------
    def test_s_only_member_is_not_texted_for_a_grade(self) -> None:
        post_s = self._post("BTC 전일 대비 -5.20% 급락", importance="S", tags=["BTC"])
        post_a = self._post("비트코인 현물 ETF 자금 유입 3주 연속", importance="A", tags=["BTC"])
        self._member("010-7000-0001", ["BTC"], threshold="S_only")

        result_s = self._dispatch([post_s])
        self.assertEqual(result_s["sent"], 1)
        self.assertEqual(result_s["skipped_threshold"], 0)

        result_a = self._dispatch([post_a])
        self.assertEqual(result_a["sent"], 0)
        self.assertEqual(result_a["skipped_threshold"], 1)
        self.assertEqual(len(self.sent), 1)

    def test_s_and_a_member_is_texted_for_both(self) -> None:
        post_s = self._post("BTC 전일 대비 -5.20% 급락", importance="S", tags=["BTC"])
        post_a = self._post("비트코인 현물 ETF 자금 유입 3주 연속", importance="A", tags=["BTC"])
        self._member("010-7000-0002", ["BTC"], threshold="S_and_A")

        result = self._dispatch([post_s, post_a])
        self.assertEqual(result["sent"], 2)
        self.assertEqual(len(self.sent), 2)
        self.assertTrue(any("S긴급" in text for _, text in self.sent))
        self.assertTrue(any("A주요" in text for _, text in self.sent))

    def test_b_grade_hidden_and_draft_posts_never_go_out(self) -> None:
        post_b = self._post("비트코인 거래량 소폭 증가", importance="B", tags=["BTC"])
        post_hidden = self._post("BTC 급등 속보", importance="S", tags=["BTC"], status="hidden")
        post_draft = self._post("BTC 폭락 속보", importance="S", tags=["BTC"], status="draft")
        self._member("010-7000-0003", ["BTC"], threshold="S_and_A")

        result = self._dispatch([post_b, post_hidden, post_draft])
        self.assertEqual(result["posts"], 0)
        self.assertEqual(result["sent"], 0)
        self.assertEqual(self.sent, [])

    # --- 관심종목 매칭 ---------------------------------------------------
    def test_canonical_ten_asset_matching(self) -> None:
        cases = [
            ("BTC", {"title": "비트코인 1억 돌파", "tags": ["BTC"]}),
            ("ETH", {"title": "이더리움 업그레이드 완료", "tags": []}),
            ("NVDA", {"title": "엔비디아 실적 발표", "tags": ["NVDA"]}),
            ("AAPL", {"title": "애플 신제품 공개", "tags": []}),
            ("TSLA", {"title": "테슬라 인도량 발표", "tags": ["TSLA"]}),
            ("삼성전자", {"title": "삼성전자 4분기 잠정 실적", "tags": []}),
            ("SK하이닉스", {"title": "하이닉스 HBM 증설", "tags": []}),
            ("나스닥", {"title": "나스닥 사상 최고치", "tags": []}),
            ("코스피", {"title": "코스피 2,800선 회복", "tags": []}),
            ("연준·금리", {"title": "FOMC 회의 결과 발표", "tags": []}),
        ]
        for asset, post in cases:
            hits = db.post_watch_assets(post, config.WATCHLIST_ASSETS)
            self.assertIn(asset, hits, f"{asset} ← {post}")
        # 관계없는 글은 어느 관심자산에도 걸리지 않는다
        self.assertEqual(db.post_watch_assets({"title": "국제 유가 소폭 상승", "tags": ["유가"]},
                                              config.WATCHLIST_ASSETS), [])
        # 회원이 고른 관심자산과의 교집합만 돌려준다
        self.assertEqual(db.post_watch_assets({"title": "나스닥 급등", "tags": []},
                                              ["BTC", "나스닥"]), ["나스닥"])
        # 티커 표기(숫자 코드)도 같은 자산으로 본다
        self.assertEqual(db.post_watch_assets({"title": "005930 공시", "tags": []}, ["삼성전자"]),
                         ["삼성전자"])

    def test_member_without_matching_watchlist_is_skipped(self) -> None:
        post = self._post("BTC 전일 대비 -5.20% 급락", importance="S", tags=["BTC"])
        self._member("010-7000-0004", ["AAPL", "NVDA"], threshold="S_and_A")
        self._member("010-7000-0005", [], threshold="S_and_A")   # 관심종목 없음

        result = self._dispatch([post])
        self.assertEqual(result["sent"], 0)
        self.assertEqual(result["skipped_watchlist"], 2)
        self.assertEqual(self.sent, [])

    def test_suspended_member_is_not_notified(self) -> None:
        post = self._post("BTC 전일 대비 -5.20% 급락", importance="S", tags=["BTC"])
        self._member("010-7000-0006", ["BTC"], status="suspended")
        result = self._dispatch([post])
        self.assertEqual(result["members"], 0)
        self.assertEqual(self.sent, [])

    # --- 야간 게이트 -----------------------------------------------------
    def test_quiet_hours_gate(self) -> None:
        post = self._post("BTC 전일 대비 -5.20% 급락", importance="S", tags=["BTC"])
        self._member("010-7000-0007", ["BTC"], sms_enabled=False)
        night = datetime(2026, 12, 1, 23, 30, tzinfo=KST)

        blocked = self._dispatch([post], now=night)
        self.assertEqual(blocked["sent"], 0)
        self.assertEqual(blocked["quiet_hours"], 1)
        self.assertEqual(self.sent, [])
        with db.session() as conn:
            row = conn.execute(
                "SELECT * FROM alert_logs WHERE phone = ? ORDER BY id DESC LIMIT 1",
                ("010-7000-0007",),
            ).fetchone()
        self.assertEqual(row["status"], "quiet_hours")
        self.assertEqual(int(row["post_id"]), int(post["id"]))
        self.assertEqual(row["importance"], "S")

        # 야간 문자를 켜 둔 회원은 같은 시각에도 받는다(다른 글).
        post2 = self._post("BTC 전일 대비 +6.10% 급등", importance="S", tags=["BTC"])
        self._member("010-7000-0008", ["BTC"], sms_enabled=True)
        self._member("010-7000-0009", ["BTC"], sms_enabled=False)
        night_ok = self._dispatch([post2], now=night)
        self.assertEqual(night_ok["sent"], 1)
        # 앞서 만든 010-7000-0007 도 같은 글에 야간 보류로 기록된다
        self.assertEqual(night_ok["quiet_hours"], 2)
        self.assertEqual([phone for phone, _ in self.sent], ["010-7000-0008"])

        # 낮에는 야간 문자를 꺼 둔 회원도 그대로 받는다
        post3 = self._post("BTC 전일 대비 -4.40% 급락", importance="S", tags=["BTC"])
        day = datetime(2026, 12, 1, 8, 0, tzinfo=KST)
        self._member("010-7000-0010", ["BTC"], sms_enabled=False)
        day_ok = self._dispatch([post3], now=day)
        self.assertEqual(day_ok["quiet_hours"], 0)
        self.assertIn("010-7000-0010", [phone for phone, _ in self.sent])

    # --- 중복 -----------------------------------------------------------
    def test_same_member_is_never_texted_twice_for_one_post(self) -> None:
        post = self._post("BTC 전일 대비 -5.20% 급락", importance="S", tags=["BTC"])
        self._member("010-7000-0011", ["BTC"])
        first = self._dispatch([post])
        second = self._dispatch([post])
        self.assertEqual(first["sent"], 1)
        self.assertEqual(second["sent"], 0)
        self.assertEqual(second["skipped_duplicate"], 1)
        self.assertEqual(len(self.sent), 1)
        with db.session() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM alert_logs WHERE phone = ? AND post_id = ?",
                ("010-7000-0011", int(post["id"])),
            ).fetchone()[0]
        self.assertEqual(count, 1)

    def test_failed_send_is_logged_as_failed(self) -> None:
        post = self._post("BTC 전일 대비 -5.20% 급락", importance="S", tags=["BTC"])
        self._member("010-7000-0012", ["BTC"])

        def broken_send(phone: str, text: str) -> dict:
            return {"ok": False, "sent": False, "error": "발송 실패"}

        with db.session() as conn:
            result = self.collector.dispatch_breaking_news_alerts(
                conn, [post], send_fn=broken_send,
                now=datetime(2026, 12, 1, 10, 0, tzinfo=KST),
            )
            row = conn.execute(
                "SELECT * FROM alert_logs WHERE phone = ? ORDER BY id DESC LIMIT 1",
                ("010-7000-0012",),
            ).fetchone()
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["sent"], 0)
        self.assertEqual(row["status"], "failed")

    def test_test_mode_is_logged_separately(self) -> None:
        post = self._post("BTC 전일 대비 -5.20% 급락", importance="S", tags=["BTC"])
        self._member("010-7000-0013", ["BTC"])

        def unconfigured(phone: str, text: str) -> dict:
            return {"ok": True, "sent": False, "test_mode": True, "mode": "unconfigured"}

        with db.session() as conn:
            result = self.collector.dispatch_breaking_news_alerts(
                conn, [post], send_fn=unconfigured,
                now=datetime(2026, 12, 1, 10, 0, tzinfo=KST),
            )
        self.assertEqual(result["test_mode"], 1)
        self.assertEqual(result["sent"], 0)

    def test_dispatch_uses_stored_post_row(self) -> None:
        """넘긴 dict 가 아니라 저장된 행을 기준으로 판단한다 — 발행 직후 숨긴 글은 나가지 않는다."""
        post = self._post("BTC 전일 대비 -5.20% 급락", importance="S", tags=["BTC"])
        self._member("010-7000-0014", ["BTC"])
        with db.session() as conn:
            conn.execute("UPDATE posts SET status = 'hidden' WHERE id = ?", (post["id"],))
            conn.commit()
        stale = dict(post, status="published")
        result = self._dispatch([stale])
        self.assertEqual(result["posts"], 0)
        self.assertEqual(self.sent, [])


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
            cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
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
                                        "password": self.password, "watchlist": ["BTC"]})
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
