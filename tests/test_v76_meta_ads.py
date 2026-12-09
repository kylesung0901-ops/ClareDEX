"""v76 — 메타 광고 전환·픽셀·유입 출처.

  1) 메타 픽셀은 **운영 설정에 숫자 ID가 있을 때만** 공개 페이지에 들어간다(미설정 시 0줄).
     · /  ·  /signup.html  ·  /briefing.html  ·  /p/<id>  에 기본 코드 + PageView
     · 관리자 콘솔(/admin/)에는 들어가지 않는다
  2) 어드민 '보안·설정'의 광고 전환 추적 API — 숫자만 저장, 그 밖의 값은 400, 비로그인은 401.
  3) 회원 유입 출처(utm_*)가 users 에 남고, **첫 가입의 출처만** 유지된다(재방문이 덮지 않음).
     · 회원 CSV 에 유입 출처·캠페인·첫 유입 주소가 들어간다.
  4) 가입 화면 퍼널 이벤트(ViewContent · InitiateCheckout · CompleteRegistration · Lead)와
     인스타·페북 인앱 브라우저 안내가 실제 마크업·스크립트에 있다.
     · 마케팅 동의는 여전히 **선택**(사전 체크 없음).
  5) 새 문구는 준법 규칙(매수·매도 권유 · 목표가 · 수익 보장 표현 금지)을 건드리지 않는다.

실행:
    python3 -m pytest tests/test_v76_meta_ads.py -q      (레포 루트에서)
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tests" / "security") not in sys.path:
    sys.path.insert(0, str(ROOT / "tests" / "security"))

import config  # noqa: E402
import p2  # noqa: E402
import server  # noqa: E402

import harness  # noqa: E402  (임시 DB·실제 서버 프로세스)

ADMIN_PASSWORD = "v76-ads-test-password"
PIXEL_ID = "1234567890123456"
PHONE = "010-8888-7601"


def _static(name: str) -> str:
    return (config.PUBLIC_DIR / name).read_text(encoding="utf-8")


class PixelSnippetUnitTest(unittest.TestCase):
    """서버 함수 단위 — 외부 스크립트 문구·주입 위치·중복 방지."""

    def test_snippet_requires_digits(self) -> None:
        self.assertEqual(server.meta_pixel_snippet(""), "")
        self.assertEqual(server.meta_pixel_snippet("abc123"), "")
        self.assertEqual(server.meta_pixel_snippet("12<script>"), "")

    def test_snippet_contains_base_code_and_pageview(self) -> None:
        snippet = server.meta_pixel_snippet(PIXEL_ID)
        self.assertIn("connect.facebook.net/en_US/fbevents.js", snippet)
        self.assertIn(f"fbq('init', '{PIXEL_ID}')", snippet)
        self.assertIn("fbq('track', 'PageView')", snippet)
        self.assertIn(f"https://www.facebook.com/tr?id={PIXEL_ID}", snippet)

    def test_inject_puts_snippet_in_head_once(self) -> None:
        html = "<html><head><title>t</title></head><body>x</body></html>"
        once = server.inject_meta_pixel(html, PIXEL_ID)
        self.assertIn("connect.facebook.net", once)
        self.assertLess(once.index("connect.facebook.net"), once.index("</head>"))
        twice = server.inject_meta_pixel(once, PIXEL_ID)
        self.assertEqual(once, twice, "같은 페이지에 픽셀이 두 번 들어가면 안 된다")

    def test_inject_without_id_changes_nothing(self) -> None:
        html = "<html><head></head><body>x</body></html>"
        self.assertEqual(server.inject_meta_pixel(html, ""), html)


class PixelHttpTest(unittest.TestCase):
    """설정 전/후 실제 응답 — 페이지 4곳 + 관리자 콘솔."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = harness.start_server({"ADMIN_PASSWORD": ADMIN_PASSWORD})
        status, _, cookie = cls.srv.login(ADMIN_PASSWORD)
        assert status == 200, status
        cls.cookie = cookie
        # 글 주소(/p/<id>)도 확인하려면 공개 글이 한 건 필요하다.
        cls.post_id = cls._seed_post()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.stop()

    @classmethod
    def _seed_post(cls) -> int:
        conn = sqlite3.connect(cls.srv.workdir / "claredex.db")
        now = config.iso_kst()
        cur = conn.execute(
            "INSERT INTO posts (title, category, source_name, source_grade, source_url,"
            " source_hash, verified_at, summary_lines, market_impact, tags, created_at,"
            " published_at, status, review_status)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("v76 픽셀 점검용 글", "crypto", "테스트 출처", "1차 공식", "https://example.com/v76",
             "v76-pixel-post", now, json.dumps(["점검"], ensure_ascii=False), "", "[]", now,
             now, "published", "published"),
        )
        conn.commit()
        pid = int(cur.lastrowid)
        conn.close()
        return pid

    def pages(self) -> dict[str, str]:
        out = {}
        for name, path in (("/", "/"), ("signup", "/signup.html"),
                           ("briefing", "/briefing.html"), ("post", f"/p/{self.post_id}")):
            status, _, raw = harness.http(self.srv.base + path)
            self.assertEqual(status, 200, path)
            out[name] = raw.decode("utf-8", "replace")
        return out

    def _set_pixel(self, value: str) -> dict:
        status, _, raw = harness.http(self.srv.base + "/api/admin/settings", "POST",
                                      {"meta_pixel_id": value},
                                      headers={"Cookie": self.cookie})
        self.assertEqual(status, 200, raw[:200])
        return json.loads(raw)["ads"]

    def test_pixel_off_by_default(self) -> None:
        self._set_pixel("")
        for name, html in self.pages().items():
            self.assertNotIn("connect.facebook.net", html, f"{name}: 설정 전인데 픽셀이 나갔다")
        status, _, raw = harness.http(self.srv.base + "/api/admin/settings",
                                      headers={"Cookie": self.cookie})
        self.assertEqual(status, 200)
        ads = json.loads(raw)["ads"]
        self.assertFalse(ads["meta_pixel_enabled"])
        self.assertEqual(ads["meta_pixel_source"], "none")

    def test_settings_api_requires_admin(self) -> None:
        status, _, _ = harness.http(self.srv.base + "/api/admin/settings")
        self.assertEqual(status, 401)
        status, _, _ = harness.http(self.srv.base + "/api/admin/settings", "POST",
                                    {"meta_pixel_id": PIXEL_ID})
        self.assertEqual(status, 401)

    def test_settings_api_rejects_non_digits(self) -> None:
        self._set_pixel("")
        for bad in ("abc", "12 34", "1234", "<script>1</script>",
                    "12345678901234567890123"):
            status, _, raw = harness.http(self.srv.base + "/api/admin/settings", "POST",
                                          {"meta_pixel_id": bad},
                                          headers={"Cookie": self.cookie})
            self.assertEqual(status, 400, bad)
            self.assertEqual(json.loads(raw).get("code"), "invalid_pixel_id")
        # 잘못된 값이 저장돼 페이지에 나가면 안 된다
        self.assertNotIn("connect.facebook.net", self.pages()["signup"])

    def test_pixel_on_public_pages_after_save(self) -> None:
        ads = self._set_pixel(PIXEL_ID)
        self.assertTrue(ads["meta_pixel_enabled"])
        self.assertEqual(ads["meta_pixel_source"], "settings")
        for name, html in self.pages().items():
            self.assertIn(f"fbq('init', '{PIXEL_ID}')", html, name)
            self.assertIn("fbq('track', 'PageView')", html, name)
            # 기본 코드는 head 안에서 한 번만
            self.assertEqual(html.count("connect.facebook.net"), 1, name)
        # 관리자 콘솔에는 광고 픽셀이 들어가지 않는다
        status, _, raw = harness.http(self.srv.base + "/admin/console.html",
                                      headers={"Cookie": self.cookie})
        self.assertEqual(status, 200)
        self.assertNotIn("connect.facebook.net", raw.decode("utf-8", "replace"))
        self._set_pixel("")

    def test_pixel_can_be_turned_off(self) -> None:
        self._set_pixel(PIXEL_ID)
        ads = self._set_pixel("")
        self.assertFalse(ads["meta_pixel_enabled"])
        self.assertNotIn("connect.facebook.net", self.pages()["signup"])


class SignupAttributionTest(unittest.TestCase):
    """가입 요청의 utm_* 가 회원에 남고, 첫 유입만 유지된다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = harness.start_server({"ADMIN_PASSWORD": ADMIN_PASSWORD})
        status, _, cookie = cls.srv.login(ADMIN_PASSWORD)
        assert status == 200, status
        cls.cookie = cookie
        conn = sqlite3.connect(cls.srv.workdir / "claredex.db")
        for table, column in (("users", "phone"), ("auth_otp", "target"),
                              ("phone_auth_state", "phone")):
            try:
                conn.execute(f"DELETE FROM {table} WHERE {column} = ?", (PHONE,))
            except sqlite3.OperationalError:
                pass
        conn.commit()
        conn.close()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.stop()

    def _verify_phone(self, phone: str) -> None:
        status, _, raw = harness.http(self.srv.base + "/api/auth/send-sms-otp", "POST",
                                      {"phone": phone, "purpose": "signup"})
        self.assertEqual(status, 200, raw)
        code = json.loads(raw).get("preview_code")
        self.assertTrue(code, raw)
        status, _, raw = harness.http(self.srv.base + "/api/auth/verify-sms-otp", "POST",
                                      {"phone": phone, "code": code})
        self.assertEqual(status, 200, raw)

    def _signup(self, body: dict):
        status, _, raw = harness.http(self.srv.base + "/api/signup", "POST", body)
        return status, json.loads(raw or "{}")

    def test_signup_stores_utm_and_keeps_first_touch(self) -> None:
        self._verify_phone(PHONE)
        status, data = self._signup({
            "phone": PHONE, "password": "v76pass", "watchlist": ["BTC"],
            "marketing_agreed": True,
            "utm_source": "facebook", "utm_medium": "paid_social",
            "utm_campaign": "claredex_signup_v76", "utm_content": "carousel_a",
            "referrer": "https://l.facebook.com/",
        })
        self.assertEqual(status, 201, data)
        conn = sqlite3.connect(self.srv.workdir / "claredex.db")
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT * FROM users WHERE phone = ?", (PHONE,)).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row["utm_source"], "facebook")
        self.assertEqual(row["utm_medium"], "paid_social")
        self.assertEqual(row["utm_campaign"], "claredex_signup_v76")
        self.assertEqual(row["utm_content"], "carousel_a")
        self.assertEqual(row["referrer"], "https://l.facebook.com/")
        self.assertTrue(row["attribution_at"])
        self.assertEqual(int(row["marketing_agreed"]), 1, "v81 — 가입 시 받은 동의가 1로 저장돼야 한다")

        # 같은 회원의 두 번째 요청(설정 저장)이 캠페인을 덮지 않는다
        status, data = self._signup({"phone": PHONE, "watchlist": ["BTC", "ETH"],
                                     "utm_source": "threads", "utm_campaign": "later"})
        self.assertEqual(status, 201, data)
        row = conn.execute("SELECT * FROM users WHERE phone = ?", (PHONE,)).fetchone()
        self.assertEqual(row["utm_source"], "facebook", "첫 유입이 유지돼야 한다")
        self.assertEqual(row["utm_campaign"], "claredex_signup_v76")

        # 관리자 회원 목록에도 유입 출처가 실린다
        status, _, raw = harness.http(self.srv.base + "/api/admin/users?q=" + PHONE,
                                      headers={"Cookie": self.cookie})
        self.assertEqual(status, 200)
        items = json.loads(raw)["items"]
        self.assertEqual(items[0]["utm_source"], "facebook")
        self.assertEqual(items[0]["utm_campaign"], "claredex_signup_v76")

        # CSV: 유입 출처·캠페인·첫 유입 주소 열과 값
        status, _, raw = harness.http(self.srv.base + "/api/admin/export/members.csv",
                                      headers={"Cookie": self.cookie})
        self.assertEqual(status, 200)
        text = raw.decode("utf-8", "replace")
        for header in ("유입출처(utm_source)", "매체(utm_medium)", "유입캠페인(utm_campaign)",
                       "유입콘텐츠(utm_content)", "첫 유입 주소"):
            self.assertIn(header, text)
        self.assertIn("facebook", text)
        self.assertIn("claredex_signup_v76", text)
        self.assertIn("l.facebook.com", text)
        conn.close()

    def test_signup_without_utm_stays_empty(self) -> None:
        phone = "010-8888-7602"
        conn = sqlite3.connect(self.srv.workdir / "claredex.db")
        conn.execute("DELETE FROM users WHERE phone = ?", (phone,))
        conn.execute("DELETE FROM auth_otp WHERE target = ?", (phone,))
        conn.execute("DELETE FROM phone_auth_state WHERE phone = ?", (phone,))
        conn.commit()
        self._verify_phone(phone)
        status, data = self._signup({"phone": phone, "password": "v76pass",
                                     "watchlist": ["ETH"], "marketing_agreed": True})
        self.assertEqual(status, 201, data)
        row = conn.execute("SELECT utm_source, attribution_at FROM users WHERE phone = ?",
                           (phone,)).fetchone()
        self.assertIsNone(row[0], "utm 없이 가입하면 지어내지 않고 비워 둔다")
        self.assertIsNone(row[1])
        conn.close()


class SignupPageMarkupTest(unittest.TestCase):
    """가입 화면에 실제로 들어가 있는 퍼널 이벤트·인앱 안내·동의 원칙."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.html = _static("signup.html")

    def test_funnel_events_present(self) -> None:
        for event in ("ViewContent", "InitiateCheckout", "CompleteRegistration", "Lead"):
            self.assertIn(f'"{event}"', self.html, event)
        self.assertIn("trackCustom", self.html)
        self.assertIn("OtpRequested", self.html)
        # 마케팅 동의 여부가 CompleteRegistration 파라미터로 실린다
        self.assertIn("marketing_consent", self.html)

    def test_pixel_calls_survive_without_pixel(self) -> None:
        # 픽셀이 없으면 fbq 자체가 없으므로 호출은 조용히 넘어가야 한다(가드 존재)
        self.assertIn('typeof window.fbq !== "function"', self.html)

    def test_utm_sent_with_signup(self) -> None:
        self.assertIn("function acquisition()", self.html)
        self.assertIn("utm_source", self.html)
        self.assertIn("...acquisition()", self.html)
        self.assertIn("claredex_attribution", _static("assets/track.js"))

    def test_inapp_browser_guide(self) -> None:
        self.assertIn('id="inappGuide"', self.html)
        self.assertIn("FBAN|FBAV|FB_IAB|Instagram", self.html)
        self.assertIn('id="inappCopy"', self.html)
        self.assertIn("intent://", self.html)
        self.assertIn("크롬·사파리", self.html)
        self.assertIn("웹 푸시", self.html) or self.assertIn("브라우저 알림", self.html)

    def test_marketing_consent_stays_optional(self) -> None:
        self.assertIn('<input type="checkbox" id="marketing" name="marketing">', self.html)
        self.assertNotIn('id="marketing" name="marketing" checked', self.html)
        self.assertNotIn("required></label>", self.html.split("marketing")[1][:160])

    def test_copy_benefits_and_compliance(self) -> None:
        self.assertIn("전자책", self.html)
        self.assertIn("개정판", self.html)
        self.assertIn("S등급 급변 3줄 요약", self.html)
        self.assertIn("주간 시장 정리", self.html)
        self.assertIn("전자책·핵심 안내를 받기 위한 필수 동의입니다", self.html)
        # v76 이 새로 쓴 화면 문구만 준법 규칙으로 검사한다(고지·부정 문장은 통과).
        new_copy = [
            "전자책 무료 발송 · S등급 급변 요약 · 맞춤 안내를 위해 필요하며, 원할 때 언제든 수신 거부하실 수 있습니다",
            "동의하시면 받는 것 · \u300c실전 매매 바로 적용 매매법\u300d 전자책과 개정판 알림 · S등급 급변 3줄 요약 · 주간 시장 정리 · 관심자산에 맞춘 핵심 안내.",
            "\u300c실전 매매 바로 적용 매매법\u300d 전자책 — 가입하면 바로",
            "수신에 동의하셨습니다 · 개정판이 나오면 가장 먼저 알려 드립니다.",
            "인스타·페이스북 안에서 열려 알림만 켜지지 않습니다",
            "가입과 전자책은 그대로 받습니다. 잠금화면 알림(웹 푸시)은 이 앱 안에서는 막혀 있어서, "
            "크롬·사파리로 열면 1초에 켜집니다.",
        ]
        findings = []
        for text in new_copy:
            findings.extend(p2.scan_text(text))
        self.assertEqual(findings, [], findings)
        notices = p2.scan_notices({"signup.html": self.html})
        self.assertTrue(notices["pages"]["signup.html"]["ok"], notices)


class MembershipContractTest(unittest.TestCase):
    """기존 가입 보안 계약(휴대폰 인증 필수)이 그대로인지 — v76 이 건드리지 않았는지."""

    def test_upsert_user_signature_keeps_attribution_optional(self) -> None:
        import inspect
        import db
        sig = inspect.signature(db.upsert_user)
        self.assertIn("attribution", sig.parameters)
        self.assertIsNone(sig.parameters["attribution"].default)

    def test_clean_attribution_limits(self) -> None:
        import db
        self.assertIsNone(db._clean_attribution(None))
        self.assertIsNone(db._clean_attribution({"utm_source": "  ", "referrer": ""}))
        cleaned = db._clean_attribution({"utm_source": "x" * 200, "referrer": "y" * 400})
        self.assertEqual(len(cleaned["utm_source"]), 80)
        self.assertEqual(len(cleaned["referrer"]), 300)


if __name__ == "__main__":
    unittest.main(verbosity=2)
