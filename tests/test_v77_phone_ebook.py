"""v77 — 휴대폰 번호 자동 하이픈 · 전자책 받기 요청 · 운영자 문의 알림.

  1) 휴대폰 번호 입력란(가입 #phone · 로그인 #loginPhone · 재설정 #resetPhone)에 숫자만 넣어도
     010-1234-5678 (10자리 010-123-4567)로 하이픈이 들어간다. 붙여넣기(+82·0082)도 숫자만 뽑고,
     하이픈 바로 뒤에서 백스페이스를 누르면 하이픈이 아니라 그 앞 숫자가 지워진다(커서가 멈추지 않음).
  2) 가입 완료 카드의 전자책은 파일이 없으면 '전자책 받기 요청' 한 번으로 POST /api/leads
     (kind=ebook_request)에 접수된다 — 번호·이름은 가입하며 받은 값을 그대로 쓴다. 중복 클릭은 한 건,
     운영자가 '발송완료'로 바꾸면 같은 번호의 새 요청은 새 건으로 쌓인다. Meta 픽셀 Lead 도 함께 쏜다.
  3) 리드·문의가 접수되면 운영자 기기(admin_push_subscriptions)로 웹 푸시 + 텔레그램(설정 시)이
     나간다. 어드민 /admin/#leads 에는 '이 기기에서 문의 푸시 알림 켜기' 버튼과 전자책 요청 배지·
     발송완료 상태가 있다.

실행:
    python3 -m pytest tests/test_v77_phone_ebook.py -q      (레포 루트에서)
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tests" / "security") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests" / "security"))

import config  # noqa: E402
import db  # noqa: E402
import push_service  # noqa: E402
import server  # noqa: E402

import harness  # noqa: E402  (임시 DB·실제 서버 프로세스)

ADMIN_PASSWORD = "v77-phone-ebook-password"
PHONE = "010-7777-7781"
_LIB_CANDIDATES = (
    "/workspace/.pw-deps/usr/lib/x86_64-linux-gnu",
    "/workspace/.libs/usr/lib/x86_64-linux-gnu",
    str(Path.home() / ".pw-deps/usr/lib/x86_64-linux-gnu"),
)


def _static(name: str) -> str:
    return (config.PUBLIC_DIR / name).read_text(encoding="utf-8")


def _browser_env() -> dict:
    """브라우저 실행에만 LD_LIBRARY_PATH 를 준다 — 서버 서브프로세스 환경은 건드리지 않는다."""
    extra = [p for p in _LIB_CANDIDATES if Path(p).is_dir()]
    env = dict(os.environ)
    if extra:
        cur = env.get("LD_LIBRARY_PATH") or ""
        env["LD_LIBRARY_PATH"] = ":".join(extra + ([cur] if cur else []))
    return env


# --------------------------------------------------------------------------- 1) 마크업·자산
class PhoneFormatAssetTest(unittest.TestCase):
    """phone-format.js 가 실제 화면에 v77 로 실려 있고, 규칙이 코드에 그대로 있다."""

    def test_asset_exists(self) -> None:
        path = config.PUBLIC_DIR / "assets" / "phone-format.js"
        self.assertTrue(path.is_file(), "public/assets/phone-format.js 가 있어야 합니다")
        code = path.read_text(encoding="utf-8")
        self.assertIn("window.ClareDEXPhone", code)
        self.assertIn('input[type="tel"]', code)

    def test_pages_load_script_with_v77(self) -> None:
        for name in ("signup.html", "index.html"):
            html = _static(name)
            self.assertIn('assets/phone-format.js?v=20261214v97', html, name)
            self.assertIn('<script src="assets/phone-format.js', html, name)

    def test_formatting_rules(self) -> None:
        code = (config.PUBLIC_DIR / "assets" / "phone-format.js").read_text(encoding="utf-8")
        # 11자리 → 3-4-4, 10자리 → 3-3-4, 010·+82·0082 처리, 11자리 상한
        self.assertIn("d.length === 11", code)
        self.assertIn("d.length === 10", code)
        self.assertIn('"0082"', code)
        self.assertIn('"82"', code)
        self.assertIn("MAX = 11", code)
        # 하이픈 뒤 백스페이스 — 하이픈 앞 숫자를 함께 지운다
        self.assertIn('e.key !== "Backspace"', code)
        self.assertIn("preventDefault", code)
        # 붙여넣기·자동완성도 input 이벤트로 정리
        self.assertIn('addEventListener("input"', code)
        self.assertIn('addEventListener("blur"', code)

    def test_phone_inputs_have_no_blocking_maxlength(self) -> None:
        signup = _static("signup.html")
        index = _static("index.html")
        for field in ('id="phone"', 'id="loginPhone"', 'id="resetPhone"', 'id="proPhone"'):
            html = signup if field == 'id="phone"' else index
            start = html.find(field)
            self.assertGreater(start, 0, field)
            tag = html[start:html.find(">", start)]
            if "maxlength" in tag:
                value = int(tag.split("maxlength=")[1].split('"')[1].split("'")[1]
                            if "maxlength=\"" not in tag else
                            tag.split('maxlength="')[1].split('"')[0])
                self.assertGreaterEqual(value, 13, f"{field}: 010-1234-5678(13자리)를 받아야 합니다")

    def test_inquiry_contact_is_not_phone_only(self) -> None:
        """문의 연락처는 텔레메일·이메일도 받는 칸 — 자동 하이픈 대상이 아니다(type=text)."""
        html = _static("signup.html")
        start = html.find('id="inquiryContact"')
        self.assertGreater(start, 0)
        tag = html[html.rfind("<input", 0, start):html.find(">", start)]
        self.assertIn('type="text"', tag)


# --------------------------------------------------------------------------- 2) 브라우저 실측
class PhoneFormatBrowserTest(unittest.TestCase):
    """Playwright — 실제로 타이핑·붙여넣기·백스페이스를 눌러 값과 커서를 확인한다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = harness.start_server({"ADMIN_PASSWORD": ADMIN_PASSWORD})
        cls._pw = None
        cls.browser = None
        try:
            from playwright.sync_api import sync_playwright
        except Exception:  # noqa: BLE001
            return
        cls._pw = sync_playwright().start()
        try:
            cls.browser = cls._pw.chromium.launch(env=_browser_env())
        except Exception:  # noqa: BLE001
            cls._pw.stop()
            cls._pw = None
            cls.browser = None

    @classmethod
    def tearDownClass(cls) -> None:
        if getattr(cls, "browser", None) is not None:
            try:
                cls.browser.close()
            except Exception:  # noqa: BLE001
                pass
        if getattr(cls, "_pw", None) is not None:
            try:
                cls._pw.stop()
            except Exception:  # noqa: BLE001
                pass
        srv = getattr(cls, "srv", None)
        if srv is not None:
            srv.stop()

    def setUp(self) -> None:
        if getattr(self, "browser", None) is None:
            self.skipTest("playwright chromium 실행 불가 — 브라우저 실측을 건너뜁니다")
        self.page = self.browser.new_page()

    def tearDown(self) -> None:
        page = getattr(self, "page", None)
        if page is not None:
            try:
                page.close()
            except Exception:  # noqa: BLE001
                pass

    def _value(self, selector: str) -> str:
        return self.page.eval_on_selector(selector, "e => e.value")

    def _open_signup(self) -> None:
        """v93 — 번호 폼은 첫 화면에서 숨겨져 있다. 건너뛰기로 열고 #phone 으로 들어간다."""
        self.page.goto(self.srv.base + "/signup.html", wait_until="load")
        self.page.wait_for_timeout(500)
        if self.page.locator("#sgFormCard").is_hidden():
            self.page.click("#diagSkipBtn")
            self.page.wait_for_selector("#sgFormCard", state="visible", timeout=15000)

    def test_typing_digits_adds_hyphens(self) -> None:
        self._open_signup()
        self.page.click("#phone")
        self.page.keyboard.type("01012345678", delay=8)
        self.assertEqual(self._value("#phone"), "010-1234-5678")

    def test_extra_digits_are_capped_at_11(self) -> None:
        self._open_signup()
        self.page.click("#phone")
        self.page.keyboard.type("010123456789012", delay=5)
        self.assertEqual(self._value("#phone"), "010-1234-5678")

    def test_paste_forms_are_normalized(self) -> None:
        self._open_signup()
        self.page.click("#phone")
        # 붙여넣기와 같은 경로(값 설정 + input 이벤트)
        for raw in ("01012345678", "010-1234-5678", "+82 10-1234-5678", "0082 10 1234 5678"):
            with self.subTest(raw=raw):
                self.page.fill("#phone", raw)
                self.assertEqual(self._value("#phone"), "010-1234-5678")

    def test_ten_digits_use_three_three_four(self) -> None:
        self._open_signup()
        self.page.click("#phone")
        self.page.keyboard.type("0101234567", delay=5)
        self.assertEqual(self._value("#phone"), "010-123-4567")

    def test_backspace_right_after_hyphen_deletes_digit(self) -> None:
        self._open_signup()
        self.page.click("#phone")
        self.page.keyboard.type("0101234", delay=5)
        self.assertEqual(self._value("#phone"), "010-1234")
        # 커서를 첫 하이픈 바로 뒤(010-|1234)에 두고 백스페이스
        self.page.eval_on_selector("#phone", "e => e.setSelectionRange(4, 4)")
        self.page.keyboard.press("Backspace")
        self.assertEqual(self._value("#phone"), "011-234")
        # 이어서 타이핑하면 그대로 이어진다(커서가 멈추지 않는다)
        self.page.keyboard.press("End")
        self.page.keyboard.type("5678", delay=5)
        self.assertEqual(self._value("#phone"), "011-234-5678")

    def test_letters_are_dropped(self) -> None:
        self._open_signup()
        self.page.click("#phone")
        self.page.fill("#phone", "010-1234-5678")
        self.page.keyboard.type("a", delay=5)
        self.assertEqual(self._value("#phone"), "010-1234-5678")

    def test_login_and_reset_fields_are_formatted(self) -> None:
        self.page.goto(self.srv.base + "/", wait_until="load")
        for selector in ("#loginPhone", "#resetPhone"):
            with self.subTest(selector=selector):
                value = self.page.evaluate(
                    """(sel) => {
                        const el = document.querySelector(sel);
                        el.value = '01012345678';
                        el.dispatchEvent(new Event('input', { bubbles: true }));
                        return el.value;
                    }""", selector)
                self.assertEqual(value, "010-1234-5678")


# --------------------------------------------------------------------------- 3) 전자책 요청 API
class EbookRequestHttpTest(unittest.TestCase):
    """임시 DB 서버 — 접수·중복·발송완료·어드민 노출·운영자 알림 API."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = harness.start_server({"ADMIN_PASSWORD": ADMIN_PASSWORD})

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.stop()

    def _cookie(self) -> str:
        status, headers, _ = harness.http(self.srv.base + "/api/admin/login", "POST",
                                          {"password": ADMIN_PASSWORD})
        self.assertEqual(status, 200)
        return (headers.get("Set-Cookie") or "").split(";")[0]

    def _lead_rows(self, phone: str) -> list[dict]:
        conn = sqlite3.connect(self.srv.workdir / "claredex.db")
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute("SELECT * FROM leads WHERE phone = ? ORDER BY id", (phone,)).fetchall()
            return [dict(r) for r in rows]
        finally:
            conn.close()

    def test_ebook_request_requires_phone(self) -> None:
        status, _, raw = harness.http(self.srv.base + "/api/leads", "POST",
                                      {"kind": "ebook_request"})
        self.assertEqual(status, 400)
        self.assertEqual(harness.json_body(raw).get("code"), "phone_required")

    def test_request_dedupes_then_reopens_after_sent(self) -> None:
        status, _, raw = harness.http(self.srv.base + "/api/leads", "POST",
                                      {"kind": "ebook_request", "phone": PHONE,
                                       "cta_id": "signup_ebook_request",
                                       "utm_source": "threads"})
        self.assertEqual(status, 201)
        body = harness.json_body(raw)
        first_id = body["lead"]["id"]
        self.assertFalse(body["duplicate"])
        self.assertIn("순차 발송", body["message"])
        rows = self._lead_rows(PHONE)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "ebook_request")
        self.assertEqual(rows[0]["status"], "waiting")
        self.assertEqual(rows[0]["utm_source"], "threads")

        # 같은 번호로 한 번 더 — 새 행 없이 같은 접수
        status, _, raw = harness.http(self.srv.base + "/api/leads", "POST",
                                      {"kind": "ebook_request", "phone": PHONE})
        body = harness.json_body(raw)
        self.assertTrue(body["duplicate"])
        self.assertEqual(body["lead"]["id"], first_id)
        self.assertEqual(len(self._lead_rows(PHONE)), 1)

        # 운영자가 '발송완료'로 바꾸면 같은 번호도 새 건으로 접수된다
        cookie = self._cookie()
        status, _, raw = harness.http(self.srv.base + f"/api/admin/leads/{first_id}", "PATCH",
                                      {"status": "sent"}, headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        self.assertEqual(harness.json_body(raw)["lead"]["status"], "sent")
        status, _, raw = harness.http(self.srv.base + "/api/leads", "POST",
                                      {"kind": "ebook_request", "phone": PHONE})
        body = harness.json_body(raw)
        self.assertEqual(status, 201)
        self.assertFalse(body["duplicate"])
        self.assertNotEqual(body["lead"]["id"], first_id)
        self.assertEqual(len(self._lead_rows(PHONE)), 2)

    def test_admin_lead_list_shows_ebook_badge(self) -> None:
        # 다른 테스트 순서에 기대지 않게 이 테스트가 직접 한 건 심는다(rate limit 과도 분리).
        conn = sqlite3.connect(self.srv.workdir / "claredex.db")
        conn.row_factory = sqlite3.Row
        try:
            db.add_lead(conn, kind="ebook_request", phone="010-9999-7702",
                        interest="전자책 · 실전 매매 바로 적용 매매법",
                        utm_source="instagram", cta_id="signup_ebook_request",
                        note="「실전 매매 바로 적용 매매법」 전자책 발송 요청")
        finally:
            conn.close()
        cookie = self._cookie()
        status, _, raw = harness.http(self.srv.base + "/api/admin/leads?kind=ebook_request",
                                      headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        data = harness.json_body(raw)
        self.assertTrue(data["items"], "전자책 요청이 목록에 있어야 합니다")
        item = data["items"][0]
        self.assertEqual(item["kind"], "ebook_request")
        self.assertEqual(item["kind_label"], "전자책 요청")
        self.assertEqual(item["phone"], "010-9999-7702")
        self.assertEqual(item["utm_source"], "instagram")
        statuses = {s["key"]: s["label"] for s in data["statuses"]}
        self.assertEqual(statuses.get("sent"), "발송완료")
        kinds = {k["key"]: k["label"] for k in data["kinds"]}
        self.assertEqual(kinds.get("ebook_request"), "전자책 요청")

    def test_admin_endpoints_require_login(self) -> None:
        for path in ("/api/admin/push/status", "/api/admin/leads"):
            with self.subTest(path=path):
                status, _, _ = harness.http(self.srv.base + path)
                self.assertEqual(status, 401, path)
        for path, body in (("/api/admin/push/subscribe", {"endpoint": "x"}),
                           ("/api/admin/push/test", {})):
            with self.subTest(path=path):
                status, _, _ = harness.http(self.srv.base + path, "POST", body)
                self.assertEqual(status, 401, path)

    def test_admin_push_subscribe_and_status(self) -> None:
        cookie = self._cookie()
        status, _, raw = harness.http(self.srv.base + "/api/admin/push/status",
                                      headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        self.assertEqual(harness.json_body(raw).get("active"), 0)

        status, _, raw = harness.http(self.srv.base + "/api/admin/push/subscribe", "POST",
                                      {"endpoint": "bad"}, headers={"Cookie": cookie})
        self.assertEqual(status, 400)

        endpoint = "https://push.example.invalid/v77-test-device-0001"
        status, _, raw = harness.http(self.srv.base + "/api/admin/push/subscribe", "POST",
                                      {"endpoint": endpoint,
                                       "keys": {"p256dh": "B" + "a" * 86, "auth": "b" * 22},
                                       "label": "테스트 PC"},
                                      headers={"Cookie": cookie})
        self.assertEqual(status, 200)
        self.assertEqual(harness.json_body(raw).get("active"), 1)

        status, _, raw = harness.http(self.srv.base + "/api/admin/push/status",
                                      headers={"Cookie": cookie})
        data = harness.json_body(raw)
        self.assertEqual(data.get("active"), 1)
        self.assertTrue(any(str(d.get("tail") or "").endswith("0001") for d in data.get("devices") or []))


# --------------------------------------------------------------------------- 4) 운영자 알림 파이프
class AdminLeadNotifyTest(unittest.TestCase):
    """push_service·server 함수 단위 — 네트워크 없이 발송 대상·본문·실패 처리를 확인한다."""

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        db.init_db(conn)
        return conn

    def test_ebook_payload(self) -> None:
        payload = push_service.build_admin_lead_payload(
            {"id": 11, "kind": "ebook_request", "phone": "010-1234-5678"})
        self.assertEqual(payload["title"], "📩 새 전자책 발송 요청")
        self.assertEqual(payload["body"], "010-****-5678 님이 전자책을 요청했습니다")
        self.assertEqual(payload["url"], "/admin/#leads")
        self.assertIn("11", payload["tag"])

    def test_other_kinds_have_their_own_title(self) -> None:
        inquiry = push_service.build_admin_lead_payload(
            {"id": 1, "kind": "inquiry", "contact": "텔레그램 @test"})
        pro = push_service.build_admin_lead_payload({"id": 2, "kind": "pro_waitlist", "phone": PHONE})
        self.assertIn("문의", inquiry["title"])
        self.assertIn("텔레그램 @test", inquiry["body"])
        self.assertIn("Pro", pro["title"])
        self.assertTrue(all(p["url"] == "/admin/#leads" for p in (inquiry, pro)))

    def test_send_to_admin_subscriptions(self) -> None:
        conn = self._conn()
        db.save_admin_push_subscription(conn, "https://push.example/a", "k1", "a1", label="PC")
        db.save_admin_push_subscription(conn, "https://push.example/b", "k2", "a2", label="폰")
        sent: list[dict] = []

        def fake_send(subscription: dict, payload: dict) -> dict:
            sent.append({"endpoint": subscription.get("endpoint"), "title": payload.get("title")})
            return {"ok": True, "status": 201}

        result = push_service.send_to_admin_subscriptions(
            conn, push_service.build_admin_test_payload(), send_fn=fake_send)
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["sent"], 2)
        self.assertTrue(result["ok"])
        self.assertEqual(len(sent), 2)
        subs = db.list_admin_push_subscriptions(conn, active_only=True)
        self.assertTrue(all(s.get("last_sent_at") for s in subs))

    def test_expired_subscription_is_deactivated(self) -> None:
        conn = self._conn()
        db.save_admin_push_subscription(conn, "https://push.example/gone", "k", "a")

        def expired(subscription: dict, payload: dict) -> dict:
            return {"ok": False, "expired": True, "status": 410}

        result = push_service.send_to_admin_subscriptions(
            conn, push_service.build_admin_test_payload(), send_fn=expired)
        self.assertEqual(result["expired"], 1)
        self.assertFalse(result["ok"])
        self.assertEqual(db.count_admin_push_subscriptions(conn, active_only=True), 0)

    def test_no_subscription_is_reported(self) -> None:
        conn = self._conn()
        result = push_service.send_to_admin_subscriptions(
            conn, push_service.build_admin_test_payload(), send_fn=lambda s, p: {"ok": True})
        self.assertTrue(result["no_subscription"])
        self.assertFalse(result["ok"])

    def test_notify_sends_push_and_telegram(self) -> None:
        calls: dict[str, object] = {}

        @contextmanager
        def fake_session():
            yield self._conn()

        def fake_push(conn, payload):
            calls["push"] = payload
            return {"ok": True, "sent": 1}

        def fake_telegram(text):
            calls["telegram"] = text
            return {"ok": True}

        lead = {"id": 5, "kind": "ebook_request", "phone": PHONE, "status": "waiting",
                "created_at": config.iso_kst(), "utm_source": "threads"}
        with mock.patch.object(db, "session", fake_session), \
                mock.patch.object(push_service, "send_to_admin_subscriptions", fake_push), \
                mock.patch.object(server, "admin_telegram_target", lambda: ("token", "chat")), \
                mock.patch.object(server, "_send_admin_telegram", fake_telegram):
            thread = server.notify_admin_new_lead(lead)
            self.assertIsNotNone(thread)
            thread.join(5)

        self.assertEqual(calls["push"]["title"], "📩 새 전자책 발송 요청")
        self.assertIn("전자책 요청", str(calls["telegram"]))
        self.assertIn("010-****-7781", str(calls["telegram"]))
        self.assertIn("admin/#leads", str(calls["telegram"]))

    def test_notify_without_telegram_does_not_fail(self) -> None:
        @contextmanager
        def fake_session():
            yield self._conn()

        with mock.patch.object(db, "session", fake_session), \
                mock.patch.object(push_service, "send_to_admin_subscriptions",
                                  lambda conn, payload: {"ok": False, "no_subscription": True}), \
                mock.patch.object(server, "admin_telegram_target", lambda: None):
            thread = server.notify_admin_new_lead({"id": 6, "kind": "inquiry", "contact": "@x"})
            thread.join(5)


# --------------------------------------------------------------------------- 5) 문구·배선 확인
class EbookCopyAndWiringTest(unittest.TestCase):
    def test_signup_card_copy_and_request_wiring(self) -> None:
        html = _static("signup.html")
        self.assertIn("전자책 받기 요청", html)
        self.assertIn("가입하신 번호로 담당자가 순차 발송해 드립니다", html)
        self.assertNotIn("등록 대기 중", html)
        self.assertIn('kind: "ebook_request"', html)
        self.assertIn('cta_id: "signup_ebook_request"', html)
        self.assertIn("접수 완료 · 가입하신 번호로 순차 발송해 드립니다", html)
        # Meta 픽셀 — 요청 시 Lead
        self.assertIn('cdxPixel("Lead", { content_name: "전자책 발송 요청"', html)
        # 파일이 있으면 기존 다운로드 동작 유지
        self.assertIn('fetch(EBOOK_SRC, { method: "HEAD", cache: "no-store" })', html)
        self.assertIn("window.open(EBOOK_SRC", html)

    def test_ebook_api_note(self) -> None:
        source = (ROOT / "server.py").read_text(encoding="utf-8")
        self.assertIn("가입하신 번호로 담당자가 순차 발송해 드립니다.", source)
        self.assertNotIn("전자책 파일 등록 대기 중", source)

    def test_leads_trigger_admin_notify(self) -> None:
        source = (ROOT / "server.py").read_text(encoding="utf-8")
        self.assertIn("notify_admin_new_lead(lead", source)
        self.assertIn("/api/admin/push/subscribe", source)
        self.assertIn("/api/admin/push/test", source)
        self.assertIn("find_waiting_lead", source)

    def test_admin_console_has_push_button_and_filters(self) -> None:
        console = _static("admin/console.html")
        self.assertIn('id="leadPushEnable"', console)
        self.assertIn("이 기기에서 문의 푸시 알림 켜기", console)
        self.assertIn('value="ebook_request"', console)
        self.assertIn('value="sent"', console)
        app = _static("admin/app.js")
        self.assertIn("admin/push/subscribe", app)
        self.assertIn("admin/push/status", app)
        self.assertIn("admin/push/test", app)
        self.assertIn("ebook_request: \"전자책 요청\"", app)

    def test_db_lead_kinds_and_statuses(self) -> None:
        self.assertIn("ebook_request", db.LEAD_KINDS)
        self.assertIn("sent", db.LEAD_STATUSES)
        self.assertEqual(db.LEAD_LABELS["ebook_request"], "전자책 요청")
        self.assertEqual(db.LEAD_STATUS_LABELS["sent"], "발송완료")


if __name__ == "__main__":
    unittest.main()
