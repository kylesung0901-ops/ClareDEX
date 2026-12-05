"""어드민 2단계 인증(RFC 6238 TOTP) — 외부 패키지 없이 표준 라이브러리만 쓴다.

- ``#security`` 화면에서 시크릿을 발급(otpauth:// URI + 수동 입력 키)하고 6자리 코드로 활성화한다.
- 활성화한 뒤에는 ``POST /api/admin/login`` 이 비밀번호 + 6자리 코드를 함께 받아야 세션을 준다.
- **시크릿을 발급하지 않은 기본 상태(상태 파일 없음)에서는 기존 어드민 로그인과 100% 똑같이 동작한다.**

저장 위치(기본 ``data/admin_totp.json``)는 `admin_auth.json` 과 같은 방식으로 docker 볼륨에 남는다.
환경변수 ``CLAREDEX_ADMIN_TOTP_FILE`` 로 경로를 바꿀 수 있다(검증·테스트가 실제 운영 파일을 건드리지 않게).

코드는 RFC 4226(HOTP)/RFC 6238(TOTP) 그대로다:
    counter = floor(unix_time / 30)
    mac     = HMAC-SHA1(secret, counter.to_bytes(8, "big"))
    offset  = mac[-1] & 0x0F
    code    = (int.from_bytes(mac[offset:offset+4], "big") & 0x7FFFFFFF) % 10**6
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import struct
import threading
import time
from pathlib import Path

import config

# ---------------------------------------------------------------- 상수
TOTP_DIGITS = 6
TOTP_PERIOD = 30
TOTP_WINDOW = 1          # 앞뒤 1칸(±30초) 허용 — 휴대폰 시계 오차
SECRET_BYTES = 20        # 160bit (RFC 4226 권장)
ISSUER = "ClareDEX Admin"
ACCOUNT = "admin@claredex.com"
B32_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"

STATE_ENV = "CLAREDEX_ADMIN_TOTP_FILE"

_lock = threading.Lock()


def state_path(path: Path | str | None = None) -> Path:
    """상태 파일 경로 — 인자 > 환경변수 > data/admin_totp.json."""
    if path is not None:
        return Path(path)
    raw = (os.environ.get(STATE_ENV) or "").strip()
    if raw:
        return Path(raw)
    return config.DATA_DIR / "admin_totp.json"


# ---------------------------------------------------------------- base32
def base32_encode(raw: bytes) -> str:
    """base32(패딩 없이) — 인증 앱 수동 입력용 키."""
    return base64.b32encode(raw).decode("ascii").rstrip("=")


def base32_decode(text: str) -> bytes:
    """공백·하이픈·소문자를 받아 준다. O→0, I/L→1 같은 흔한 혼동은 그대로 둔다(알파벳에 없으면 제거)."""
    cleaned = re.sub(r"[^A-Z2-7]", "", str(text or "").upper())
    if not cleaned:
        raise ValueError("빈 시크릿")
    pad = (-len(cleaned)) % 8
    return base64.b32decode(cleaned + "=" * pad, casefold=False)


def normalize_secret(text: str) -> str:
    return re.sub(r"[^A-Z2-7]", "", str(text or "").upper())


# ---------------------------------------------------------------- HOTP / TOTP
def generate_secret(nbytes: int = SECRET_BYTES) -> str:
    """새 시크릿(base32, 패딩 없음). 20바이트 = 32자."""
    return base32_encode(secrets.token_bytes(nbytes))


def counter_at(at: float | int | None = None, period: int = TOTP_PERIOD) -> int:
    when = time.time() if at is None else at
    return int(when // period)


def hotp(secret: str, counter: int, digits: int = TOTP_DIGITS) -> str:
    """RFC 4226 HOTP — counter 는 음수일 수 없다."""
    if counter < 0:
        raise ValueError("counter 는 0 이상이어야 합니다")
    key = base32_decode(secret)
    mac = hmac.new(key, struct.pack(">Q", int(counter)), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    value = struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % (10 ** digits)).zfill(digits)


def totp(secret: str, at: float | int | None = None, digits: int = TOTP_DIGITS,
         period: int = TOTP_PERIOD) -> str:
    """RFC 6238 TOTP — 기본 6자리·30초."""
    return hotp(secret, counter_at(at, period), digits)


def normalize_code(code: object) -> str:
    """'123 456' · '123-456' 도 받아 6자리 숫자만 남긴다."""
    return re.sub(r"\D", "", str(code if code is not None else ""))


def match_code(secret: str, code: object, at: float | int | None = None,
               window: int = TOTP_WINDOW, digits: int = TOTP_DIGITS,
               period: int = TOTP_PERIOD) -> int | None:
    """일치하면 그 코드의 counter 를, 아니면 None. 비교는 타이밍 세이프."""
    text = normalize_code(code)
    if len(text) != digits:
        return None
    base = counter_at(at, period)
    matched: int | None = None
    for step in range(-abs(window), abs(window) + 1):
        counter = base + step
        if counter < 0:
            continue
        if hmac.compare_digest(hotp(secret, counter, digits), text):
            # 창 안에서 가장 최근 것(가장 큰 counter)을 쓴다 — 같은 코드 재사용 판정이 정확해진다.
            if matched is None or counter > matched:
                matched = counter
    return matched


def otpauth_uri(secret: str, account: str = ACCOUNT, issuer: str = ISSUER,
                digits: int = TOTP_DIGITS, period: int = TOTP_PERIOD) -> str:
    from urllib.parse import quote

    label = quote(f"{issuer}:{account}", safe="")
    params = (f"secret={normalize_secret(secret)}&issuer={quote(issuer, safe='')}"
              f"&algorithm=SHA1&digits={digits}&period={period}")
    return f"otpauth://totp/{label}?{params}"


def seconds_left(at: float | int | None = None, period: int = TOTP_PERIOD) -> int:
    when = time.time() if at is None else at
    return int(period - (when % period))


# ---------------------------------------------------------------- 상태 저장
def _empty_state() -> dict:
    return {
        "version": 1,
        "enabled": False,
        "secret": None,
        "pending_secret": None,
        "pending_created_at": None,
        "activated_at": None,
        "last_counter": None,
        "updated_at": None,
        "updated_by": None,
    }


def _read(path: Path) -> dict | None:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001  (파일 없음·형식 오류 → 미설정 상태)
        return None
    if not isinstance(raw, dict):
        return None
    state = _empty_state()
    state.update({k: raw.get(k) for k in state if k in raw})
    state["enabled"] = bool(raw.get("enabled")) and bool(raw.get("secret"))
    return state


def load_state(path: Path | str | None = None) -> dict | None:
    """저장된 상태(없으면 None). 시크릿 원문은 서버 밖으로 내보내지 않는다."""
    return _read(state_path(path))


def _write(state: dict, path: Path | str | None = None) -> dict:
    target = state_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    state = dict(state)
    state["version"] = 1
    state["updated_at"] = config.iso_kst()
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, target)
    return state


def is_enabled(path: Path | str | None = None) -> bool:
    state = load_state(path)
    return bool(state and state.get("enabled"))


def status(path: Path | str | None = None) -> dict:
    """어드민 화면용 요약 — 시크릿 값 자체는 넣지 않는다."""
    state = load_state(path) or _empty_state()
    return {
        "available": True,
        "enabled": bool(state.get("enabled")),
        "activated_at": state.get("activated_at"),
        "pending": bool(state.get("pending_secret") and not state.get("enabled")),
        "pending_created_at": state.get("pending_created_at"),
        "issuer": ISSUER,
        "account": ACCOUNT,
        "digits": TOTP_DIGITS,
        "period": TOTP_PERIOD,
        "window": TOTP_WINDOW,
        "algorithm": "SHA1",
        "last_used_at": state.get("last_used_at"),
    }


def start_setup(updated_by: str = "admin", path: Path | str | None = None,
                issuer: str = ISSUER, account: str = ACCOUNT) -> dict:
    """시크릿을 발급한다. 아직 켜지지 않는다 — 6자리 코드 확인(activate)까지 필요하다."""
    secret = generate_secret()
    with _lock:
        state = load_state(path) or _empty_state()
        state["pending_secret"] = secret
        state["pending_created_at"] = config.iso_kst()
        state["updated_by"] = updated_by or "admin"
        _write(state, path)
    return {
        "ok": True,
        "secret": secret,
        "manual_key": secret,
        "otpauth_uri": otpauth_uri(secret, account=account, issuer=issuer),
        "issuer": issuer,
        "account": account,
        "digits": TOTP_DIGITS,
        "period": TOTP_PERIOD,
        "algorithm": "SHA1",
    }


def pending_setup(path: Path | str | None = None, issuer: str = ISSUER,
                  account: str = ACCOUNT) -> dict | None:
    """발급만 하고 아직 활성화하지 않은 시크릿이 있으면 다시 보여 준다(QR 재스캔용)."""
    state = load_state(path)
    if not state or not state.get("pending_secret") or state.get("enabled"):
        return None
    secret = state["pending_secret"]
    return {
        "ok": True,
        "secret": secret,
        "manual_key": secret,
        "otpauth_uri": otpauth_uri(secret, account=account, issuer=issuer),
        "issuer": issuer,
        "account": account,
        "digits": TOTP_DIGITS,
        "period": TOTP_PERIOD,
        "algorithm": "SHA1",
    }


def activate(code: object, updated_by: str = "admin", path: Path | str | None = None,
             at: float | int | None = None) -> dict:
    """발급한 시크릿에 6자리 코드가 맞으면 2FA 를 켠다."""
    with _lock:
        state = load_state(path)
        if not state or not state.get("pending_secret"):
            return {"ok": False, "code": "no_pending_secret",
                    "error": "먼저 2FA 설정을 시작해 주세요."}
        counter = match_code(state["pending_secret"], code, at=at)
        if counter is None:
            return {"ok": False, "code": "invalid_code",
                    "error": "인증 앱의 6자리 코드가 맞지 않습니다. 기기 시각을 확인해 주세요."}
        state["secret"] = state["pending_secret"]
        state["pending_secret"] = None
        state["pending_created_at"] = None
        state["enabled"] = True
        state["activated_at"] = config.iso_kst()
        # 켤 때 쓴 코드는 '로그인 코드'로 소진하지 않는다 — 켜자마자 첫 로그인이 막히지 않게.
        # (켜기는 로그인한 운영자만 할 수 있으므로 이 코드가 재사용돼도 위험하지 않다)
        state["last_counter"] = None
        state["last_used_at"] = config.iso_kst()
        state["updated_by"] = updated_by or "admin"
        _write(state, path)
    return {"ok": True, "enabled": True, "activated_at": state["activated_at"]}


def cancel_setup(path: Path | str | None = None) -> dict:
    with _lock:
        state = load_state(path)
        if not state or not state.get("pending_secret"):
            return {"ok": True, "pending": False}
        state["pending_secret"] = None
        state["pending_created_at"] = None
        _write(state, path)
    return {"ok": True, "pending": False}


def disable(updated_by: str = "admin", path: Path | str | None = None) -> dict:
    """2FA 를 끈다 — 호출 쪽이 비밀번호(+코드)를 먼저 확인한다."""
    with _lock:
        state = load_state(path) or _empty_state()
        state["enabled"] = False
        state["secret"] = None
        state["pending_secret"] = None
        state["pending_created_at"] = None
        state["activated_at"] = None
        state["last_counter"] = None
        state["updated_by"] = updated_by or "admin"
        _write(state, path)
    return {"ok": True, "enabled": False}


def verify_login(code: object, path: Path | str | None = None,
                 at: float | int | None = None) -> dict:
    """활성화된 시크릿으로 로그인 코드를 검증한다. 같은 코드 재사용(리플레이)은 거부한다."""
    state = load_state(path)
    if not state or not state.get("enabled") or not state.get("secret"):
        return {"ok": False, "code": "not_enabled", "error": "2FA 가 켜져 있지 않습니다."}
    counter = match_code(state["secret"], code, at=at)
    if counter is None:
        return {"ok": False, "code": "invalid_code", "error": "인증 앱의 6자리 코드가 맞지 않습니다."}
    with _lock:
        state = load_state(path)
        if not state or not state.get("enabled") or not state.get("secret"):
            return {"ok": False, "code": "not_enabled", "error": "2FA 가 켜져 있지 않습니다."}
        last = state.get("last_counter")
        if last is not None and counter <= int(last):
            return {"ok": False, "code": "replayed_code",
                    "error": "이미 사용한 코드입니다. 인증 앱의 새 코드를 입력해 주세요."}
        state["last_counter"] = counter
        state["last_used_at"] = config.iso_kst()
        _write(state, path)
    return {"ok": True, "counter": counter}
