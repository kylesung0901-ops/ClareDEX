"""v74 — 커뮤니티·투표·댓글·종목광장.

사용자 지시: "어드민페이지를 리버스 엔지니어링 관점으로 … 고객들이 더 재미를 붙일까,
소통할까, 댓글을 달아서 커뮤니티의 장이 될까" → 1·2·3안 모두 구현.

이 파일이 지키는 계약
  1) 1초 관점 투표 — 비회원도 클릭 한 번, 1인 1표(토큰+IP), 결과는 즉시 비율.
  2) /p/<id> 댓글·대댓글 — 읽기는 누구나, 비회원이 쓰려 하면 10초 인증 가입으로.
  3) 회원 댓글은 서버가 정한 닉네임 + 실제 DB 활동 뱃지(가짜 활동 없음).
  4) 어드민 '오늘의 토론 질문' — 어떤 글이든 1클릭 등록/수정, 글 상단·댓글 최상단 고정.
  5) 종목별 한줄 광장 — 종목 칩 전환, 읽기는 누구나, 쓰기는 휴대폰 인증 회원.
  6) 새 문구는 금지어(매수·매도·호재·악재·확실·보장) 0건, 에셋 버전은 ?v=20261209v82.

실행:
    python3 -m pytest tests/test_v74_community.py -q      (레포 루트에서)
"""
from __future__ import annotations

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
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import db  # noqa: E402
import p2  # noqa: E402
import server  # noqa: E402  (투표자 서명 쿠키 발급)
import server  # noqa: E402

ASSET_VERSION = "20261209v82"
TMP_DB = tempfile.mkdtemp(prefix="claredex-v74-")


def _http(url: str, method: str = "GET", body: dict | None = None, cookie: str | None = None,
          timeout: float = 10.0):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw or "{}"), resp
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        try:
            return exc.code, json.loads(raw or "{}"), exc
        except json.JSONDecodeError:
            return exc.code, {}, exc


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _seed_post(conn, title: str = "테스트 속보") -> int:
    cur = conn.execute(
        """INSERT INTO posts (title, category, source_name, source_grade, source_url,
                              source_hash, verified_at, summary_lines, market_impact,
                              tags, created_at, importance)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (title, "us-stock", "미 SEC EDGAR", "전자공시", "https://example.com/v74",
         f"hash-v74-{title}", "2026-12-07T09:00:00+09:00", json.dumps(["요약"], ensure_ascii=False),
         "확인 포인트", json.dumps(["NVDA"]), "2026-12-07T09:00:00+09:00", "A"),
    )
    conn.commit()
    return int(cur.lastrowid)


def _seed_user(conn, phone: str = "010-7777-7000", nickname: str | None = None) -> int:
    conn.execute("DELETE FROM users WHERE phone = ?", (phone,))
    cur = conn.execute(
        """INSERT INTO users (name, provider, phone, phone_verified, watchlist, created_at, status, nickname)
           VALUES (?, 'phone', ?, 1, '[]', ?, 'active', ?)""",
        ("테스터", phone, "2026-12-07T09:00:00+09:00", nickname),
    )
    conn.commit()
    return int(cur.lastrowid)


# ---------------------------------------------------------------- DB: 투표
class VoteDbTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-vote-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "t.db")
        self._patch.start()
        db.init_db()
        with db.session() as conn:
            self.post_id = _seed_post(conn)

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def test_one_person_one_vote(self) -> None:
        with db.session() as conn:
            first = db.add_vote(conn, self.post_id, "positive", "key-a")
            self.assertTrue(first["created"])
            self.assertEqual(first["totals"]["positive"], 1)
            again = db.add_vote(conn, self.post_id, "volatile", "key-a")
            self.assertFalse(again["created"])          # 새 표를 만들지 않는다
            self.assertEqual(again["choice"], "positive")  # 처음 고른 선택 유지
            self.assertEqual(again["totals"]["total"], 1)
            other = db.add_vote(conn, self.post_id, "volatile", "key-b")
            self.assertTrue(other["created"])
            self.assertEqual(other["totals"]["total"], 2)

    def test_breakdown_percentages(self) -> None:
        with db.session() as conn:
            db.add_vote(conn, self.post_id, "positive", "k1")
            db.add_vote(conn, self.post_id, "watch", "k2")
            db.add_vote(conn, self.post_id, "watch", "k3")
            data = db.vote_breakdown(conn, self.post_id, "k2")
        self.assertEqual(data["total"], 3)
        self.assertEqual(data["my_choice"], "watch")
        self.assertEqual(sum(o["pct"] for o in data["options"]), 100)
        self.assertEqual([o["key"] for o in data["options"]], ["positive", "watch", "volatile"])
        self.assertEqual([o["label"] for o in data["options"]], ["긍정 요인", "신중·관망", "단기 변동"])

    def test_invalid_choice_and_voter_key(self) -> None:
        with db.session() as conn:
            with self.assertRaises(ValueError):
                db.add_vote(conn, self.post_id, "up", "k1")
            with self.assertRaises(ValueError):
                db.add_vote(conn, self.post_id, "positive", "")

    def test_vote_count_in_engagement_counts(self) -> None:
        with db.session() as conn:
            db.add_vote(conn, self.post_id, "positive", "k1")
            db.add_vote(conn, self.post_id, "watch", "k2")
            counts = db.engagement_counts(conn, [self.post_id])
        self.assertEqual(counts[self.post_id]["vote_count"], 2)

    def test_voter_key_never_stores_raw_token(self) -> None:
        key = server.voter_key_for("1.2.3.4", "browser-token", "UA")
        self.assertEqual(len(key), 40)
        self.assertNotIn("browser-token", key)
        # 같은 사람(토큰+IP)은 늘 같은 키, 다른 IP 는 다른 키
        self.assertEqual(key, server.voter_key_for("1.2.3.4", "browser-token", "UA"))
        self.assertNotEqual(key, server.voter_key_for("5.6.7.8", "browser-token", "UA"))


# ---------------------------------------------------------------- DB: 뱃지·닉네임
class BadgeDbTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-badge-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "t.db")
        self._patch.start()
        db.init_db()
        with db.session() as conn:
            self.post_id = _seed_post(conn)
            self.uid = _seed_user(conn)

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def test_badge_rules_use_real_counts(self) -> None:
        none = db.activity_badges({"comments": 0, "plaza": 0, "total": 0, "streak": 0})
        self.assertEqual(none, [])
        first = db.activity_badges({"comments": 1, "plaza": 0, "total": 1, "streak": 1})
        self.assertEqual([b["key"] for b in first], ["first"])
        talk = db.activity_badges({"comments": 3, "plaza": 0, "total": 3, "streak": 1})
        self.assertEqual([b["key"] for b in talk], ["talk"])
        plaza = db.activity_badges({"comments": 0, "plaza": 3, "total": 3, "streak": 1})
        self.assertEqual([b["key"] for b in plaza], ["plaza"])
        streak = db.activity_badges({"comments": 1, "plaza": 1, "total": 2, "streak": 3})
        self.assertEqual(streak[0]["key"], "streak")
        self.assertIn("3일", streak[0]["label"])
        # 화면이 더덕더덕해지지 않게 최대 2개만
        many = db.activity_badges({"comments": 9, "plaza": 9, "total": 18, "streak": 5})
        self.assertEqual(len(many), 2)

    def test_streak_counts_consecutive_days(self) -> None:
        self.assertEqual(db._streak_days({"2026-12-07", "2026-12-06", "2026-12-05"}, "2026-12-07"), 3)
        # 오늘 아직 안 남겼어도 어제까지 이어졌으면 2일
        self.assertEqual(db._streak_days({"2026-12-06", "2026-12-05"}, "2026-12-07"), 2)
        self.assertEqual(db._streak_days({"2026-12-07", "2026-12-05"}, "2026-12-07"), 1)
        self.assertEqual(db._streak_days(set(), "2026-12-07"), 0)

    def test_member_activity_reads_comments_and_plaza(self) -> None:
        with db.session() as conn:
            for i in range(3):
                db.add_comment(conn, self.post_id, "무시됨", f"댓글 {i}", user_id=self.uid)
            db.add_plaza_post(conn, "BTC", self.uid, "한 줄 의견")
            activity = db.member_activity(conn, [self.uid])[self.uid]
        self.assertEqual(activity["comments"], 3)
        self.assertEqual(activity["plaza"], 1)
        self.assertEqual([b["key"] for b in activity["badges"]], ["talk"])

    def test_anonymous_comments_do_not_create_activity(self) -> None:
        with db.session() as conn:
            db.add_comment(conn, self.post_id, "익명", "회원 아닌 댓글")
            self.assertEqual(db.member_activity(conn, [self.uid]), {})

    def test_display_name_priority(self) -> None:
        user = {"id": 42, "nickname": "고래", "name": "홍길동"}
        self.assertEqual(db.display_name(user), "고래")
        self.assertEqual(db.display_name({"id": 42, "nickname": "", "name": "홍길동"}), "홍길동")
        self.assertEqual(db.display_name({"id": 42, "nickname": None, "name": ""}), "투자자·0042")
        self.assertEqual(db.default_nickname(None), "투자자·0000")

    def test_nickname_validation(self) -> None:
        self.assertEqual(db.clean_nickname("  고래   관찰자 "), "고래 관찰자")
        for bad in ("", "가", "가" * 17, "010-1234-5678", "admin", "클레어덱스", "test@example.com",
                    "https://x.com", "운영자"):
            with self.assertRaises(ValueError, msg=bad):
                db.clean_nickname(bad)

    def test_set_nickname_keeps_member(self) -> None:
        with db.session() as conn:
            updated = db.set_nickname(conn, self.uid, "새닉네임")
            self.assertEqual(updated["nickname"], "새닉네임")
            self.assertEqual(db.display_name(updated), "새닉네임")


# ---------------------------------------------------------------- DB: 종목 광장
class PlazaDbTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-plaza-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "t.db")
        self._patch.start()
        db.init_db()
        with db.session() as conn:
            self.uid = _seed_user(conn, phone="010-7777-7100")

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def test_add_list_and_counts(self) -> None:
        with db.session() as conn:
            saved = db.add_plaza_post(conn, "BTC", self.uid, "  거래소   순유출이 줄었습니다 ")
            self.assertEqual(saved["body"], "거래소 순유출이 줄었습니다")
            db.add_plaza_post(conn, "ETH", self.uid, "가스비 낮음")
            btc = db.plaza_list(conn, "BTC")
            counts = db.plaza_counts(conn)
        self.assertEqual(len(btc), 1)
        self.assertEqual(btc[0]["symbol"], "BTC")
        self.assertEqual(btc[0]["user_id"], self.uid)
        self.assertEqual(counts["BTC"], 1)
        self.assertEqual(counts["ETH"], 1)
        self.assertEqual(counts["NVDA"], 0)

    def test_symbol_and_length_validation(self) -> None:
        with db.session() as conn:
            with self.assertRaises(ValueError):
                db.add_plaza_post(conn, "없는종목", self.uid, "의견")
            with self.assertRaises(ValueError):
                db.add_plaza_post(conn, "BTC", self.uid, "가")
            with self.assertRaises(ValueError):
                db.add_plaza_post(conn, "BTC", self.uid, "가" * (db.PLAZA_MAX_LEN + 1))

    def test_plaza_symbols_match_brief(self) -> None:
        self.assertEqual(set(db.PLAZA_SYMBOLS),
                         {"BTC", "ETH", "삼성전자", "SK하이닉스", "NVDA", "연준·금리"})


# ---------------------------------------------------------------- 화면 렌더(SSR) 계약
class CommunityRenderTest(unittest.TestCase):
    def _post(self, **extra) -> dict:
        post = {"id": 77, "title": "테스트 속보", "category": "us-stock", "topic": "filing",
                "source_name": "미 SEC EDGAR", "source_grade": "전자공시",
                "source_url": "https://example.com/x", "published_at": "2026-12-07T09:00:00+09:00",
                "verified_at": "2026-12-07T09:00:00+09:00", "summary_lines": ["요약"],
                "market_impact": "확인 포인트", "affected_assets": [], "tags": [],
                "conclusion": "3초 결론", "key_numbers": [], "card": None, "status": "published"}
        post.update(extra)
        return post

    def test_guest_post_page_has_vote_and_comment_gate(self) -> None:
        post = self._post()
        payload = {"comments": [], "comment_count": 0,
                   "vote": {"options": [{"key": k, "label": lb, "count": 0, "pct": 0}
                                        for k, lb in db.VOTE_CHOICES],
                            "total": 0, "my_choice": None,
                            "question": db.VOTE_QUESTION_DEFAULT, "official": False}}
        html = server.build_post_page(post, tier=p2.GUEST, community=payload)
        self.assertIn('id="postVote"', html)
        self.assertIn("1초 관점 투표", html)
        for label in ("긍정 요인", "신중·관망", "단기 변동"):
            self.assertIn(label, html)
        self.assertIn('id="postComments"', html)
        self.assertIn('id="commentGate"', html)
        # 비회원은 댓글 폼이 아니라 10초 인증 가입으로
        self.assertNotIn('id="commentForm"', html)
        self.assertIn("/signup.html?from=comment&amp;next=/p/77", html)
        self.assertIn("10초 휴대폰 인증으로 의견 남기기", html)

    def test_member_post_page_has_form_and_nickname(self) -> None:
        post = self._post()
        payload = {"comments": [{"id": 1, "post_id": 77, "parent_id": None, "user_id": 5,
                                 "author_name": "고래", "display_name": "고래",
                                 "badges": [{"key": "first", "label": "첫 의견"}],
                                 "body": "의견입니다", "created_at": "2026-12-07T09:00:00+09:00",
                                 "replies": []}],
                   "comment_count": 1,
                   "vote": {"options": [{"key": k, "label": lb, "count": 2, "pct": 33}
                                        for k, lb in db.VOTE_CHOICES],
                            "total": 6, "my_choice": "watch",
                            "question": db.VOTE_QUESTION_DEFAULT, "official": False}}
        html = server.build_post_page(post, tier=p2.MEMBER, community=payload, member_name="고래")
        self.assertIn('id="commentForm"', html)
        self.assertNotIn('id="commentGate"', html)
        self.assertIn("고래", html)
        self.assertIn("첫 의견", html)
        self.assertIn("badge-chip", html)
        self.assertIn("의견입니다", html)

    def test_official_question_banner(self) -> None:
        post = self._post(discussion_question="이 발표, 내 종목에는 어떤 영향일까요?")
        payload = {"comments": [], "comment_count": 0,
                   "vote": {"options": [], "total": 0, "my_choice": None,
                            "question": post["discussion_question"], "official": True}}
        html = server.build_post_page(post, tier=p2.GUEST, community=payload)
        self.assertIn("CLAREDEX 공식 질문", html)
        self.assertIn("이 발표, 내 종목에는 어떤 영향일까요?", html)
        self.assertIn("vote-official", html)

    def test_feed_badge_only_when_counts(self) -> None:
        self.assertEqual(server._ssr_engagement_badge({"vote_count": 0, "comment_count": 0}), "")
        self.assertEqual(server._ssr_engagement_badge({"vote_count": 3, "comment_count": 2}), "투표 3명 · 댓글 2개")
        self.assertEqual(server._ssr_engagement_badge({"vote_count": 0, "comment_count": 4}), "댓글 4개")

    def test_plaza_block_guest_and_member(self) -> None:
        payload = {"symbol": "BTC",
                   "symbols": [{"key": s, "count": 0} for s in db.PLAZA_SYMBOLS],
                   "items": [{"id": 1, "symbol": "BTC", "user_id": 5, "body": "한 줄",
                              "created_at": "2026-12-07T09:00:00+09:00",
                              "display_name": "고래", "badges": []}],
                   "count": 1, "total_count": 1}
        guest = server._ssr_plaza(payload, p2.GUEST)
        self.assertIn('id="plazaChips"', guest)
        self.assertIn("한 줄", guest)
        self.assertIn('id="plazaGate"', guest)
        self.assertNotIn('id="plazaForm"', guest)
        member = server._ssr_plaza(payload, p2.MEMBER)
        self.assertIn('id="plazaForm"', member)
        self.assertNotIn('id="plazaGate"', member)


# ---------------------------------------------------------------- HTTP (실서버)
class CommunityHttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(os.environ, ADMIN_PASSWORD='claredex-admin-2026'), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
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
        cls.phone = "010-7777-7463"
        cls.post_id = None
        cls.user_id = None
        if cls.ready:
            status, data, _ = _http(cls.base + "/api/posts?limit=5")
            posts = (data.get("posts") or []) if status == 200 else []
            cls.post_id = int(posts[0]["id"]) if posts else None
            with db.session() as conn:
                cls.user_id = _seed_user(conn, phone=cls.phone, nickname=None)
                cls.member_cookie = f"claredex_member_session={server.make_member_token(cls.user_id)}"

    @classmethod
    def tearDownClass(cls) -> None:
        try:
            cls.proc.terminate()
            cls.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            cls.proc.kill()
        # 테스트가 만든 댓글·투표·광장·회원·질문만 지운다
        try:
            conn = sqlite3.connect(config.DB_PATH)
            if getattr(cls, "user_id", None):
                conn.execute("DELETE FROM post_comments WHERE user_id = ?", (cls.user_id,))
                conn.execute("DELETE FROM plaza_posts WHERE user_id = ?", (cls.user_id,))
                conn.execute("DELETE FROM users WHERE id = ?", (cls.user_id,))
            if getattr(cls, "post_id", None):
                conn.execute("DELETE FROM post_comments WHERE post_id = ? AND body LIKE ?",
                             (cls.post_id, "%v74%"))
                conn.execute("DELETE FROM post_votes WHERE post_id = ? AND voter_key LIKE ?",
                             (cls.post_id, "%"))
                conn.execute("UPDATE posts SET discussion_question = NULL,"
                             " discussion_question_at = NULL WHERE id = ?", (cls.post_id,))
            conn.commit()
            conn.close()
        except Exception:  # noqa: BLE001
            pass

    def setUp(self) -> None:
        if not getattr(self, "ready", False) or not getattr(self, "post_id", None):
            self.skipTest("서버 또는 글이 없어 HTTP 확인을 건너뜁니다")

    # ---- 1) 1초 관점 투표
    def test_vote_once_then_same_person_blocked(self) -> None:
        url = f"{self.base}/api/posts/{self.post_id}/votes"
        # 1인 1표는 서버가 서명해 발급한 쿠키로 식별한다(2026-12-08 보안 수정).
        #   테스트 실행마다 새 쿠키 = 이 테스트만의 새 사람 → 앞선 실행과 섞이지 않는다.
        voter_cookie = "claredex_voter=" + server.make_voter_token()
        _, before, _ = _http(f"{self.base}/api/posts/{self.post_id}/engagement",
                             cookie=voter_cookie)
        base_total = int((before.get("vote") or {}).get("total") or 0)
        status, data, _ = _http(url, "POST", {"choice": "positive"}, cookie=voter_cookie)
        self.assertEqual(status, 201, data)
        self.assertTrue(data["created"])
        self.assertEqual(data["vote"]["my_choice"], "positive")
        self.assertEqual(data["vote"]["total"], base_total + 1)
        status, data, _ = _http(url, "POST", {"choice": "watch"}, cookie=voter_cookie)
        self.assertEqual(status, 200, data)
        self.assertFalse(data["created"])
        self.assertEqual(data["vote"]["my_choice"], "positive")   # 첫 선택 유지
        self.assertEqual(data["vote"]["total"], base_total + 1)
        status, data, _ = _http(url, "POST", {"choice": "up"}, cookie=voter_cookie)
        self.assertEqual(status, 400)
        self.assertEqual(data.get("code"), "invalid_choice")
        status, _, _ = _http(f"{self.base}/api/posts/99999999/votes", "POST",
                             {"choice": "positive"}, cookie=voter_cookie)
        self.assertEqual(status, 404)

    def test_engagement_has_vote_block(self) -> None:
        status, data, _ = _http(f"{self.base}/api/posts/{self.post_id}/engagement?token=v74-eng")
        self.assertEqual(status, 200)
        vote = data.get("vote") or {}
        self.assertEqual([o["key"] for o in vote.get("options") or []], ["positive", "watch", "volatile"])
        self.assertEqual(vote.get("question"), db.VOTE_QUESTION_DEFAULT)
        self.assertIsInstance(vote.get("total"), int)

    # ---- 2) 댓글 — 회원 표시 이름·뱃지
    def test_member_comment_uses_nickname_and_badge(self) -> None:
        url = f"{self.base}/api/posts/{self.post_id}/comments"
        status, data, _ = _http(url, "POST", {"body": "v74 회원 댓글", "author_name": "사칭시도"},
                                cookie=self.member_cookie)
        self.assertEqual(status, 201, data)
        last = data["comments"][-1]
        self.assertEqual(last["body"], "v74 회원 댓글")
        self.assertNotEqual(last["author_name"], "사칭시도")   # 서버가 정한 이름을 쓴다
        self.assertTrue(last["member"])
        self.assertIsInstance(last["badges"], list)
        self.assertTrue(any(b["key"] == "first" for b in last["badges"]))
        status, data, _ = _http(url, "POST", {"body": "v74 답글", "parent_id": last["id"]},
                                cookie=self.member_cookie)
        self.assertEqual(status, 201)
        self.assertEqual(len(data["comments"][-1]["replies"]), 1)

    def test_guest_post_page_guides_signup(self) -> None:
        req = urllib.request.Request(f"{self.base}/p/{self.post_id}")
        with urllib.request.urlopen(req, timeout=10) as resp:
            html = resp.read().decode("utf-8")
        self.assertIn('id="postVote"', html)
        self.assertIn('id="postComments"', html)
        self.assertIn(f"/signup.html?from=comment&amp;next=/p/{self.post_id}", html)

    def test_member_post_page_has_form(self) -> None:
        req = urllib.request.Request(f"{self.base}/p/{self.post_id}",
                                     headers={"Cookie": self.member_cookie})
        with urllib.request.urlopen(req, timeout=10) as resp:
            html = resp.read().decode("utf-8")
        self.assertIn('id="commentForm"', html)
        self.assertNotIn('id="commentGate"', html)

    # ---- 3) 닉네임
    def test_nickname_member_only(self) -> None:
        status, _, _ = _http(f"{self.base}/api/me/nickname", "POST", {"nickname": "고래"})
        self.assertEqual(status, 401)
        status, data, _ = _http(f"{self.base}/api/me/nickname", "POST", {"nickname": "v74고래"},
                                cookie=self.member_cookie)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["nickname"], "v74고래")
        status, data, _ = _http(f"{self.base}/api/me/nickname", "POST", {"nickname": "010-1234-5678"},
                                cookie=self.member_cookie)
        self.assertEqual(status, 400)
        self.assertEqual(data.get("code"), "invalid_nickname")

    # ---- 4) 종목별 한줄 광장
    def test_plaza_read_open_write_member_only(self) -> None:
        status, data, _ = _http(f"{self.base}/api/plaza?symbol=BTC")
        self.assertEqual(status, 200)
        self.assertEqual(data["symbol"], "BTC")
        self.assertEqual([s["key"] for s in data["symbols"]], list(db.PLAZA_SYMBOLS))
        status, data, _ = _http(f"{self.base}/api/plaza?symbol=" + urllib.parse.quote("없는종목"))
        self.assertEqual(status, 200)
        self.assertEqual(data["symbol"], "BTC")     # 모르는 종목은 첫 종목으로
        status, data, _ = _http(f"{self.base}/api/plaza", "POST", {"symbol": "BTC", "body": "v74 게스트"})
        self.assertEqual(status, 401)
        self.assertEqual(data.get("code"), "member_required")
        self.assertIn("/signup.html?from=plaza", data.get("signup") or "")
        status, data, _ = _http(f"{self.base}/api/plaza", "POST",
                                {"symbol": "BTC", "body": "v74 광장 한 줄"}, cookie=self.member_cookie)
        self.assertEqual(status, 201, data)
        self.assertEqual(data["items"][0]["body"], "v74 광장 한 줄")
        self.assertEqual(data["items"][0]["user_id"], self.user_id)
        self.assertTrue(data["items"][0]["display_name"])
        status, data, _ = _http(f"{self.base}/api/plaza", "POST",
                                {"symbol": "BTC", "body": "가"}, cookie=self.member_cookie)
        self.assertEqual(status, 400)

    # ---- 5) 어드민 오늘의 질문
    def test_admin_question_requires_session(self) -> None:
        status, _, _ = _http(f"{self.base}/api/admin/discussion-question")
        self.assertEqual(status, 401)

    def test_admin_question_one_click(self) -> None:
        status, data, resp = _http(f"{self.base}/api/admin/login", "POST",
                                   {"password": "claredex-admin-2026"})
        self.assertEqual(status, 200, data)
        cookie = "; ".join(c.split(";")[0] for c in (resp.headers.get_all("Set-Cookie") or []))
        self.assertIn("claredex_admin", cookie)
        status, data, _ = _http(f"{self.base}/api/admin/discussion-question", cookie=cookie)
        self.assertEqual(status, 200)
        self.assertTrue(data.get("presets"))
        self.assertGreaterEqual(int(data.get("max_len") or 0), 40)
        question = "v74 오늘의 질문 — 이 발표, 내 종목에는 어떤 영향일까요?"
        status, data, _ = _http(f"{self.base}/api/admin/discussion-question", "POST",
                                {"post_id": self.post_id, "question": question}, cookie=cookie)
        self.assertEqual(status, 200, data)
        self.assertEqual(data["question"], question)
        self.assertEqual(data["permalink"], f"/p/{self.post_id}")
        # 글 페이지: 배너 + 투표 질문이 공식 질문으로
        req = urllib.request.Request(f"{self.base}/p/{self.post_id}")
        with urllib.request.urlopen(req, timeout=10) as resp2:
            html = resp2.read().decode("utf-8")
        self.assertIn("CLAREDEX 공식 질문", html)
        self.assertIn(question, html)
        # 내리기
        status, data, _ = _http(f"{self.base}/api/admin/discussion-question", "POST",
                                {"post_id": self.post_id, "question": ""}, cookie=cookie)
        self.assertEqual(status, 200)
        self.assertIsNone(data.get("question"))
        status, data, _ = _http(f"{self.base}/api/admin/discussion-question", "POST",
                                {"post_id": self.post_id, "question": "가" * 200}, cookie=cookie)
        self.assertEqual(status, 400)
        status, data, _ = _http(f"{self.base}/api/admin/discussion-question", "POST",
                                {"post_id": 99999999, "question": "x"}, cookie=cookie)
        self.assertEqual(status, 404)

    # ---- 6) 에셋 버전
    def test_asset_version_v74(self) -> None:
        for page in ("index.html", "post.html", "signup.html", "briefing.html"):
            html = (config.PUBLIC_DIR / page).read_text(encoding="utf-8")
            self.assertIn(f"style.css?v={ASSET_VERSION}", html, page)
        self.assertIn(f"social.js?v={ASSET_VERSION}",
                      (config.PUBLIC_DIR / "post.html").read_text(encoding="utf-8"))
        console = (config.PUBLIC_DIR / "admin" / "console.html").read_text(encoding="utf-8")
        # v78 — 관리자 콘솔 스크립트는 신규 가입 텔레그램 알림 칸이 붙어 따로 올렸다.
        self.assertIn("app.js?v=20261209v82", console)


# ---------------------------------------------------------------- 문구·구조
class CommunityCopyTest(unittest.TestCase):
    """새 커뮤니티 문구는 리딩방 오해 표현이 한 개도 없어야 한다."""

    NEW_COPY = (
        db.VOTE_QUESTION_DEFAULT,
        "이슈, 시장에 어떤 영향일까요? 긍정 요인 신중·관망 단기 변동 클릭 한 번이면 끝 · 1인 1표",
        "읽기는 누구나. 의견은 휴대폰 인증 한 번이면 남길 수 있습니다. 10초 휴대폰 인증으로 의견 남기기",
        "공식 원문을 읽은 사람들의 관점입니다. 매수·매도 권유가 아닙니다.",
        "공식 원문을 본 사람들이 한 줄로 남기는 관점입니다. 매수·매도 권유가 아닙니다.",
        "종목별 한줄 광장 · 종목 칩을 눌러 이 종목의 한 줄을 봐 주세요.",
        "첫 의견 · 토론 참여 · 종목 광장 · 연속 출석",
        "CLAREDEX 공식 질문 · 오늘의 토론 질문",
        "이 이슈, 내 종목에는 어떤 영향일까요?",
        "오늘 이 발표에서 가장 먼저 확인해야 할 숫자는 무엇일까요?",
        "이 속보는 어디까지 이미 가격에 반영됐을까요?",
        "지금 시장 반응은 과한 편일까요, 아직 초입일까요?",
        "다음 발표 전까지 무엇을 확인해 두어야 할까요?",
    )

    def test_no_banned_phrases(self) -> None:
        for sentence in self.NEW_COPY:
            self.assertEqual(p2.scan_text(sentence), [], sentence)

    def test_pages_have_no_new_banned_phrases(self) -> None:
        """글 페이지 본문(태그 제거)을 금지어 점검기에 그대로 넣어 0건."""
        import re as _re
        post = {"id": 77, "title": "테스트 속보", "category": "us-stock", "topic": "filing",
                "source_name": "미 SEC EDGAR", "source_grade": "전자공시",
                "source_url": "https://example.com/x", "published_at": "2026-12-07T09:00:00+09:00",
                "verified_at": "2026-12-07T09:00:00+09:00", "summary_lines": ["요약"],
                "market_impact": "확인 포인트", "affected_assets": [], "tags": [],
                "conclusion": "3초 결론", "key_numbers": [], "card": None, "status": "published"}
        payload = {"comments": [], "comment_count": 0,
                   "vote": {"options": [{"key": k, "label": lb, "count": 1, "pct": 50}
                                        for k, lb in db.VOTE_CHOICES],
                            "total": 2, "my_choice": None,
                            "question": db.VOTE_QUESTION_DEFAULT, "official": False}}
        html = server.build_post_page(post, tier=p2.GUEST, community=payload)
        body = html.split("</head>", 1)[-1]
        text = _re.sub(r"<script.*?</script>", " ", body, flags=_re.S)
        text = _re.sub(r"<style.*?</style>", " ", text, flags=_re.S)
        text = _re.sub(r"<[^>]+>", "\n", text)
        self.assertEqual(p2.scan_text(text), [])

    def test_admin_question_panel_markup(self) -> None:
        console = (config.PUBLIC_DIR / "admin" / "console.html").read_text(encoding="utf-8")
        self.assertIn('id="questionPanel"', console)
        self.assertIn('id="questionPost"', console)
        self.assertIn('id="questionPresets"', console)
        self.assertIn("오늘의 토론 질문", console)
        app_js = (config.PUBLIC_DIR / "admin" / "app.js").read_text(encoding="utf-8")
        self.assertIn("admin/discussion-question", app_js)

    def test_plaza_section_on_home(self) -> None:
        html = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        self.assertIn('id="plaza"', html)
        self.assertIn("종목별 한줄 광장", html)
        for symbol in db.PLAZA_SYMBOLS:
            self.assertIn(f'data-plaza="{symbol}"', html)


if __name__ == "__main__":
    unittest.main(verbosity=2)
