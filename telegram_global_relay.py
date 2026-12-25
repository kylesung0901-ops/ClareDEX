"""글로벌(영어) 텔레그램 실시간 미러 데몬 — @Clare_PerpDEX 채널 글을 올라오는 즉시 영어로 번역해
@claredex_global 포럼 토픽(TELEGRAM_GLOBAL_THREAD_ID, 예: 4)으로 옮긴다.

사용자 지시(2026-12-24)
  "2번 해결해줘 / 한국 클레어덱스 텔레그램 글 올라오는거 바로 미러링해서 / 이미지는 그대로 사용 /
   그리고 해당 내용은 가독성있게 영어로 바로 번역해서 / 실시간으로 올라가야 돼"
  · 2026-12-10 의 '한글 이미지 차단 · 김치프리미엄 글 차단' 규칙은 이 지시로 대체됐다 —
    한국 채널에 올라오는 **모든 글**이 대상이고, 이미지·영상·문서는 같은 file_id 그대로 올린다.

동작
  1) `@ClareDEXGlobal_bot` 의 getUpdates 를 long-polling(timeout=25, allowed_updates=["channel_post"])으로
     감시한다 — 실패하면 지수 백오프(1s → 60s). `TELEGRAM_GLOBAL_BOT_TOKEN` 은 한국 채널 관리자여야
     `channel_post` 업데이트를 받는다(사용자 1회 조치: @Clare_PerpDEX 관리자에 봇 추가).
  2) `channel_post.chat.username`(대소문자 무시) 또는 `str(chat.id)` 가 `TELEGRAM_CHANNEL_ID` 와 일치할
     때만 처리한다(다른 채널 글은 무시).
  3) 처리 순서
     ㉠ 24시간 넘은 오래된 백로그는 건너뛰고 offset 만 전진(첫 기동 폭주 방지)
     ㉡ `message_id` 중복 방지 — 상태 파일 `data/telegram_global_relay_state.json` 에 최근 500개
     ㉢ `sns_autopilot.publish_telegram()` 이 직접 글로벌로 보낸 글과 중복 방지 —
        발송 성공 시 `mark_mirrored(text)` 가 남긴 정규화 해시(또는 앞부분 40자)와 10분 안에 같으면 건너뜀
     ㉣ 미디어: photo(가장 고화질 file_id) → sendPhoto · video → sendVideo · animation → sendAnimation ·
        document → sendDocument. file_id 그대로 전송이 실패하면 getFile 다운로드 → multipart 업로드 fallback
     ㉤ 본문/캡션은 `telegram_global.translate_to_english()` 로 번역(영어 금융 속보 톤).
        캡션이 1024자를 넘으면 미디어에 1024자 이내 캡션(단어 경계)을 붙여 먼저 보내고, 곧바로
        `sendMessage` 로 전체 영어 번역문을 이어서 올린다.
     ㉥ `message_thread_id`(TELEGRAM_GLOBAL_THREAD_ID) 자동 포함 — telegram_global 발송 헬퍼가 붙인다
  4) 모든 예외를 격리한다 — 데몬 스레드는 어떤 오류에도 죽지 않는다.
  5) getUpdates 는 봇당 단일 폴러여야 409 Conflict 가 안 나므로 `data/telegram_global_relay.lock`
     (flock)을 잡은 프로세스만 폴링한다.

환경변수
  TELEGRAM_GLOBAL_BOT_TOKEN   `@ClareDEXGlobal_bot` 봇 토큰(글로벌 미러와 공용)
  TELEGRAM_CHANNEL_ID         미러 소스인 한국 채널 — `@Clare_PerpDEX`(숫자 chat id 도 가능)
  TELEGRAM_GLOBAL_CHAT_ID     대상 — 기본 `@claredex_global`
  TELEGRAM_GLOBAL_THREAD_ID   대상 토픽 — 예: `4`
  TELEGRAM_GLOBAL_RELAY       `1`(기본) 이면 폴링 시작 · `0` 이면 비활성
  TELEGRAM_GLOBAL_DRY_RUN     `1` 이면 실제 폴링·전송을 하지 않는다
  TELEGRAM_GLOBAL_RELAY_STATE 상태 파일 경로(기본 `data/telegram_global_relay_state.json`)
  TELEGRAM_GLOBAL_RELAY_LOCK  프로세스 락 경로(기본 `data/telegram_global_relay.lock`)

CLI
    python3 telegram_global_relay.py check   # 설정·상태 요약(토큰 값은 출력하지 않음)
    python3 telegram_global_relay.py run     # 포그라운드 데몬 실행
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import config
import telegram_global as tg

POLL_TIMEOUT = 25                 # getUpdates long-poll 대기(초)
POLL_HTTP_TIMEOUT_EXTRA = 15.0    # urllib timeout 여유분
PAUSE_BETWEEN_POLLS = 0.5
INITIAL_BACKOFF = 1.0
MAX_BACKOFF = 60.0
LOCK_RETRY_SECONDS = 30.0
MAX_TRACKED_MESSAGE_IDS = 500
MIRROR_TTL_SECONDS = 10 * 60      # sns_autopilot 이 이미 보낸 글과의 중복 차단 TTL
MIRROR_PREFIX_LENGTH = 40         # 같은 앞부분 40자도 같은 글로 본다
MIRROR_ENTRIES_KEEP = 50
BACKLOG_MAX_AGE_SECONDS = 24 * 3600
STATE_FILENAME = "telegram_global_relay_state.json"
LOCK_FILENAME = "telegram_global_relay.lock"
MEDIA_METHODS = {
    "photo": "sendPhoto",
    "video": "sendVideo",
    "animation": "sendAnimation",
    "document": "sendDocument",
}


# ------------------------------------------------------------------- 설정 (환경변수만)
def _env(name: str) -> str:
    return str(os.environ.get(name) or "").strip()


def _log(message: str) -> None:
    """도커 로그에 즉시 보이는 한 줄 로그 — 비밀값은 가리고, 실패해도 데몬을 죽이지 않는다."""
    try:
        text = str(message or "")
        secret = tg.bot_token()
        if secret:
            text = text.replace(secret, "***")
        print(f"[글로벌 미러] {text}", flush=True)
    except Exception:  # noqa: BLE001 — 로그가 폴러를 막지 않는다
        pass


def _poll_error_hint(error: str) -> str:
    """getUpdates 오류 코드별 확인 안내(401/409/400 등)."""
    if "409" in error:
        return " — 다른 폴러가 같은 봇을 폴링 중이거나 웹훅이 설정되어 있습니다"
    if "401" in error or "404" in error:
        return " — TELEGRAM_GLOBAL_BOT_TOKEN 이 올바른지 확인하세요"
    if "400" in error:
        return " — getUpdates 요청이 거부됐습니다(토큰·allowed_updates 확인)"
    if "429" in error:
        return " — Telegram 요청 한도 초과, 백오프 후 재시도합니다"
    return ""


def source_channel() -> str:
    """미러 소스 — 한국 클레어덱스 채널(`TELEGRAM_CHANNEL_ID`, 예: `@Clare_PerpDEX`)."""
    return _env("TELEGRAM_CHANNEL_ID")


def relay_enabled() -> bool:
    flag = _env("TELEGRAM_GLOBAL_RELAY").lower()
    return flag not in ("0", "false", "no", "off")


def relay_ready() -> bool:
    """실제 폴링을 시작할 조건 — 활성 + 봇 토큰 + 한국 채널 + dry-run 아님."""
    return relay_enabled() and not tg.dry_run() and bool(tg.bot_token()) and bool(source_channel())


def state_path() -> Path:
    override = _env("TELEGRAM_GLOBAL_RELAY_STATE")
    return Path(override) if override else config.DATA_DIR / STATE_FILENAME


def lock_path() -> Path:
    override = _env("TELEGRAM_GLOBAL_RELAY_LOCK")
    return Path(override) if override else config.DATA_DIR / LOCK_FILENAME


# ------------------------------------------------------------------ 상태 파일
def _int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def empty_state() -> dict:
    return {"last_update_id": 0, "forwarded_message_ids": [], "mirrored": [], "updated_at": ""}


def load_state(path: str | Path | None = None) -> dict:
    target = Path(path) if path else state_path()
    state = empty_state()
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return state
    if isinstance(data, dict):
        state["last_update_id"] = _int(data.get("last_update_id"))
        ids = data.get("forwarded_message_ids")
        if isinstance(ids, list):
            state["forwarded_message_ids"] = [_int(v) for v in ids if _int(v)][-MAX_TRACKED_MESSAGE_IDS:]
        mirrored = data.get("mirrored")
        if isinstance(mirrored, list):
            state["mirrored"] = [entry for entry in mirrored
                                 if isinstance(entry, dict) and entry.get("h")][-MIRROR_ENTRIES_KEEP:]
        state["updated_at"] = str(data.get("updated_at") or "")
    return state


def save_state(state: dict, path: str | Path | None = None) -> Path:
    """원자적 저장 — 임시 파일에 쓰고 os.replace(서버 스레드와 cron 이 같이 읽고 쓴다)."""
    target = Path(path) if path else state_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(state, ensure_ascii=False, indent=2)
    tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(payload, encoding="utf-8")
    os.replace(tmp, target)
    return target


@contextlib.contextmanager
def _state_guard(path: Path):
    """state 파일 read-modify-write 직렬화 — 서버(relay 스레드)와 cron(sns_autopilot)이 같이 쓴다."""
    handle = None
    try:
        guard = path.with_name(path.name + ".guard")
        guard.parent.mkdir(parents=True, exist_ok=True)
        handle = open(guard, "a+")
        try:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        except Exception:  # noqa: BLE001 — fcntl 이 없는 환경(Windows)은 단일 프로세스 가정
            pass
        yield
    finally:
        if handle is not None:
            try:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except Exception:  # noqa: BLE001
                pass
            try:
                handle.close()
            except OSError:
                pass


# ------------------------------------------------------------ 본문 정규화·중복
def normalize_text(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def text_hash(text) -> str:
    norm = normalize_text(text)
    if not norm:
        return ""
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]


def text_prefix(text) -> str:
    return normalize_text(text)[:MIRROR_PREFIX_LENGTH]


def _epoch(now=None) -> float:
    if now is None:
        return time.time()
    if isinstance(now, datetime):
        return now.timestamp()
    try:
        return float(now)
    except (TypeError, ValueError):
        return time.time()


def _prune_mirrored(entries, ts: float) -> list[dict]:
    fresh: list[dict] = []
    for entry in entries or []:
        if not isinstance(entry, dict) or not entry.get("h"):
            continue
        try:
            at = float(entry.get("at") or 0)
        except (TypeError, ValueError):
            continue
        if ts - at <= MIRROR_TTL_SECONDS:
            fresh.append(entry)
    return fresh[-MIRROR_ENTRIES_KEEP:]


def is_duplicate_text(text, state: dict, ts: float) -> bool:
    """10분 안에 이미 글로벌로 보낸 글과 같은 글이면 True — 정규화 해시 또는 앞부분 40자."""
    norm = normalize_text(text)
    if not norm:
        return False
    digest = text_hash(norm)
    prefix = text_prefix(norm)
    for entry in _prune_mirrored(state.get("mirrored"), ts):
        if entry.get("h") == digest:
            return True
        if prefix and entry.get("p") == prefix:
            return True
    return False


def _remember_mirrored(state: dict, text: str, ts: float) -> None:
    digest = text_hash(text)
    if not digest:
        return
    entries = _prune_mirrored(state.get("mirrored"), ts)
    entries.append({"h": digest, "p": text_prefix(text), "at": int(ts)})
    state["mirrored"] = entries[-MIRROR_ENTRIES_KEEP:]


def _remember_message(state: dict, message_id: int) -> None:
    if not message_id:
        return
    ids = [value for value in state.get("forwarded_message_ids") or [] if value != message_id]
    ids.append(message_id)
    state["forwarded_message_ids"] = ids[-MAX_TRACKED_MESSAGE_IDS:]


def mark_mirrored(text: str, now=None) -> dict:
    """`sns_autopilot` 이 글로벌로 이미 보낸 글을 기록 — relay 가 10분 안에 같은 글을 건너뛴다.

    가볍게 예외를 삼킨다(훅 실패가 한국어·글로벌 발송 결과를 바꾸지 않는다).
    """
    try:
        digest = text_hash(text)
        if not digest:
            return {"ok": False, "reason": "empty_text"}
        ts = _epoch(now)
        path = state_path()
        with _state_guard(path):
            state = load_state(path)
            _remember_mirrored(state, text, ts)
            state["updated_at"] = config.iso_kst()
            save_state(state, path)
        return {"ok": True, "hash": digest}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": "mark_failed", "error": f"{type(exc).__name__}: {exc}"[:200]}


# --------------------------------------------------------------- 채널·미디어 판별
def chat_matches(chat) -> bool:
    """이 채팅이 미러 소스(`TELEGRAM_CHANNEL_ID`)인지 — username(대소문자 무시) 또는 chat.id."""
    if not isinstance(chat, dict):
        return False
    target = source_channel()
    if not target:
        return False
    wanted = target.strip()
    wanted_name = ""
    if wanted.startswith("@"):
        wanted_name = wanted[1:]
    elif "t.me/" in wanted:
        wanted_name = wanted.rstrip("/").rsplit("/", 1)[-1]
    username = str(chat.get("username") or "").strip().lstrip("@")
    if username and wanted_name and username.lower() == wanted_name.lower():
        return True
    chat_id = chat.get("id")
    return chat_id is not None and str(chat_id).strip() == wanted


def extract_media(message: dict) -> tuple[str, str] | None:
    """channel_post 에서 (종류, file_id) 를 꺼낸다 — photo 는 가장 고화질(가장 큰) 한 장."""
    photos = message.get("photo")
    if isinstance(photos, list) and photos:
        candidates = [item for item in photos if isinstance(item, dict) and item.get("file_id")]
        if candidates:
            best = max(candidates, key=lambda item: (
                _int(item.get("width")) * _int(item.get("height")),
                _int(item.get("file_size")),
            ))
            return "photo", str(best["file_id"])
    for kind in ("video", "animation", "document"):
        media = message.get(kind)
        if isinstance(media, dict) and media.get("file_id"):
            return kind, str(media["file_id"])
    return None


# ------------------------------------------------------------------- 번역·발송
def _upload_fallback(method: str, caption: str, file_id: str, *, post_fn=None, post_file_fn=None,
                     fetch_file_fn=None) -> dict | None:
    """file_id 직접 전송 실패 → getFile 다운로드 → multipart 업로드 한 번."""
    fetcher = fetch_file_fn or tg.fetch_file_bytes
    fetched = fetcher(file_id)
    if not fetched:
        return None
    try:
        filename, data = fetched
    except (TypeError, ValueError):
        return None
    if not data:
        return None
    result = tg.send_media(method, caption, media_bytes=data, filename=str(filename or "file.bin"),
                           post_fn=post_fn, post_file_fn=post_file_fn)
    if result.get("ok"):
        result["fallback"] = "file_upload"
    return result


def deliver(media: tuple[str, str] | None, translated: str, *, post_fn=None, post_file_fn=None,
            fetch_file_fn=None) -> dict:
    """미디어(있으면)와 영어 번역문을 글로벌 토픽에 올린다.

    캡션이 1024자를 넘으면 미디어는 1024자 이내 캡션(단어 경계)으로 먼저 보내고, 이어서 전체 번역문을
    `sendMessage` 로 올린다.
    """
    text = str(translated or "").strip()
    if not media:
        return tg.send_text(text, post_fn=post_fn)
    kind, file_id = media
    method = MEDIA_METHODS.get(kind)
    if not method:
        return {"ok": False, "status": "failed", "reason": "unsupported_media", "kind": kind}
    caption = tg._caption(text) if text else ""
    overflow = bool(text) and len(text) > tg.CAPTION_LIMIT
    result = tg.send_media(method, caption, file_id=file_id, post_fn=post_fn, post_file_fn=post_file_fn)
    if not result.get("ok"):
        fallback = _upload_fallback(method, caption, file_id, post_fn=post_fn,
                                    post_file_fn=post_file_fn, fetch_file_fn=fetch_file_fn)
        if fallback is not None:
            result = fallback
    if not result.get("ok"):
        return result
    messages = [{"method": result.get("method") or method, "message_id": result.get("message_id")}]
    if overflow:
        follow = tg.send_text(text, post_fn=post_fn)
        messages.extend(follow.get("messages") or [])
        result = {**result, "followup_ok": bool(follow.get("ok")),
                  **({"followup_error": follow.get("error") or follow.get("reason")}
                     if not follow.get("ok") else {})}
    return {**result, "overflow": overflow, "messages": messages, "kind": kind}


def process_update(update, state: dict, *, now=None, translate_fn=None, post_fn=None,
                   post_file_fn=None, fetch_file_fn=None) -> dict:
    """getUpdates 의 update 하나 처리 — state 를 제자리에서 갱신한다(저장은 poll_once).

    어떤 예외도 올리지 않는다.
    """
    try:
        if not isinstance(update, dict):
            return {"status": "ignored", "reason": "invalid_update"}
        update_id = _int(update.get("update_id"))
        if update_id > _int(state.get("last_update_id")):
            state["last_update_id"] = update_id
        message = update.get("channel_post")
        if not isinstance(message, dict):
            return {"status": "ignored", "reason": "not_channel_post", "update_id": update_id}
        message_id = _int(message.get("message_id"))
        if not chat_matches(message.get("chat")):
            return {"status": "ignored", "reason": "other_channel", "update_id": update_id,
                    "message_id": message_id}
        ts = _epoch(now)
        posted_at = message.get("date")
        if isinstance(posted_at, (int, float)) and ts - float(posted_at) > BACKLOG_MAX_AGE_SECONDS:
            # 오래된 백로그 — 올리지 않고 offset 만 전진시켜 폭주를 막는다.
            return {"status": "skipped", "reason": "stale_backlog", "update_id": update_id,
                    "message_id": message_id}
        forwarded = state.setdefault("forwarded_message_ids", [])
        if message_id and message_id in forwarded:
            return {"status": "duplicate", "reason": "duplicate_message_id", "message_id": message_id}
        source = str(message.get("text") or message.get("caption") or "").strip()
        if source and is_duplicate_text(source, state, ts):
            # sns_autopilot 이 직접 글로벌로 보낸 글 — 다시 올리지 않는다.
            _remember_message(state, message_id)
            return {"status": "duplicate", "reason": "already_mirrored", "message_id": message_id}
        media = extract_media(message)
        if not source and not media:
            return {"status": "skipped", "reason": "no_content", "message_id": message_id}
        translated = ""
        if source:
            result = tg.translate_to_english(source, translate_fn=translate_fn)
            if not result.get("ok"):
                # 번역에 실패하면 한국어를 해외 채널에 올리지 않는다 — 그 글은 건너뛴다.
                _log(f"번역 실패 translate_failed message_id={message_id} — 글로벌 생략: "
                     f"{result.get('error') or 'translate_failed'}")
                return {"status": "failed", "reason": "translate_failed",
                        "error": result.get("error"), "message_id": message_id}
            translated = result["text"]
        sent = deliver(media, translated, post_fn=post_fn, post_file_fn=post_file_fn,
                       fetch_file_fn=fetch_file_fn)
        if not sent.get("ok"):
            _log(f"글로벌 전송 실패 message_id={message_id}: "
                 f"{sent.get('error') or sent.get('reason') or 'send_failed'}")
            return {"status": "failed", "reason": sent.get("reason") or "send_failed",
                    "error": sent.get("error"), "message_id": message_id}
        _remember_message(state, message_id)
        if source:
            _remember_mirrored(state, source, ts)
        return {"status": "forwarded", "message_id": message_id,
                "media": media[0] if media else None, "overflow": bool(sent.get("overflow")),
                "messages": sent.get("messages") or [], "translated": translated,
                **({"fallback": sent.get("fallback")} if sent.get("fallback") else {})}
    except Exception as exc:  # noqa: BLE001 — 한 글의 오류가 폴러를 죽이지 않는다
        return {"status": "failed", "reason": "exception",
                "error": f"{type(exc).__name__}: {exc}"[:200]}


# ------------------------------------------------------------------- 폴링
def get_updates(offset: int | None = None, *, timeout: int = POLL_TIMEOUT, post_fn=None) -> dict:
    payload: dict = {"timeout": int(timeout), "allowed_updates": ["channel_post"]}
    if offset:
        payload["offset"] = int(offset)
    url = f"{tg.TELEGRAM_API}/bot{tg.bot_token()}/getUpdates"
    return (post_fn or tg.post_json)(url, payload, timeout=float(timeout) + POLL_HTTP_TIMEOUT_EXTRA)


def poll_once(*, now=None, timeout: int = POLL_TIMEOUT, translate_fn=None, post_fn=None,
              post_file_fn=None, fetch_file_fn=None, updates_fn=None) -> dict:
    """getUpdates 1회 + 받은 channel_post 처리·저장. 락(프로세스 단일 폴러)은 호출한 쪽(run_forever)이 잡는다."""
    path = state_path()
    state = load_state(path)
    last_update_id = _int(state.get("last_update_id"))
    offset = last_update_id + 1 if last_update_id > 0 else None
    try:
        response = (updates_fn or get_updates)(offset, timeout=timeout, post_fn=post_fn)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": "poll_error", "updates": 0, "results": [],
                "error": f"{type(exc).__name__}: {exc}"[:200]}
    if not isinstance(response, dict) or not response.get("ok"):
        detail = ""
        if isinstance(response, dict):
            detail = str(response.get("description") or response.get("error") or "")
        return {"ok": False, "status": "poll_failed", "updates": 0, "results": [],
                "error": detail[:200] or "invalid_response"}
    updates = response.get("result") if isinstance(response.get("result"), list) else []
    results: list[dict] = []
    if updates:
        # 읽기-처리-쓰기 동안만 잠깐 잠근다(long-poll 25초 동안은 잡지 않는다 — cron 의 mark_mirrored 와 공유).
        with _state_guard(path):
            state = load_state(path)
            ts = _epoch(now)
            for update in updates:
                results.append(process_update(update, state, now=now, translate_fn=translate_fn,
                                              post_fn=post_fn, post_file_fn=post_file_fn,
                                              fetch_file_fn=fetch_file_fn))
            state["mirrored"] = _prune_mirrored(state.get("mirrored"), ts)
            state["updated_at"] = config.iso_kst()
            save_state(state, path)
    return {"ok": True, "updates": len(updates), "results": results, "state": state}


# ---------------------------------------------------- 멀티프로세스 락 (봇당 단일 폴러)
def _acquire_process_lock():
    """`data/telegram_global_relay.lock` 배타 락 — 못 잡으면 None(다른 프로세스가 폴링 중)."""
    path = lock_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(path, "a+")
    except OSError:
        return None
    try:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except ImportError:
        try:
            import msvcrt
            handle.seek(0)
            if handle.tell() == 0:
                handle.write(" ")
                handle.flush()
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except Exception:  # noqa: BLE001
            handle.close()
            return None
    except Exception:  # noqa: BLE001 — 이미 다른 프로세스가 잡고 있다
        handle.close()
        return None
    try:
        handle.seek(0)
        handle.truncate()
        handle.write(json.dumps({"pid": os.getpid(), "at": config.iso_kst()}, ensure_ascii=False))
        handle.flush()
    except OSError:
        pass
    return handle


def _release_process_lock(handle) -> None:
    if handle is None:
        return
    try:
        import fcntl
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except Exception:  # noqa: BLE001
        pass
    try:
        handle.close()
    except Exception:  # noqa: BLE001
        pass


def lock_held_by_other() -> bool:
    """다른 프로세스가 폴러 락을 잡고 있는지(CLI check 용) — 잠깐 잡았다 바로 놓는다."""
    handle = _acquire_process_lock()
    if handle is None:
        return True
    _release_process_lock(handle)
    return False


# ------------------------------------------------------------------- 루프
def run_forever(*, max_polls: int | None = None, stop_event: threading.Event | None = None,
                sleep_fn=time.sleep, now_fn=None, poll_kwargs: dict | None = None) -> dict:
    """long-polling 루프 — 실패하면 지수 백오프, 락을 못 잡으면 대기(또는 max_polls 면 locked 반환)."""
    polls = 0
    forwarded = 0
    errors = 0
    last_error = ""
    backoff = INITIAL_BACKOFF
    lock_handle = None
    try:
        while True:
            if stop_event is not None and stop_event.is_set():
                break
            if max_polls is not None and polls >= max_polls:
                break
            if lock_handle is None:
                lock_handle = _acquire_process_lock()
                if lock_handle is None:
                    if max_polls is not None:
                        return {"ok": False, "status": "locked", "reason": "another_poller",
                                "polls": polls, "forwarded": forwarded}
                    sleep_fn(LOCK_RETRY_SECONDS)
                    continue
            polls += 1
            try:
                result = poll_once(now=now_fn() if now_fn else None, **(poll_kwargs or {}))
            except Exception as exc:  # noqa: BLE001 — 어떤 오류에도 루프는 계속
                result = {"ok": False, "status": "poll_error", "results": [],
                          "error": f"{type(exc).__name__}: {exc}"[:200]}
            if result.get("ok"):
                backoff = INITIAL_BACKOFF
                forwarded += sum(1 for item in result.get("results") or []
                                 if item.get("status") == "forwarded")
                if max_polls is None or polls < max_polls:
                    sleep_fn(PAUSE_BETWEEN_POLLS)
            else:
                errors += 1
                last_error = str(result.get("error") or result.get("status") or "poll_failed")
                _log(f"getUpdates 오류(연속 {errors}회): {last_error}{_poll_error_hint(last_error)}")
                if max_polls is not None and polls >= max_polls:
                    break
                sleep_fn(backoff)
                backoff = min(backoff * 2.0, MAX_BACKOFF)
        return {"ok": errors == 0, "status": "stopped", "polls": polls, "forwarded": forwarded,
                "errors": errors, **({"error": last_error} if last_error else {})}
    finally:
        _release_process_lock(lock_handle)


_BACKGROUND_LOCK = threading.Lock()
_BACKGROUND_THREAD: threading.Thread | None = None


def start_background(*, force: bool = False) -> threading.Thread | None:
    """서버 시작 시 1회 — 조건이 맞을 때만 daemon 스레드로 폴러를 띄운다(중복 기동 방지 락)."""
    global _BACKGROUND_THREAD
    with _BACKGROUND_LOCK:
        if _BACKGROUND_THREAD is not None and _BACKGROUND_THREAD.is_alive():
            return _BACKGROUND_THREAD
        if not force and not relay_ready():
            if not relay_enabled():
                _log("TELEGRAM_GLOBAL_RELAY=0 — 실시간 미러 비활성")
            elif tg.dry_run():
                _log("TELEGRAM_GLOBAL_DRY_RUN=1 — 실시간 미러를 시작하지 않습니다")
            else:
                _log("실시간 미러 설정 부족 — "
                     f"봇 토큰 {'있음' if tg.bot_token() else '없음'} · "
                     f"소스 채널 {source_channel() or '없음'}")
            return None
        topic = tg.thread_id()
        fallback = ", ".join(tg.FALLBACK_MODELS) or "없음"
        _log(f"실시간 미러 데몬 시작 — 소스 {source_channel()} → {tg.chat_id()}"
             + (f" · 토픽 {topic}" if topic else " · 기본 토픽")
             + f" · 번역 모델 {tg.model()} (폴백 {fallback})")
        thread = threading.Thread(target=_background_target,
                                  name="claredex-telegram-global-relay", daemon=True)
        _BACKGROUND_THREAD = thread
        thread.start()
        return thread


def _background_target() -> None:
    try:
        result = run_forever()
    except Exception as exc:  # noqa: BLE001
        _log(f"데몬 종료: {type(exc).__name__}: {exc}")
        return
    if result.get("status") == "locked":
        _log("다른 프로세스가 폴러를 잡고 있어 이 프로세스는 건너뜁니다")


# ------------------------------------------------------------------- 상태·CLI
def status() -> dict:
    """설정·상태 요약 — 토큰 값은 절대 담지 않는다."""
    path = state_path()
    state = load_state(path)
    info = tg.status()
    return {
        "enabled": relay_enabled(),
        "ready": relay_ready(),
        "source_channel": source_channel() or None,
        "bot_configured": bool(tg.bot_token()),
        "target_chat": info.get("chat_id"),
        "thread_id": info.get("thread_id"),
        "translator": info.get("translator"),
        "model": info.get("model"),
        "fallback_models": info.get("fallback_models") or [],
        "dry_run": info.get("dry_run"),
        "state_path": str(path),
        "lock_path": str(lock_path()),
        "last_update_id": _int(state.get("last_update_id")),
        "forwarded_count": len(state.get("forwarded_message_ids") or []),
        "recent_mirrored": len(_prune_mirrored(state.get("mirrored"), time.time())),
        "updated_at": state.get("updated_at") or None,
    }


def _print_status(info: dict) -> None:
    print(f"글로벌 실시간 미러: {'준비됨' if info.get('ready') else '대기/비활성'}"
          f" (TELEGRAM_GLOBAL_RELAY={'on' if info.get('enabled') else 'off'})")
    print(f"  소스   {info.get('source_channel') or '없음 — TELEGRAM_CHANNEL_ID 미설정'}")
    print(f"  대상   {info.get('target_chat') or '—'}"
          + (f" · 토픽 {info.get('thread_id')}" if info.get("thread_id") else " · 기본 토픽"))
    translator = info.get("translator") or "없음"
    model_text = ""
    if info.get("translator") == "gemini":
        fallback = ", ".join(info.get("fallback_models") or [])
        model_text = f" ({info.get('model')}" + (f" · 폴백 {fallback}" if fallback else "") + ")"
    elif info.get("translator"):
        model_text = f" ({info.get('model')})"
    print(f"  번역기 {translator}{model_text}")
    print(f"  상태   last_update_id={info.get('last_update_id')}"
          f" · forwarded {info.get('forwarded_count')}개"
          f" · 최근 미러 해시 {info.get('recent_mirrored')}개"
          + (f" · 갱신 {info.get('updated_at')}" if info.get("updated_at") else ""))
    if not info.get("bot_configured"):
        print("  ⚠ TELEGRAM_GLOBAL_BOT_TOKEN 이 없어 폴링하지 않습니다")
    if info.get("dry_run"):
        print("  ⚠ TELEGRAM_GLOBAL_DRY_RUN=1 — 실제 폴링·전송을 하지 않습니다")


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else "check"
    if command == "check":
        info = status()
        _print_status(info)
        return 0 if info.get("ready") else 1
    if command == "run":
        info = status()
        if not info.get("ready"):
            _print_status(info)
            return 1
        try:
            result = run_forever()
        except KeyboardInterrupt:
            return 0
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get("ok") else 1
    print("사용: python3 telegram_global_relay.py [check|run]")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
