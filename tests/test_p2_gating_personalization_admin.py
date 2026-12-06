"""P2 — 게이팅 · 개인화(관심종목·아침 8시·내 종목 캘린더) · 어드민(승인 큐·놓친 사건·컴플라이언스).

실행:
    python3 -m pytest tests/test_p2_gating_personalization_admin.py -q      (레포 루트에서)
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import card  # noqa: E402
import config  # noqa: E402
import content  # noqa: E402
import db  # noqa: E402
import p2  # noqa: E402
import server  # noqa: E402

VERIFIED = "2026-12-05T17:50:00+09:00"
HUMAN_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/140.0.0.0 Mobile Safari/537.36")


def _sample_card() -> dict:
    return card.make_card(
        card_type="dart-supply",
        one_line="서한, 1,642.8억 계약 확정 (매출 대비 38.2%)",
        what_happened="서한이 단일판매·공급계약 체결을 공시했습니다.",
        numbers=[
            {"label": "계약금액", "actual": 164_283_791_700, "unit": "원",
             "derived": "매출 대비 38.2%", "source_field": "계약금액 총액(원)"},
            {"label": "최근 매출액", "actual": 430_000_000_000, "unit": "원"},
            {"label": "계약기간", "actual": 15, "unit": "개월"},
        ],
        context=["최근 12개월 같은 유형 공시 2건"],
        history={"basis": "같은 유형 공시 뒤 다음 거래일", "n": 8, "period": "2024~2026",
                 "metric": "다음 거래일 등락", "median": 1.2, "min": -4.1, "max": 6.3,
                 "up": 5, "down": 3, "formula": "(종가/전일 종가-1)*100",
                 "disclaimer": "과거 사례이며 미래를 예측하지 않습니다"},
        affected=[{"symbol": "서한", "name": "서한", "market": "코스닥", "why": "직접"}],
        next_checkpoints=[{"when_kst": "2027-03-02", "what": "납입일"},
                          {"when_kst": "2027-04-16", "what": "신주 상장 예정일"}],
        source={"name": "금감원 DART", "url": "https://dart.fss.or.kr/x", "grade": "1차 공식",
                "published_at": "2026-12-04T16:29:00+09:00", "verified_at": VERIFIED},
        confidence="확정", confidence_reason="원문 표 3개 칸 파싱",
        importance="A", importance_reason="매출 대비 38.2%",
    )


def _post(**extra) -> dict:
    base = dict(title="서한 단일판매ㆍ공급계약체결", category="kr-stock", source_name="금감원 DART",
                source_grade="1차 공식", source_url="https://dart.fss.or.kr/p2",
                source_hash=content.sha256_url("https://dart.fss.or.kr/p2"), verified_at=VERIFIED,
                summary_lines=["서한이 계약을 공시했습니다."], market_impact="확인할 것",
                tags=["서한"], published_at="2026-12-05T03:00:00+09:00", topic="kr-filing",
                importance="A", conclusion="서한, 1,642.8억 계약 확정",
                key_numbers=[], affected_assets=["서한"], created_at=VERIFIED, status="published",
                card=None, card_version=None)
    base.update(extra)
    return base


class GatingTest(unittest.TestCase):
    def test_guest_sees_first_number_only(self) -> None:
        view = p2.gated_card(_sample_card(), p2.GUEST)
        items = view["numbers"]["items"]
        self.assertEqual(len(items), 3)
        self.assertFalse(items[0]["locked"])
        self.assertTrue(items[1]["locked"])
        self.assertTrue(items[2]["locked"])
        self.assertEqual(view["numbers"]["locked_count"], 2)
        self.assertIn("나머지 숫자 2개", view["numbers"]["teaser"])
        self.assertIn("과거 8회 기록", view["numbers"]["teaser"])
        self.assertEqual(view["numbers"]["cta"], "무료로 전체 보기")

    def test_member_sees_everything(self) -> None:
        view = p2.gated_card(_sample_card(), p2.MEMBER)
        self.assertEqual(view["numbers"]["locked_count"], 0)
        self.assertFalse(any(i["locked"] for i in view["numbers"]["items"]))
        self.assertFalse(view["history"]["locked"])
        self.assertEqual(view["history"]["n"], 8)
        self.assertEqual(len(view["next_checkpoints"]["items"]), 2)
        self.assertEqual(view["next_checkpoints"]["calendar_cta"], "내 캘린더에 추가")

    def test_guest_history_and_checkpoints_teasers(self) -> None:
        view = p2.gated_card(_sample_card(), p2.GUEST)
        self.assertTrue(view["history"]["locked"])
        self.assertEqual(view["history"]["teaser"], "과거 8회 기록 있음")
        self.assertIsNone(view["history"].get("median"))
        self.assertEqual(len([i for i in view["next_checkpoints"]["items"] if not i["locked"]]), 1)
        self.assertIn("1개가 더", view["next_checkpoints"]["teaser"])

    def test_recap_gating(self) -> None:
        recap = [{"offset_minutes": 0, "status": "recorded", "btc_usd": 90000},
                 {"offset_minutes": 10, "status": "recorded", "btc_usd": 89000},
                 {"offset_minutes": 60, "status": "recorded", "btc_usd": 88000},
                 {"offset_minutes": 1440, "status": "recorded", "btc_usd": 87000}]
        guest = p2.recap_view(recap, p2.GUEST)
        self.assertEqual([r["offset_minutes"] for r in guest["items"]], [0, 10])
        self.assertEqual(guest["hidden_count"], 2)
        member = p2.recap_view(recap, p2.MEMBER)
        self.assertEqual(len(member["items"]), 4)

    def test_upsell_copy_has_no_directional_claim(self) -> None:
        for text in (p2.watch_upsell("서한", "서한")["body"], p2.change_upsell(-7.2)["body"],
                     p2.event_upsell({"title": "미 CPI", "datetime_kst": "2026-12-10T22:30:00+09:00",
                                      "d_day": "D-1"}, 8)["body"]):
            self.assertFalse(any(word in text for word in ("매수", "매도", "목표가", "호재", "악재")))


class AssetAndRuleTest(unittest.TestCase):
    def test_search_assets_by_name_ticker_and_corp_code(self) -> None:
        self.assertEqual(p2.search_assets("삼성")[0]["symbol"], "삼성전자")
        self.assertEqual(p2.search_assets("005930")[0]["symbol"], "삼성전자")
        self.assertEqual(p2.search_assets("BTC")[0]["symbol"], "BTC")
        extra = p2.search_assets("서한", ["서한"])
        self.assertEqual(extra[0]["symbol"], "서한")

    def test_rule_normalization(self) -> None:
        rule = p2.normalize_rule({"grade_scope": "bad", "delivery_mode": "bad",
                                  "quiet_start": "25:00", "types": ["dart", "dart"]})
        self.assertEqual(rule["grade_scope"], "S_and_A")
        self.assertEqual(rule["delivery_mode"], "instant")
        self.assertEqual(rule["quiet_start"], "22:00")
        self.assertEqual(rule["types"], ["dart", "dart"])


class TempDbCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="claredex-p2-")
        self.db_path = Path(self.tmp.name) / "p2.db"
        self._old_db = config.DB_PATH
        self._old_data = config.DATA_DIR
        config.DB_PATH = self.db_path
        config.DATA_DIR = Path(self.tmp.name)
        db.init_db()

    def tearDown(self) -> None:
        config.DB_PATH = self._old_db
        config.DATA_DIR = self._old_data
        self.tmp.cleanup()


class PersonalizationTest(TempDbCase):
    def _market(self) -> dict:
        return {"ok": True, "values": {"btc_krw": 90_000_000, "eth_krw": 4_100_000, "kimp_pct": 1.8},
                "items": [
                    {"key": "btc_krw", "display": "90,000,000원", "delta": -6.2, "source": "업비트",
                     "as_of": "2026-12-05T08:00:00+09:00"},
                    {"key": "eth_krw", "display": "4,100,000원", "delta": -7.1, "source": "업비트",
                     "as_of": "2026-12-05T08:00:00+09:00"}]}

    def test_personal_morning_briefing_uses_watchlist_only(self) -> None:
        now = config.parse_kst("2026-12-05T08:00:00+09:00")
        with db.session() as conn:
            user = db.upsert_user(conn, email="p2-brief@claredex.test", phone="010-8800-8801",
                                  phone_verified=True, watchlist=["서한"])
            db.insert_post(conn, _post(card=_sample_card(), dedupe_key="p2-brief-1"))
            db.insert_post(conn, _post(title="삼성전자 유상증자", tags=[],
                                       source_url="https://dart.fss.or.kr/other",
                                       source_hash=content.sha256_url("https://dart.fss.or.kr/other"),
                                       dedupe_key="p2-brief-2"))
            payload = p2.personal_briefing(conn, user, market=self._market(), now=now)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["time_kst"], "08:00")
        self.assertEqual(payload["watchlist"], ["서한"])
        self.assertEqual(payload["overnight"]["count"], 1)
        self.assertIn("서한", payload["overnight"]["items"][0]["title"])
        self.assertIn("계약금액", payload["overnight"]["items"][0]["numbers"])
        self.assertTrue(payload["coins"])
        self.assertTrue(payload["briefing_lines"])
        self.assertTrue(any(line.startswith("①") for line in payload["briefing_lines"]))

    def test_my_calendar_and_ics(self) -> None:
        now = config.parse_kst("2026-12-05T08:00:00+09:00")
        with db.session() as conn:
            user = db.upsert_user(conn, email="p2-cal@claredex.test", phone="010-8800-8802",
                                  phone_verified=True, watchlist=["서한"])
            db.insert_post(conn, _post(card=_sample_card(), dedupe_key="p2-cal-1"))
            payload = p2.my_calendar(conn, user, now=now)
            token = db.ensure_calendar_token(conn, int(user["id"]))
        self.assertTrue(payload["ok"])
        dates = {e["date_kst"] for e in payload["events"]}
        self.assertIn("2027-03-02", dates)
        self.assertIn("2027-04-16", dates)
        self.assertIn("token=", payload["subscribe_url"])
        ics = p2.calendar_ics(payload["events"])
        self.assertIn("BEGIN:VCALENDAR", ics)
        self.assertIn("BEGIN:VEVENT", ics)
        self.assertIn("납입일", ics)
        self.assertTrue(token)

    def test_checkpoint_date_parsing(self) -> None:
        self.assertEqual(p2.parse_checkpoint_date("2027년 03월 02일"), "2027-03-02")
        self.assertEqual(p2.parse_checkpoint_date("2027-04-16"), "2027-04-16")
        self.assertIsNone(p2.parse_checkpoint_date("확인 중"))


class ReviewQueueTest(TempDbCase):
    def test_publish_requires_approval_and_edit_history(self) -> None:
        with db.session() as conn:
            post_id, _ = db.insert_post(conn, _post(card=_sample_card(), status="draft",
                                                    dedupe_key="p2-review-1"))
            # 초안 상태에서는 바로 공개할 수 없다.
            with self.assertRaises(ValueError):
                db.set_review_status(conn, post_id, "published")
            row = db.set_review_status(conn, post_id, "review")
            self.assertEqual(row["review_status"], "review")
            row = db.set_review_status(conn, post_id, "approved")
            self.assertEqual(row["review_status"], "approved")
            row = db.set_review_status(conn, post_id, "published")
            self.assertEqual(row["review_status"], "published")
            self.assertEqual(row["status"], "published")

            numbers = [dict(n) for n in row["card"]["numbers"]]
            numbers[0]["display"] = "1,700억원(수정)"
            numbers[0]["derived"] = "매출 대비 38.2%(원문)"
            updated = db.update_card_numbers(conn, post_id, numbers)
            self.assertEqual(updated["card"]["numbers"][0]["display"], "1,700억원(수정)")
            edits = db.list_post_edits(conn, post_id)
        self.assertTrue(edits)
        self.assertEqual(edits[0]["field"], "card.numbers")
        self.assertNotEqual(edits[0]["before_value"][0]["display"],
                            edits[0]["after_value"][0]["display"])
        self.assertTrue(edits[0]["after_value"][0]["display"].startswith("1,700억"))

    def test_queue_counts_and_grade_distribution(self) -> None:
        with db.session() as conn:
            db.insert_post(conn, _post(card=_sample_card(), status="draft", dedupe_key="p2-q-1"))
            db.insert_post(conn, _post(title="두번째 글", source_url="https://dart.fss.or.kr/q2",
                                       source_hash=content.sha256_url("https://dart.fss.or.kr/q2"),
                                       card=_sample_card(), importance="S", dedupe_key="p2-q-2"))
            queued = db.list_review_queue(conn)
            counts = db.review_queue_counts(conn)
            dist = db.grade_distribution(conn, 7)
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]["status"], "draft")
        self.assertEqual(counts["draft"], 1)
        self.assertEqual(dist["period"]["total"], 2)


class MissedEventAndComplianceTest(unittest.TestCase):
    def _now(self) -> datetime:
        return config.parse_kst("2026-12-05T12:00:00+09:00")

    def test_coin_level_without_post_is_flagged(self) -> None:
        market = {"items": [{"key": "btc_krw", "delta": -11.2, "source_url": "https://upbit.com"}]}
        findings = p2.detect_missed_events(posts=[], calendar={"events": []}, market=market,
                                           now=self._now())
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0]["kind"], "coin_move")
        self.assertEqual(findings[0]["severity"], "S")
        self.assertIn("-11.20%", findings[0].get("detail") or findings[0].get("title"))

    def test_coin_level_with_post_is_not_flagged(self) -> None:
        market = {"items": [{"key": "btc_krw", "delta": -5.5}]}
        post = _post(title="BTC -5% 단계 급변", published_at="2026-12-05T11:00:00+09:00")
        findings = p2.detect_missed_events(posts=[post], calendar={"events": []}, market=market,
                                           now=self._now())
        self.assertEqual(findings, [])

    def test_event_result_missing_and_top_cap(self) -> None:
        calendar = {"events": [{"id": "cpi-1", "title": "미 11월 CPI", "datetime_kst": "2026-12-05T11:00:00+09:00",
                                "source_url": "https://bls.gov"}]}
        dart_rows = [{"corp_name": "삼성전자", "report_nm": "유상증자결정", "rcept_dt": "20261205",
                      "rcept_no": "202612050001"}]
        findings = p2.detect_missed_events(posts=[], calendar=calendar, market={"items": []},
                                           now=self._now(), dart_rows=dart_rows)
        kinds = {f["kind"] for f in findings}
        self.assertIn("event_result_missing", kinds)
        self.assertIn("top_cap_filing_missing", kinds)

    def test_compliance_scan_blocks_banned_words_but_not_disclaimers(self) -> None:
        self.assertTrue(p2.scan_text("지금 매수하세요"))
        self.assertTrue(p2.scan_text("목표가 5만원"))
        self.assertFalse(p2.scan_text("매수·매도 권유가 아닙니다. 개별 투자 상담 불가."))
        post = _post(card=_sample_card())
        post["market_impact"] = "지금 매수하세요"
        scan = p2.scan_post(post)
        self.assertTrue(scan["blocked"])
        clean = p2.scan_post(_post(card=_sample_card()))
        self.assertFalse(clean["blocked"])


# ---------------------------------------------------------------- HTTP (실서버)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _request(url: str, method: str = "GET", body: dict | None = None, *, cookie: str = "",
             timeout: float = 15.0):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "*/*", "User-Agent": HUMAN_UA}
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


class HttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="claredex-p2-http-")
        cls.db_path = Path(cls.tmp.name) / "http.db"
        cls.secret = "p2-test-session-secret"
        old = config.DB_PATH
        config.DB_PATH = cls.db_path
        os.environ["CLAREDEX_SESSION_SECRET"] = cls.secret
        try:
            db.init_db()
            with db.session() as conn:
                user = db.upsert_user(conn, email="p2-http@claredex.test", phone="010-8800-9901",
                                      phone_verified=True, watchlist=["서한"])
                cls.user_id = int(user["id"])
                cls.guest_post, _ = db.insert_post(conn, _post(card=_sample_card(),
                                                               dedupe_key="p2-http-post"))
                cls.draft_post, _ = db.insert_post(conn, _post(
                    title="P2 초안 글", source_url="https://dart.fss.or.kr/draft",
                    source_hash=content.sha256_url("https://dart.fss.or.kr/draft"),
                    card=_sample_card(), status="draft", dedupe_key="p2-http-draft"))
        finally:
            config.DB_PATH = old
        cls.cookie = f"claredex_member_session={server.make_member_token(cls.user_id)}"
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ)
        env.update({
            "CLAREDEX_DB_PATH": str(cls.db_path),
            "CLAREDEX_SESSION_SECRET": cls.secret,
            "CLAREDEX_MARKET_CACHE": str(Path(cls.tmp.name) / "market_cache.json"),
            "CLAREDEX_EVENT_REMINDERS": "0",
            "CLAREDEX_ALERT_OPS": "0",
            "CLAREDEX_STATS_FETCH": "0",
            "ADMIN_PASSWORD": "p2-admin-pass",
        })
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env,
        )
        cls.ready = False
        for _ in range(160):
            if cls.proc.poll() is not None:
                break
            try:
                status, _, _ = _request(cls.base + "/api/health", timeout=1.5)
                if status == 200:
                    cls.ready = True
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        cls.admin_cookie = ""
        if cls.ready:
            status, headers, _ = _request(cls.base + "/api/admin/login", "POST",
                                          {"password": "p2-admin-pass"})
            if status == 200:
                cls.admin_cookie = (headers.get("Set-Cookie") or "").split(";")[0]

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.proc.terminate()
            cls.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            cls.proc.kill()
        cls.tmp.cleanup()

    def setUp(self) -> None:
        if not self.ready:
            self.skipTest("테스트 서버가 뜨지 않았습니다")

    def test_api_posts_gates_card_for_guest_and_member(self) -> None:
        status, _, raw = _request(f"{self.base}/api/posts?limit=20")
        self.assertEqual(status, 200)
        data = _json(raw)
        self.assertEqual(data["tier"], "guest")
        item = next(p for p in data["posts"] if int(p["id"]) == int(self.guest_post))
        nums = item["card"]["numbers"]
        self.assertTrue(nums["items"][1]["locked"])
        self.assertIn("나머지 숫자", nums["teaser"])
        self.assertTrue(item["card"]["history"]["locked"])

        status, _, raw = _request(f"{self.base}/api/posts/{self.guest_post}", cookie=self.cookie)
        self.assertEqual(status, 200)
        data = _json(raw)
        self.assertEqual(data["tier"], "member")
        self.assertFalse(any(n["locked"] for n in data["post"]["card"]["numbers"]["items"]))
        self.assertFalse(data["post"]["card"]["history"]["locked"])

    def test_home_preload_does_not_leak_locked_numbers(self) -> None:
        status, _, html = _request(self.base + "/")
        self.assertEqual(status, 200)
        # 비회원 첫 HTML(window.__CLAREDEX_PRELOAD__)에 잠긴 두 번째 숫자 값이 실리지 않는다.
        self.assertNotIn("4,300.0억원", html)
        self.assertIn("gate", html.lower())

    def test_post_page_ssr_gating(self) -> None:
        status, _, html = _request(f"{self.base}/p/{self.guest_post}")
        self.assertEqual(status, 200)
        self.assertIn("gate-blur", html)
        self.assertIn("나머지 숫자", html)
        self.assertIn("과거 8회 기록 있음", html)
        status, _, html2 = _request(f"{self.base}/p/{self.guest_post}", cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertNotIn("나머지 숫자", html2)
        self.assertIn("내 캘린더에 추가", html2)

    def test_member_personalization_endpoints(self) -> None:
        status, _, raw = _request(f"{self.base}/api/briefing/mine")
        self.assertEqual(status, 401)
        status, _, raw = _request(f"{self.base}/api/briefing/mine", cookie=self.cookie)
        self.assertEqual(status, 200)
        data = _json(raw)
        self.assertEqual(data["time_kst"], "08:00")
        self.assertEqual(data["watchlist"], ["서한"])

        status, _, raw = _request(f"{self.base}/api/me/calendar")
        self.assertEqual(status, 401)
        status, _, raw = _request(f"{self.base}/api/me/calendar", cookie=self.cookie)
        self.assertEqual(status, 200)
        cal = _json(raw)
        self.assertTrue(cal["subscribe_url"].startswith("/api/me/calendar.ics?token="))
        status, head, ics = _request(self.base + cal["subscribe_url"])
        self.assertEqual(status, 200)
        self.assertIn("text/calendar", head.get("Content-Type") or "")
        self.assertIn("BEGIN:VCALENDAR", ics)

    def test_watch_toggle_and_rules(self) -> None:
        status, _, _ = _request(f"{self.base}/api/me/watchlist/toggle", "POST",
                                {"symbol": "삼성전자"})
        self.assertEqual(status, 401)
        status, _, raw = _request(f"{self.base}/api/me/watchlist/toggle", "POST",
                                  {"symbol": "삼성전자"}, cookie=self.cookie)
        self.assertEqual(status, 200)
        self.assertTrue(_json(raw)["watched"])
        status, _, raw = _request(f"{self.base}/api/me/watchlist/toggle", "POST",
                                  {"symbol": "삼성전자"}, cookie=self.cookie)
        self.assertFalse(_json(raw)["watched"])

        rules = [{"symbol": "서한", "grade_scope": "S_only", "types": ["dart"],
                  "quiet_start": "23:00", "quiet_end": "06:30", "delivery_mode": "daily_digest"}]
        status, _, raw = _request(f"{self.base}/api/me/watch-rules", "POST", {"rules": rules},
                                  cookie=self.cookie)
        self.assertEqual(status, 200)
        saved = _json(raw)
        self.assertEqual(saved["rules"][0]["grade_scope"], "S_only")
        self.assertEqual(saved["rules"][0]["delivery_mode"], "daily_digest")
        status, _, raw = _request(f"{self.base}/api/me/watch-rules", cookie=self.cookie)
        self.assertEqual(_json(raw)["rules"][0]["quiet_start"], "23:00")

    def test_admin_review_queue_and_publish_gate(self) -> None:
        status, _, raw = _request(f"{self.base}/api/admin/review-queue", cookie=self.admin_cookie)
        self.assertEqual(status, 200)
        data = _json(raw)
        self.assertGreaterEqual(data["counts"]["pending"], 1)
        self.assertTrue(any(int(p["id"]) == int(self.draft_post) for p in data["items"]))

        status, _, raw = _request(f"{self.base}/api/admin/posts/status", "POST",
                                  {"id": self.draft_post, "status": "published"},
                                  cookie=self.admin_cookie)
        self.assertEqual(status, 409)
        self.assertEqual(_json(raw)["code"], "review_required")

        for to in ("review", "approved"):
            status, _, raw = _request(f"{self.base}/api/admin/posts/review", "POST",
                                      {"id": self.draft_post, "to": to}, cookie=self.admin_cookie)
            self.assertEqual(status, 200, raw)
        status, _, raw = _request(f"{self.base}/api/admin/posts/review", "POST",
                                  {"id": self.draft_post, "to": "published"}, cookie=self.admin_cookie)
        self.assertEqual(status, 200, raw)
        self.assertEqual(_json(raw)["review_status"], "published")

        numbers = _sample_card()["numbers"]
        numbers[0]["display"] = "1,642.8억원"
        status, _, raw = _request(f"{self.base}/api/admin/posts/numbers", "POST",
                                  {"id": self.draft_post, "numbers": numbers}, cookie=self.admin_cookie)
        self.assertEqual(status, 200, raw)
        self.assertTrue(_json(raw)["edits"])

    def test_admin_monitors(self) -> None:
        status, _, raw = _request(f"{self.base}/api/admin/grade-distribution",
                                  cookie=self.admin_cookie)
        self.assertEqual(status, 200)
        self.assertIn("period", _json(raw))
        status, _, raw = _request(f"{self.base}/api/admin/missed-events", cookie=self.admin_cookie)
        self.assertEqual(status, 200)
        self.assertIn("findings", _json(raw))
        status, _, raw = _request(f"{self.base}/api/admin/missed-events/scan", "POST", {},
                                  cookie=self.admin_cookie, timeout=40.0)
        self.assertEqual(status, 200)
        self.assertIn("scanned_at", _json(raw))
        status, _, raw = _request(f"{self.base}/api/admin/compliance", cookie=self.admin_cookie)
        self.assertEqual(status, 200)
        self.assertIn("notices", _json(raw))
        status, _, raw = _request(f"{self.base}/api/admin/compliance/scan", "POST",
                                  {"scope": "all"}, cookie=self.admin_cookie)
        self.assertEqual(status, 200)
        self.assertIn("checked", _json(raw))

    def test_assets_search(self) -> None:
        status, _, raw = _request(f"{self.base}/api/assets/search?q=" + urllib.parse.quote("삼성"))
        self.assertEqual(status, 200)
        items = _json(raw)["items"]
        self.assertEqual(items[0]["symbol"], "삼성전자")
        self.assertEqual(items[0]["corp_code"], "00126380")


class StaticMarkupTest(unittest.TestCase):
    def test_gating_and_personalization_markup(self) -> None:
        index = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        for needle in ("detailCard", "renderDetailCard", "unlock_numbers",
                       "click_watch_star", "아침 8시 브리핑", "내 종목 캘린더"):
            self.assertIn(needle, index)
        self.assertIn("남들이 기사로 읽을 때 이미 늦습니다", index)
        post = (config.PUBLIC_DIR / "post.html").read_text(encoding="utf-8")
        self.assertIn("{{WATCH_BLOCK}}", post)
        self.assertIn("click_watch_star", post)
        briefing = (config.PUBLIC_DIR / "briefing.html").read_text(encoding="utf-8")
        for needle in ("myMorningCard", "myCalendarCopy", "내 종목 캘린더", "08:00"):
            self.assertIn(needle, briefing)
        admin = (config.PUBLIC_DIR / "admin" / "console.html").read_text(encoding="utf-8")
        for needle in ("reviewQueuePanel", "gradeDistPanel", "missedEventsPanel", "compliancePanel"):
            self.assertIn(needle, admin)

    def test_dockerfile_copies_all_python_modules(self) -> None:
        dockerfile = (config.BASE_DIR / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY *.py ./", dockerfile)


if __name__ == "__main__":
    unittest.main()
