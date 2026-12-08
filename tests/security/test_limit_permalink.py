"""16번(Pillow 취약 버전) + 5번(limit 음수 / `/p/<큰 정수>` 502) 재현.

고치기 전: GET /api/posts?limit=-5 가 전체 글을 반환했고(SQLite 음수 LIMIT = 무제한),
          GET /p/999999999999999999999 가 OverflowError 로 502 였다.
고친 뒤:  limit 는 1 이상으로 클램프, SQLite 범위 밖 글 id 는 404.

실행: python3 tests/security/test_limit_permalink.py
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
                   status)
VALUES (?, 'us-stock', '테스트 출처', '전자공시', ?, ?, '2026-12-01T09:00:00+09:00', ?,
        '테스트 영향', ?, '2026-12-01T09:00:00+09:00', 'A', 'published')
"""


class LimitAndPermalinkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.srv = harness.start_server()
        db_path = cls.srv.workdir / "claredex.db"
        conn = sqlite3.connect(db_path)
        for i in range(3):
            conn.execute(POST_INSERT, (f"보안 테스트 글 {i}", f"https://example.com/{i}",
                                       f"hash-{i}", json.dumps([f"요약 {i}"], ensure_ascii=False),
                                       json.dumps(["BTC"])))
        conn.commit()
        conn.close()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.srv.stop()

    def _count(self, query: str) -> int:
        status, _, raw = harness.http(self.srv.base + "/api/posts" + query)
        self.assertEqual(status, 200)
        return int(harness.json_body(raw).get("count") or 0)

    def test_negative_limit_is_clamped(self) -> None:
        self.assertEqual(self._count("?limit=-5"), 1)
        self.assertEqual(self._count("?limit=0"), 1)
        self.assertEqual(self._count("?limit=2"), 2)

    def test_huge_permalink_is_404(self) -> None:
        status, _, _ = harness.http(self.srv.base + "/p/999999999999999999999")
        self.assertEqual(status, 404)
        status, _, _ = harness.http(self.srv.base + "/p/0")
        self.assertEqual(status, 404)

    def test_huge_api_post_id_is_not_500(self) -> None:
        status, _, _ = harness.http(self.srv.base + "/api/posts/999999999999999999999/engagement")
        self.assertEqual(status, 404)

    def test_existing_permalink_still_works(self) -> None:
        _, _, raw = harness.http(self.srv.base + "/api/posts?limit=1")
        post_id = harness.json_body(raw)["posts"][0]["id"]
        status, _, body = harness.http(self.srv.base + f"/p/{post_id}")
        self.assertEqual(status, 200)
        self.assertIn(b"<html", body.lower())

    def test_db_layer_refuses_negative_limit(self) -> None:
        import server  # noqa: E402 — 같은 프로세스에서 DB 계층만 직접 확인
        from unittest import mock
        import config  # noqa: E402
        import db  # noqa: E402
        with mock.patch.object(config, "DB_PATH", self.srv.workdir / "claredex.db"):
            with db.session() as conn:
                self.assertEqual(len(db.list_posts(conn, limit=-5)), 1)
                self.assertEqual(len(db.list_posts(conn, limit=0)), 1)
                self.assertGreaterEqual(len(db.list_posts(conn)), 3)

    def test_pillow_is_fixed_version(self) -> None:
        requirement = (harness.ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertIn("Pillow>=13", requirement)
        import PIL  # noqa: E402
        major = int(PIL.__version__.split(".")[0])
        self.assertGreaterEqual(major, 13, f"설치된 Pillow {PIL.__version__}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
