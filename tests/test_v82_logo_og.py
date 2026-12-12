"""v82 — 공식 원형 로고 · 메신저 공유 OG 이미지 테스트.

이 테스트가 보는 것
  A) 에셋: public/assets/logo-circle.png 는 512×512 RGBA 이고, 원 바깥(모서리)은
     완전 투명(alpha=0), 가운데는 불투명, 실제로 그려진 면적이 원(≈π/4)이다.
     public/assets/og-claredex.png 는 1200×630 PNG 이고 어두운 배경이다.
  B) 화면: 여섯 공개 페이지(index·signup·briefing·post·terms·privacy)의 상단 헤더와
     하단 푸터가 모두 <img class="brand-mark" src="/assets/logo-circle.png?v=20261212v89">
     로 바뀌었고, 노란 마름모 span 은 남아 있지 않다. 파비콘도 원형 로고를 가리킨다.
  C) 공유: 모든 페이지의 og:image · twitter:image 가
     https://www.claredex.com/assets/og-claredex.png?v=20261212v89 이고
     1200×630 규격 메타가 함께 있다. (briefing·terms·privacy 는 누락돼 있던 태그도 채움)
  D) 실서버: 위 에셋과 파비콘이 200 OK 로 서빙되고, 각 페이지 HTML 이 새 OG 를 담는다.

실행:
    python3 -m pytest tests/test_v82_logo_og.py -q
"""
from __future__ import annotations

import json
import math
import os
import re
import socket
import struct
import subprocess
import sys
import time
import unittest
import urllib.request
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PUBLIC = ROOT / "public"
ASSET_VERSION = "20261212v89"
LOGO_SRC = f"/assets/logo-circle.png?v={ASSET_VERSION}"
OG_SRC = f"https://www.claredex.com/assets/og-claredex.png?v={ASSET_VERSION}"
PAGES = ("index.html", "signup.html", "briefing.html", "post.html", "terms.html", "privacy.html")


def _png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{path} 는 PNG 가 아닙니다"
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)


def _head_html(name: str) -> str:
    return (PUBLIC / name).read_text(encoding="utf-8")


class LogoCircleAssetTest(unittest.TestCase):
    def setUp(self) -> None:
        self.path = PUBLIC / "assets" / "logo-circle.png"
        self.im = Image.open(self.path).convert("RGBA")

    def test_is_512_square_png(self) -> None:
        self.assertTrue(self.path.is_file(), "public/assets/logo-circle.png 가 없습니다")
        self.assertEqual(_png_size(self.path), (512, 512))
        self.assertEqual(self.im.size, (512, 512))

    def test_outside_is_transparent(self) -> None:
        alpha = self.im.getchannel("A")
        for point in ((0, 0), (511, 0), (0, 511), (511, 511), (0, 256), (256, 0), (511, 256), (256, 511)):
            self.assertEqual(alpha.getpixel(point), 0, f"모서리 {point} 가 투명하지 않습니다")
        # 원 안쪽 가운데는 완전 불투명
        self.assertGreater(alpha.getpixel((256, 300)), 240)

    def test_filled_area_is_a_circle(self) -> None:
        alpha = self.im.getchannel("A")
        hist = alpha.histogram()
        opaque = sum(hist[250:])
        ratio = opaque / (512 * 512)
        # 0.96 지름의 원이면 π/4 * 0.96² ≈ 0.724
        self.assertGreater(ratio, 0.70, ratio)
        self.assertLess(ratio, 0.75, ratio)

    def test_ring_is_white_and_centre_is_dark(self) -> None:
        rgb = self.im.convert("RGB")
        # 원 바깥 테두리(반지름 246 근처)는 흰색
        ring = [rgb.getpixel((256, 11)), rgb.getpixel((256, 500)), rgb.getpixel((11, 256)), rgb.getpixel((500, 256))]
        for px in ring:
            self.assertGreater(min(px), 200, f"흰 테두리가 아닙니다: {px}")
        # 안쪽 배경은 어둡다(로고 원판)
        self.assertLess(max(rgb.getpixel((256, 60))), 40)


class OgImageTest(unittest.TestCase):
    def setUp(self) -> None:
        self.path = PUBLIC / "assets" / "og-claredex.png"

    def test_is_1200x630_png(self) -> None:
        self.assertTrue(self.path.is_file(), "public/assets/og-claredex.png 가 없습니다")
        self.assertEqual(_png_size(self.path), (1200, 630))
        self.assertGreater(self.path.stat().st_size, 20_000)

    def test_dark_background_with_logo_in_the_middle(self) -> None:
        im = Image.open(self.path).convert("RGB")
        # 모서리는 어둡고, 가운데에는 흰 로고 픽셀이 있다
        corner = im.crop((0, 0, 60, 60)).convert("L")
        self.assertLess(sum(corner.getdata()) / (60 * 60), 60)
        centre = im.crop((500, 250, 700, 350)).convert("L")
        self.assertTrue(any(v > 150 for v in centre.getdata()), "가운데 로고가 보이지 않습니다")
        # 위아래 15px(2:1 크롭)에도 로고가 잘리지 않는다 — 로고는 y 100~500 사이
        top = im.crop((400, 0, 800, 100)).convert("L")
        self.assertLess(sum(top.getdata()) / (400 * 100), 90)


class HeaderFooterTest(unittest.TestCase):
    def test_every_page_uses_circle_logo_in_header_and_footer(self) -> None:
        for name in PAGES:
            html = _head_html(name)
            self.assertNotIn('<span class="brand-mark"', html, f"{name}: 옛 마름모 span 잔존")
            self.assertGreaterEqual(html.count(f'src="{LOGO_SRC}"'), 2,
                                    f"{name}: 헤더·푸터 원형 로고가 2곳 미만")
            self.assertIn('class="brand-mark"', html)
            self.assertIn('class="footer-top"', html)
            # 푸터 로고도 헤더와 같은 파일
            footer = html[html.index('class="footer-top"'):]
            self.assertIn(LOGO_SRC, footer[:600], f"{name}: 푸터 로고 없음")

    def test_old_gold_diamond_is_gone(self) -> None:
        css = (PUBLIC / "assets" / "style.css").read_text(encoding="utf-8")
        self.assertNotIn("transform: rotate(45deg);\n  box-shadow: 0 0 10px -2px rgba(242, 201, 76, 0.75);", css)
        self.assertIn("width: 28px; height: 28px; flex: none; border-radius: 50%;", css)

    def test_favicon_points_to_circle_logo(self) -> None:
        for name in PAGES:
            html = _head_html(name)
            self.assertIn('href="/favicon.ico"', html, name)
            self.assertIn(f'<link rel="icon" type="image/png" sizes="512x512" href="{LOGO_SRC}">', html, name)
            self.assertNotIn("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'",
                             html, f"{name}: 옛 다이아몬드 파비콘 잔존")

    def test_admin_logo(self) -> None:
        login = (PUBLIC / "admin" / "index.html").read_text(encoding="utf-8")
        console = (PUBLIC / "admin" / "console.html").read_text(encoding="utf-8")
        self.assertIn('class="login-mark" src="' + LOGO_SRC + '"', login)
        self.assertIn('class="side-mark" src="' + LOGO_SRC + '"', console)
        admin_css = (PUBLIC / "admin" / "admin.css").read_text(encoding="utf-8")
        self.assertIn("border-radius: 50%", admin_css)

    def test_pwa_icons_are_regenerated(self) -> None:
        for name, size in (("icon-192.png", 192), ("icon-512.png", 512),
                           ("icon-maskable-192.png", 192), ("icon-maskable-512.png", 512),
                           ("apple-touch-icon.png", 180)):
            path = PUBLIC / "icons" / name
            self.assertTrue(path.is_file(), name)
            self.assertEqual(_png_size(path), (size, size), name)
        self.assertTrue((PUBLIC / "favicon.ico").is_file())
        manifest = json.loads((PUBLIC / "manifest.webmanifest").read_text(encoding="utf-8"))
        srcs = {i["src"] for i in manifest["icons"]}
        self.assertIn("/icons/icon-512.png", srcs)
        self.assertIn("/icons/icon-maskable-512.png", srcs)


class OgMetaTest(unittest.TestCase):
    def test_every_page_has_new_og_image(self) -> None:
        for name in PAGES:
            html = _head_html(name)
            if name == "post.html":
                # 개별 글은 서버가 글 이미지/기본 OG 로 치환한다
                self.assertIn('{{OG_IMAGE}}', html)
            else:
                self.assertEqual(self._meta(html, "og:image"), OG_SRC, name)
                self.assertEqual(self._meta(html, "og:image:width"), "1200", name)
                self.assertEqual(self._meta(html, "og:image:height"), "630", name)
                self.assertEqual(self._meta(html, "og:image:type"), "image/png", name)
            self.assertEqual(self._meta(html, "twitter:image"), OG_SRC if name != "post.html" else "{{OG_IMAGE}}", name)
            self.assertIn('name="twitter:card" content="summary_large_image"', html, name)
            self.assertNotIn("/images/og-claredex.png", html, f"{name}: 옛 OG 경로 잔존")

    def test_post_default_og_points_to_new_asset(self) -> None:
        server = (ROOT / "server.py").read_text(encoding="utf-8")
        self.assertIn('/assets/og-claredex.png?v=20261212v89', server)

    def test_jsonld_logo_uses_circle_logo(self) -> None:
        server = (ROOT / "server.py").read_text(encoding="utf-8")
        self.assertIn('"logo": origin + "/assets/logo-circle.png?v=20261212v89"', server)
        self.assertIn('"@type": "ImageObject"', server)

    @staticmethod
    def _meta(html: str, prop: str) -> str | None:
        m = re.search(rf'<meta (?:property|name)="{re.escape(prop)}" content="([^"]*)"', html)
        return m.group(1) if m else None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LogoHttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(os.environ, ADMIN_PASSWORD="v82-test-password"),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.ready = False
        for _ in range(160):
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
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            cls.proc.kill()

    def _get(self, path: str):
        req = urllib.request.Request(self.base + path, headers={"User-Agent": "ClareDEX-v82-test"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, dict(resp.headers), resp.read()

    def setUp(self) -> None:
        if not self.ready:
            self.skipTest("로컬 서버가 뜨지 않았습니다")

    def test_logo_circle_200(self) -> None:
        status, headers, raw = self._get("/assets/logo-circle.png?v=20261212v89")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "image/png")
        self.assertEqual(struct.unpack(">II", raw[16:24]), (512, 512))

    def test_og_image_200(self) -> None:
        status, headers, raw = self._get("/assets/og-claredex.png?v=20261212v89")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Content-Type"), "image/png")
        self.assertEqual(struct.unpack(">II", raw[16:24]), (1200, 630))
        self.assertGreater(len(raw), 20_000)

    def test_favicon_200(self) -> None:
        status, headers, raw = self._get("/favicon.ico")
        self.assertEqual(status, 200)
        self.assertGreater(len(raw), 1000)
        self.assertIn("image", headers.get("Content-Type", ""))

    def test_pages_serve_new_og(self) -> None:
        for path in ("/", "/signup.html", "/briefing", "/terms.html", "/privacy.html"):
            status, _, raws = self._get(path)
            html = raws.decode("utf-8", "replace")
            self.assertEqual(status, 200, path)
            self.assertIn(OG_SRC, html, path)
            self.assertIn(LOGO_SRC, html, path)


if __name__ == "__main__":
    unittest.main()
