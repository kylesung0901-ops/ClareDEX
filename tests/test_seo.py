"""SEO 테스트 — sitemap.xml · robots.txt · JSON-LD 구조화 데이터.

- server 계층: build_sitemap()/build_robots() 문자열 (임시 DB 로 공개/숨김 구분)
- HTTP 계층: 임시 포트의 server.py 에서 GET /sitemap.xml · GET /robots.txt
- 정적 계층: public/index.html · public/signup.html 의 JSON-LD · canonical

실행:
    python3 tests/test_seo.py
    python3 -m pytest tests/test_seo.py -q      (레포 루트에서)
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
import db  # noqa: E402
import server  # noqa: E402

SM_NS = "{http://www.sitemaps.org/schemas/sitemap/0.9}"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _get(url: str, timeout: float = 10.0):
    req = urllib.request.Request(url, headers={"Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def _insert_post(conn, title: str, status: str, verified_at: str, importance: str = "A") -> int:
    cur = conn.execute(
        """INSERT INTO posts (title, category, source_name, source_grade, source_url,
                              source_hash, verified_at, published_at, summary_lines,
                              market_impact, tags, created_at, importance, status)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (title, "us-stock", "미 SEC EDGAR", "전자공시", f"https://example.com/{title}",
         f"hash-{title}", verified_at, verified_at, json.dumps(["요약"], ensure_ascii=False),
         "시장 영향", json.dumps(["NVDA"]), verified_at, importance, status),
    )
    return int(cur.lastrowid)


class SitemapUnitTest(unittest.TestCase):
    """build_sitemap() — 공개 글만, 기본 페이지 포함, XML 형식."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="claredex-seo-")
        self._patch = mock.patch.object(config, "DB_PATH", Path(self._tmp.name) / "test.db")
        self._patch.start()
        db.init_db()
        with db.session() as conn:
            self.published_id = _insert_post(conn, "공개 글", "published", "2026-11-30T21:00:00+09:00")
            self.hidden_id = _insert_post(conn, "숨김 글", "hidden", "2026-11-29T09:00:00+09:00")
            conn.commit()

    def tearDown(self) -> None:
        self._patch.stop()
        self._tmp.cleanup()

    def test_sitemap_is_valid_xml_with_base_pages(self) -> None:
        xml = server.build_sitemap()
        root = ET.fromstring(xml)
        self.assertEqual(root.tag, f"{SM_NS}urlset")
        locs = [el.text for el in root.iter(f"{SM_NS}loc")]
        base = config.PUBLIC_BASE_URL.rstrip("/")
        self.assertIn(f"{base}/", locs)
        self.assertIn(f"{base}/signup.html", locs)

    def test_sitemap_lists_published_posts_only(self) -> None:
        xml = server.build_sitemap()
        # PR #41: 해시 주소(/#post-ID) 대신 글 고유 주소(/p/<id>)를 넣는다.
        self.assertIn(f"/p/{self.published_id}</loc>", xml)
        self.assertNotIn(f"/p/{self.hidden_id}</loc>", xml)
        self.assertNotIn("#post-", xml)

    def test_sitemap_lastmod_is_iso_date(self) -> None:
        root = ET.fromstring(server.build_sitemap())
        lastmods = [el.text for el in root.iter(f"{SM_NS}lastmod")]
        self.assertTrue(lastmods)
        self.assertTrue(all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", m or "") for m in lastmods), lastmods)
        self.assertIn("2026-11-30", lastmods)

    def test_sitemap_respects_custom_base(self) -> None:
        xml = server.build_sitemap("https://preview.example.com/")
        self.assertIn("<loc>https://preview.example.com/</loc>", xml)
        self.assertNotIn(f"<loc>{config.PUBLIC_BASE_URL}/</loc>", xml)


class RobotsUnitTest(unittest.TestCase):
    def test_allows_site_and_blocks_admin_api(self) -> None:
        robots = server.build_robots()
        self.assertIn("User-agent: *", robots)
        self.assertIn("Allow: /", robots)
        self.assertIn("Disallow: /admin/", robots)
        self.assertIn("Disallow: /api/", robots)
        self.assertIn(f"Sitemap: {config.PUBLIC_BASE_URL.rstrip('/')}/sitemap.xml", robots)

    def test_no_wildcard_block_of_public_pages(self) -> None:
        robots = server.build_robots()
        self.assertNotIn("Disallow: /\n", robots)
        self.assertNotIn("Disallow: /signup", robots)
        self.assertNotIn("Disallow: /assets/", robots)


class StaticSeoTest(unittest.TestCase):
    """public HTML — JSON-LD · canonical · robots meta."""

    def setUp(self) -> None:
        self.index_html = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")
        self.signup_html = (config.PUBLIC_DIR / "signup.html").read_text(encoding="utf-8")

    def _json_ld(self, html: str) -> list[dict]:
        blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        self.assertTrue(blocks, "JSON-LD 블록이 없습니다")
        return [json.loads(block) for block in blocks]

    def test_index_has_website_and_organization(self) -> None:
        data = self._json_ld(self.index_html)[0]
        self.assertEqual(data.get("@context"), "https://schema.org")
        nodes = data.get("@graph") or [data]
        types = {node.get("@type") for node in nodes}
        self.assertIn("WebSite", types)
        self.assertIn("Organization", types)
        site = next(n for n in nodes if n.get("@type") == "WebSite")
        self.assertEqual(site.get("url"), "https://www.claredex.com/")
        self.assertEqual(site.get("inLanguage"), "ko-KR")
        org = next(n for n in nodes if n.get("@type") == "Organization")
        self.assertEqual(org.get("url"), "https://www.claredex.com/")
        self.assertTrue(org.get("email"))

    def test_index_has_canonical_and_robots(self) -> None:
        self.assertIn('<link rel="canonical" href="https://www.claredex.com/">', self.index_html)
        self.assertIn('<meta name="robots" content="index, follow">', self.index_html)
        self.assertIn('<meta property="og:url" content="https://www.claredex.com/">', self.index_html)

    def test_signup_has_canonical(self) -> None:
        self.assertIn('<link rel="canonical" href="https://www.claredex.com/signup.html">',
                      self.signup_html)
        self.assertIn('<meta property="og:url" content="https://www.claredex.com/signup.html">',
                      self.signup_html)


class SeoHttpTest(unittest.TestCase):
    """실서버(임시 포트)에서 /sitemap.xml · /robots.txt 응답을 확인한다."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(os.environ, ADMIN_PASSWORD='seo-test-password'), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.ready = False
        for _ in range(120):
            if cls.proc.poll() is not None:
                break
            try:
                status, _, _ = _get(cls.base + "/api/health", timeout=1.5)
                if status == 200:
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
            cls.proc.kill()

    def setUp(self) -> None:
        if not self.ready:
            self.skipTest("테스트 서버가 뜨지 않았습니다")

    def test_sitemap_endpoint(self) -> None:
        status, headers, raw = _get(self.base + "/sitemap.xml")
        self.assertEqual(status, 200)
        self.assertIn("xml", headers.get("Content-Type", ""))
        root = ET.fromstring(raw.decode("utf-8"))
        locs = [el.text for el in root.iter(f"{SM_NS}loc")]
        base = config.PUBLIC_BASE_URL.rstrip("/")
        self.assertIn(f"{base}/", locs)
        self.assertIn(f"{base}/signup.html", locs)

    def test_robots_endpoint(self) -> None:
        status, headers, raw = _get(self.base + "/robots.txt")
        self.assertEqual(status, 200)
        self.assertIn("text/plain", headers.get("Content-Type", ""))
        body = raw.decode("utf-8")
        self.assertIn("User-agent: *", body)
        self.assertIn("Disallow: /admin/", body)
        self.assertIn("Disallow: /api/", body)
        self.assertIn(f"Sitemap: {config.PUBLIC_BASE_URL.rstrip('/')}/sitemap.xml", body)

    def test_admin_remains_noindex(self) -> None:
        status, _, raw = _get(self.base + "/admin/")
        self.assertEqual(status, 200)
        self.assertIn("noindex", raw.decode("utf-8", "replace"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
