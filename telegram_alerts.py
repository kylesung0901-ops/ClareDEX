"""단방향 텔레그램 알림 봇 (PR #44).

회원이 웹에서 연결 링크(`https://t.me/{bot}?start={token}`)를 눌러 봇을 열면 chat_id 가 회원에게 붙고,
그 뒤로는 서버가 보내는 알림만 도착한다. 사용자가 봇에 무슨 말을 보내든 고정 안내 한 줄만 답한다.

  · /start <token>  → 연결 (토큰은 30분 만료 · 1회용)
  · 그 밖의 모든 메시지 → "고객지원은 https://t.me/claredex_kr 입니다. 개별 투자 상담은 불가합니다."

봇은 환경변수로만 켠다(웹훅 secret 도 함께). 토큰이 없으면 링크를 만들지 않고 '설정 필요'를 그대로 알린다.
  CLAREDEX_TELEGRAM_ALERT_BOT_USERNAME   예: claredex_alert_bot
  CLAREDEX_TELEGRAM_ALERT_BOT_TOKEN      BotFather 토큰
  CLAREDEX_TELEGRAM_WEBHOOK_SECRET       /api/telegram/webhook/<secret> 경로 값
"""
from __future__ import annotations

import json
import os
import re
import secrets
import urllib.request
from datetime import datetime

import config
import utm

HELP_REPLY = "고객지원은 https://t.me/claredex_kr 입니다. 개별 투자 상담은 불가합니다."
LINK_OK_REPLY = ("클레어덱스 알림이 연결되었습니다. 이제 S등급 속보와 아침 브리핑을 이 대화로 보내 드립니다.\n"
                 "질문·상담은 고객지원 https://t.me/claredex_kr 로 부탁드립니다.")
LINK_EXPIRED_REPLY = ("연결 링크가 만료되었거나 이미 사용되었습니다. "
                      + utm.site_link("telegram_bot", "/briefing", campaign="telegram_relink")
                      + " 에서 새 연결 링크를 만들어 주세요.")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
POLL_STATE_PATH = config.DATA_DIR / "telegram_poll_state.json"


def bot_username() -> str:
    return str(os.environ.get("CLAREDEX_TELEGRAM_ALERT_BOT_USERNAME") or "").strip().lstrip("@")


def bot_token() -> str:
    return str(os.environ.get("CLAREDEX_TELEGRAM_ALERT_BOT_TOKEN") or "").strip()


def webhook_secret() -> str:
    return str(os.environ.get("CLAREDEX_TELEGRAM_WEBHOOK_SECRET") or "").strip()


def configured() -> bool:
    return bool(bot_username() and bot_token())


def new_link_token() -> str:
    return secrets.token_urlsafe(24)


def deep_link(token: str) -> str | None:
    """t.me 딥링크. 봇 사용자명이 설정되지 않았으면 링크를 만들지 않는다(가짜 주소 금지)."""
    username = bot_username()
    if not username or not TOKEN_RE.match(str(token or "")):
        return None
    return f"https://t.me/{username}?start={token}"


# ---------------------------------------------------------------- 텔레그램 API

def post_json(url: str, payload: dict, timeout: float = 10.0) -> dict:
    """텔레그램 Bot API 호출 — 테스트에서는 이 함수만 바꾼다."""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except Exception as exc:  # noqa: BLE001 — 발송 실패는 호출한 쪽이 기록한다
        return {"ok": False, "error": str(exc)}


def get_json(url: str, timeout: float = 10.0) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8") or "{}")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def with_notice(text: str) -> str:
    """P0-7: 봇 메시지에도 3종 고지 한 줄을 붙인다(이미 있으면 두 번 넣지 않는다)."""
    body = str(text or "").rstrip()
    if not body or "유사투자자문업자" in body:
        return body
    return f"{body}\n\n{config.TELEGRAM_NOTICE}"


def send_message(chat_id: str | int, text: str, post_fn=None) -> dict:
    """봇 → 회원 1:1 메시지. 실패하면 {ok: False, error} 를 그대로 돌려준다."""
    text = with_notice(text)
    if not configured():
        return {"ok": False, "error": "bot_token_unconfigured"}
    if str(os.environ.get("CLAREDEX_TELEGRAM_DRY_RUN", "")).strip().lower() in ("1", "true", "yes"):
        # 시험·오프라인 환경: 실제 발송 없이 성공으로 처리한다(발송 로그로 확인).
        return {"ok": True, "dry_run": True}
    payload = {"chat_id": str(chat_id), "text": text, "disable_web_page_preview": True}
    url = f"https://api.telegram.org/bot{bot_token()}/sendMessage"
    result = (post_fn or post_json)(url, payload)
    return result if isinstance(result, dict) else {"ok": False, "error": "invalid_response"}


# ---------------------------------------------------------------- 업데이트 처리

def _message_of(update: dict) -> dict | None:
    for key in ("message", "edited_message", "channel_post"):
        msg = update.get(key) if isinstance(update, dict) else None
        if isinstance(msg, dict):
            return msg
    return None


def handle_update(conn, update: dict, reply_fn=None, now: datetime | None = None) -> dict:
    """봇이 받은 업데이트 1건 — 연결 또는 고정 안내. 그 밖의 동작은 하지 않는다."""
    import db

    now = now or config.now_kst()
    msg = _message_of(update)
    if not msg:
        return {"ok": True, "action": "ignored", "reason": "no_message"}
    chat = msg.get("chat") or {}
    chat_id = str(chat.get("id") or "").strip()
    if not chat_id:
        return {"ok": True, "action": "ignored", "reason": "no_chat"}
    text = str(msg.get("text") or "").strip()
    reply_fn = reply_fn or send_message

    if text.startswith("/start"):
        parts = text.split()
        token = parts[1].strip() if len(parts) > 1 else ""
        link = db.get_telegram_link(conn, token, now=now) if token else None
        if not link or link.get("used") or link.get("expired"):
            reply_fn(chat_id, LINK_EXPIRED_REPLY)
            return {"ok": True, "action": "link_failed", "chat_id": chat_id,
                    "reason": "expired" if link and link.get("expired") else "invalid"}
        user_id = int(link["user_id"])
        db.set_telegram_chat(conn, user_id, chat_id)
        db.mark_telegram_link_used(conn, token, now=now)
        reply_fn(chat_id, LINK_OK_REPLY)
        db.log_delivery(conn, channel="telegram", kind="link", status="sent",
                        user_id=user_id, reference=f"chat:{chat_id}",
                        detail="텔레그램 연결 완료", when=now)
        return {"ok": True, "action": "linked", "chat_id": chat_id, "user_id": user_id}

    # 자유 대화·질문·다른 명령 — 상담하지 않고 고정 안내만 보낸다(양방향 상담 금지).
    reply_fn(chat_id, HELP_REPLY)
    return {"ok": True, "action": "help", "chat_id": chat_id}


def webhook_payload(conn, payload: dict, reply_fn=None, now: datetime | None = None) -> dict:
    return handle_update(conn, payload if isinstance(payload, dict) else {}, reply_fn=reply_fn, now=now)


# ---------------------------------------------------------------- 폴링 (웹훅을 쓰지 않는 배포용)

def load_poll_state() -> dict:
    try:
        return json.loads(POLL_STATE_PATH.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def save_poll_state(state: dict) -> None:
    try:
        POLL_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        POLL_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass


def poll_updates(conn, reply_fn=None, get_fn=None, now: datetime | None = None) -> dict:
    """getUpdates 로 밀린 업데이트를 처리한다(웹훅 미설정 배포). 토큰이 없으면 아무 것도 하지 않는다."""
    if not bot_token():
        return {"ok": False, "error": "bot_token_unconfigured", "handled": 0}
    state = load_poll_state()
    offset = int(state.get("offset") or 0)
    url = f"https://api.telegram.org/bot{bot_token()}/getUpdates?timeout=0&limit=20"
    if offset:
        url += f"&offset={offset}"
    data = (get_fn or get_json)(url)
    if not data.get("ok"):
        return {"ok": False, "error": data.get("error") or "getUpdates 실패", "handled": 0}
    handled = []
    for update in data.get("result") or []:
        handled.append(handle_update(conn, update, reply_fn=reply_fn, now=now))
        try:
            offset = max(offset, int(update.get("update_id") or 0) + 1)
        except (TypeError, ValueError):
            continue
    if handled:
        save_poll_state({"offset": offset, "checked_at": config.iso_kst(now)})
    return {"ok": True, "handled": len(handled), "actions": handled}


# ---------------------------------------------------------------- 아침 브리핑 발송

BRIEFING_SEND_STATE = config.DATA_DIR / "briefing_send_state.json"


def _briefing_text(payload: dict) -> str:
    lines = [f"클레어덱스 · {payload.get('format_title') or '오늘 확인할 항목'} ({payload.get('date_kst')})"]
    # P2 아침 8시 맞춤 브리핑 — 회원별 4줄(내 종목 공시·일정·코인·복기).
    if payload.get("briefing_lines"):
        lines.append(payload.get("title") or "아침 8시 · 내 종목 한 장")
        lines.extend(str(x) for x in payload["briefing_lines"])
        lines.append("자세히: " + utm.site_link("telegram_bot", "/briefing", campaign="morning_briefing"))
        lines.append("개별 투자 상담 불가 · 과거 사례는 미래를 예측하지 않습니다.")
        lines.append(" · ".join(config.LEGAL_NOTICES))
        return "\n".join(lines)
    overnight = payload.get("overnight") or {}
    lines.append(f"밤사이 공식 공시 {overnight.get('count', 0)}건")
    for item in (overnight.get("items") or [])[:3]:
        lines.append(f"· {item.get('title')}")
    events = payload.get("today_events") or []
    if events:
        for event in events[:3]:
            lines.append(f"오늘 일정 · {event.get('title')} {str(event.get('datetime_kst'))[11:16]} KST")
    else:
        lines.append("오늘 예정된 공식 일정 없음")
    indicators = payload.get("indicators") or []
    if indicators:
        lines.append("지표 · " + " · ".join(f"{i.get('label')} {i.get('display')}" for i in indicators))
    # P0-2: 봇으로 나가는 사이트 링크에는 utm_source=telegram_bot 을 붙인다.
    lines.append("자세히: " + utm.site_link("telegram_bot", "/briefing", campaign="morning_briefing"))
    lines.append("개별 투자 상담 불가 · 과거 사례는 미래를 예측하지 않습니다.")
    lines.append(" · ".join(config.LEGAL_NOTICES))
    return "\n".join(lines)


def broadcast_morning_briefing(conn, now: datetime | None = None, market: dict | None = None,
                               send_fn=None) -> dict:
    """아침 브리핑을 신청한 회원(텔레그램 연결)에게 하루 한 번 보낸다."""
    import briefing

    now = now or config.now_kst()
    today = now.strftime("%Y-%m-%d")
    try:
        state = json.loads(BRIEFING_SEND_STATE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        state = {}
    if state.get("last_sent_date") == today:
        return {"ok": True, "already_sent": True, "sent": 0}
    subscribers = [s for s in _subscribers(conn) if str(s.get("telegram_chat_id") or "").strip()]
    if not subscribers:
        return {"ok": True, "sent": 0, "subscribers": 0}
    import p2

    send_fn = send_fn or send_message
    sent = 0
    failed = 0
    for sub in subscribers:
        # 회원마다 관심종목만 모은 아침 브리핑을 만든다(발송 실패가 다른 회원을 막지 않는다).
        try:
            payload = p2.personal_briefing(conn, sub, market=market, now=now)
        except Exception:  # noqa: BLE001 — 개인화 계산 실패 시 공통 브리핑으로 폴백
            payload = briefing.build_briefing(conn, market=market, now=now)
        text = _briefing_text(payload)
        result = send_fn(sub["telegram_chat_id"], text) or {}
        if result.get("ok"):
            sent += 1
            _log(conn, int(sub["id"]), sub.get("phone"), "sent", "아침 브리핑", now)
        else:
            failed += 1
            _log(conn, int(sub["id"]), sub.get("phone"), "failed",
                 str(result.get("error") or "발송 실패"), now)
    try:
        BRIEFING_SEND_STATE.write_text(json.dumps({"last_sent_date": today,
                                                   "sent": sent, "failed": failed,
                                                   "at": config.iso_kst(now)}),
                                       encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "sent": sent, "failed": failed, "subscribers": len(subscribers)}


def _subscribers(conn) -> list[dict]:
    import db

    return db.briefing_subscribers(conn)


def _log(conn, user_id: int, phone: str | None, status: str, detail: str, now: datetime) -> None:
    import db

    db.log_delivery(conn, channel="telegram", kind="briefing", status=status,
                    user_id=user_id, phone=phone, detail=detail, when=now,
                    delivered_at=config.iso_kst(now) if status == "sent" else None)
