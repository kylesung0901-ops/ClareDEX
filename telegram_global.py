"""글로벌(영어) 텔레그램 미러 — 한국 채널(@Clare_PerpDEX)의 글을 이미지 그대로, 본문은 영어로.

사용자 요청(2026-12-08)
  "한국인들한테 보내는 클레어덱스 이미지+글을 해외용 글로벌 텔레그램에도 같이 보내줘.
   이미지는 그대로 보내고 글만 영어로 번역해서."
  대상: `@ClareDEXGlobal_bot` · 그룹 `t.me/claredex_global` 포럼 토픽 `4`

변경(2026-12-24 — 2026-12-10 '한글 이미지·김치프리미엄 차단' 규칙을 최신 사용자 지시로 되돌린다)
  "2번 해결해줘 / 한국 클레어덱스 텔레그램 글 올라오는거 바로 미러링해서 / 이미지는 그대로 사용 /
   그리고 해당 내용은 가독성있게 영어로 바로 번역해서 / 실시간으로 올라가야 돼"
  · 이미지: `photo_lang` 과 무관하게 **그대로** 보낸다(sendPhoto · 원본 사진 유지). 12-10 의
    '한글 이미지 차단(photo_dropped)' 은 더 이상 하지 않는다. `photo_lang` 인자는 호환을 위해
    받아만 두고 무시한다.
  · 한국 전용 지표(김치프리미엄 등)도 더 이상 차단하지 않는다 — 한국 채널에 올라오는 **모든 글**을
    가독성 있게 영어로 번역해 그대로 미러링한다(김치프리미엄 → 'Kimchi premium'). 12-10 의
    `korea_only_topic` 필터와 12-24 오전의 '김프 조각 제거(strip)' 단계는 이 지시로 retired.
  · 실시간 `channel_post` 미러는 `telegram_global_relay.py` 가 담당한다. 이 모듈은 번역·발송
    프리미티브(send_message/send_photo/send_media/send_text/translate_to_english/fetch_file_bytes)를
    제공한다.

동작
  1) 한국어 채널 발송이 **성공한 뒤**에만 부른다(`sns_autopilot.publish_telegram`).
  2) 본문을 영어 금융·암호화폐 속보 톤으로 번역한다 — 숫자·퍼센트·통화·시각(KST)·줄 수·이모지는
     그대로 두고, 매수·매도 권유나 면책 문구는 덧붙이지 않는다. 번역기는 Gemini → OpenAI 순서.
  3) 이미지는 그대로 `sendPhoto` 로 보낸다 — file_id · 공개 URL · 로컬 파일(multipart) 모두 지원,
     file_id·URL 이 실패하면 같은 파일을 직접 업로드(multipart)해 한 번 더 시도한다. 캡션은 영어
     번역문이며 텔레그램 캡션 상한 1024자에서 단어 경계로 자른다.
  4) 텍스트만 있는 글은 4096자 단위로 나눠 `sendMessage` 로 전체 번역문을 보낸다.
  5) 포럼 토픽이면 `message_thread_id` 를 페이로드에 넣는다(`TELEGRAM_GLOBAL_THREAD_ID=4`).

원칙
  · 글로벌 발송의 어떤 실패도 한국어 발송 결과·상태 저장을 바꾸지 않는다(예외 격리, never raise).
  · 토큰은 코드에 두지 않는다 — `.env` 의 환경변수만 읽는다.
  · 회원 1:1 봇 알림·아침 브리핑 DM 은 미러하지 않는다(개인 대화를 공개 그룹에 올리지 않는다).
  · 번역에 실패하면 영어 대신 한국어를 올리지 않는다 — 그 글은 글로벌에 나가지 않고 사유만 남는다.

환경변수
  TELEGRAM_GLOBAL_BOT_TOKEN       `@ClareDEXGlobal_bot` 봇 토큰 (없으면 미러 전체 비활성)
  TELEGRAM_GLOBAL_CHAT_ID         기본 `@claredex_global`
  TELEGRAM_GLOBAL_THREAD_ID       예: `4` (비우면 생략 — 그룹 기본 토픽)
  TELEGRAM_GLOBAL_TRANSLATE_MODEL 번역 모델 (기본 `gemini-3.5-flash-lite` · 폴백 `gemini-2.5-flash`.
                                  2026-12-25 gemini-2.5-flash-lite 가 신규 사용자에게 HTTP 404
                                  (no longer available)로 막혀 기본을 Gemini 3.5 Flash-Lite 로 올렸다.
                                  기본 모델이 404/400(모델 미지원)/429/일시 오류로 실패하면 즉시
                                  폴백 체인(`FALLBACK_MODELS`)으로 재시도하고 404 는 warning 로그를 남긴다.
                                  thinkingBudget 0 · 출력 최소화로 번역 비용을 낮춘다)
  TELEGRAM_GLOBAL_DRY_RUN         `1` 이면 실제 전송 없이 성공 처리(발송 로그로 확인)

CLI
    python3 telegram_global.py check                 # 설정 상태(토큰 값은 노출하지 않음)
    python3 telegram_global.py translate "본문"       # 번역만 확인 — 전송하지 않음
"""
from __future__ import annotations

import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.request
from pathlib import Path

TELEGRAM_API = "https://api.telegram.org"
CAPTION_LIMIT = 1024          # 미디어(sendPhoto·sendVideo·sendAnimation·sendDocument) 캡션 상한
MESSAGE_LIMIT = 4096          # sendMessage 본문 상한
DEFAULT_CHAT_ID = "@claredex_global"
DEFAULT_THREAD_ID = ""        # 비우면 message_thread_id 를 넣지 않는다(.env 예시 값은 4)
# 2026-12-25 — gemini-2.5-flash-lite 가 HTTP 404(no longer available to new users)로 막혀
# 기본을 gemini-3.5-flash-lite 로 올리고, 실패하면 gemini-2.5-flash 로 자동 폴백한다.
DEFAULT_MODEL = "gemini-3.5-flash-lite"
FALLBACK_MODELS = ("gemini-2.5-flash",)
OPENAI_MODEL = "gpt-4o-mini"
# 번역 출력 상한 — 짧은 속보는 512 토큰으로 충분하고, 긴 글만 늘린다(비용 최소화).
TRANSLATE_MAX_TOKENS = 512
TRANSLATE_MAX_TOKENS_LONG = 2048
TRANSLATE_LONG_INPUT_CHARS = 600
TRANSLATE_TEMPERATURE = 0.1
TRANSLATE_TIMEOUT = 30.0
SEND_TIMEOUT = 20.0
DOWNLOAD_TIMEOUT = 60.0
HANGUL_RE = re.compile(r"[\uac00-\ud7a3]")
# sendMedia 계열 메서드 → 파일을 담는 페이로드 필드 이름
MEDIA_FIELDS = {
    "sendPhoto": "photo",
    "sendVideo": "video",
    "sendAnimation": "animation",
    "sendDocument": "document",
}
_MIME = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
    ".gif": "image/gif", ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm",
    ".pdf": "application/pdf", ".zip": "application/zip", ".bin": "application/octet-stream",
}

TRANSLATE_PROMPT = (
    "You translate Korean crypto and finance breaking-news posts into English for a global "
    "Telegram channel. Rules:\n"
    "1. Output ONLY the translated post. No preface, no quotes, no notes, no code fences.\n"
    "2. Keep the same number of lines and the same order. Keep every emoji.\n"
    "3. Keep every number, percentage, price, ticker and time exactly as written. Write Korean won "
    "as 'KRW 69,045,000' and keep '+/-' signs. '30분봉' is '30-minute candles'.\n"
    "4. Use the standard English names: 비트코인→Bitcoin, 이더리움→Ethereum, 업비트→Upbit, "
    "빗썸→Bithumb, 김치프리미엄→Kimchi premium, 급락→plunge, 급등→surge, 최근 24시간→last 24 hours, "
    "1시간→in the last hour, 공포탐욕지수→Fear & Greed Index.\n"
    "5. Tone: short factual newswire lines a trader reads in two seconds. Plain English. Keep it "
    "clean and readable for Telegram: one idea per line, no wall of text, no extra blank lines.\n"
    "6. Do not add facts, links, hashtags, brand names, disclaimers, or any buy/sell advice or "
    "forecast. Do not drop a fact that is in the original.\n"
    "7. No Korean characters in the output."
)


# ------------------------------------------------------------------- 설정 (환경변수만)
def _env(name: str) -> str:
    return str(os.environ.get(name) or "").strip()


def _redact(text) -> str:
    """로그·오류 문자열에 API 키·봇 토큰 같은 비밀값이 남지 않게 가린다."""
    out = str(text or "")
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY", "TELEGRAM_GLOBAL_BOT_TOKEN"):
        secret = _env(name)
        if secret:
            out = out.replace(secret, "***")
    return out


def _warn(message: str) -> None:
    """도커 로그에 즉시 보이는 한 줄 warning — 비밀값은 넣지 않는다."""
    try:
        print(f"[telegram-global] WARNING: {_redact(message)}", file=sys.stderr, flush=True)
    except Exception:  # noqa: BLE001 — 로그 출력이 번역을 막지 않는다
        pass


def bot_token() -> str:
    return _env("TELEGRAM_GLOBAL_BOT_TOKEN")


def chat_id() -> str:
    return _env("TELEGRAM_GLOBAL_CHAT_ID") or DEFAULT_CHAT_ID


def thread_id() -> int | None:
    """포럼 토픽 번호. 비었거나 숫자가 아니면 None — 페이로드에 넣지 않는다."""
    raw = _env("TELEGRAM_GLOBAL_THREAD_ID") or DEFAULT_THREAD_ID
    if not raw:
        return None
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def configured() -> bool:
    """봇 토큰이 있어야 미러를 켠다(채팅 ID 는 기본값 @claredex_global)."""
    return bool(bot_token())


def dry_run() -> bool:
    return _env("TELEGRAM_GLOBAL_DRY_RUN").lower() in ("1", "true", "yes")


def model() -> str:
    return _env("TELEGRAM_GLOBAL_TRANSLATE_MODEL") or DEFAULT_MODEL


def status() -> dict:
    """설정 상태 — 토큰 값은 절대 담지 않는다."""
    return {
        "configured": configured(),
        "chat_id": chat_id() if configured() else None,
        "thread_id": thread_id(),
        "translator": translate_provider(),
        "model": model() if translate_provider() == "gemini" else (OPENAI_MODEL if translate_provider() else ""),
        "fallback_models": list(FALLBACK_MODELS) if translate_provider() == "gemini" else [],
        "dry_run": dry_run(),
        "caption_limit": CAPTION_LIMIT,
        "message_limit": MESSAGE_LIMIT,
        # 2026-12-24 사용자 지시 — 이미지 그대로 · 한국 채널의 모든 글 번역 미러링.
        "keep_images": True,
        "korea_only_topic_filter": False,
    }


# ------------------------------------------------------------------ 번역 (Gemini/OpenAI)
def translate_provider() -> str:
    """번역에 쓸 수 있는 모델 — 'gemini' | 'openai' | ''."""
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        if _env(name):
            return "gemini"
    if _env("OPENAI_API_KEY"):
        return "openai"
    return ""


def _http_json(url: str, payload: dict, headers: dict | None = None,
               timeout: float = TRANSLATE_TIMEOUT) -> dict:
    """JSON POST — 실패하면 예외를 올린다(번역 실패는 호출한 쪽이 잡는다)."""
    request = urllib.request.Request(
        url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 — 고정 https
        return json.loads(response.read().decode("utf-8") or "{}")


# thinkingConfig(thinkingBudget 0) 지원 여부 캐시 — None: 아직 모름 · True: 지원 · False: 미지원(생략).
# 2026-12-24 사용자 지시(비용 절감) — thinking 토큰을 아끼려고 0 으로 두되, 모델이 그 필드를 모르면
# 한 번만 빼고 다시 보내고 이후로는 처음부터 넣지 않는다.
_THINKING_CONFIG_SUPPORTED: bool | None = None


def _gemini_generation_config(with_thinking_config: bool, *, text_len: int = 0) -> dict:
    config: dict = {
        "temperature": TRANSLATE_TEMPERATURE,
        "maxOutputTokens": (TRANSLATE_MAX_TOKENS_LONG if text_len > TRANSLATE_LONG_INPUT_CHARS
                            else TRANSLATE_MAX_TOKENS),
    }
    if with_thinking_config:
        config["thinkingConfig"] = {"thinkingBudget": 0}
    return config


def _gemini_payload(text: str, *, with_thinking_config: bool) -> dict:
    return {
        "contents": [{"parts": [{"text": TRANSLATE_PROMPT},
                               {"text": "Korean post:\n" + text}]}],
        "generationConfig": _gemini_generation_config(with_thinking_config, text_len=len(text)),
    }


def _thinking_rejected(exc: Exception) -> bool:
    """thinkingConfig 필드를 거부한 요청 오류인지 — HTTP 400 이거나 오류 문구가 그 필드를 가리킬 때."""
    if isinstance(exc, urllib.error.HTTPError):
        return int(getattr(exc, "code", 0) or 0) == 400
    message = str(exc).lower()
    return any(token in message for token in ("thinkingconfig", "thinkingbudget", "unknown name"))


_FALLBACK_HTTP_CODES = frozenset({400, 404, 429})


def _http_code(exc: Exception) -> int:
    if isinstance(exc, urllib.error.HTTPError):
        return int(getattr(exc, "code", 0) or 0)
    return 0


def _should_fallback(exc: Exception) -> bool:
    """폴백 모델로 넘어갈 오류 — 모델 미지원(400/404) · 한도(429) · 5xx/네트워크 같은 일시 오류."""
    code = _http_code(exc)
    if code:
        return code in _FALLBACK_HTTP_CODES or code >= 500
    return True


def _error_summary(exc: Exception) -> str:
    return _redact(f"{type(exc).__name__}: {exc}")[:160]


def gemini_models(primary: str | None = None) -> tuple[str, ...]:
    """번역 시도 순서 — 기본 모델(env 또는 DEFAULT_MODEL) 다음에 폴백 체인(중복 제거)."""
    first = primary or model()
    chain = [first]
    for name in FALLBACK_MODELS:
        if name not in chain:
            chain.append(name)
    return tuple(chain)


def _gemini_translate_with_model(text: str, name: str, *, key: str, call) -> str:
    global _THINKING_CONFIG_SUPPORTED
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{name}:generateContent?key={key}"
    data = None
    if _THINKING_CONFIG_SUPPORTED is not False:
        try:
            data = call(url, _gemini_payload(text, with_thinking_config=True), {})
            _THINKING_CONFIG_SUPPORTED = True
        except Exception as exc:  # noqa: BLE001 — 필드를 모르는 모델이면 그 필드만 빼고 한 번 더
            if not _thinking_rejected(exc):
                raise
            _THINKING_CONFIG_SUPPORTED = False
    if data is None:
        data = call(url, _gemini_payload(text, with_thinking_config=False), {})
    parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    return "".join(str(part.get("text") or "") for part in parts)


def _gemini_translate(text: str, *, http_json_fn=None, model_name: str | None = None) -> str:
    """기본 모델 → 실패하면 폴백 체인 순서로 즉시 재시도한다.

    thinkingConfig 거부(400)는 그 필드만 빼고 한 번 더 시도하고, 그래도 실패하면 폴백 모델로 넘어간다.
    404 로 실패한 모델은 도커 로그에서 바로 보이게 한 줄 warning 을 남긴다(비밀값 제외).
    """
    key = _env("GEMINI_API_KEY") or _env("GOOGLE_API_KEY")
    call = http_json_fn or _http_json
    chain = gemini_models(model_name)
    failures: list[str] = []
    for index, name in enumerate(chain):
        try:
            return _gemini_translate_with_model(text, name, key=key, call=call)
        except Exception as exc:  # noqa: BLE001 — 다음 모델(폴백 체인)로 넘어간다
            failures.append(f"{name}: {_error_summary(exc)}")
            if not _should_fallback(exc):
                break
            next_name = chain[index + 1] if index + 1 < len(chain) else ""
            code = _http_code(exc)
            status = f"HTTP {code}" if code else type(exc).__name__
            _warn(f"model {name} failed ({status})"
                  + (f" — falling back to {next_name}" if next_name else " — no fallback model left"))
    raise RuntimeError("; ".join(failures) or "gemini_translate_failed")


def _openai_translate(text: str, *, http_json_fn=None) -> str:
    key = _env("OPENAI_API_KEY")
    payload = {
        "model": OPENAI_MODEL,
        "messages": [{"role": "system", "content": TRANSLATE_PROMPT},
                     {"role": "user", "content": text}],
        "temperature": 0.2,
    }
    data = (http_json_fn or _http_json)("https://api.openai.com/v1/chat/completions", payload,
                                        {"Authorization": f"Bearer {key}"})
    return str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")


def _clean_translation(text: str) -> str:
    """모델이 붙인 코드블록·따옴표·앞머리 말머리를 걷어낸다."""
    out = str(text or "").strip()
    out = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", out).strip()
    out = re.sub(r'^["“\'](.*)["”\']$', r"\1", out, flags=re.DOTALL).strip()
    out = re.sub(r"^(English|Translation)\s*:\s*", "", out, flags=re.IGNORECASE).strip()
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


def translate_to_english(text: str, *, translate_fn=None, http_json_fn=None) -> dict:
    """한국어 본문 → 영어. 실패해도 예외를 올리지 않고 {ok: False, error} 로 돌려준다.

    `translate_fn` 은 테스트·수동 주입용(문자열을 받아 문자열을 돌려주는 함수).
    """
    source = str(text or "").strip()
    if not source:
        return {"ok": False, "text": "", "provider": "", "error": "empty_text"}
    if not HANGUL_RE.search(source):
        # 이미 영어(또는 숫자만) — 번역 호출 없이 그대로 보낸다.
        return {"ok": True, "text": source, "provider": "passthrough", "errors": []}

    providers = translate_provider()
    calls = []
    if translate_fn is not None:
        calls.append(("injected", translate_fn))
    else:
        if providers == "gemini":
            calls.append(("gemini", lambda value: _gemini_translate(value, http_json_fn=http_json_fn)))
        if _env("OPENAI_API_KEY"):
            calls.append(("openai", lambda value: _openai_translate(value, http_json_fn=http_json_fn)))
    if not calls:
        return {"ok": False, "text": "", "provider": "", "error": "translator_unavailable"}

    errors: list[str] = []
    for name, fn in calls:
        try:
            raw = fn(source)
        except Exception as exc:  # noqa: BLE001 — 다음 번역기로 넘어간다
            errors.append(f"{name}: {type(exc).__name__}: {exc}"[:160])
            continue
        cleaned = _clean_translation(raw)
        if not cleaned:
            errors.append(f"{name}: empty_output")
            continue
        if HANGUL_RE.search(cleaned):
            # 해외 채널에는 한국어를 남기지 않는다 — 다른 번역기로 한 번 더.
            errors.append(f"{name}: korean_remaining")
            continue
        return {"ok": True, "text": cleaned, "provider": name, "errors": errors}
    return {"ok": False, "text": "", "provider": "", "error": "; ".join(errors) or "translate_failed"}


# ---------------------------------------------------------------------- 발송
def _payload_base() -> dict:
    payload: dict = {"chat_id": chat_id()}
    topic = thread_id()
    if topic:
        payload["message_thread_id"] = topic
    return payload


def post_json(url: str, payload: dict, timeout: float = SEND_TIMEOUT) -> dict:
    """텔레그램 Bot API 호출(JSON) — 테스트에서는 이 함수만 바꾼다."""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return json.loads(response.read().decode("utf-8") or "{}")
    except Exception as exc:  # noqa: BLE001 — 실패는 호출한 쪽이 기록한다
        return {"ok": False, "error": str(exc)}


def post_multipart(url: str, payload: dict, files: dict, timeout: float = SEND_TIMEOUT) -> dict:
    """파일 업로드(sendPhoto·sendVideo·sendDocument multipart). `files` = {name: (filename, bytes, mime)}."""
    boundary = "----claredex" + secrets.token_hex(12)
    chunks: list[bytes] = []
    for name, value in payload.items():
        chunks.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'
                      .encode("utf-8") + str(value).encode("utf-8") + b"\r\n")
    for name, (filename, data, mime) in files.items():
        chunks.append((f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"; '
                       f'filename="{filename}"\r\nContent-Type: {mime}\r\n\r\n').encode("utf-8")
                      + data + b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    request = urllib.request.Request(
        url, data=b"".join(chunks), method="POST",
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310
            return json.loads(resp.read().decode("utf-8") or "{}")
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": str(exc)}


def _mime_of(path: Path) -> str:
    return _MIME.get(path.suffix.lower(), "application/octet-stream")


def _result_of(response, method: str, photo: bool) -> dict:
    if not isinstance(response, dict):
        return {"ok": False, "status": "failed", "reason": "invalid_response", "method": method}
    if not response.get("ok"):
        detail = response.get("description") or response.get("error") or "telegram 응답 ok=false"
        return {"ok": False, "status": "failed", "reason": "telegram_rejected", "method": method,
                "error": str(detail)[:200]}
    message = response.get("result") if isinstance(response.get("result"), dict) else {}
    return {"ok": True, "status": "sent", "method": method, "photo": photo,
            "message_id": (message or {}).get("message_id"),
            "chat": ((message or {}).get("chat") or {}).get("username") or chat_id()}


def _caption(text: str) -> str:
    """미디어 캡션 1024자 상한 — 단어 경계에서 자른다."""
    value = str(text or "").rstrip()
    if len(value) <= CAPTION_LIMIT:
        return value
    cut = value[:CAPTION_LIMIT - 1]
    space = cut.rfind(" ")
    if space > CAPTION_LIMIT - 120:
        cut = cut[:space]
    return cut.rstrip() + "…"


def split_message(text: str, limit: int = MESSAGE_LIMIT) -> list[str]:
    """텍스트 메시지 4096자 상한 — 줄바꿈 → 공백 순서로 단어 경계에서 나눈다."""
    value = str(text or "").strip()
    if not value:
        return []
    if len(value) <= limit:
        return [value]
    chunks: list[str] = []
    remaining = value
    while len(remaining) > limit:
        cut = remaining[:limit]
        idx = cut.rfind("\n")
        if idx < limit - 200:
            idx = cut.rfind(" ")
        if idx <= 0:
            idx = limit
        chunks.append(remaining[:idx].rstrip())
        remaining = remaining[idx:].lstrip()
    if remaining:
        chunks.append(remaining)
    return [chunk for chunk in chunks if chunk]


def fetch_file_bytes(file_id: str, *, post_fn=None, open_fn=None) -> tuple[str, bytes] | None:
    """telegram file_id → (파일 이름, 원본 바이트). getFile → /file/bot 다운로드. 실패는 None."""
    try:
        info = (post_fn or post_json)(f"{TELEGRAM_API}/bot{bot_token()}/getFile", {"file_id": file_id})
        if not isinstance(info, dict) or not info.get("ok"):
            return None
        path = str((info.get("result") or {}).get("file_path") or "").strip()
        if not path:
            return None
        url = f"{TELEGRAM_API}/file/bot{bot_token()}/{path}"
        opener = open_fn or urllib.request.urlopen
        with opener(url, timeout=DOWNLOAD_TIMEOUT) as response:  # noqa: S310 — 고정 https
            data = response.read()
        if not data:
            return None
        return path.rsplit("/", 1)[-1] or "file.bin", data
    except Exception:  # noqa: BLE001 — fallback 실패는 호출한 쪽이 결과로 남긴다
        return None


def send_message(text: str, *, post_fn=None) -> dict:
    if not configured():
        return {"ok": False, "status": "skipped", "reason": "not_configured"}
    if dry_run():
        return {"ok": True, "status": "skipped", "reason": "dry_run", "method": "sendMessage"}
    payload = {**_payload_base(), "text": text, "disable_web_page_preview": True}
    url = f"{TELEGRAM_API}/bot{bot_token()}/sendMessage"
    return _result_of((post_fn or post_json)(url, payload), "sendMessage", False)


def send_text(text: str, *, post_fn=None) -> dict:
    """텍스트 글 — 4096자 상한에 맞춰 나눠 sendMessage 로 전체 본문을 올린다."""
    chunks = split_message(text)
    if not chunks:
        return {"ok": False, "status": "skipped", "reason": "empty_text", "method": "sendMessage"}
    results = [send_message(chunk, post_fn=post_fn) for chunk in chunks]
    ok = all(bool(result.get("ok")) for result in results)
    failed = next((result for result in results if not result.get("ok")), {})
    return {
        "ok": ok, "status": "sent" if ok else "failed", "method": "sendMessage",
        "message_id": (results[0] or {}).get("message_id"),
        "messages": [{"method": "sendMessage", "message_id": result.get("message_id"),
                      "status": result.get("status")} for result in results],
        **({"reason": failed.get("reason") or "send_failed"} if not ok else {}),
        **({"error": failed.get("error")} if failed.get("error") else {}),
    }


def _send_multipart_file(method: str, caption: str, field: str, photo_path: str | Path, *,
                         post_fn=None, post_file_fn=None) -> dict:
    path = Path(photo_path)
    try:
        data = path.read_bytes()
    except OSError as exc:
        return {"ok": False, "status": "failed", "reason": "photo_unreadable",
                "method": method, "error": str(exc)[:200]}
    files = {field: (path.name, data, _mime_of(path))}
    payload = {**_payload_base()}
    if caption:
        payload["caption"] = caption
    url = f"{TELEGRAM_API}/bot{bot_token()}/{method}"
    return _result_of((post_file_fn or post_multipart)(url, payload, files), method, field == "photo")


def send_photo(caption: str, *, photo: str | None = None, photo_url: str | None = None,
               photo_path: str | Path | None = None, post_fn=None, post_file_fn=None) -> dict:
    """같은 이미지 + 영어 캡션. `photo` 에는 file_id 또는 공개 URL 을 넣는다.

    file_id·URL 이 실패하면 `photo_path` 가 있을 때 같은 파일을 직접 업로드(multipart)해 한 번 더
    시도한다(`fallback: "file_upload"`).
    """
    if not configured():
        return {"ok": False, "status": "skipped", "reason": "not_configured"}
    if dry_run():
        return {"ok": True, "status": "skipped", "reason": "dry_run", "method": "sendPhoto"}
    ref = photo or photo_url
    url = f"{TELEGRAM_API}/bot{bot_token()}/sendPhoto"
    if ref:
        payload = {**_payload_base(), "photo": ref, "caption": caption}
        result = _result_of((post_fn or post_json)(url, payload), "sendPhoto", True)
        if result.get("ok") or not photo_path:
            return result
        retry = _send_multipart_file("sendPhoto", caption, "photo", photo_path,
                                     post_fn=post_fn, post_file_fn=post_file_fn)
        if retry.get("ok"):
            retry["fallback"] = "file_upload"
        return retry
    if photo_path:
        return _send_multipart_file("sendPhoto", caption, "photo", photo_path,
                                    post_fn=post_fn, post_file_fn=post_file_fn)
    return send_message(caption, post_fn=post_fn)


def send_media(method: str, caption: str = "", *, file_id: str | None = None,
               media_url: str | None = None, media_path: str | Path | None = None,
               media_bytes: bytes | None = None, filename: str | None = None,
               mime: str | None = None, post_fn=None, post_file_fn=None) -> dict:
    """사진·영상·애니메이션·문서를 원본 그대로 글로벌 토픽에 올린다.

    `file_id`(같은 봇 토큰으로 받은 파일 ID) → 재업로드 없이 그대로 전송.
    없거나 비면 `media_url` → `media_path`/`media_bytes`(multipart) 순서.
    """
    field = MEDIA_FIELDS.get(method)
    if not field:
        return {"ok": False, "status": "failed", "reason": "unsupported_method", "method": method}
    if not configured():
        return {"ok": False, "status": "skipped", "reason": "not_configured"}
    if dry_run():
        return {"ok": True, "status": "skipped", "reason": "dry_run", "method": method}
    url = f"{TELEGRAM_API}/bot{bot_token()}/{method}"
    ref = file_id or media_url
    if ref:
        payload = {**_payload_base(), field: ref}
        if caption:
            payload["caption"] = caption
        return _result_of((post_fn or post_json)(url, payload), method, field == "photo")
    data: bytes | None = None
    name = filename or "file.bin"
    if media_bytes is not None:
        data = bytes(media_bytes)
    elif media_path:
        path = Path(media_path)
        try:
            data = path.read_bytes()
            name = path.name
        except OSError as exc:
            return {"ok": False, "status": "failed", "reason": "media_unreadable",
                    "method": method, "error": str(exc)[:200]}
    if data is None:
        return send_message(caption, post_fn=post_fn)
    files = {field: (name, data, mime or _mime_of(Path(name)))}
    payload = {**_payload_base()}
    if caption:
        payload["caption"] = caption
    return _result_of((post_file_fn or post_multipart)(url, payload, files), method, field == "photo")


def mirror(text: str, *, photo_url: str | None = None, photo_path: str | Path | None = None,
           photo_lang: str | None = None, translate_fn=None, post_fn=None,
           post_file_fn=None) -> dict:
    """한국어 글을 글로벌 채널에 영어로 미러링한다. 어떤 경우에도 예외를 올리지 않는다.

    2026-12-24 사용자 지시 — 이미지는 그대로, 한국 채널의 모든 글(김치프리미엄 포함)을 번역해
    미러링한다. `photo_lang` 은 예전 시그니처와의 호환을 위해 받아만 두고 무시한다.
    """
    try:
        return _mirror(text, photo_url=photo_url, photo_path=photo_path,
                       translate_fn=translate_fn, post_fn=post_fn, post_file_fn=post_file_fn)
    except Exception as exc:  # noqa: BLE001 — 미러 실패가 한국어 발송을 막지 않는다
        return {"ok": False, "status": "skipped", "reason": "mirror_error",
                "error": f"{type(exc).__name__}: {exc}"[:200]}


def _mirror(text: str, *, photo_url, photo_path, translate_fn, post_fn, post_file_fn) -> dict:
    if not configured():
        return {"ok": False, "status": "skipped", "reason": "not_configured"}
    if dry_run():
        return {"ok": True, "status": "skipped", "reason": "dry_run"}

    translated = translate_to_english(text, translate_fn=translate_fn)
    if not translated.get("ok"):
        return {"ok": False, "status": "skipped", "reason": "translate_failed",
                "error": translated.get("error")}
    body = translated["text"]
    caption = _caption(body)
    has_media = bool(photo_url or photo_path)
    if has_media:
        # 이미지는 그대로 — 공개 URL(또는 파일) 실패 시 같은 파일 업로드로 한 번 더.
        result = send_photo(caption, photo_url=photo_url, photo_path=photo_path,
                            post_fn=post_fn, post_file_fn=post_file_fn)
    else:
        result = send_text(body, post_fn=post_fn)

    result.update({"provider": translated.get("provider"),
                   "caption": caption if has_media else body,
                   "truncated": has_media and caption != body,
                   "translate_errors": translated.get("errors") or []})
    return result


# ------------------------------------------------------------------------- CLI
def _print_status(info: dict) -> None:
    print(f"글로벌 텔레그램 미러: {'활성' if info.get('configured') else '미설정'}")
    if info.get("configured"):
        topic = info.get("thread_id")
        print(f"  채널   {info.get('chat_id')}" + (f" · 토픽 {topic}" if topic else " · 기본 토픽"))
        translator = info.get("translator") or "없음"
        model_text = ""
        if info.get("translator") == "gemini":
            fallback = ", ".join(info.get("fallback_models") or [])
            model_text = f" ({info.get('model')}" + (f" · 폴백 {fallback}" if fallback else "") + ")"
        elif info.get("translator"):
            model_text = f" ({info.get('model')})"
        print(f"  번역기 {translator}{model_text}")
        if not info.get("translator"):
            print("  ⚠ 번역기가 없어 미러를 건너뜁니다 — GEMINI_API_KEY(또는 OPENAI_API_KEY) 필요")
        print("  규칙   이미지 그대로 · 한국 채널의 모든 글을 영어로 번역해 미러링(2026-12-24)")
    else:
        print("  TELEGRAM_GLOBAL_BOT_TOKEN 이 없습니다 — 한국어 발송만 그대로 나갑니다")


def main(argv: list[str] | None = None) -> int:
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else "check"
    if command == "check":
        _print_status(status())
        return 0 if configured() else 1
    if command == "translate":
        text = " ".join(args[1:]).strip()
        if not text:
            print('사용: python3 telegram_global.py translate "한국어 본문"')
            return 2
        result = translate_to_english(text)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("ok") else 1
    print("사용: python3 telegram_global.py [check|translate <본문>]")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
