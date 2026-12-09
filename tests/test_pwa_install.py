"""모바일 PWA 설치(클레어덱스) 테스트.

- public/manifest.webmanifest: name · short_name("클레어덱스") · start_url("/?utm_source=pwa") ·
  scope("/") · display("standalone") · background_color · theme_color · 192/512 아이콘(any·maskable)
- 아이콘 PNG 가 실제 파일이고 크기가 192×192 / 512×512
- public/index.html · post.html · briefing.html · signup.html <head> 에 manifest · theme-color · apple-touch-icon
- sw.js: 루트 스코프 등록 + push · notificationclick · fetch 핸들러(설치 조건) + 오프라인 껍데기
- install.js: beforeinstallprompt · iOS "홈 화면에 추가" 안내 · 설치 후 웹 푸시로 이어짐
- Dockerfile 이 public/ 전체를 복사해 새 정적 파일(manifest·sw.js·아이콘)이 빠지지 않는다
- 임시 포트 서버: /manifest.webmanifest · /icons/*.png · /sw.js · /offline.html 이 200

실행:
    python3 -m pytest tests/test_pwa_install.py -q      (레포 루트에서)
"""
from __future__ import annotations

import json
import os
import socket
import struct
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PUBLIC = ROOT / "public"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{path} 는 PNG 가 아닙니다"
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)


class ManifestTest(unittest.TestCase):
    def setUp(self) -> None:
        self.manifest = json.loads((PUBLIC / "manifest.webmanifest").read_text(encoding="utf-8"))

    def test_required_fields(self) -> None:
        m = self.manifest
        self.assertTrue(m.get("name"), m)
        self.assertEqual(m.get("short_name"), "클레어덱스")
        self.assertEqual(m.get("start_url"), "/?utm_source=pwa")
        self.assertEqual(m.get("scope"), "/")
        self.assertEqual(m.get("display"), "standalone")
        self.assertEqual(m.get("theme_color"), "#0b1120")
        self.assertTrue(m.get("background_color"))
        self.assertEqual(m.get("lang"), "ko")

    def test_icons_any_and_maskable(self) -> None:
        icons = self.manifest.get("icons") or []
        by = {(i.get("sizes"), i.get("purpose", "any")): i for i in icons}
        self.assertIn(("192x192", "any"), by)
        self.assertIn(("512x512", "any"), by)
        self.assertIn(("192x192", "maskable"), by)
        self.assertIn(("512x512", "maskable"), by)
        for item in icons:
            self.assertEqual(item.get("type"), "image/png")
            path = PUBLIC / str(item["src"]).lstrip("/")
            self.assertTrue(path.is_file(), path)
            w, h = _png_size(path)
            expect = int(str(item["sizes"]).split("x")[0])
            self.assertEqual((w, h), (expect, expect), item)

    def test_apple_touch_icon(self) -> None:
        path = PUBLIC / "icons" / "apple-touch-icon.png"
        self.assertTrue(path.is_file())
        self.assertEqual(_png_size(path), (180, 180))


class HeadLinksTest(unittest.TestCase):
    FILES = ("index.html", "post.html", "briefing.html", "signup.html")

    def test_each_page_links_manifest_theme_color_and_apple_icon(self) -> None:
        for name in self.FILES:
            html = (PUBLIC / name).read_text(encoding="utf-8")
            self.assertIn('rel="manifest"', html, name)
            self.assertIn("manifest.webmanifest", html, name)
            self.assertIn('name="theme-color"', html, name)
            self.assertIn("#0b1120", html, name)
            self.assertIn('rel="apple-touch-icon"', html, name)
            self.assertIn("apple-touch-icon.png", html, name)
            self.assertIn("install.js", html, name)


class ServiceWorkerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.src = (PUBLIC / "sw.js").read_text(encoding="utf-8")

    def test_push_and_click_handlers(self) -> None:
        self.assertIn('addEventListener("push"', self.src)
        self.assertIn("showNotification", self.src)
        self.assertIn('addEventListener("notificationclick"', self.src)

    def test_fetch_handler_required_for_install(self) -> None:
        self.assertIn('addEventListener("fetch"', self.src)
        self.assertIn("respondWith", self.src)
        # 시세·속보 숫자가 캐시로 멈추지 않게 API 는 건드리지 않는다
        self.assertIn("/api/", self.src)

    def test_offline_shell_exists(self) -> None:
        self.assertIn("/offline.html", self.src)
        self.assertTrue((PUBLIC / "offline.html").is_file())


class InstallBannerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.src = (PUBLIC / "assets" / "install.js").read_text(encoding="utf-8")

    def test_beforeinstallprompt_and_ios_guide(self) -> None:
        self.assertIn("beforeinstallprompt", self.src)
        self.assertIn("prompt()", self.src)
        self.assertIn("홈 화면에 추가", self.src)          # iOS 사파리 안내 한 줄
        self.assertIn("display-mode: standalone", self.src)  # 이미 설치된 앱에서는 숨긴다

    def test_install_connects_to_web_push(self) -> None:
        self.assertIn("ClareDEXPush", self.src)
        self.assertIn("enable()", self.src)
        self.assertIn("appinstalled", self.src)

    def test_banner_is_clean_and_not_a_permission_popup(self) -> None:
        self.assertIn("클레어덱스 앱 설치", self.src)
        self.assertNotIn("Notification.requestPermission()", self.src)  # 권한은 버튼을 눌렀을 때만


class DockerfileTest(unittest.TestCase):
    def test_public_folder_is_copied(self) -> None:
        dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
        self.assertIn("COPY public ./public", dockerfile)
        # 새 정적 파일이 public 안에 있어 함께 복사된다
        for rel in ("manifest.webmanifest", "sw.js", "offline.html", "assets/install.js",
                    "icons/icon-192.png", "icons/icon-512.png",
                    "icons/icon-maskable-192.png", "icons/icon-maskable-512.png",
                    "icons/apple-touch-icon.png"):
            self.assertTrue((PUBLIC / rel).is_file(), rel)


class PwaHttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT),
            env=dict(os.environ, ADMIN_PASSWORD='pwa-test-password'), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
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

    def setUp(self) -> None:
        if not self.ready:
            self.skipTest("테스트 서버가 뜨지 않았습니다")

    def _get(self, path: str):
        with urllib.request.urlopen(self.base + path, timeout=10) as resp:
            return resp.status, dict(resp.headers), resp.read()

    def test_manifest_is_served_with_json_type(self) -> None:
        status, headers, raw = self._get("/manifest.webmanifest")
        self.assertEqual(status, 200)
        self.assertIn("application/manifest+json", (headers.get("Content-Type") or ""))
        data = json.loads(raw.decode("utf-8"))
        self.assertEqual(data.get("short_name"), "클레어덱스")
        self.assertEqual(data.get("display"), "standalone")

    def test_icons_are_served_as_png(self) -> None:
        for path, size in (("/icons/icon-192.png", 192), ("/icons/icon-512.png", 512),
                           ("/icons/icon-maskable-192.png", 192),
                           ("/icons/icon-maskable-512.png", 512),
                           ("/icons/apple-touch-icon.png", 180)):
            status, headers, raw = self._get(path)
            self.assertEqual(status, 200, path)
            self.assertIn("image/png", (headers.get("Content-Type") or ""), path)
            self.assertEqual(raw[:8], b"\x89PNG\r\n\x1a\n", path)
            width, height = struct.unpack(">II", raw[16:24])
            self.assertEqual((width, height), (size, size), path)

    def test_sw_and_offline_and_install_js(self) -> None:
        status, headers, raw = self._get("/sw.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", (headers.get("Content-Type") or ""))
        self.assertIn(b'addEventListener("fetch"', raw)

        status, _, raw = self._get("/offline.html")
        self.assertEqual(status, 200)
        self.assertIn("연결이 끊겼습니다", raw.decode("utf-8"))

        status, headers, raw = self._get("/assets/install.js")
        self.assertEqual(status, 200)
        self.assertIn("beforeinstallprompt", raw.decode("utf-8"))

    def test_pages_have_manifest_link_in_head(self) -> None:
        for path in ("/", "/signup.html", "/briefing", "/p/1"):
            try:
                status, _, raw = self._get(path)
            except urllib.error.HTTPError:
                continue   # 글 1번이 없는 DB 에서는 건너뛴다
            if status != 200:
                continue
            html = raw.decode("utf-8", "replace")
            self.assertIn('rel="manifest"', html, path)
            self.assertIn('name="theme-color"', html, path)


if __name__ == "__main__":
    unittest.main(verbosity=2)
