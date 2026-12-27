"""7번(투표 토큰 위조·OTP 요금 폭탄) 재현.

고치기 전: 관점 투표의 1인 1표 키가 요청 본문 token 이라 token 만 바꾸면 몇 표든 던질 수 있었고,
          OTP 발송에는 대상별 제한만 있어 번호를 바꾸면 문자 요금이 그대로 나갔다.
고친 뒤:  투표자는 서버가 서명해 발급한 쿠키로만 식별되고, OTP 발송은 IP·전역·일일 상한이 있다.

실행: python3 tests/security/test_vote_and_otp.py
"""
from __future__ import annotations

import json
import sqlite3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import harness  # noqa: E402

POST_INSERT = """
INSERT INTO posts (title, category, source_name, source_grade, source_url, source_hash,
                   verified_at, summary_lines, market_impact, tags, created_at, importance,
                   status, discussion_question)
VALUES (?, 'us-stock', '테스트 출처', '전자공시', ?, ?, '2026-12-01T09:00:00+09:00', ?,
        '테스트 영향', ?, '2026-12-01T09:00:00+09:00', 'A', 'published', NULL)
"""


def _seed(srv) -> int:
    conn = sqlite3.connect(srv.workdir / "claredex.db")
    cur = conn.execute(POST_INSERT, ("투표 테스트 글", "https://example.com/v", "hash-v",
                                     json.dumps(["요약"], ensure_ascii=False), json.dumps(["BTC"])))
    conn.commit()
    post_id = int(cur.lastrowid)
    conn.close()
    return post_id


class VoteTokenSpoofTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        # v102(2026-12-27) 단방향 정보 제공 기본값에서는 관점 투표가 403 one_way_mode 로 차단된다.
        # 이 보안 회귀 테스트는 투표 코드가 다시 켜질 때를 대비해 서버를 명시적 옵트인
        # (ONE_WAY_MODE=0)으로 띄워 토큰 위조 방어 로직 자체를 계속 검증한다.
        cls.srv = harness.start_server({"ONE_WAY_MODE": "0"})
        cls.post_id = _seed(cls.srv)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.stop()

    def _total(self) -> int:
        _, _, raw = harness.http(self.srv.base + f"/api/posts/{self.post_id}/engagement")
        return int(harness.json_body(raw)["vote"]["total"])

    def test_rotating_body_token_cannot_multiply_votes(self) -> None:
        # 다른 클라이언트처럼 보이게 XFF 를 준다(신뢰 프록시 뒤 IP).
        ip = {"X-Forwarded-For": "198.51.100.11"}
        base = self._total()
        for token in ("a", "b", "c", "d", "e"):
            harness.http(self.srv.base + f"/api/posts/{self.post_id}/votes", "POST",
                         {"choice": "positive", "token": token}, headers=ip)
        self.assertEqual(self._total(), base + 1, "본문 token 회전으로 표가 늘었다")

    def test_reserved_cookie_is_bound_server_side(self) -> None:
        ip = {"X-Forwarded-For": "198.51.100.12"}
        _, headers, _ = harness.http(self.srv.base + f"/api/posts/{self.post_id}/engagement",
                                     headers=ip)
        cookie = (headers.get("Set-Cookie") or "").split(";")[0]
        self.assertIn("claredex_voter=", cookie)
        base = self._total()
        for choice in ("positive", "cautious", "watch", "volatile"):
            harness.http(self.srv.base + f"/api/posts/{self.post_id}/votes", "POST",
                         {"choice": choice, "token": "forged-" + choice},
                         headers={**ip, "Cookie": cookie})
        self.assertEqual(self._total(), base + 1, "같은 쿠키로 여러 표가 생겼다")
        # 쿠키를 지우고 다시 받아도 같은 날·같은 기기에서는 같은 신원이다.
        harness.http(self.srv.base + f"/api/posts/{self.post_id}/votes", "POST",
                     {"choice": "cautious", "token": "another"}, headers=ip)
        self.assertEqual(self._total(), base + 1, "쿠키 삭제로 표를 다시 던질 수 있다")

    def test_forged_cookie_does_not_create_identity(self) -> None:
        ip = {"X-Forwarded-For": "198.51.100.13"}
        base = self._total()
        forged = "v1.deadbeef.00000000000000000000000000000000"
        for _ in range(3):
            harness.http(self.srv.base + f"/api/posts/{self.post_id}/votes", "POST",
                         {"choice": "positive"}, headers={**ip, "Cookie": f"claredex_voter={forged}"})
        self.assertEqual(self._total(), base + 1)


class OtpSendLimitTest(unittest.TestCase):
    def test_ip_limit_blocks_number_rotation(self) -> None:
        srv = harness.start_server({"CLAREDEX_OTP_IP_MAX": "3", "CLAREDEX_OTP_GLOBAL_MAX": "100"})
        try:
            codes = []
            for i in range(6):
                status, _, _ = harness.http(
                    srv.base + "/api/auth/send-sms-otp", "POST",
                    {"phone": f"010-7{i:03d}-0000", "purpose": "signup"})
                codes.append(status)
            self.assertIn(429, codes, f"번호를 바꿔 OTP 를 무제한 발송할 수 있다: {codes}")
            self.assertEqual(codes[:3], [200, 200, 200])
        finally:
            srv.stop()

    def test_global_limit_blocks_ip_rotation(self) -> None:
        srv = harness.start_server({"CLAREDEX_OTP_IP_MAX": "100", "CLAREDEX_OTP_GLOBAL_MAX": "3"})
        try:
            codes = []
            for i in range(8):
                status, _, _ = harness.http(
                    srv.base + "/api/auth/send-sms-otp", "POST",
                    {"phone": f"010-6{i:03d}-0000", "purpose": "signup"},
                    headers={"X-Forwarded-For": f"198.51.100.{i + 1}"})
                codes.append(status)
            self.assertIn(429, codes, f"IP 를 바꿔 전역 상한을 피했다: {codes}")
        finally:
            srv.stop()


if __name__ == "__main__":
    unittest.main(verbosity=2)
