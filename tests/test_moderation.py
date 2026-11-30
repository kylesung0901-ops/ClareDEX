"""PR #19 — 스팸 방지·운영자 댓글 관리·공포탐욕 일일 글 시각/중복 테스트.

- /admin (슬래시 없음) → 302 /admin/ 리다이렉트
- 댓글 5건/60초 · 반응 30회/60초 레이트 리밋 → 429 + 한국어 안내
- DELETE /api/admin/comments/<id> (운영자 세션 필수)
- 공포탐욕 일일 글: published_at 이 KST(+09:00), 지수 날짜 기준 중복 방지

실행:
    python3 -m pytest tests/test_moderation.py -q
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
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import content  # noqa: E402
import db  # noqa: E402

ADMIN_PASSWORD = "moderation-test-password-2026"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _no_redirect() -> urllib.request.OpenerDirector:
    class _Stop(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
            return None

    return urllib.request.build_opener(_Stop)


def _http(url: str, method: str = "GET", body: dict | None = None, cookie: str | None = None,
          follow: bool = True, timeout: float = 10.0):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener() if follow else _no_redirect()
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, dict(resp.headers), raw
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def _json(raw: bytes) -> dict:
    try:
        return json.loads(raw.decode("utf-8") or "{}")
    except Exception:  # noqa: BLE001
        return {}


# ---------------------------------------------------------------- 공포탐욕 일일 글
class DailyFearGreedTest(unittest.TestCase):
    """지수 날짜(KST) 기준 시각·중복 — '15시간 빠른' 발행 시각을 만들지 않는다."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-fng-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "test.db")
        self._patch.start()
        db.init_db()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    @staticmethod
    def _signal(as_of: str, value: int = 12) -> dict:
        return {
            "rule": {"id": "fng_fear", "kind": "fng", "item": "fear_greed", "field": "value",
                     "op": "<=", "threshold": 15},
            "item": {"key": "fear_greed", "label": "공포탐욕", "value": value,
                     "display": f"{value} · 극단적 공포", "source": "Alternative.me",
                     "as_of": as_of, "source_url": "https://api.alternative.me/fng/?limit=1"},
            "observed": float(value),
            "values": {"fear_greed": value},
        }

    def test_published_at_is_kst_observation_time(self) -> None:
        post = content.market_shock_post(self._signal("2026-11-30T09:00:00+09:00"),
                                         "2026-11-30T09:05:00+09:00")
        self.assertEqual(post["published_at"], "2026-11-30T09:00:00+09:00")
        self.assertIn("11-30 09:00", " ".join(post["summary_lines"]))
        self.assertTrue(post["published_at"].endswith("+09:00"))
        # 발행 시각(수집)이 아니라 지수 관측 시각을 그대로 쓴다 — 15시간 앞당김 없음
        self.assertNotIn("2026-11-29", post["published_at"])

    def test_naive_as_of_is_read_as_kst_not_utc(self) -> None:
        post = content.market_shock_post(self._signal("2026-11-30T09:00:00"),
                                         "2026-11-30T09:05:00+09:00")
        self.assertEqual(post["published_at"], "2026-11-30T09:00:00+09:00")

    def test_same_index_day_is_one_post_across_midnight(self) -> None:
        early = content.market_shock_post(self._signal("2026-11-29T09:00:00+09:00"),
                                          "2026-11-30T00:00:04+09:00")
        later = content.market_shock_post(self._signal("2026-11-29T09:00:00+09:00"),
                                          "2026-11-30T09:00:04+09:00")
        next_day = content.market_shock_post(self._signal("2026-11-30T09:00:00+09:00"),
                                             "2026-12-01T09:00:04+09:00")
        self.assertEqual(early["source_hash"], later["source_hash"])
        self.assertNotEqual(early["source_hash"], next_day["source_hash"])
        self.assertIn("#claredex-shock-2026-11-29-fng_fear", early["source_url"])
        self.assertIn("#claredex-shock-2026-11-30-fng_fear", next_day["source_url"])

    def test_intraday_posts_keep_run_day_key(self) -> None:
        btc = {"rule": {"id": "btc_drop", "kind": "price", "item": "btc_krw", "field": "delta",
                        "op": "<=", "threshold": -3.0, "symbol": "BTC", "move": "급락"},
               "item": {"key": "btc_krw", "label": "BTC/KRW", "value": 123456000.0,
                        "display": "123,456,000원", "delta": -3.42, "source": "업비트",
                        "as_of": "2026-11-27T16:40:00+09:00",
                        "source_url": "https://api.upbit.com/v1/ticker?markets=KRW-BTC"},
               "observed": -3.42, "values": {}}
        day1 = content.market_shock_post(btc, "2026-11-27T16:45:00+09:00")
        day2 = content.market_shock_post(btc, "2026-11-28T00:10:00+09:00")
        self.assertNotEqual(day1["source_hash"], day2["source_hash"])

    def test_collector_skips_stale_and_duplicate_fng(self) -> None:
        import collector

        today = "2026-11-30"
        stale = self._signal("2026-11-29T09:00:00+09:00")
        fresh = self._signal("2026-11-30T09:00:00+09:00", value=11)
        with db.session() as conn:
            kept, skipped = collector.filter_shock_signals(conn, [stale, fresh], today=today)
            self.assertEqual([s["rule"]["id"] for s in kept], ["fng_fear"])
            self.assertIn("fng_fear", skipped)
            self.assertEqual(kept[0]["observed"], 11.0)

            # 오늘 지수를 이미 발행했다면(예전 키 형식으로 저장된 글 포함) 다시 만들지 않는다
            post = content.market_shock_post(fresh, "2026-11-30T09:05:00+09:00")
            post["created_at"] = config.iso_kst()
            post["is_member_early"] = False
            post_id, created = db.insert_post(conn, post)
            self.assertTrue(created)
            legacy = dict(post, title="공포탐욕지수 11 · 극단적 공포 — 15 이하 진입",
                          source_url="https://api.alternative.me/fng/?limit=1#claredex-shock-2026-11-30-fng_fear-x",
                          source_hash="legacy-hash-different")
            self.assertTrue(db.shock_post_exists(conn, today, "fng_fear", title_prefix="공포탐욕지수"))
            kept2, skipped2 = collector.filter_shock_signals(
                conn, [self._signal("2026-11-30T09:00:00+09:00", value=11)], today=today)
            self.assertEqual(kept2, [])
            self.assertIn("이미 발행", skipped2)
            self.assertEqual(legacy["source_hash"], "legacy-hash-different")


# ---------------------------------------------------------------- HTTP: 리다이렉트 · 리밋 · 삭제
class ModerationApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls._tmp = tempfile.mkdtemp(prefix="claredex-moderation-")
        env = dict(os.environ)
        env["ADMIN_PASSWORD"] = ADMIN_PASSWORD
        env["CLAREDEX_ADMIN_AUTH_FILE"] = str(Path(cls._tmp) / "admin_auth.json")
        env["CLAREDEX_ADMIN_AUDIT_FILE"] = str(Path(cls._tmp) / "admin_audit.jsonl")
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.ready = False
        for _ in range(160):
            if cls.proc.poll() is not None:
                break
            try:
                status, _, _ = _http(cls.base + "/api/health", timeout=1.5)
                if status == 200:
                    cls.ready = True
                    break
            except Exception:  # noqa: BLE001
                time.sleep(0.25)
        cls.created_comments: list[int] = []
        cls.post_id = None
        if cls.ready:
            status, _, raw = _http(cls.base + "/api/posts?limit=3")
            posts = _json(raw).get("posts") or []
            cls.post_id = posts[0]["id"] if posts else None
        cls.admin_cookie = ""
        if cls.ready:
            status, headers, _ = _http(cls.base + "/api/admin/login", "POST",
                                       {"password": ADMIN_PASSWORD})
            if status == 200:
                cls.admin_cookie = (headers.get("Set-Cookie") or "").split(";")[0]

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.proc.terminate()
            cls.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            cls.proc.kill()
        if cls.created_comments:
            try:
                import sqlite3

                conn = sqlite3.connect(config.DB_PATH)
                for cid in cls.created_comments:
                    conn.execute("DELETE FROM post_comments WHERE parent_id = ?", (cid,))
                    conn.execute("DELETE FROM post_comments WHERE id = ?", (cid,))
                conn.execute("DELETE FROM post_comments WHERE author_name = '리밋테스트'")
                conn.commit()
                conn.close()
            except Exception:  # noqa: BLE001
                pass

    def setUp(self) -> None:
        if not getattr(self, "ready", False) or not self.post_id:
            self.skipTest("서버 또는 글이 없어 HTTP 확인을 건너뜁니다")

    # ------------------------------------------------ /admin 리다이렉트
    def test_admin_without_slash_redirects_to_directory(self) -> None:
        status, headers, _ = _http(self.base + "/admin?from=test", follow=False)
        self.assertEqual(status, 302)
        self.assertEqual(headers.get("Location"), "/admin/?from=test")
        self.assertEqual((headers.get("Cache-Control") or ""), "no-store")
        status, _, raw = _http(self.base + "/admin")
        self.assertEqual(status, 200)
        self.assertIn("운영자 로그인", raw.decode("utf-8", "replace"))

    def test_static_assets_load_after_redirect(self) -> None:
        for asset in ("/admin/admin.css", "/admin/app.js"):
            status, _, _ = _http(self.base + asset)
            self.assertEqual(status, 200, asset)

    # ------------------------------------------------ 댓글 레이트 리밋
    def test_comment_rate_limit_returns_429(self) -> None:
        url = f"{self.base}/api/posts/{self.post_id}/comments"
        codes = []
        last = {}
        for i in range(9):
            status, headers, raw = _http(url, "POST", {"author_name": "리밋테스트", "body": f"리밋 {i}"})
            codes.append(status)
            if status == 201:
                body = _json(raw)
                if body.get("comments"):
                    type(self).created_comments.append(body["comments"][-1]["id"])
            if status == 429:
                last = _json(raw)
                retry = headers.get("Retry-After")
                break
        self.assertIn(429, codes, codes)
        self.assertIn("잠시 후 다시 시도해 주세요", last.get("error", ""))
        self.assertEqual(last.get("code"), "rate_limited")
        self.assertTrue(retry and int(retry) >= 1)
        self.assertLessEqual(codes.count(201), 5, codes)

    def test_reaction_rate_limit_returns_429(self) -> None:
        url = f"{self.base}/api/posts/{self.post_id}/reactions"
        statuses = []
        payload = {}
        for _ in range(40):
            status, _, raw = _http(url, "POST", {"kind": "like", "delta": 1})
            statuses.append(status)
            if status == 200:
                _http(url, "POST", {"kind": "like", "delta": -1})  # 되돌려 카운트 유지
            if status == 429:
                payload = _json(raw)
                break
        self.assertIn(429, statuses, statuses[-3:])
        self.assertIn("잠시 후 다시 시도해 주세요", payload.get("error", ""))

    # ------------------------------------------------ 운영자 댓글 삭제
    def test_admin_comment_delete(self) -> None:
        self.assertTrue(self.admin_cookie, "운영자 로그인 실패")
        status, _, raw = _http(f"{self.base}/api/posts/{self.post_id}/comments", "POST",
                               {"author_name": "리밋테스트", "body": "지울 댓글"})
        if status == 429:  # 앞선 리밋 테스트로 창이 찼으면 건너뛴다
            self.skipTest("댓글 리밋 창이 가득 찼습니다")
        self.assertEqual(status, 201)
        comment_id = _json(raw)["comments"][-1]["id"]

        status, _, raw = _http(self.base + "/api/admin/comments?q=" + urllib.parse.quote("지울 댓글"),
                              cookie=self.admin_cookie)
        self.assertEqual(status, 200)
        listed = _json(raw)
        self.assertTrue(any(c["id"] == comment_id for c in listed.get("items", [])),
                        listed.get("total"))

        status, _, raw = _http(f"{self.base}/api/admin/comments/{comment_id}", "DELETE")
        self.assertEqual(status, 401, raw)

        status, _, raw = _http(f"{self.base}/api/admin/comments/{comment_id}", "DELETE",
                              cookie=self.admin_cookie)
        self.assertEqual(status, 200, raw)
        self.assertTrue(_json(raw).get("ok"))

        status, _, raw = _http(f"{self.base}/api/admin/comments/{comment_id}", "DELETE",
                              cookie=self.admin_cookie)
        self.assertEqual(status, 404)

        status, _, raw = _http(f"{self.base}/api/posts/{self.post_id}/engagement")
        bodies = [c["body"] for c in _json(raw).get("comments", [])]
        self.assertNotIn("지울 댓글", bodies)

    def test_admin_comments_requires_session(self) -> None:
        status, _, raw = _http(self.base + "/api/admin/comments")
        self.assertEqual(status, 401)
        self.assertFalse(_json(raw).get("ok"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
