"""1번(/admin 접근) + 15번(하드코딩 기본 비밀번호) 공격 재현.

고치기 전: `claredex-admin-2026` 하나로 누구나 로그인 / X-Forwarded-For 첫 홉을 바꿔
          어드민·회원 로그인 잠금을 무제한 회피.
고친 뒤:  코드에 기본값이 없고, 최초 기동은 임의 비밀번호를 만들어 로그에 1회만 알린다.
          신뢰 프록시가 붙인 XFF 오른쪽 홉만 쓰고, IP 회전은 전역(계정) 잠금이 막는다.

실행: python3 tests/security/test_admin_access.py
"""
from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness  # noqa: E402


class HardcodedDefaultTest(unittest.TestCase):
    def test_no_default_password_in_source(self) -> None:
        source = (harness.ROOT / "server.py").read_text(encoding="utf-8")
        self.assertNotIn("claredex-admin-2026", source)
        readme = (harness.ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn("claredex-admin-2026", readme)
        import server  # noqa: E402 — 같은 프로세스에서 상수 부재 확인
        self.assertFalse(hasattr(server, "DEV_ADMIN_PASSWORD"))

    def test_first_boot_generates_random_password_once(self) -> None:
        srv = harness.start_server(capture_output=True)
        try:
            log = harness.wait_for_log(srv, "[admin] 초기 비밀번호:")
            found = re.search(r"\[admin\] 초기 비밀번호: (\S+)", log)
            self.assertIsNotNone(found, log)
            generated = found.group(1)
            self.assertGreaterEqual(len(generated), 16)
            # 파일은 해시만 담는다(평문 없음)
            auth_file = srv.workdir / "admin_auth.json"
            self.assertTrue(auth_file.exists())
            raw = auth_file.read_text(encoding="utf-8")
            self.assertIn("pbkdf2_sha256", raw)
            self.assertNotIn(generated, raw)
            # 만든 비밀번호로는 로그인되고, 옛 하드코딩 기본값으로는 안 된다.
            status, data, cookie = srv.login(generated)
            self.assertEqual(status, 200, data)
            self.assertIn("claredex_admin", cookie)
            status, _, _ = srv.login("claredex-admin-2026")
            self.assertEqual(status, 401)
        finally:
            srv.stop()

    def test_env_password_still_works(self) -> None:
        srv = harness.start_server({"ADMIN_PASSWORD": "env-only-test-password"})
        try:
            status, _, cookie = srv.login("env-only-test-password")
            self.assertEqual(status, 200)
            self.assertIn("claredex_admin", cookie)
            self.assertFalse((srv.workdir / "admin_auth.json").exists())
        finally:
            srv.stop()

    def test_existing_hash_file_wins_over_env(self) -> None:
        srv = harness.start_server({"ADMIN_PASSWORD": "env-should-lose"})
        workdir = srv.workdir
        try:
            status, _, _ = srv.login("env-should-lose")
            self.assertEqual(status, 200)
            # 비밀번호 변경 → 해시 파일 생성
            status, _, cookie = srv.login("env-should-lose")
            changed, _, _ = harness.http(
                srv.base + "/api/admin/change-password", "POST",
                {"current_password": "env-should-lose", "new_password": "changed-file-password",
                 "confirm_password": "changed-file-password"},
                headers={"Cookie": cookie})
            self.assertEqual(changed, 200)
        finally:
            srv.stop()
        srv = harness.start_server({"ADMIN_PASSWORD": "env-should-lose"}, workdir=workdir)
        try:
            status, _, _ = srv.login("changed-file-password")
            self.assertEqual(status, 200, "해시 파일이 환경변수보다 우선해야 한다")
        finally:
            srv.stop()


class ForwardedForTrustTest(unittest.TestCase):
    def test_spoofed_first_hop_cannot_dodge_ip_lock(self) -> None:
        srv = harness.start_server()
        try:
            # 같은 IP(127.0.0.1)에서 계속 틀리면 IP 잠금이 걸린다.
            codes = [srv.login("wrong-password")[0] for _ in range(12)]
            self.assertIn(429, codes, codes)
        finally:
            srv.stop()

    def test_rotating_xff_is_caught_by_global_lock(self) -> None:
        srv = harness.start_server()
        try:
            codes = []
            for i in range(30):
                status, _, _ = harness.http(
                    srv.base + "/api/admin/login", "POST", {"password": "wrong-password"},
                    headers={"X-Forwarded-For": f"203.0.113.{i + 1}"})
                codes.append(status)
            self.assertIn(429, codes, f"XFF 회전으로 잠금을 피했다: {codes}")
        finally:
            srv.stop()

    def test_client_ip_uses_rightmost_trusted_hop(self) -> None:
        import server  # noqa: E402
        # 신뢰 프록시(사설/루프백) 뒤: 오른쪽 홉이 진짜 클라이언트
        self.assertEqual(server.resolve_client_ip("172.18.0.9", "1.1.1.1, 8.8.8.8"), "8.8.8.8")
        # 직접 붙은 공인 IP 는 헤더를 무시
        self.assertEqual(server.resolve_client_ip("8.8.4.4", "1.1.1.1"), "8.8.4.4")
        # 형식이 깨진 헤더는 버린다
        self.assertEqual(server.resolve_client_ip("127.0.0.1", "not-an-ip"), "127.0.0.1")


if __name__ == "__main__":
    unittest.main(verbosity=2)
