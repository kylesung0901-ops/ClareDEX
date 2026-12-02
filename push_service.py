"""웹 푸시(Service Worker + PushManager + VAPID) 발송 모듈.

- VAPID 키: `VAPID_PUBLIC_KEY`·`VAPID_PRIVATE_KEY`·`VAPID_SUBJECT` 환경변수가 있으면 그대로 쓰고,
  없으면 `data/vapid_keys.json` 에 만들어 영구 보관한다(서버를 다시 띄워도 같은 키).
- 구독은 DB(`push_subscriptions`)에 둔다. 만료(404/410) 응답을 받은 구독은 active=0 으로 내려
  다음 발송에서 건너뛴다(구독 기록 자체는 지우지 않는다 — 발송 이력을 사실대로 남긴다).
- 발송 라이브러리(pywebpush)가 없거나 한 건이 실패해도 호출한 쪽(수집기·서버)을 멈추지 않는다.
  테스트에서는 send_fn 을 넣어 네트워크 없이 검증한다.
"""
from __future__ import annotations

import base64
import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import config

DEFAULT_SUBJECT = "mailto:AdminContact@claredex.com"
PUSH_ICON = "/images/og-claredex.png"
PUSH_TTL_SECONDS = 600
PUSH_TIMEOUT_SECONDS = 10
MAX_ENDPOINT_LENGTH = 1000
# 야간(22:00–07:00 KST)에 '야간 알림'을 끈 회원에게는 푸시도 보내지 않는다(문자와 같은 규칙).
QUIET_START_HOUR = 22
QUIET_END_HOUR = 7

_KEY_LOCK = threading.Lock()
_KEY_CACHE: dict[str, dict] = {}
_VAPID_CACHE: dict[str, Any] = {}


# ------------------------------------------------------------------ VAPID 키
def key_path() -> Path:
    """키 파일 경로 — 테스트·운영에서 CLAREDEX_VAPID_KEY_FILE 로 바꿀 수 있다."""
    override = (os.environ.get("CLAREDEX_VAPID_KEY_FILE") or "").strip()
    return Path(override) if override else (config.DATA_DIR / "vapid_keys.json")


def subject() -> str:
    return (os.environ.get("VAPID_SUBJECT") or "").strip() or DEFAULT_SUBJECT


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64u_decode(text: str) -> bytes:
    value = str(text or "").strip()
    if not value:
        raise ValueError("빈 키")
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _env_keys() -> tuple[str, str]:
    return ((os.environ.get("VAPID_PUBLIC_KEY") or "").strip(),
            (os.environ.get("VAPID_PRIVATE_KEY") or "").strip())


def _generate_keys() -> dict:
    """P-256 키 한 쌍을 만들어 base64url 로 담는다."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    private_key = ec.generate_private_key(ec.SECP256R1())
    private_raw = private_key.private_numbers().private_value.to_bytes(32, "big")
    public_raw = private_key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return {"public_key": _b64u_encode(public_raw), "private_key": _b64u_encode(private_raw)}


def _public_from_private(private_key: str) -> str:
    """개인키만 있을 때 공개키를 계산한다(브라우저 applicationServerKey 용)."""
    from cryptography.hazmat.primitives import serialization

    vapid = _vapid(private_key)
    public_raw = vapid.public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return _b64u_encode(public_raw)


def _valid_private(value: str) -> bool:
    try:
        return len(_b64u_decode(value)) == 32
    except Exception:  # noqa: BLE001
        return False


def _valid_public(value: str) -> bool:
    try:
        raw = _b64u_decode(value)
    except Exception:  # noqa: BLE001
        return False
    return len(raw) in (64, 65) and raw[0] == 4


def load_keys(path: Path | None = None, *, refresh: bool = False) -> dict:
    """VAPID 키를 돌려준다 — 환경변수 우선, 없으면 파일에 만들고 재사용한다.

    반환: {public_key, private_key, subject, source: 'env'|'file', created_at}
    """
    env_public, env_private = _env_keys()
    if env_private and not _valid_private(env_private):
        raise ValueError("VAPID_PRIVATE_KEY 형식이 올바르지 않습니다 (base64url 32바이트).")
    if env_private:
        public = env_public or _public_from_private(env_private)
        if not _valid_public(public):
            raise ValueError("VAPID_PUBLIC_KEY 형식이 올바르지 않습니다 (base64url 65바이트).")
        return {"public_key": public, "private_key": env_private,
                "subject": subject(), "source": "env", "created_at": None}

    target = Path(path) if path else key_path()
    cache_key = str(target)
    with _KEY_LOCK:
        if not refresh and cache_key in _KEY_CACHE:
            return dict(_KEY_CACHE[cache_key])
        data: dict = {}
        if target.is_file():
            try:
                loaded = json.loads(target.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    data = loaded
            except Exception:  # noqa: BLE001 — 깨진 파일은 새로 만든다
                data = {}
        public = str(data.get("public_key") or "")
        private = str(data.get("private_key") or "")
        if not (_valid_private(private) and _valid_public(public)):
            generated = _generate_keys()
            data = {**generated, "created_at": config.iso_kst()}
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, target)
        record = {
            "public_key": data["public_key"],
            "private_key": data["private_key"],
            "subject": subject(),
            "source": "file",
            "created_at": data.get("created_at"),
        }
        _KEY_CACHE[cache_key] = record
        return dict(record)


def public_key(path: Path | None = None) -> str:
    return load_keys(path)["public_key"]


def configured() -> bool:
    try:
        return bool(public_key()) and bool(load_keys()["private_key"])
    except Exception:  # noqa: BLE001
        return False


def _vapid(private_key: str):
    cached = _VAPID_CACHE.get(private_key)
    if cached is not None:
        return cached
    from py_vapid import Vapid

    vapid = Vapid.from_string(private_key=private_key)
    _VAPID_CACHE[private_key] = vapid
    return vapid


# ------------------------------------------------------------------ 페이로드
def _clip(text: Any, limit: int) -> str:
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "…"


def is_quiet_hours(now: datetime) -> bool:
    return now.hour >= QUIET_START_HOUR or now.hour < QUIET_END_HOUR


def build_breaking_payload(post: dict) -> dict:
    """S/A등급 속보 1건 → Service Worker 가 showNotification 으로 띄울 JSON."""
    level = str(post.get("importance") or "").upper()
    label = config.breaking_alert_label(level)
    title = _clip(post.get("title") or "새 공식 속보", 70)
    summary = post.get("summary_lines") or []
    if isinstance(summary, str):
        summary = [summary]
    body = _clip(post.get("market_impact") or (summary[0] if summary else ""), 120)
    post_id = post.get("id")
    try:
        post_id = int(post_id) if post_id is not None else None
    except (TypeError, ValueError):
        post_id = None
    return {
        "title": f"[클레어덱스 {label}] {title}",
        "body": body or "3초 요약과 시장 영향 한 줄을 지금 확인하세요.",
        "url": f"/#post-{post_id}" if post_id else "/#breaking",
        "tag": f"claredex-post-{post_id}" if post_id else "claredex-post",
        "importance": level,
        "post_id": post_id,
        "icon": PUSH_ICON,
        "badge": PUSH_ICON,
        "sent_at": config.iso_kst(),
    }


def build_event_reminder_payload(reminder: dict) -> dict:
    """공식 일정 '발표 N분 전' 알림 1건 → Service Worker 알림 JSON."""
    title = _clip(reminder.get("event_title") or "공식 일정", 70)
    lead = int(reminder.get("lead_minutes") or config.EVENT_REMINDER_LEAD_MINUTES)
    when = ""
    try:
        when = config.fmt_kst(config.parse_kst(str(reminder.get("event_at"))), "%m/%d %H:%M")
    except Exception:  # noqa: BLE001 — 시각 표기가 빠져도 알림은 보낸다
        when = ""
    return {
        "title": f"[클레어덱스 일정] {lead}분 뒤 {title}",
        "body": (f"{when} KST 발표 예정입니다. 발표 전 확인할 3가지를 지금 확인하세요."
                 if when else "발표가 다가옵니다. 발표 전 확인할 3가지를 지금 확인하세요."),
        "url": "/#calendar",
        "tag": f"claredex-event-{reminder.get('event_id') or 'reminder'}",
        "event_id": reminder.get("event_id"),
        "icon": PUSH_ICON,
        "badge": PUSH_ICON,
        "sent_at": config.iso_kst(),
    }


def send_event_reminder(conn, reminder: dict,
                        send_fn: Callable[[dict, dict], dict] | None = None) -> dict:
    """예약한 회원 번호의 푸시 구독으로 '발표 N분 전' 알림을 보낸다(문자 발송 없음)."""
    import db  # 순환 임포트 방지

    phone = str(reminder.get("phone") or "").strip()
    result = {"ok": False, "sent": 0, "failed": 0, "expired": 0, "total": 0,
              "code": None, "error": None}
    if not phone:
        result.update(code="phone_required", error="예약에 휴대폰 번호가 없습니다.")
        return result
    subscriptions = db.list_push_subscriptions(conn, active_only=True, phone=phone)
    result["total"] = len(subscriptions)
    if not subscriptions:
        result.update(code="not_subscribed",
                      error="이 번호로 등록된 푸시 구독이 없습니다. 이 기기에서 푸시를 켜면 알림을 받을 수 있습니다.")
        return result
    payload = build_event_reminder_payload(reminder)
    when = config.iso_kst()
    for row in subscriptions:
        outcome = _safe_send(send_fn, _subscription_dict(row), payload)
        if outcome.get("ok"):
            result["sent"] += 1
            db.mark_push_sent(conn, str(row.get("endpoint")), when)
        else:
            result["failed"] += 1
            if outcome.get("expired"):
                result["expired"] += 1
                db.deactivate_push_subscription(conn, str(row.get("endpoint")))
    result["ok"] = result["sent"] > 0
    if not result["ok"] and not result["error"]:
        result.update(code="send_failed", error="예약 알림을 보내지 못했습니다.")
    return result


def build_test_payload() -> dict:
    return {
        "title": "[클레어덱스] 테스트 푸시",
        "body": "이 알림이 잠금화면에 보이면 이 기기의 푸시 알림이 켜진 것입니다.",
        "url": "/#breaking",
        "tag": "claredex-test",
        "test": True,
        "icon": PUSH_ICON,
        "badge": PUSH_ICON,
        "sent_at": config.iso_kst(),
    }


# ------------------------------------------------------------------ 발송
def _default_send(subscription: dict, payload: dict) -> dict:
    """실제 웹 푸시 1건. 실패 응답(404/410)은 expired 로 알린다."""
    endpoint = str(subscription.get("endpoint") or "")
    keys = subscription.get("keys") or {}
    p256dh = str(keys.get("p256dh") or subscription.get("p256dh") or "")
    auth = str(keys.get("auth") or subscription.get("auth") or "")
    if not (endpoint and p256dh and auth):
        return {"ok": False, "status": None, "expired": False,
                "error": "구독 정보(endpoint·p256dh·auth)가 불완전합니다."}
    try:
        from pywebpush import webpush
    except Exception as exc:  # noqa: BLE001 — 라이브러리 미설치가 서버를 멈추지 않는다
        return {"ok": False, "status": None, "expired": False,
                "error": f"pywebpush 미설치: {exc}", "unavailable": True}
    keys_record = load_keys()
    try:
        response = webpush(
            subscription_info={"endpoint": endpoint, "keys": {"p256dh": p256dh, "auth": auth}},
            data=json.dumps(payload, ensure_ascii=False),
            vapid_private_key=_vapid(keys_record["private_key"]),
            vapid_claims={"sub": keys_record["subject"]},
            ttl=PUSH_TTL_SECONDS,
            timeout=PUSH_TIMEOUT_SECONDS,
        )
    except Exception as exc:  # noqa: BLE001 — WebPushException 포함
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
        return {"ok": False, "status": status, "expired": status in (404, 410),
                "error": _clip(exc, 200)}
    status = getattr(response, "status_code", 201)
    return {"ok": 200 <= int(status) < 300, "status": int(status),
            "expired": int(status) in (404, 410), "error": None}


def _safe_send(send_fn: Callable[[dict, dict], dict] | None, sub: dict, payload: dict) -> dict:
    fn = send_fn or _default_send
    try:
        result = fn(sub, payload)
    except Exception as exc:  # noqa: BLE001 — 한 건 실패가 전체를 멈추지 않는다
        return {"ok": False, "status": None, "expired": False, "error": _clip(exc, 200)}
    if isinstance(result, bool):  # 간단한 스텁 허용
        return {"ok": result, "status": 201 if result else None, "expired": False, "error": None}
    if not isinstance(result, dict):
        return {"ok": False, "status": None, "expired": False,
                "error": "발송 결과를 확인할 수 없습니다."}
    return result


def _subscription_dict(row: dict) -> dict:
    """DB 행 → webpush 가 받는 구독 모양."""
    return {
        "endpoint": row.get("endpoint"),
        "p256dh": row.get("p256dh"),
        "auth": row.get("auth"),
        "user_phone": row.get("user_phone"),
        "keys": {"p256dh": row.get("p256dh"), "auth": row.get("auth")},
    }


def broadcast_breaking_post(conn, post: dict, send_fn: Callable[[dict, dict], dict] | None = None,
                            now: datetime | None = None) -> dict:
    """새 S/A등급 속보 1건을 등록된 웹 푸시 구독자에게 보낸다.

    · 대상 글: importance 가 S/A 이고 status 가 published 인 글만(숨김·초안은 보내지 않는다).
    · 회원 번호가 연결된 구독은 '내 알림 설정'의 등급(S_only → S만)과 관심종목을 따른다.
      번호 없는 구독(가입 전에 이 기기만 켠 경우)은 등록한 그대로 S/A 를 모두 받는다.
    · 만료(404/410) 응답을 받은 구독은 active=0 으로 내린다.
    """
    import db  # 순환 임포트 방지

    result = {"ok": True, "post_id": None, "importance": None, "total": 0,
              "sent": 0, "failed": 0, "expired": 0, "skipped_preference": 0,
              "quiet_hours": 0, "test_mode": 0}
    if not isinstance(post, dict):
        return result
    resolved = post
    post_id = post.get("id")
    if post_id is not None:
        try:
            stored = db.get_post(conn, int(post_id))
            if stored:
                resolved = stored
        except Exception:  # noqa: BLE001 — 조회 실패는 넘긴 값으로 판단한다
            resolved = post
    if str(resolved.get("status") or "published") != "published":
        return result
    level = str(resolved.get("importance") or "").upper()
    if level not in config.BREAKING_ALERT_LEVELS:
        return result
    result["post_id"] = resolved.get("id")
    result["importance"] = level

    subscriptions = db.list_push_subscriptions(conn, active_only=True)
    result["total"] = len(subscriptions)
    if not subscriptions:
        return result

    payload = build_breaking_payload(resolved)
    now_dt = now or config.now_kst()
    when = config.iso_kst(now_dt)
    quiet = is_quiet_hours(now_dt)
    members: dict[str, dict | None] = {}
    for row in subscriptions:
        phone = str(row.get("user_phone") or "").strip()
        member = None
        if phone:
            if phone not in members:
                members[phone] = db.get_user_by_phone(conn, phone)
            member = members[phone]
        if member:
            threshold = db.normalize_alert_threshold(member.get("alert_threshold"))
            if threshold == "S_only" and level != "S":
                result["skipped_preference"] += 1
                continue
            watchlist = member.get("watchlist") or []
            if watchlist and not db.post_watch_assets(resolved, watchlist):
                result["skipped_preference"] += 1
                continue
            # 야간 알림을 끈 회원은 밤에 깨우지 않는다(문자 발송과 같은 규칙).
            sms_enabled = member.get("sms_enabled")
            sms_enabled = True if sms_enabled is None else bool(int(sms_enabled))
            if quiet and not sms_enabled:
                result["quiet_hours"] += 1
                continue
        outcome = _safe_send(send_fn, _subscription_dict(row), payload)
        if outcome.get("ok"):
            result["sent"] += 1
            if outcome.get("test_mode"):
                result["test_mode"] += 1
            db.mark_push_sent(conn, str(row.get("endpoint")), when)
        else:
            result["failed"] += 1
            if outcome.get("expired"):
                result["expired"] += 1
                db.deactivate_push_subscription(conn, str(row.get("endpoint")))
    return result


def send_test_push(conn, endpoint: str | None = None, phone: str | None = None,
                   send_fn: Callable[[dict, dict], dict] | None = None) -> dict:
    """이 기기(또는 이 번호의 최근 구독)로 테스트 푸시 1건."""
    import db  # 순환 임포트 방지

    row = None
    if endpoint:
        row = db.get_push_subscription(conn, endpoint)
    elif phone:
        rows = db.list_push_subscriptions(conn, active_only=True, phone=phone)
        row = rows[0] if rows else None
    if not row:
        return {"ok": False, "code": "not_subscribed",
                "error": "이 기기의 푸시 구독을 찾지 못했습니다. 푸시 알림을 먼저 켜 주세요."}
    if not int(row.get("active") or 0):
        return {"ok": False, "code": "subscription_inactive",
                "error": "이 기기의 푸시 구독이 만료되었습니다. 푸시 알림을 다시 켜 주세요."}
    payload = build_test_payload()
    outcome = _safe_send(send_fn, _subscription_dict(row), payload)
    if outcome.get("ok"):
        db.mark_push_sent(conn, str(row.get("endpoint")), config.iso_kst())
        return {"ok": True, "sent": True, "status": outcome.get("status"),
                "endpoint_tail": str(row.get("endpoint"))[-12:],
                "message": "테스트 푸시를 보냈습니다. 잠금화면 알림을 확인해 주세요."}
    if outcome.get("expired"):
        db.deactivate_push_subscription(conn, str(row.get("endpoint")))
        return {"ok": False, "code": "subscription_expired", "status": outcome.get("status"),
                "error": "푸시 구독이 만료되었습니다. 푸시 알림을 다시 켜 주세요."}
    if outcome.get("unavailable"):
        return {"ok": False, "code": "push_unavailable",
                "error": "서버에 푸시 발송 라이브러리가 준비되지 않았습니다."}
    # 기술 오류 문구는 사용자 화면에 그대로 내보내지 않는다(서버 로그·테스트에서만 확인).
    return {"ok": False, "code": "send_failed", "status": outcome.get("status"),
            "error": "테스트 푸시를 보내지 못했습니다. 잠시 후 다시 시도해 주세요."}
