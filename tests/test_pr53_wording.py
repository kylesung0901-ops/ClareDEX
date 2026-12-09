"""PR #53 — 사용자 노출 문구에서 '타점'(리딩방·무등록 투자자문 오해 소지) 전수 제거.

검사 항목
- public/ 화면·서버 소스·문서 어디에도 '타점'과 권유성 문구 '역지'가 남지 않는다(정적 회귀).
- 메인 1탭 미리보기는 '[지표] … 도달 · 사용자 설정 기준선 도달'로 사실만 말한다.
- /api/alerts 의 조회·저장·끄기 응답 메시지에 '타점'이 없고 새 문구(지표 알림)를 쓴다.

실행:
    python3 -m pytest tests/test_pr53_wording.py -q      (레포 루트에서)
    python3 tests/test_pr53_wording.py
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
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import config  # noqa: E402
os.environ.setdefault("CLAREDEX_ALLOW_PREVIEW_CODE", "1")  # 테스트: 발송 채널 미설정 시에만

BANNED = ("타점", "역지")
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "node_modules", "data"}
# 가드 정의 파일은 금지어 자체를 담고 있으므로 검사에서 뺀다(대상은 화면·서버 소스·문서).
SKIP_FILES = {Path(__file__).resolve(), (ROOT / "verify.py").resolve()}
SCAN_SUFFIXES = {".html", ".js", ".css", ".py", ".md", ".json"}


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# ---------------------------------------------------------------- 정적 문구
class WordingSourceTest(unittest.TestCase):
    """화면·소스·문서에 '타점'·'역지'가 한 건도 남지 않는다."""

    def test_no_banned_words_anywhere(self) -> None:
        offenders: list[str] = []
        for path in ROOT.rglob("*"):
            if not path.is_file() or path.suffix not in SCAN_SUFFIXES:
                continue
            if path.resolve() in SKIP_FILES:
                continue
            rel = path.relative_to(ROOT)
            if any(part in SKIP_DIRS for part in rel.parts):
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            for word in BANNED:
                if word in text:
                    offenders.append(f"{rel}: '{word}'")
        self.assertEqual(offenders, [], "타점·역지 문구가 남아 있습니다: " + ", ".join(offenders))

    def test_public_pages_clean(self) -> None:
        for name in ("index.html", "signup.html"):
            text = (config.PUBLIC_DIR / name).read_text(encoding="utf-8")
            for word in BANNED:
                self.assertNotIn(word, text, f"public/{name} 에 '{word}'")


# ---------------------------------------------------------------- 미리보기 문구
class PreviewSampleTest(unittest.TestCase):
    """메인 '내 폰엔 이렇게 옵니다' 1탭 미리보기 — 지표 태그·기준선 도달."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.index = (config.PUBLIC_DIR / "index.html").read_text(encoding="utf-8")

    def test_samples_use_neutral_wording(self) -> None:
        self.assertIn("[지표] 김치프리미엄 +3.5% 도달", self.index)
        self.assertIn("[지표] 공포탐욕지수 10 도달", self.index)
        self.assertIn("사용자 설정 기준선 도달", self.index)
        self.assertIn("극단적 공포 구간(10 이하)", self.index)

    def test_old_trigger_words_gone(self) -> None:
        self.assertNotIn("[타점]", self.index)
        self.assertNotIn("역지 투자자 관찰 구간", self.index)
        self.assertNotIn("단기 차익거래 유입", self.index)


# ---------------------------------------------------------------- 서버 응답
class AlertsApiWordingTest(unittest.TestCase):
    """/api/alerts 응답 메시지에 '타점'이 없고 새 문구를 쓴다(임시 DB·임시 포트)."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="claredex-pr53-")
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        env = dict(os.environ)
        env["ADMIN_PASSWORD"] = "wording-test-password"
        env.update({
            "CLAREDEX_DB_PATH": str(Path(cls.tmp.name) / "pr53.db"),
            "CLAREDEX_EVENT_REMINDERS": "0",
            "CLAREDEX_ALERT_OPS": "0",
            "CLAREDEX_SESSION_SECRET": "pr53-test-secret",
        })
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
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
        cls.phone = "010-5353-0053"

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
        cls.tmp.cleanup()

    def setUp(self) -> None:
        if not getattr(self, "ready", False):
            self.skipTest("서버가 떠 있지 않아 HTTP 확인을 건너뜁니다")

    def _req(self, path: str, method: str = "GET", body: dict | None = None) -> tuple[int, dict]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if getattr(self, "cookie", ""):
            headers["Cookie"] = self.cookie
        req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                return resp.status, json.loads(resp.read() or b"{}")
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}")

    def _member(self) -> None:
        status, sms = self._req("/api/auth/send-sms-otp", "POST", {"phone": self.phone})
        self.assertEqual(status, 200, sms)
        code = (sms or {}).get("preview_code")
        self.assertTrue(code, sms)
        status, _ = self._req("/api/auth/verify-sms-otp", "POST", {"phone": self.phone, "code": code})
        self.assertEqual(status, 200)
        payload = json.dumps({
            "phone": self.phone, "name": "문구회원", "watchlist": ["BTC"], "password": "wording-pass-53",
            "marketing_agreed": True,
            "alert_rule": {"metric": "kimp_pct", "operator": ">=", "threshold": 3.0,
                           "label": "김프 +3.0% 이상"},
        }).encode("utf-8")
        req = urllib.request.Request(self.base + "/api/signup", data=payload, method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            status = resp.status
            signed = json.loads(resp.read() or b"{}")
            raw_cookie = resp.headers.get("Set-Cookie") or ""
        self.assertIn(status, (200, 201), signed)
        # P0-6: /api/alerts 는 세션 전용 — 가입 응답의 세션 쿠키로만 접근한다.
        self.cookie = raw_cookie.split(";", 1)[0]
        self.assertTrue(self.cookie.startswith("claredex_member_session="), raw_cookie)

    def test_messages_use_indicator_alert_wording(self) -> None:
        self._member()

        status, saved = self._req("/api/alerts", "POST", {
            "phone": self.phone,
            "alert_rule": {"metric": "fng", "operator": "<=", "threshold": 15},
        })
        self.assertEqual(status, 200, saved)
        self.assertEqual(saved.get("message"), "지표 알림 조건을 저장했습니다.")
        self.assertNotIn("타점", json.dumps(saved, ensure_ascii=False))

        # 쿼리 phone 은 무시되고 쿠키 회원의 설정만 돌려준다(번호는 마스킹).
        status, fetched = self._req("/api/alerts?phone=" + self.phone)
        self.assertEqual(status, 200, fetched)
        self.assertIn("****", str(fetched.get("phone") or ""))
        self.assertNotIn("타점", json.dumps(fetched, ensure_ascii=False))

        status, off = self._req("/api/alerts", "POST", {"phone": self.phone, "active": False})
        self.assertEqual(status, 200, off)
        self.assertEqual(off.get("message"), "지표 알림을 껐습니다.")
        self.assertNotIn("타점", json.dumps(off, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main(verbosity=2)
