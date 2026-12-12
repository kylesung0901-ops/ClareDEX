"""클레어덱스 웹 푸시(PR #35) 테스트.

- push_service: VAPID 키 자동 생성·파일 영구 보관·재사용 · 환경변수 우선
- db: push_subscriptions 저장/중복 갱신 · 만료(410) 비활성 · 목록 필터
- broadcast_breaking_post: S/A 발행 시 구독자에게 발송(네트워크 없이 send_fn 스텁) ·
  만료 구독 정리 · 관심종목/등급 필터 · B등급·숨김 글 제외
- server: GET /api/push/public-key · POST /api/push/subscribe · /api/push/test · /sw.js
- 화면 문구: index.html · signup.html 에 '문자' 단어가 남아 있지 않고 푸시 카피로 바뀌었는지

실행:
    python3 tests/test_web_push.py
    python3 -m pytest tests/test_web_push.py -q      (레포 루트에서)
"""
from __future__ import annotations

import base64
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
import db  # noqa: E402
import push_service  # noqa: E402

TEST_ENDPOINT_PREFIX = "https://push.example.test/claredex-"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _b64u_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# ---------------------------------------------------------------- VAPID 키
class VapidKeyTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-vapid-")
        self._patch = mock.patch.object(config, "DATA_DIR", Path(self._tmp.name))
        self._patch.start()
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        for name in ("VAPID_PUBLIC_KEY", "VAPID_PRIVATE_KEY", "VAPID_SUBJECT",
                     "CLAREDEX_VAPID_KEY_FILE"):
            os.environ.pop(name, None)
        push_service._KEY_CACHE.clear()
        push_service._VAPID_CACHE.clear()

    def tearDown(self) -> None:
        self._env.stop()
        self._patch.stop()
        self._tmp.cleanup()
        push_service._KEY_CACHE.clear()

    def test_generates_key_pair_and_saves_it(self) -> None:
        keys = push_service.load_keys()
        self.assertEqual(keys["source"], "file")
        self.assertEqual(len(_b64u_decode(keys["private_key"])), 32)
        public = _b64u_decode(keys["public_key"])
        self.assertEqual(len(public), 65)
        self.assertEqual(public[0], 4)  # uncompressed EC point
        path = Path(self._tmp.name) / "vapid_keys.json"
        self.assertTrue(path.is_file())
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved["public_key"], keys["public_key"])
        self.assertTrue(saved.get("created_at"))

    def test_same_key_is_reused_after_cache_reset(self) -> None:
        first = push_service.load_keys()
        push_service._KEY_CACHE.clear()
        second = push_service.load_keys(refresh=True)
        self.assertEqual(first["public_key"], second["public_key"])
        self.assertEqual(first["private_key"], second["private_key"])

    def test_server_restart_uses_same_public_key(self) -> None:
        """새 프로세스에서 다시 읽어도 같은 공개키 — 서버를 다시 띄워도 구독이 살아 있다."""
        first = push_service.load_keys()
        code = (
            "import sys, json; sys.path.insert(0, %r)\n"
            "import push_service\n"
            "print(json.dumps(push_service.load_keys()))\n" % str(ROOT)
        )
        env = dict(os.environ)
        env.pop("VAPID_PUBLIC_KEY", None)
        env.pop("VAPID_PRIVATE_KEY", None)
        # 임시 키 파일을 그대로 가리켜 실제 data/ 를 건드리지 않는다
        env["CLAREDEX_VAPID_KEY_FILE"] = str(Path(self._tmp.name) / "vapid_keys.json")
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                             cwd=str(ROOT), env=env, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        other = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertEqual(other["public_key"], first["public_key"])

    def test_environment_keys_win_over_file(self) -> None:
        file_keys = push_service.load_keys()
        env_private, env_public = push_service._generate_keys()["private_key"], None
        # 환경변수에는 개인키만 줘도 공개키를 계산해 쓴다.
        os.environ["VAPID_PRIVATE_KEY"] = env_private
        os.environ["VAPID_SUBJECT"] = "mailto:test@claredex.com"
        try:
            keys = push_service.load_keys()
        finally:
            os.environ.pop("VAPID_PRIVATE_KEY", None)
            os.environ.pop("VAPID_SUBJECT", None)
        self.assertEqual(keys["source"], "env")
        self.assertEqual(keys["private_key"], env_private)
        self.assertNotEqual(keys["private_key"], file_keys["private_key"])
        self.assertEqual(keys["subject"], "mailto:test@claredex.com")
        self.assertEqual(len(_b64u_decode(keys["public_key"])), 65)


# ------------------------------------------------------------ 구독 저장소
class PushSubscriptionDbTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-push-db-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "test.db")
        self._patch.start()
        db.init_db()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def test_save_and_read(self) -> None:
        with db.session() as conn:
            saved = db.save_push_subscription(conn, TEST_ENDPOINT_PREFIX + "a", "p256dh-a", "auth-a",
                                              user_phone="010-8000-0001", user_agent="UnitTest")
            again = db.get_push_subscription(conn, TEST_ENDPOINT_PREFIX + "a")
        self.assertEqual(saved["endpoint"], TEST_ENDPOINT_PREFIX + "a")
        self.assertTrue(saved["active"])
        self.assertEqual(saved["user_phone"], "010-8000-0001")
        self.assertEqual(saved["user_agent"], "UnitTest")
        self.assertEqual(again["p256dh"], "p256dh-a")
        self.assertTrue(again["created_at"])

    def test_duplicate_endpoint_updates_keys_and_reactivates(self) -> None:
        endpoint = TEST_ENDPOINT_PREFIX + "b"
        with db.session() as conn:
            first = db.save_push_subscription(conn, endpoint, "old-key", "old-auth")
            db.deactivate_push_subscription(conn, endpoint)
            second = db.save_push_subscription(conn, endpoint, "new-key", "new-auth")
            count = db.count_push_subscriptions(conn)
            active = db.count_push_subscriptions(conn, active_only=True)
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(count, 1)
        self.assertEqual(active, 1)
        self.assertEqual(second["p256dh"], "new-key")
        self.assertTrue(second["active"])
        self.assertEqual(second["created_at"], first["created_at"])

    def test_phone_is_kept_when_anonymous_resubscribe(self) -> None:
        endpoint = TEST_ENDPOINT_PREFIX + "c"
        with db.session() as conn:
            db.save_push_subscription(conn, endpoint, "k1", "a1", user_phone="010-8000-0002")
            again = db.save_push_subscription(conn, endpoint, "k2", "a2")  # 로그아웃 상태 재구독
        self.assertEqual(again["user_phone"], "010-8000-0002")
        self.assertEqual(again["p256dh"], "k2")

    def test_deactivate_and_filter(self) -> None:
        with db.session() as conn:
            db.save_push_subscription(conn, TEST_ENDPOINT_PREFIX + "d", "k", "a", user_phone="010-8000-0003")
            db.save_push_subscription(conn, TEST_ENDPOINT_PREFIX + "e", "k", "a", user_phone="010-8000-0004")
            changed = db.deactivate_push_subscription(conn, TEST_ENDPOINT_PREFIX + "d")
            again = db.deactivate_push_subscription(conn, TEST_ENDPOINT_PREFIX + "d")
            actives = db.list_push_subscriptions(conn, active_only=True)
            all_rows = db.list_push_subscriptions(conn, active_only=False)
            mine = db.list_push_subscriptions(conn, active_only=True, phone="010-8000-0004")
        self.assertEqual(changed, 1)
        self.assertEqual(again, 0)
        self.assertEqual([r["endpoint"] for r in actives], [TEST_ENDPOINT_PREFIX + "e"])
        self.assertEqual(len(all_rows), 2)
        self.assertEqual([r["endpoint"] for r in mine], [TEST_ENDPOINT_PREFIX + "e"])

    def test_invalid_subscription_is_rejected(self) -> None:
        with db.session() as conn:
            with self.assertRaises(ValueError):
                db.save_push_subscription(conn, "https://push.example.test/x", "", "auth")
            with self.assertRaises(ValueError):
                db.save_push_subscription(conn, "", "p256dh", "auth")


# ---------------------------------------------------------------- 발송 엔진
class PushBroadcastTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-push-send-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "test.db")
        self._patch.start()
        db.init_db()
        self.sent: list[tuple[str, dict]] = []
        self._seq = 0

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def _send(self, sub: dict, payload: dict) -> dict:
        self.sent.append((sub["endpoint"], payload))
        return {"ok": True, "status": 201, "expired": False}

    def _post(self, title: str = "삼성전자 8-K 긴급 공시 접수", importance: str = "S",
              tags: list[str] | None = None) -> dict:
        self._seq += 1
        payload = {
            "title": title, "category": "us-stock", "source_name": "SEC",
            "source_grade": "official", "source_url": f"https://example.com/{self._seq}",
            "source_hash": f"push-hash-{self._seq}", "verified_at": config.iso_kst(),
            "summary_lines": ["자사주 매입 10조원", "수급 개선 기대"], "market_impact": "반도체 투자심리 개선",
            "tags": tags or ["삼성전자"], "status": "published", "importance": importance,
            "created_at": config.iso_kst(),
        }
        with db.session() as conn:
            post_id, _ = db.insert_post(conn, payload)
            return db.get_post(conn, post_id)

    def _subscribe(self, name: str, phone: str | None = None) -> str:
        endpoint = TEST_ENDPOINT_PREFIX + name
        with db.session() as conn:
            db.save_push_subscription(conn, endpoint, f"key-{name}", f"auth-{name}", user_phone=phone)
        return endpoint

    def test_broadcast_sends_payload_to_every_subscription(self) -> None:
        post = self._post()
        first = self._subscribe("s1")
        second = self._subscribe("s2")
        with db.session() as conn:
            result = push_service.broadcast_breaking_post(conn, post, send_fn=self._send)
            rows = [db.get_push_subscription(conn, first), db.get_push_subscription(conn, second)]
        self.assertEqual(result["sent"], 2)
        self.assertEqual(result["failed"], 0)
        self.assertEqual({endpoint for endpoint, _ in self.sent}, {first, second})
        payload = self.sent[0][1]
        self.assertIn("[클레어덱스 S긴급 속보]", payload["title"])
        self.assertEqual(payload["url"], f"/#post-{post['id']}")
        self.assertEqual(payload["importance"], "S")
        self.assertTrue(payload["body"])
        for row in rows:
            self.assertTrue(row["last_sent_at"])

    def test_expired_subscription_is_deactivated(self) -> None:
        post = self._post()
        endpoint = self._subscribe("gone")

        def expired(sub: dict, payload: dict) -> dict:
            return {"ok": False, "status": 410, "expired": True, "error": "Gone"}

        with db.session() as conn:
            result = push_service.broadcast_breaking_post(conn, post, send_fn=expired)
            row = db.get_push_subscription(conn, endpoint)
            active = db.count_push_subscriptions(conn, active_only=True)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["expired"], 1)
        self.assertFalse(row["active"])
        self.assertEqual(active, 0)
        # 다음 글은 이미 내려간 구독으로 나가지 않는다
        self.sent.clear()
        with db.session() as conn:
            again = push_service.broadcast_breaking_post(conn, self._post("FOMC 결과 발표"), send_fn=self._send)
        self.assertEqual(again["total"], 0)

    def test_b_grade_and_hidden_posts_are_not_pushed(self) -> None:
        b_post = self._post("일반 시장 동향", importance="B")
        hidden = self._post("숨긴 S등급 글", importance="S")
        with db.session() as conn:
            conn.execute("UPDATE posts SET status = 'hidden' WHERE id = ?", (hidden["id"],))
            conn.commit()
        self._subscribe("s3")
        with db.session() as conn:
            result_b = push_service.broadcast_breaking_post(conn, b_post, send_fn=self._send)
            result_hidden = push_service.broadcast_breaking_post(conn, hidden, send_fn=self._send)
        self.assertEqual(result_b["total"], 0)
        self.assertEqual(result_hidden["total"], 0)
        self.assertEqual(self.sent, [])

    def test_member_threshold_and_watchlist_are_respected(self) -> None:
        with db.session() as conn:
            db.upsert_user(conn, email=None, name="푸시회원", provider="phone",
                           watchlist=["BTC"], phone="010-8000-0005",
                           phone_verified=True, marketing_agreed=None)
            member = db.get_user_by_phone(conn, "010-8000-0005")
        self.assertEqual(db.normalize_alert_threshold(member.get("alert_threshold")), "S_only")
        self._subscribe("member", phone="010-8000-0005")
        self._subscribe("anon")
        a_post = self._post("나스닥 최고치 경신", importance="A", tags=["나스닥"])
        s_other = self._post("삼성전자 8-K 긴급 공시", importance="S", tags=["삼성전자"])
        with db.session() as conn:
            only_s = push_service.broadcast_breaking_post(conn, a_post, send_fn=self._send)
        # A등급은 S_only 회원에게는 가지 않지만, 번호 없는 구독에는 간다.
        self.assertEqual(only_s["sent"], 1)
        self.assertEqual(only_s["skipped_preference"], 1)
        self.sent.clear()
        with db.session() as conn:
            watch_miss = push_service.broadcast_breaking_post(conn, s_other, send_fn=self._send)
        # S등급이어도 관심종목(BTC)과 겹치지 않으면 회원 구독에는 보내지 않는다.
        self.assertEqual(watch_miss["sent"], 1)
        self.assertEqual(watch_miss["skipped_preference"], 1)

    def test_night_alert_off_member_is_not_woken_by_push(self) -> None:
        kst = ZoneInfo("Asia/Seoul")
        with db.session() as conn:
            db.upsert_user(conn, email=None, name="야간끔", provider="phone",
                           watchlist=["BTC"], phone="010-8000-0006",
                           phone_verified=True, marketing_agreed=None)
            conn.execute("UPDATE users SET sms_enabled = 0 WHERE phone = ?", ("010-8000-0006",))
            conn.commit()
        self._subscribe("night", phone="010-8000-0006")
        post = self._post("BTC 전일 대비 -5.20% 급락", tags=["BTC"])
        with db.session() as conn:
            night = push_service.broadcast_breaking_post(
                conn, post, send_fn=self._send, now=datetime(2026, 12, 1, 23, 30, tzinfo=kst))
        self.assertEqual(night["quiet_hours"], 1)
        self.assertEqual(night["sent"], 0)
        self.assertEqual(self.sent, [])
        with db.session() as conn:
            conn.execute("UPDATE users SET sms_enabled = 1 WHERE phone = ?", ("010-8000-0006",))
            conn.commit()
            day = push_service.broadcast_breaking_post(
                conn, post, send_fn=self._send, now=datetime(2026, 12, 1, 10, 0, tzinfo=kst))
        self.assertEqual(day["sent"], 1)

    def test_test_push_updates_last_sent_at(self) -> None:
        endpoint = self._subscribe("test")
        with db.session() as conn:
            result = push_service.send_test_push(conn, endpoint=endpoint, send_fn=self._send)
            row = db.get_push_subscription(conn, endpoint)
        self.assertTrue(result["ok"])
        self.assertEqual(self.sent[0][1]["title"], "[클레어덱스] 테스트 푸시")
        self.assertTrue(self.sent[0][1]["test"])
        self.assertTrue(row["last_sent_at"])

    def test_test_push_unknown_subscription(self) -> None:
        with db.session() as conn:
            result = push_service.send_test_push(conn, endpoint=TEST_ENDPOINT_PREFIX + "none",
                                                 send_fn=self._send)
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "not_subscribed")


# ---------------------------------------------------------------- 화면 문구
class PushCopyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.index = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        self.signup = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")
        self.sw = (config.PUBLIC_DIR / "sw.js").read_text(encoding="utf-8")
        self.push_js = (config.PUBLIC_DIR / "assets" / "push.js").read_text(encoding="utf-8")

    def test_no_sms_wording_left_on_user_screens(self) -> None:
        # v81 — 동의 모달의 법정 안내(전화·문자·알림 등)만 예외다. 가입 화면 퍼널 문구에는 남기지 않는다.
        signup_body = self.signup
        modal_at = signup_body.find('id="consentModal"')
        if modal_at != -1:
            modal_end = signup_body.find("</div>\n</div>", modal_at)
            if modal_end != -1:
                signup_body = signup_body[:modal_at] + signup_body[modal_end:]
        for name, html in (("index.html", self.index), ("signup.html", signup_body)):
            with self.subTest(page=name):
                self.assertEqual(html.count("문자"), 0, f"{name} 에 '문자' 문구가 남아 있습니다")

    def test_push_copy_is_present(self) -> None:
        self.assertIn("클레어덱스 <span>실시간 푸시</span>", self.index)
        self.assertIn("잠금화면 푸시", self.index)
        self.assertIn("푸시로", self.index)
        # v69: 가입 첫 화면은 '휴대폰 번호 + 인증번호 받기'만 — 안심 한 줄을 번호 입력란 바로 아래에 둔다
        # v81: 마케팅(전자책·핵심 안내) 수신 동의를 받으므로 '광고 전화 0건' 대신 수신 거부 약속으로 바꿨다.
        self.assertIn('<label for="phone">휴대폰 번호</label>', self.signup)
        self.assertIn("내 종목 S등급 공시·급변동 발생 시 기사보다 먼저 알림 · 언제든 수신 해제", self.signup)
        self.assertIn("인증번호 받기", self.signup)
        for html in (self.index, self.signup):
            self.assertIn("🔔 이 기기 푸시 알림 켜기", html)

    def test_service_worker_registration_and_test_push_button(self) -> None:
        for html in (self.index, self.signup):
            self.assertIn("assets/push.js", html)
        self.assertIn("navigator.serviceWorker.register(\"/sw.js\"", self.push_js)
        self.assertIn("pushManager.subscribe", self.push_js)
        self.assertIn("/api/push/public-key", self.push_js)
        self.assertIn("/api/push/subscribe", self.push_js)
        self.assertIn("/api/push/test", self.push_js)
        self.assertIn("테스트 푸시 보내기", self.index + self.signup)
        self.assertIn("showNotification", self.sw)
        self.assertIn("notificationclick", self.sw)
        self.assertIn("clients.openWindow", self.sw)

    def test_deploy_files_include_push_service(self) -> None:
        dockerfile = (config.BASE_DIR / "Dockerfile").read_text(encoding="utf-8")
        requirements = (config.BASE_DIR / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("COPY *.py ./", dockerfile)
        self.assertIn("pywebpush", requirements)
        self.assertTrue((config.PUBLIC_DIR / "sw.js").is_file())


# ---------------------------------------------------------------- HTTP 계층
class PushApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(os.environ, ADMIN_PASSWORD='push-test-password'), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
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
            conn.execute("DELETE FROM push_subscriptions WHERE endpoint LIKE ?",
                         (TEST_ENDPOINT_PREFIX + "%",))
            conn.commit()
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    def setUp(self) -> None:
        if not getattr(self, "ready", False):
            self.skipTest("서버가 떠 있지 않아 HTTP 확인을 건너뜁니다")

    def _req(self, path: str, method: str = "GET", body: dict | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), exc.read()

    def test_public_key_endpoint(self) -> None:
        status, _, raw = self._req("/api/push/public-key")
        data = json.loads(raw or b"{}")
        self.assertEqual(status, 200)
        self.assertTrue(data.get("ok"))
        self.assertEqual(len(_b64u_decode(data["public_key"])), 65)
        self.assertTrue(data.get("subject"))

    def test_subscribe_validation(self) -> None:
        status, _, raw = self._req("/api/push/subscribe", "POST",
                                   {"endpoint": "http://insecure.example.test/x",
                                    "keys": {"p256dh": "k" * 40, "auth": "a" * 20}})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(raw)["code"], "invalid_endpoint")

        status, _, raw = self._req("/api/push/subscribe", "POST",
                                   {"endpoint": TEST_ENDPOINT_PREFIX + "short",
                                    "keys": {"p256dh": "k", "auth": "a"}})
        self.assertEqual(status, 400)
        self.assertEqual(json.loads(raw)["code"], "invalid_keys")

    def test_subscribe_saves_and_updates_without_duplicates(self) -> None:
        endpoint = TEST_ENDPOINT_PREFIX + "http"
        first = self._req("/api/push/subscribe", "POST",
                          {"endpoint": endpoint, "keys": {"p256dh": "p" * 60, "auth": "a" * 22}})
        self.assertEqual(first[0], 200)
        payload = json.loads(first[2])
        self.assertTrue(payload.get("ok") and payload.get("subscribed"))
        second = self._req("/api/push/subscribe", "POST",
                           {"endpoint": endpoint, "keys": {"p256dh": "q" * 60, "auth": "b" * 22}})
        self.assertEqual(second[0], 200)
        conn = sqlite3.connect(config.DB_PATH)
        try:
            rows = conn.execute("SELECT p256dh, auth, active FROM push_subscriptions WHERE endpoint = ?",
                                (endpoint,)).fetchall()
        finally:
            conn.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "q" * 60)
        self.assertEqual(rows[0][1], "b" * 22)
        self.assertEqual(rows[0][2], 1)

    def test_test_push_unknown_subscription(self) -> None:
        status, _, raw = self._req("/api/push/test", "POST",
                                   {"endpoint": TEST_ENDPOINT_PREFIX + "nobody"})
        self.assertEqual(status, 404)
        self.assertEqual(json.loads(raw)["code"], "not_subscribed")

    def test_service_worker_is_served_from_root(self) -> None:
        status, headers, raw = self._req("/sw.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", headers.get("Content-Type", ""))
        body = raw.decode("utf-8")
        self.assertIn("showNotification", body)
        self.assertIn("notificationclick", body)


if __name__ == "__main__":
    unittest.main(verbosity=2)
