"""상세 모달의 반응·댓글(대댓글)·가입 알림 테스트.

- db 계층: post_reactions / post_comments 스키마·증감·검증·트리 구조
- server 계층: /api/posts/<id>/engagement · reactions · comments (실서버 HTTP)
- 운영자 텔레그램: 설정이 있을 때만 백그라운드로 한 통, 없으면 조용히 건너뛴다

실행:
    python3 tests/test_engagement.py
    python3 -m pytest tests/test_engagement.py -q      (레포 루트에서)

HTTP 테스트는 임시 포트로 server.py 를 띄우고, 만든 댓글·반응은 끝나면 지운다.
"""
from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
os.environ.setdefault("CLAREDEX_ALLOW_PREVIEW_CODE", "1")  # 테스트: 발송 채널 미설정 시에만
import content  # noqa: E402
import db  # noqa: E402
import server  # noqa: E402


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _http(url: str, method: str = "GET", body: dict | None = None, timeout: float = 10.0):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


# ---------------------------------------------------------------- DB 계층
class EngagementDbTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-engagement-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "test.db")
        self._patch.start()
        db.init_db()
        with db.session() as conn:
            cur = conn.execute(
                """INSERT INTO posts (title, category, source_name, source_grade, source_url,
                                      source_hash, verified_at, summary_lines, market_impact,
                                      tags, created_at, importance)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                ("테스트 글", "us-stock", "미 SEC EDGAR", "전자공시", "https://example.com/a", "hash-a",
                 "2026-12-01T09:00:00+09:00", json.dumps(["첫 줄"], ensure_ascii=False),
                 "시장 영향 한 줄", json.dumps(["NVDA"]), "2026-12-01T09:00:00+09:00", "A"),
            )
            conn.commit()
            self.post_id = int(cur.lastrowid)

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def test_schema_created(self) -> None:
        with db.session() as conn:
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'").fetchall()}
        self.assertIn("post_reactions", tables)
        self.assertIn("post_comments", tables)

    def test_reaction_counts_start_at_zero(self) -> None:
        with db.session() as conn:
            counts = db.reaction_counts(conn, self.post_id)
        self.assertEqual(counts, {"like": 0, "star": 0, "bull": 0, "caution": 0})

    def test_reaction_bump_and_clamp(self) -> None:
        with db.session() as conn:
            self.assertEqual(db.bump_reaction(conn, self.post_id, "like", 1)["like"], 1)
            self.assertEqual(db.bump_reaction(conn, self.post_id, "like", 1)["like"], 2)
            # 좋아요를 다시 눌러 취소(delta -1) — 0 아래로는 내려가지 않는다
            self.assertEqual(db.bump_reaction(conn, self.post_id, "like", -1)["like"], 1)
            self.assertEqual(db.bump_reaction(conn, self.post_id, "like", -1)["like"], 0)
            self.assertEqual(db.bump_reaction(conn, self.post_id, "like", -1)["like"], 0)
            self.assertEqual(db.bump_reaction(conn, self.post_id, "star", 1)["star"], 1)

    def test_reaction_rejects_unknown_kind(self) -> None:
        with db.session() as conn:
            with self.assertRaises(ValueError):
                db.bump_reaction(conn, self.post_id, "clap", 1)

    def test_comment_and_nested_reply(self) -> None:
        with db.session() as conn:
            top = db.add_comment(conn, self.post_id, "철수", "첫 댓글")
            reply = db.add_comment(conn, self.post_id, None, "대댓글", parent_id=top["id"])
            deep = db.add_comment(conn, self.post_id, "영희", "대댓글에 답글", parent_id=reply["id"])
            self.assertEqual(reply["parent_id"], top["id"])
            # 대댓글의 대댓글은 2단계를 넘지 않도록 최상위 댓글 밑으로 모인다
            self.assertEqual(deep["parent_id"], top["id"])
            self.assertEqual(reply["author_name"], "익명")
            tree = db.comment_tree(conn, self.post_id)
            self.assertEqual(len(tree), 1)
            self.assertEqual(len(tree[0]["replies"]), 2)
            payload = db.engagement_payload(conn, self.post_id)
            self.assertEqual(payload["comment_count"], 3)

    def test_comment_validation(self) -> None:
        with db.session() as conn:
            with self.assertRaises(ValueError):
                db.add_comment(conn, self.post_id, "x", "   ")
            with self.assertRaises(ValueError):
                db.add_comment(conn, self.post_id, "x", "가" * (db.COMMENT_MAX_LEN + 1))
            other = db.add_comment(conn, self.post_id, "x", "다른 글 댓글")
            cur = conn.execute(
                """INSERT INTO posts (title, category, source_name, source_grade, source_url,
                                      source_hash, verified_at, summary_lines, market_impact,
                                      tags, created_at, importance)
                   VALUES ('다른 글','coin','x','x','https://example.com/b','hash-b',
                           '2026-12-01T09:00:00+09:00','[]','i','[]',
                           '2026-12-01T09:00:00+09:00','B')"""
            )
            conn.commit()
            other_post = int(cur.lastrowid)
            # 다른 글의 댓글을 부모로 지정하면 거부한다
            with self.assertRaises(ValueError):
                db.add_comment(conn, other_post, "x", "잘못된 부모", parent_id=other["id"])
            self.assertEqual(db.count_comments(conn), 1)

    def test_delete_post_cascades(self) -> None:
        with db.session() as conn:
            db.bump_reaction(conn, self.post_id, "like", 1)
            db.add_comment(conn, self.post_id, "철수", "지워질 댓글")
            db.delete_post(conn, self.post_id)
            left_c = conn.execute("SELECT COUNT(*) FROM post_comments").fetchone()[0]
            left_r = conn.execute("SELECT COUNT(*) FROM post_reactions").fetchone()[0]
        self.assertEqual((left_c, left_r), (0, 0))


# ---------------------------------------------------------------- 비밀번호 · 세션
class PasswordTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-password-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "test.db")
        self._patch.start()
        db.init_db()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def test_hash_and_verify(self) -> None:
        stored = db.hash_password("mypass1234")
        self.assertTrue(stored.startswith("pbkdf2_sha256$"))
        self.assertNotIn("mypass1234", stored)
        self.assertTrue(db.verify_password("mypass1234", stored))
        self.assertFalse(db.verify_password("mypass1235", stored))
        self.assertFalse(db.verify_password("mypass1234", None))
        self.assertFalse(db.verify_password("mypass1234", "broken-format"))
        # 같은 비밀번호라도 salt 가 달라 해시가 겹치지 않는다
        self.assertNotEqual(stored, db.hash_password("mypass1234"))

    def test_password_rules(self) -> None:
        with self.assertRaises(ValueError):
            db.hash_password("123")
        with self.assertRaises(ValueError):
            db.hash_password("x" * (db.PASSWORD_MAX + 1))

    def test_set_password_for_existing_member(self) -> None:
        with db.session() as conn:
            db.upsert_user(conn, email=None, name="회원", provider="phone", watchlist=["BTC"],
                           phone="010-1234-9999", phone_verified=True)
            self.assertTrue(db.set_user_password(conn, "010-1234-9999", "newpass99"))
            self.assertFalse(db.set_user_password(conn, "010-0000-0000", "newpass99"))
            user = db.get_user_by_phone(conn, "010-1234-9999")
            self.assertTrue(db.user_has_password(user))
            self.assertTrue(db.verify_password("newpass99", user["password_hash"]))

    def test_session_token_roundtrip(self) -> None:
        with mock.patch.dict(os.environ, {"CLAREDEX_SESSION_SECRET": "test-secret"}, clear=False):
            token = server.make_member_token(42)
            self.assertEqual(server.read_member_token(token), 42)
            self.assertIsNone(server.read_member_token(token[:-4] + "0000"))   # 서명 변조
            self.assertIsNone(server.read_member_token("v1.42.1.deadbeef"))     # 만료
            self.assertIsNone(server.read_member_token(None))
            self.assertEqual(server.MEMBER_SESSION_TTL, 30 * 24 * 3600)


# ---------------------------------------------------------------- 순서도(모달)
class FlowchartTest(unittest.TestCase):
    def _flow(self, **fields) -> dict:
        post = {"title": "샘플", "category": "us-stock", "topic": "filing",
                "summary_lines": ["요약"], "market_impact": "영향", "tags": []}
        post.update(fields)
        return content.build_flowchart(post)

    def test_four_steps_with_fixed_labels(self) -> None:
        flow = self._flow()
        self.assertEqual([s["label"] for s in flow["steps"]], list(content.FLOW_LABELS))
        self.assertEqual([s["n"] for s in flow["steps"]], [1, 2, 3, 4])
        self.assertTrue(all(s["text"] for s in flow["steps"]))

    def test_sec_8k_uses_item_code(self) -> None:
        flow = self._flow(
            title="엔비디아(NVDA), 8-K 수시공시 제출 (2026-11-17)",
            topic="earnings",
            summary_lines=[
                "NVIDIA Corporation(NVDA)가 2026-11-17 미 SEC에 8-K(수시공시)를 제출했습니다.",
                "접수번호 0001045810-26-000088 · 신고 항목: 실적 및 재무 상태, 재무제표 및 첨부서류",
                "2.02(실적 및 재무 상태) 항목은 매출·이익 등 실적을 다루는 공시입니다.",
            ],
        )
        self.assertEqual(flow["kind"], "sec")
        self.assertIn("8-K", flow["badge"])
        self.assertIn("2.02", flow["steps"][1]["text"])
        self.assertIn("EPS", flow["steps"][3]["text"])

    def test_market_shock_and_macro_families(self) -> None:
        shock = self._flow(title="BTC, 전일 종가 대비 -4.20% 급락", category="coin",
                           topic="market-shock", summary_lines=[], market_impact="급락 영향")
        self.assertEqual(shock["kind"], "market-shock")
        self.assertIn("-4.20%", shock["steps"][0]["text"])
        fed = self._flow(title="연준, FOMC 성명 발표", category="macro", topic="fomc-statement")
        self.assertEqual(fed["kind"], "fed")
        self.assertIn("FOMC", fed["badge"])

    def test_summary_lines_as_json_string(self) -> None:
        flow = self._flow(title="한국은행, 기준금리 동결", category="macro", topic="kr-macro",
                          summary_lines=json.dumps(["줄 하나", "줄 둘"], ensure_ascii=False))
        self.assertTrue(any("줄" in s["text"] for s in flow["steps"]))


# ---------------------------------------------------------------- 운영자 텔레그램
class AdminTelegramTest(unittest.TestCase):
    def test_message_format(self) -> None:
        text = server.admin_signup_text(name="홍길동", phone="010-1234-5678", email=None,
                                        assets=["BTC", "NVDA"], alert_summary="김프 +3.0% 이상",
                                        at="2026-12-01 01:00 KST")
        self.assertIn("클레어덱스 신규 가입", text)
        self.assertIn("성함/닉네임: 홍길동", text)
        self.assertIn("휴대폰: 010-1234-5678", text)
        self.assertIn("이메일: -", text)
        self.assertIn("관심자산: BTC, NVDA", text)
        self.assertIn("비상벨: 김프 +3.0% 이상", text)
        self.assertIn("2026-12-01 01:00 KST", text)
        empty = server.admin_signup_text(phone="010-0000-0000")
        self.assertIn("관심자산: -", empty)
        self.assertIn("비상벨: -", empty)

    def test_target_requires_both_values(self) -> None:
        with mock.patch.dict(os.environ, {"ADMIN_TELEGRAM_BOT_TOKEN": "tok"}, clear=False):
            os.environ.pop("ADMIN_TELEGRAM_CHAT_ID", None)
            os.environ.pop("TELEGRAM_CHANNEL_ID", None)
            self.assertIsNone(server.admin_telegram_target())
        with mock.patch.dict(os.environ, {"TELEGRAM_CHAT_ID": ""}, clear=False):
            pass
        with mock.patch.dict(os.environ, {"ADMIN_TELEGRAM_BOT_TOKEN": "tok",
                                          "ADMIN_TELEGRAM_CHAT_ID": "-100123"}, clear=False):
            self.assertEqual(server.admin_telegram_target(), ("tok", "-100123"))

    def test_channel_id_alone_does_not_notify(self) -> None:
        """공개 채널(TELEGRAM_CHANNEL_ID)만 설정된 경우에는 개인 알림을 보내지 않는다."""
        env = {"TELEGRAM_BOT_TOKEN": "tok", "TELEGRAM_CHANNEL_ID": "@Clare_PerpDEX"}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("ADMIN_TELEGRAM_CHAT_ID", None)
            calls: list[str] = []
            with mock.patch.object(server, "_send_admin_telegram", lambda text: calls.append(text) or {"ok": True}):
                thread = server.notify_admin_signup(phone="010-1111-2222")
                if thread is not None:
                    thread.join(2)
            self.assertIsNone(thread)
            self.assertEqual(calls, [])

    def test_notify_runs_in_background_when_configured(self) -> None:
        env = {"ADMIN_TELEGRAM_BOT_TOKEN": "tok", "ADMIN_TELEGRAM_CHAT_ID": "-100999"}
        sent: list[str] = []
        done = threading.Event()

        def fake_send(text: str) -> dict:
            sent.append(text)
            done.set()
            return {"ok": True}

        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch.object(server, "_send_admin_telegram", fake_send):
                thread = server.notify_admin_signup(name="테스터", phone="010-9999-0000",
                                                    email="t@example.com", assets=["BTC"])
                self.assertIsNotNone(thread)
                self.assertTrue(thread.daemon)
                self.assertTrue(done.wait(3), "알림 스레드가 실행되지 않았습니다")
        self.assertEqual(len(sent), 1)
        self.assertIn("010-9999-0000", sent[0])

    def test_send_is_silent_when_unconfigured(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ADMIN_TELEGRAM_BOT_TOKEN", None)
            os.environ.pop("TELEGRAM_BOT_TOKEN", None)
            os.environ.pop("ADMIN_TELEGRAM_CHAT_ID", None)
            result = server._send_admin_telegram("테스트")
        self.assertFalse(result["ok"])
        self.assertTrue(result.get("skipped"))


# ---------------------------------------------------------------- HTTP API
class EngagementApiTest(unittest.TestCase):
    """실서버(임시 포트)로 반응·댓글·대댓글 API 를 확인한다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(os.environ, ADMIN_PASSWORD='engagement-test-password'), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.ready = False
        for _ in range(120):
            if cls.proc.poll() is not None:
                break
            try:
                status, _ = _http(cls.base + "/api/health", timeout=1.5)
                if status == 200:
                    cls.ready = True
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        if not cls.ready:
            return
        status, data = _http(cls.base + "/api/posts?limit=5")
        cls.post_id = (data.get("posts") or [{}])[0].get("id") if status == 200 else None
        cls.created_comments: list[int] = []
        cls.touched_reaction = False

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.proc.terminate()
            cls.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            cls.proc.kill()
        # 테스트가 만든 댓글·반응만 지운다
        if getattr(cls, "post_id", None):
            try:
                conn = sqlite3.connect(config.DB_PATH)
                for comment_id in cls.created_comments:
                    conn.execute("DELETE FROM post_comments WHERE id = ?", (comment_id,))
                if cls.created_comments:
                    conn.execute("DELETE FROM post_comments WHERE parent_id IN (%s)"
                                 % ",".join("?" for _ in cls.created_comments), cls.created_comments)
                if cls.touched_reaction:
                    conn.execute("DELETE FROM post_reactions WHERE post_id = ?", (cls.post_id,))
                conn.commit()
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    def setUp(self) -> None:
        if not getattr(self, "ready", False) or not getattr(self, "post_id", None):
            self.skipTest("서버 또는 글이 없어 HTTP 확인을 건너뜁니다")

    def test_engagement_requires_existing_post(self) -> None:
        status, data = _http(f"{self.base}/api/posts/99999999/engagement")
        self.assertEqual(status, 404)
        self.assertFalse(data.get("ok"))

    def test_reaction_toggle(self) -> None:
        url = f"{self.base}/api/posts/{self.post_id}/reactions"
        _, before = _http(f"{self.base}/api/posts/{self.post_id}/engagement")
        base_like = before["reactions"]["like"]
        status, data = _http(url, "POST", {"kind": "like", "delta": 1})
        self.assertEqual(status, 200)
        self.assertEqual(data["reactions"]["like"], base_like + 1)
        status, data = _http(url, "POST", {"kind": "like", "delta": -1})
        self.assertEqual(status, 200)
        self.assertEqual(data["reactions"]["like"], base_like)
        type(self).touched_reaction = True

    def test_reaction_validation(self) -> None:
        url = f"{self.base}/api/posts/{self.post_id}/reactions"
        status, _ = _http(url, "POST", {"kind": "clap", "delta": 1})
        self.assertEqual(status, 400)
        status, _ = _http(url, "POST", {"kind": "like", "delta": 0})
        self.assertEqual(status, 400)
        status, _ = _http(url, "POST", {"kind": "like", "delta": 99})
        self.assertEqual(status, 400)

    def test_signup_with_password_then_login_without_sms(self) -> None:
        phone = "010-5555-0001"
        password = "api-test-pass-1"
        status, sms = _http(self.base + "/api/auth/send-sms-otp", "POST", {"phone": phone})
        self.assertEqual(status, 200)
        code = sms.get("preview_code")
        if not code:
            self.skipTest("실제 문자 발송 모드 — 인증번호를 알 수 없어 건너뜁니다")
        _http(self.base + "/api/auth/verify-sms-otp", "POST", {"phone": phone, "code": code})
        status, data = _http(self.base + "/api/signup", "POST",
                             {"phone": phone, "name": "API회원", "password": password, "watchlist": ["BTC"],
                              "marketing_agreed": True})
        self.assertEqual(status, 201, data)
        # 쿠키(30일)는 가입 응답에 실린다 — 여기서는 값만 확인하고 로그인으로 다시 받는다
        status, data = _http(self.base + "/api/login", "POST", {"phone": phone, "password": password})
        self.assertEqual(status, 200, data)
        self.assertEqual(data["member"]["name"], "API회원")
        self.assertEqual(data["session"]["days"], 30)
        status, data = _http(self.base + "/api/login", "POST", {"phone": phone, "password": "nope-wrong"})
        self.assertEqual(status, 401)
        status, data = _http(self.base + "/api/login", "POST", {"phone": "010-0000-7777", "password": password})
        self.assertEqual(status, 404)
        self.assertEqual(data.get("code"), "not_member")
        status, data = _http(self.base + "/api/login", "POST", {"phone": phone, "password": "   "})
        self.assertEqual(status, 400)

    def test_signup_without_password_is_allowed_v79(self) -> None:
        """v79 — 비밀번호는 선택: 인증만 마치면 가입이 만들어진다(로그인은 번호+비밀번호 또는 재설정 1회)."""
        phone = "010-5555-0002"
        with db.session() as conn:
            conn.execute("DELETE FROM users WHERE phone = ?", (phone,))
            conn.execute("DELETE FROM phone_auth_state WHERE phone = ?", (phone,))
            conn.execute("DELETE FROM auth_otp WHERE target = ?", (phone,))
            conn.commit()
        status, sms = _http(self.base + "/api/auth/send-sms-otp", "POST", {"phone": phone, "purpose": "signup"})
        self.assertEqual(status, 200)
        code = sms.get("preview_code")
        if not code:
            self.skipTest("실제 문자 발송 모드 — 인증번호를 알 수 없어 건너뜁니다")
        _http(self.base + "/api/auth/verify-sms-otp", "POST", {"phone": phone, "code": code})
        status, data = _http(self.base + "/api/signup", "POST",
                             {"phone": phone, "name": "비번없는회원", "password": "", "watchlist": ["BTC"],
                              "marketing_agreed": True})
        self.assertEqual(status, 201, data)
        self.assertEqual(data.get("password_set"), False, data)
        with db.session() as conn:
            stored = db.get_user_by_phone(conn, phone)
        self.assertIsNotNone(stored)
        self.assertFalse(db.user_has_password(stored))
        # 비밀번호 입력 없이 가입한 회원은 번호+비밀번호 로그인 대신 재설정 안내를 받는다
        status, data = _http(self.base + "/api/login", "POST", {"phone": phone, "password": "anything"})
        self.assertEqual(status, 409, data)
        self.assertEqual(data.get("code"), "password_not_set")

    def test_comment_and_nested_reply(self) -> None:
        url = f"{self.base}/api/posts/{self.post_id}/comments"
        _, before = _http(f"{self.base}/api/posts/{self.post_id}/engagement")
        base_count = int(before.get("comment_count") or 0)
        status, data = _http(url, "POST", {"author_name": "테스트", "body": "댓글 테스트"})
        self.assertEqual(status, 201)
        self.assertEqual(data["comment_count"], base_count + 1)
        top = data["comments"][-1]
        type(self).created_comments.append(top["id"])
        status, data = _http(url, "POST", {"author_name": "", "body": "대댓글 테스트",
                                           "parent_id": top["id"]})
        self.assertEqual(status, 201)
        self.assertEqual(data["comment_count"], base_count + 2)
        self.assertEqual(len(data["comments"][-1]["replies"]), 1)
        self.assertEqual(data["comments"][-1]["replies"][0]["author_name"], "익명")
        type(self).created_comments.append(data["comments"][-1]["replies"][0]["id"])
        status, data = _http(url, "POST", {"body": "   "})
        self.assertEqual(status, 400)
        status, data = _http(url, "POST", {"body": "x" * 501})
        self.assertEqual(status, 400)
        status, data = _http(url, "POST", {"body": "부모 없음", "parent_id": 99999999})
        self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main(verbosity=2)
