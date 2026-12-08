"""추가 점검 — 보안 헤더·서버 배너·로그 마스킹·CSV 수식 인젝션.

고치기 전: CSP·HSTS·X-Frame-Options·Referrer-Policy·Permissions-Policy 가 전혀 없었고,
          액세스 로그에 token/phone/q 가 그대로, CSV 셀에 `=HYPERLINK(...)` 가 그대로 남았다.
고친 뒤:  모든 응답에 공통 보안 헤더 + Python 버전 숨김, 쿼리 민감값 마스킹,
          수식 문자로 시작하는 CSV 셀은 작은따옴표로 무력화.

실행: python3 tests/security/test_headers_logs_csv.py
"""
from __future__ import annotations

import sqlite3
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness  # noqa: E402

REQUIRED = ("X-Content-Type-Options", "X-Frame-Options", "Referrer-Policy",
            "Permissions-Policy", "Content-Security-Policy-Report-Only")


class HeaderTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = harness.start_server({"ADMIN_PASSWORD": "headers-test-password"})

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.stop()

    def test_common_headers_on_html_and_json(self) -> None:
        for path in ("/", "/api/health", "/api/posts?limit=1"):
            status, headers, _ = harness.http(self.srv.base + path)
            self.assertEqual(status, 200, path)
            for name in REQUIRED:
                self.assertIn(name, headers, f"{path} 에 {name} 없음")
            self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
            self.assertEqual(headers["X-Frame-Options"], "DENY")
            self.assertEqual(headers["Referrer-Policy"], "strict-origin-when-cross-origin")

    def test_static_file_has_nosniff(self) -> None:
        status, headers, _ = harness.http(self.srv.base + "/assets/social.js")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")

    def test_server_banner_hides_python(self) -> None:
        _, headers, _ = harness.http(self.srv.base + "/api/health")
        banner = headers.get("Server") or ""
        self.assertNotIn("Python", banner, banner)
        self.assertNotIn("3.12", banner, banner)

    def test_hsts_only_on_https(self) -> None:
        _, headers, _ = harness.http(self.srv.base + "/api/health")
        self.assertNotIn("Strict-Transport-Security", headers)
        _, headers, _ = harness.http(self.srv.base + "/api/health",
                                     headers={"X-Forwarded-Proto": "https"})
        self.assertIn("Strict-Transport-Security", headers)
        self.assertIn("max-age=", headers["Strict-Transport-Security"])


class LogMaskingTest(unittest.TestCase):
    def test_sensitive_query_values_are_masked(self) -> None:
        srv = harness.start_server(capture_output=True)
        try:
            harness.http(srv.base + "/api/me?phone=010-1234-5678&q=%EB%B9%84%ED%8A%B8")
            harness.http(srv.base + "/api/me/calendar.ics?token=abc123secret")
            deadline = time.time() + 5
            text = ""
            while time.time() < deadline:
                text = "\n".join(srv.log_lines)
                if "phone=[redacted]" in text and "token=[redacted]" in text:
                    break
                time.sleep(0.1)
            self.assertIn("phone=[redacted]", text)
            self.assertNotIn("010-1234-5678", text)
            self.assertIn("token=[redacted]", text)
            self.assertNotIn("abc123secret", text)
            self.assertIn("q=[redacted]", text)
        finally:
            srv.stop()


class CsvInjectionTest(unittest.TestCase):
    def test_cell_escapes_formula(self) -> None:
        import server  # noqa: E402
        self.assertEqual(server._csv_cell("=HYPERLINK(\"http://evil\")"),
                         "\"'=HYPERLINK(\"\"http://evil\"\")\"")
        self.assertTrue(server._csv_cell("+1").startswith("'"))
        self.assertTrue(server._csv_cell("-1").startswith("'"))
        self.assertTrue(server._csv_cell("@sum").startswith("'"))
        self.assertTrue(server._csv_cell("\tcmd").startswith("'"))
        self.assertEqual(server._csv_cell("정상 이름"), "정상 이름")

    def test_admin_export_escapes_member_name(self) -> None:
        srv = harness.start_server({"ADMIN_PASSWORD": "csv-test-password"})
        try:
            conn = sqlite3.connect(srv.workdir / "claredex.db")
            conn.execute(
                "INSERT INTO users (email, name, provider, watchlist, created_at, phone,"
                " phone_verified, marketing_agreed) VALUES (?,?,?,?,?,?,?,?)",
                ("evil@example.com", "=HYPERLINK(\"http://evil.example\")", "phone",
                 "[]", "2026-12-01T09:00:00+09:00", "010-0000-0001", 1, 1))
            conn.commit()
            conn.close()
            status, _, cookie = srv.login("csv-test-password")
            self.assertEqual(status, 200)
            status, _, raw = harness.http(srv.base + "/api/admin/export/members.csv",
                                          headers={"Cookie": cookie})
            self.assertEqual(status, 200)
            text = raw.decode("utf-8", "replace")
            self.assertIn("'=HYPERLINK", text)
            self.assertNotIn("\n=HYPERLINK", text)
        finally:
            srv.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
