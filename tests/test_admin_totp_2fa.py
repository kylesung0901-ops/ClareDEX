"""어드민 2단계 인증(RFC 6238 TOTP) + `public/briefing.html` 3종 고지 — 회귀 테스트.

무엇을 보는가
  1) 알고리즘: RFC 6238 공식 시험값(8자리) 그대로 · 6자리 · ±1칸 창 · 리플레이 거부
  2) 상태 파일: 발급 → 6자리 확인 → 활성화 → 끄기 · 권한 0600 · 시크릿을 응답에 흘리지 않음
  3) 로그인 호환: 2FA 를 켜지 않은 기본 상태에서는 기존 `{password}` 로그인이 그대로 통과
  4) 켜진 뒤: 코드 없이 401 `totp_required` · 틀린 코드 401 + 감사 로그 · 맞는 코드 200 + 쿠키
  5) 화면: `#security` 2FA 패널 · 로그인 화면 코드 단계 · `briefing.html` 3종 고지(컴플라이언스 점검기 통과)

실행:
    python3 -m pytest tests/test_admin_totp_2fa.py -q          (레포 루트에서)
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

import admin_totp  # noqa: E402
import config  # noqa: E402
import p2  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="claredex-totp-test-"))
TOTP_FILE = TMP / "admin_totp.json"
ADMIN_PASSWORD = "totp-test-password-2026"
HUMAN_UA = ("Mozilla/5.0 (Linux; Android 14; SM-S918N) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/140.0.0.0 Mobile Safari/537.36")


def _request(url: str, method: str = "GET", body: dict | None = None, *,
             cookie: str = "", timeout: float = 15.0):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "*/*", "User-Agent": HUMAN_UA, "X-Forwarded-For": "203.0.113.42"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if cookie:
        headers["Cookie"] = cookie
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read().decode("utf-8", "replace")


def _json(raw: str) -> dict:
    try:
        return json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {"raw": raw[:200]}


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# ====================================================================== 1) 알고리즘
class TotpAlgorithmTest(unittest.TestCase):
    def setUp(self) -> None:
        # RFC 6238 부록 B 의 시드(ASCII "12345678901234567890") — 이 값으로만 공식 시험값이 나온다.
        self.secret = admin_totp.base32_encode(b"12345678901234567890")

    def test_rfc6238_official_vectors(self) -> None:
        vectors = {
            59: "94287082",
            1111111109: "07081804",
            1111111111: "14050471",
            1234567890: "89005924",
            2000000000: "69279037",
            20000000000: "65353130",
        }
        for stamp, expected in vectors.items():
            got = admin_totp.totp(self.secret, at=stamp, digits=8)
            self.assertEqual(got, expected, f"T={stamp}")

    def test_six_digit_code_and_window(self) -> None:
        stamp = 1_800_000_000
        code = admin_totp.totp(self.secret, at=stamp)
        self.assertEqual(len(code), 6)
        self.assertTrue(code.isdigit())
        # 같은 30초 칸 안에서는 같은 코드
        self.assertEqual(admin_totp.totp(self.secret, at=stamp + 5), code)
        # 앞뒤 1칸(±30초)까지 허용
        self.assertIsNotNone(admin_totp.match_code(self.secret, code, at=stamp + 30))
        self.assertIsNotNone(admin_totp.match_code(self.secret, code, at=stamp - 30))
        # 2칸 밖은 거부, 쓰레기 입력도 거부
        self.assertIsNone(admin_totp.match_code(self.secret, code, at=stamp + 90))
        self.assertIsNone(admin_totp.match_code(self.secret, "", at=stamp))
        self.assertIsNone(admin_totp.match_code(self.secret, "12345", at=stamp))
        self.assertIsNone(admin_totp.match_code(self.secret, "abcdef", at=stamp))
        # 공백·하이픈이 섞여도 받아 준다
        self.assertIsNotNone(admin_totp.match_code(self.secret, f"{code[:3]} {code[3:]}", at=stamp))

    def test_secret_and_otpauth_uri(self) -> None:
        secret = admin_totp.generate_secret()
        self.assertEqual(len(secret), 32)              # 20바이트 → base32 32자
        self.assertTrue(all(ch in admin_totp.B32_ALPHABET for ch in secret))
        self.assertEqual(admin_totp.base32_decode(secret), admin_totp.base32_decode(secret.lower()))
        uri = admin_totp.otpauth_uri(secret)
        self.assertTrue(uri.startswith("otpauth://totp/"))
        for piece in (f"secret={secret}", "issuer=", "algorithm=SHA1", "digits=6", "period=30"):
            self.assertIn(piece, uri)


# ====================================================================== 2) 상태 파일
class TotpStateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.path = TMP / f"state-{self._testMethodName}.json"
        if self.path.exists():
            self.path.unlink()

    def test_default_state_is_off(self) -> None:
        self.assertFalse(admin_totp.is_enabled(self.path))
        status = admin_totp.status(self.path)
        self.assertFalse(status["enabled"])
        self.assertFalse(status["pending"])
        self.assertNotIn("secret", status)

    def test_setup_activate_verify_disable(self) -> None:
        setup = admin_totp.start_setup(updated_by="test", path=self.path)
        self.assertEqual(setup["manual_key"], setup["secret"])
        self.assertTrue(self.path.exists())
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        stored = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertFalse(stored["enabled"])
        self.assertTrue(stored["pending_secret"])
        # 발급만 한 상태로는 로그인에 2FA 를 요구하지 않는다
        self.assertFalse(admin_totp.is_enabled(self.path))
        self.assertTrue(admin_totp.status(self.path)["pending"])

        # 틀린 코드로는 켜지지 않는다
        bad = admin_totp.activate("000000", path=self.path, at=1_800_000_000)
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["code"], "invalid_code")
        self.assertFalse(admin_totp.is_enabled(self.path))

        stamp = 1_800_000_000
        good = admin_totp.activate(admin_totp.totp(setup["secret"], at=stamp), path=self.path, at=stamp)
        self.assertTrue(good["ok"])
        self.assertTrue(admin_totp.is_enabled(self.path))
        status = admin_totp.status(self.path)
        self.assertTrue(status["enabled"])
        self.assertFalse(status["pending"])
        self.assertNotIn("secret", status)
        self.assertNotIn("pending_secret", status)

        # 로그인 코드 검증 + 리플레이 거부
        code = admin_totp.totp(setup["secret"], at=stamp + 120)
        self.assertTrue(admin_totp.verify_login(code, path=self.path, at=stamp + 120)["ok"])
        replay = admin_totp.verify_login(code, path=self.path, at=stamp + 120)
        self.assertFalse(replay["ok"])
        self.assertEqual(replay["code"], "replayed_code")
        self.assertFalse(admin_totp.verify_login("000000", path=self.path, at=stamp + 120)["ok"])

        # 끄면 시크릿을 지우고 다시 '꺼짐' 상태로 돌아간다
        admin_totp.disable(path=self.path)
        self.assertFalse(admin_totp.is_enabled(self.path))
        stored = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertIsNone(stored["secret"])
        self.assertFalse(stored["enabled"])

    def test_pending_secret_is_reusable_until_restart(self) -> None:
        first = admin_totp.start_setup(path=self.path)
        again = admin_totp.pending_setup(path=self.path)
        self.assertIsNotNone(again)
        self.assertEqual(again["secret"], first["secret"])       # 화면을 다시 열어도 같은 키
        restarted = admin_totp.start_setup(path=self.path)
        self.assertNotEqual(restarted["secret"], first["secret"])  # 새로 발급하면 이전 키는 폐기


# ====================================================================== 3) HTTP 로그인 플로우
class AdminTotpHttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.port = _free_port()
        cls.base = f"http://127.0.0.1:{cls.port}"
        cls.totp_file = TMP / "http-admin_totp.json"
        cls.auth_file = TMP / "http-admin_auth.json"
        cls.audit_file = TMP / "http-admin_audit.jsonl"
        for path in (cls.totp_file, cls.auth_file, cls.audit_file):
            if path.exists():
                path.unlink()
        env = {
            **os.environ,
            "ADMIN_PASSWORD": ADMIN_PASSWORD,
            "CLAREDEX_ADMIN_AUTH_FILE": str(cls.auth_file),
            "CLAREDEX_ADMIN_AUDIT_FILE": str(cls.audit_file),
            "CLAREDEX_ADMIN_TOTP_FILE": str(cls.totp_file),
            "CLAREDEX_STATS_FETCH": "0",
            "CLAREDEX_EVENT_REMINDERS": "0",
            "CLAREDEX_ALERT_OPS": "0",
        }
        cls.proc = subprocess.Popen(
            [sys.executable, "server.py", "--port", str(cls.port), "--host", "127.0.0.1"],
            cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        cls.ready = False
        for _ in range(160):
            if cls.proc.poll() is not None:
                break
            try:
                status, _, _ = _request(cls.base + "/api/health", timeout=1.5)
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
        if not getattr(self, "ready", False):
            self.skipTest("서버가 떠 있지 않아 HTTP 확인을 건너뜁니다")

    def _login(self, body: dict):
        status, headers, raw = _request(self.base + "/api/admin/login", "POST", body)
        cookie = (headers.get("Set-Cookie") or "").split(";")[0]
        return status, _json(raw), cookie

    def _audit(self) -> list[dict]:
        try:
            lines = self.audit_file.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        out = []
        for line in lines:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return out

    # 알파벳 순서대로 실행된다(a → b → c). 상태 파일을 공유하므로 순서가 곧 시나리오다.

    def test_a_login_without_2fa_is_unchanged(self) -> None:
        status, data, cookie = self._login({"password": ADMIN_PASSWORD})
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("authenticated"))
        self.assertTrue(cookie.startswith("claredex_admin="), cookie)
        self.assertNotIn("totp_required", data)
        self.assertEqual(data.get("expires_in"), 30 * 24 * 3600)  # v73: 어드민 세션 30일
        # 켜지 않은 상태에서는 2FA 관련 필드가 응답에 끼어들지 않는다(기존 클라이언트 100% 호환)
        self.assertNotIn("two_factor", data)
        status, _, raw = _request(self.base + "/api/admin/security", cookie=cookie)
        info = _json(raw)
        self.assertEqual(status, 200)
        self.assertFalse(info["two_factor"]["enabled"])

    def test_b_setup_requires_admin_session(self) -> None:
        status, _, raw = _request(self.base + "/api/admin/totp/setup", "POST", {})
        self.assertEqual(status, 401, raw)
        self.assertNotIn("otpauth://", raw)

    def test_c_activate_login_and_disable_flow(self) -> None:
        status, _, cookie = self._login({"password": ADMIN_PASSWORD})
        self.assertEqual(status, 200)
        self.assertTrue(cookie)

        # 1) 발급 — otpauth URI + 수동 키
        status, _, raw = _request(self.base + "/api/admin/totp/setup", "POST", {}, cookie=cookie)
        setup = _json(raw)
        self.assertEqual(status, 200, setup)
        self.assertTrue(setup["otpauth_uri"].startswith("otpauth://totp/"))
        self.assertEqual(len(setup["manual_key"]), 32)
        secret = setup["manual_key"]
        # 다시 부르면 같은 키(재발급 아님)
        status, _, raw = _request(self.base + "/api/admin/totp/setup", "POST", {}, cookie=cookie)
        self.assertEqual(_json(raw)["manual_key"], secret)

        # 2) 아직 확인 전 — 기존 로그인 그대로
        status, data, _ = self._login({"password": ADMIN_PASSWORD})
        self.assertEqual(status, 200, data)
        self.assertNotIn("totp_required", data)

        # 3) 틀린 코드로 활성화 실패 → 여전히 꺼짐
        status, _, raw = _request(self.base + "/api/admin/totp/activate", "POST",
                                  {"code": "000000"}, cookie=cookie)
        self.assertEqual(status, 400, raw)

        # 4) 맞는 코드로 활성화
        code = admin_totp.totp(secret)
        status, _, raw = _request(self.base + "/api/admin/totp/activate", "POST",
                                  {"code": code}, cookie=cookie)
        activated = _json(raw)
        self.assertEqual(status, 200, activated)
        self.assertTrue(activated["two_factor"]["enabled"])
        self.assertTrue(any(a["action"] == "totp_enable" for a in self._audit()))

        # 5) 켜진 뒤에는 코드 없는 로그인이 401 totp_required (세션 쿠키도 주지 않는다)
        status, data, no_cookie = self._login({"password": ADMIN_PASSWORD})
        self.assertEqual(status, 401, data)
        self.assertTrue(data.get("totp_required"))
        self.assertEqual(no_cookie, "")

        # 6) 틀린 코드 401 + 감사 로그 기록
        status, data, _ = self._login({"password": ADMIN_PASSWORD, "totp_code": "000000"})
        self.assertEqual(status, 401, data)
        self.assertTrue(data.get("totp_required"))
        self.assertTrue(any(a["action"] == "totp_fail" for a in self._audit()))

        # 7) 맞는 코드 → 세션 발급
        status, data, cookie2 = self._login({"password": ADMIN_PASSWORD, "totp_code": code})
        self.assertEqual(status, 200, data)
        self.assertTrue(data.get("authenticated"))
        self.assertTrue(data.get("two_factor"))
        self.assertTrue(cookie2.startswith("claredex_admin="))

        # 8) 같은 코드 재사용(리플레이)은 거부
        status, data, _ = self._login({"password": ADMIN_PASSWORD, "totp_code": code})
        self.assertEqual(status, 401, data)
        self.assertEqual(data.get("code"), "replayed_code")

        # 9) 이미 켜진 상태에서 발급 요청은 409
        status, _, raw = _request(self.base + "/api/admin/totp/setup", "POST", {}, cookie=cookie2)
        self.assertEqual(status, 409, raw)

        # 10) 끄기: 비밀번호가 틀리면 400 이고 2FA 는 그대로
        status, _, raw = _request(self.base + "/api/admin/totp/disable", "POST",
                                  {"password": "wrong-password", "code": code}, cookie=cookie2)
        self.assertEqual(status, 400, raw)
        status, _, raw = _request(self.base + "/api/admin/security", cookie=cookie2)
        self.assertTrue(_json(raw)["two_factor"]["enabled"])

        # 11) 비밀번호가 맞아도 코드가 틀리면 꺼지지 않는다
        status, _, raw = _request(self.base + "/api/admin/totp/disable", "POST",
                                  {"password": ADMIN_PASSWORD, "code": "111111"}, cookie=cookie2)
        self.assertEqual(status, 400, raw)

        # 12) 다음 30초 칸의 코드로 끄기 — 끄고 나면 비밀번호만으로 로그인된다
        stamp = (int(time.time() // admin_totp.TOTP_PERIOD) + 1) * admin_totp.TOTP_PERIOD + 1
        wait = max(0.0, stamp - 0.2 - time.time())
        if wait:
            time.sleep(min(wait, admin_totp.TOTP_PERIOD + 1))
        fresh = admin_totp.totp(secret)
        status, _, raw = _request(self.base + "/api/admin/totp/disable", "POST",
                                  {"password": ADMIN_PASSWORD, "code": fresh}, cookie=cookie2)
        disabled = _json(raw)
        self.assertEqual(status, 200, disabled)
        self.assertFalse(disabled["two_factor"]["enabled"])
        self.assertTrue(any(a["action"] == "totp_disable" for a in self._audit()))
        status, data, cookie3 = self._login({"password": ADMIN_PASSWORD})
        self.assertEqual(status, 200, data)
        self.assertNotIn("totp_required", data)
        self.assertTrue(cookie3.startswith("claredex_admin="))


# ====================================================================== 4) 화면·고지
class TotpUiAndNoticesTest(unittest.TestCase):
    def _read(self, relative: str) -> str:
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_admin_console_has_two_factor_panel(self) -> None:
        console = self._read("public/admin/console.html")
        for marker in ('id="totpPanel"', 'id="totpStartBtn"', 'id="totpCode"',
                       'id="totpActivateBtn"', 'id="totpDisableBtn"', 'id="totpKey"'):
            self.assertIn(marker, console, marker)
        app_js = self._read("public/admin/app.js")
        for marker in ("admin/totp/setup", "admin/totp/activate", "admin/totp/disable",
                       "renderTwoFactor"):
            self.assertIn(marker, app_js, marker)
        gate = self._read("public/admin/index.html")
        self.assertIn('id="totpField"', gate)
        self.assertIn("totp_code", gate)
        self.assertIn("totp_required", gate)

    def test_server_routes_exist(self) -> None:
        server_src = self._read("server.py")
        for route in ("/api/admin/totp/setup", "/api/admin/totp/activate",
                      "/api/admin/totp/cancel", "/api/admin/totp/disable"):
            self.assertIn(f'route == "{route}"', server_src)
        self.assertIn("admin_totp", server_src)
        dockerfile = self._read("Dockerfile")
        self.assertIn("COPY *.py ./", dockerfile)   # admin_totp.py 도 이미지에 들어간다

    def test_briefing_has_three_legal_notices(self) -> None:
        briefing = self._read("public/briefing.html")
        for line in config.LEGAL_NOTICES:
            self.assertIn(line, briefing)
        self.assertIn('class="compliance"', briefing)
        # 신고 상태를 단정하는 표현은 넣지 않는다
        self.assertNotIn("신고번호:", briefing)
        self.assertNotIn("신고를 준비", briefing)

    def test_compliance_scanner_passes_all_public_pages(self) -> None:
        pages = {name: self._read(f"public/{name}")
                 for name in ("index.html", "post.html", "signup.html", "briefing.html")}
        result = p2.scan_notices(pages)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["pages"]["briefing.html"]["missing"], [])
        for page in result["pages"].values():
            self.assertEqual(page["missing"], [])


if __name__ == "__main__":
    unittest.main()
