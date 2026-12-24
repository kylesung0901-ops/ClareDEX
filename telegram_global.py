"""글로벌(영어) 텔레그램 미러 — 해외용 그룹 채널에는 **영어 글만**. 한글 이미지·한국 전용 지표는 보내지 않는다.

사용자 요청(2026-12-08)
  "한국인들한테 보내는 클레어덱스 이미지+글을 해외용 글로벌 텔레그램에도 같이 보내줘.
   이미지는 그대로 보내고 글만 영어로 번역해서."
  대상: `@ClareDEXGlobal_bot` · 그룹 `t.me/claredex_global` 포럼 토픽 `4`

수정(2026-12-10 — 2026-12-08 요청의 '이미지는 그대로'를 뒤집는다)
  "지금 이것은 한글이미지인데 … 앞으로 한글로 된 이미지는 필터링해서 클레어덱스 글로벌에는 올리지마.
   김치프리미엄은 한국만 아는것인데 … 이것은 영어로만 보는 해외권만 보는 텔레그램 채널이란 말이야"
  · 한글 이미지: `photo_lang="en"` 으로 **영문임이 확인된 이미지만** 사진으로 올린다.
    기본값(또는 `photo_lang="ko"`)은 한글 차트로 보고 사진을 떼고 영어 글만 올린다(사진은 어떤
    경우에도 글로벌로 나가지 않는다) — 결과에 `photo_dropped: "korean_image_filtered"`.
  · 한국 전용 지표(김치프리미엄·김프·Kimchi premium·kimp): 원문이든 번역문이든 있으면 그 글은
    글로벌에 올리지 않고 건너뛴다 — `{"ok": False, "status": "skipped", "reason": "korea_only_topic_filtered"}`.
  · 한국어 채널 발송(`publish_telegram` 의 `ok`·`status`)은 이 필터와 무관하게 그대로다.

수정(2026-12-24 — 급등락 속보 부가 줄의 김프 조각만 제거)
  BTC/ETH 급등락 속보 본문 마지막 줄에 `김치프리미엄 +1.08% · 공포탐욕 10` 처럼 다른 지표와 함께
  붙은 김프 조각 때문에 속보 전체가 글로벌에서 건너뛰어지던 버그를 고친다.
  · 김프 자체가 주제인 글(첫 줄이 김프이거나 본문 산문이 김프를 설명)은 기존대로 통째로 차단한다.
  · 일반 속보의 **부가 지표 줄**에만 붙은 김프 조각은 `strip_korea_only_terms` 로 떼어내고
    `공포탐욕 10` 과 나머지 줄은 그대로 번역·발송한다(결과에 `stripped_korea_only`).
  · 제거 뒤 원문과 번역문 모두 `korea_only_topic` 검사를 다시 통과해야 발송된다(이중 안전장치).

동작
  1) 한국어 채널 발송이 **성공한 뒤**에만 부른다(`sns_autopilot.publish_telegram`).
     한국어 발송이 실패했거나 텔레그램 설정이 없으면 글로벌 쪽은 아무것도 하지 않는다.
  2) 본문(사실 3~4줄)을 영어 금융·암호화폐 속보 톤으로 번역한다 — 숫자·퍼센트·통화·시각(KST)·
     줄 수·이모지는 그대로 두고, 매수·매도 권유나 면책 문구는 덧붙이지 않는다.
     번역기는 Gemini(`GEMINI_API_KEY` → `GOOGLE_API_KEY`) → OpenAI(`OPENAI_API_KEY`) 순서.
  3) **영문 이미지일 때만** `sendPhoto` 로 보낸다 — 한국어 발송과 같은 공개 URL 을 쓰고, 그 URL 로
     실패하면 같은 PNG 파일을 직접 업로드(multipart)해 한 번 더 시도한다. 캡션은 영어 번역문이며
     텔레그램 캡션 상한 1024자에서 단어 경계로 자른다. 이미지가 없거나 한글 이미지인 글은 `sendMessage`.
  4) 포럼 토픽이면 `message_thread_id` 를 페이로드에 넣는다(`TELEGRAM_GLOBAL_THREAD_ID=4`).

원칙
  · 글로벌 발송의 어떤 실패도 한국어 발송 결과·상태 저장을 바꾸지 않는다(예외 격리, never raise).
  · 토큰은 코드에 두지 않는다 — `.env` 의 환경변수만 읽는다.
  · 회원 1:1 봇 알림·아침 브리핑 DM 은 미러하지 않는다(개인 대화를 공개 그룹에 올리지 않는다).
  · 번역에 실패하면 영어 대신 한국어를 올리지 않는다 — 그 글은 글로벌에 나가지 않고 사유만 남는다.
  · 이미지 언어를 모르면 영문으로 치지 않는다(기본 = 한글 이미지) — 모르는 쪽은 차단 쪽으로 둔다.

환경변수
  TELEGRAM_GLOBAL_BOT_TOKEN       `@ClareDEXGlobal_bot` 봇 토큰 (없으면 미러 전체 비활성)
  TELEGRAM_GLOBAL_CHAT_ID         기본 `@claredex_global`
  TELEGRAM_GLOBAL_THREAD_ID       예: `4` (비우면 생략 — 그룹 기본 토픽)
  TELEGRAM_GLOBAL_TRANSLATE_MODEL 번역 모델 (기본 `gemini-2.5-flash`)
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
import urllib.request
from pathlib import Path

TELEGRAM_API = "https://api.telegram.org"
CAPTION_LIMIT = 1024          # sendPhoto 캡션 상한
DEFAULT_CHAT_ID = "@claredex_global"
DEFAULT_THREAD_ID = ""        # 비우면 message_thread_id 를 넣지 않는다(.env 예시 값은 4)
DEFAULT_MODEL = "gemini-2.5-flash"
OPENAI_MODEL = "gpt-4o-mini"
TRANSLATE_TIMEOUT = 30.0
SEND_TIMEOUT = 20.0
HANGUL_RE = re.compile(r"[\uac00-\ud7a3]")
# 해외 독자가 모르는 한국 전용 지표 — 김치프리미엄(김프)과 그 영어 표기. 원문·번역문 어디에 있어도 글로벌에는 안 보낸다.
KOREA_ONLY_RE = re.compile(r"김치\s*프리미엄|김프|kimchi|kimchi_premium|\bkimp\b", re.IGNORECASE)
# 부가 지표 조각에서 김프 표기를 지울 때 — 긴 표기부터 지운다(kimchi_premium 이 'kimchi' 만 남지 않게).
_KOREA_METRIC_NAME_RE = re.compile(
    r"김치\s*프리미엄|kimchi[\s_-]*premium|kimchi|\bkimp\b|김프", re.IGNORECASE)
# 부가 지표 조각에 남아도 되는 숫자·부호·구분자 — 이 밖의 글자가 남으면 산문(주제 글)으로 본다.
_METRIC_FRAGMENT_NOISE_RE = re.compile(r"[\s\d.,%+\-−–—:：()\[\]{}~/|]")
_CONTEXT_SEPARATOR_RE = re.compile(r"\s*[·•ㆍ]\s*")
# 사진을 글로벌에 올려도 되는 유일한 조건 — 영문임이 명시된 이미지(그 밖의 값·빈 값은 한글 이미지로 본다).
ENGLISH_PHOTO_LANGS = frozenset({"en", "en-us", "en_us", "eng", "english"})
REASON_KOREAN_IMAGE = "korean_image_filtered"
REASON_KOREA_ONLY_TOPIC = "korea_only_topic_filtered"
_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}

TRANSLATE_PROMPT = (
    "You translate Korean crypto and finance breaking-news copy into English for a global "
    "Telegram channel. Rules:\n"
    "1. Output ONLY the translated post. No preface, no quotes, no notes, no code fences.\n"
    "2. Keep the same number of lines and the same order. Keep every emoji.\n"
    "3. Keep every number, percentage, price, ticker and time exactly as written. Write Korean won "
    "as 'KRW 69,045,000' and keep '+/-' signs. '30분봉' is '30-minute candles'.\n"
    "4. Use the standard English names: 비트코인→Bitcoin, 이더리움→Ethereum, 업비트→Upbit, "
    "빗썸→Bithumb, 김치프리미엄→Kimchi premium, 급락→plunge, 급등→surge, 최근 24시간→last 24 hours, "
    "1시간→in the last hour, 공포탐욕지수→Fear & Greed Index.\n"
    "5. Tone: short factual newswire lines a trader reads in two seconds. Plain English.\n"
    "6. Do not add facts, links, hashtags, brand names, disclaimers, or any buy/sell advice or "
    "forecast. Do not drop a fact that is in the original.\n"
    "7. No Korean characters in the output."
)


# ------------------------------------------------------------------- 설정 (환경변수만)
def _env(name: str) -> str:
    return str(os.environ.get(name) or "").strip()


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


def english_photo_lang(photo_lang: str | None) -> bool:
    """이미지가 영문이라고 **확인된** 경우에만 True. 빈 값·모르는 값은 False(한글 이미지로 본다)."""
    return str(photo_lang or "").strip().lower() in ENGLISH_PHOTO_LANGS


def korea_only_topic(text: str | None) -> str:
    """한국 전용 지표(김치프리미엄 등)가 있으면 걸린 표기를 돌려준다 — 없으면 빈 문자열."""
    found = KOREA_ONLY_RE.search(str(text or ""))
    return found.group(0) if found else ""


def _korea_context_fragment(part: str) -> bool:
    """`·` 로 나눈 한 조각이 `김치프리미엄 +1.08%` 처럼 지표 값만 적은 부가 조각인지."""
    if not KOREA_ONLY_RE.search(part):
        return False
    rest = _KOREA_METRIC_NAME_RE.sub("", part)
    return not _METRIC_FRAGMENT_NOISE_RE.sub("", rest)


def strip_korea_only_terms(text: str | None) -> str:
    """한국 전용 지표(김치프리미엄) 표기를 **부가 지표 줄에서만** 떼어낸다.

    김프 자체가 주제인 글(첫 줄이 김치프리미엄·김프이거나, 본문 산문이 김프를 설명)은 원문을
    그대로 돌려준다 — 이어지는 `korea_only_topic` 검사에서 통째로 차단된다.
    BTC/ETH 급등락 속보 마지막 줄의 `김치프리미엄 +1.08% · 공포탐욕 10` 처럼 다른 지표와 함께
    붙은 조각만 걷어내고 `공포탐욕 10` 과 나머지 줄은 그대로 남긴다.
    """
    raw = str(text or "")
    if not KOREA_ONLY_RE.search(raw):
        return raw
    lines = raw.split("\n")
    first = next((i for i, line in enumerate(lines) if line.strip()), None)
    if first is None or KOREA_ONLY_RE.search(lines[first]):
        return raw          # 제목(첫 줄)이 김프 → 주제 글, 그대로 두어 차단
    out: list[str] = []
    for line in lines:
        if not KOREA_ONLY_RE.search(line):
            out.append(line)
            continue
        kept: list[str] = []
        for part in _CONTEXT_SEPARATOR_RE.split(line):
            if KOREA_ONLY_RE.search(part):
                if not _korea_context_fragment(part):
                    return raw  # 산문 속 김프 언급 → 주제 글로 보고 그대로 차단
                continue
            if part.strip():
                kept.append(part.strip())
        if kept:
            out.append(" · ".join(kept))
    stripped = "\n".join(out).strip()
    if not stripped or KOREA_ONLY_RE.search(stripped):
        # 지운 뒤에도 표기가 남거나 본문이 비면 원문 그대로 — 차단 경로로 돌려보낸다.
        return raw
    return stripped


def status() -> dict:
    """설정 상태 — 토큰 값은 절대 담지 않는다."""
    return {
        "configured": configured(),
        "chat_id": chat_id() if configured() else None,
        "thread_id": thread_id(),
        "translator": translate_provider(),
        "model": model() if translate_provider() == "gemini" else (OPENAI_MODEL if translate_provider() else ""),
        "dry_run": dry_run(),
        "caption_limit": CAPTION_LIMIT,
        # 2026-12-10 사용자 지시 — 해외권 채널에는 영어만. 상태 출력에서도 규칙을 드러낸다.
        "english_image_only": True,
        "korea_only_topic_filter": True,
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


def _gemini_translate(text: str, *, http_json_fn=None, model_name: str | None = None) -> str:
    key = _env("GEMINI_API_KEY") or _env("GOOGLE_API_KEY")
    name = model_name or model()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{name}:generateContent?key={key}"
    payload = {
        "contents": [{"parts": [{"text": TRANSLATE_PROMPT},
                               {"text": "Korean post:\n" + text}]}],
        "generationConfig": {"temperature": 0.2, "maxOutputTokens": 1024},
    }
    data = (http_json_fn or _http_json)(url, payload, {})
    parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    return "".join(str(part.get("text") or "") for part in parts)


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
    """사진 파일 업로드(sendPhoto multipart). `files` = {name: (filename, bytes, mime)}."""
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
    """sendPhoto 캡션 1024자 상한 — 단어 경계에서 자른다."""
    value = str(text or "").rstrip()
    if len(value) <= CAPTION_LIMIT:
        return value
    cut = value[:CAPTION_LIMIT - 1]
    space = cut.rfind(" ")
    if space > CAPTION_LIMIT - 120:
        cut = cut[:space]
    return cut.rstrip() + "…"


def send_message(text: str, *, post_fn=None) -> dict:
    if not configured():
        return {"ok": False, "status": "skipped", "reason": "not_configured"}
    if dry_run():
        return {"ok": True, "status": "skipped", "reason": "dry_run", "method": "sendMessage"}
    payload = {**_payload_base(), "text": text, "disable_web_page_preview": True}
    url = f"{TELEGRAM_API}/bot{bot_token()}/sendMessage"
    return _result_of((post_fn or post_json)(url, payload), "sendMessage", False)


def send_photo(caption: str, *, photo_url: str | None = None, photo_path: str | Path | None = None,
               post_fn=None, post_file_fn=None) -> dict:
    """같은 이미지 + 영어 캡션. 공개 URL → 실패하면 같은 파일 업로드 순서."""
    if not configured():
        return {"ok": False, "status": "skipped", "reason": "not_configured"}
    if dry_run():
        return {"ok": True, "status": "skipped", "reason": "dry_run", "method": "sendPhoto"}
    url = f"{TELEGRAM_API}/bot{bot_token()}/sendPhoto"
    if photo_url:
        payload = {**_payload_base(), "photo": photo_url, "caption": caption}
        return _result_of((post_fn or post_json)(url, payload), "sendPhoto", True)
    if photo_path:
        path = Path(photo_path)
        try:
            data = path.read_bytes()
        except OSError as exc:
            return {"ok": False, "status": "failed", "reason": "photo_unreadable",
                    "method": "sendPhoto", "error": str(exc)[:200]}
        files = {"photo": (path.name, data, _mime_of(path))}
        payload = {**_payload_base(), "caption": caption}
        return _result_of((post_file_fn or post_multipart)(url, payload, files), "sendPhoto", True)
    return send_message(caption, post_fn=post_fn)


def mirror(text: str, *, photo_url: str | None = None, photo_path: str | Path | None = None,
           photo_lang: str | None = None, translate_fn=None, post_fn=None,
           post_file_fn=None) -> dict:
    """한국어 글을 글로벌 채널에 영어로 미러링한다. 어떤 경우에도 예외를 올리지 않는다.

    `photo_lang` — 그 이미지가 무슨 언어로 쓰였는지. `"en"`(영문)일 때만 사진을 함께 올린다.
    비우면(기본) 한글 이미지로 보고 사진을 떼고 영어 글만 올린다(2026-12-10 사용자 지시).
    """
    try:
        return _mirror(text, photo_url=photo_url, photo_path=photo_path, photo_lang=photo_lang,
                       translate_fn=translate_fn, post_fn=post_fn, post_file_fn=post_file_fn)
    except Exception as exc:  # noqa: BLE001 — 미러 실패가 한국어 발송을 막지 않는다
        return {"ok": False, "status": "skipped", "reason": "mirror_error",
                "error": f"{type(exc).__name__}: {exc}"[:200]}


def _mirror(text: str, *, photo_url, photo_path, photo_lang, translate_fn, post_fn,
            post_file_fn) -> dict:
    if not configured():
        return {"ok": False, "status": "skipped", "reason": "not_configured"}
    if dry_run():
        return {"ok": True, "status": "skipped", "reason": "dry_run"}

    # 1) 한국 전용 지표(김치프리미엄 등) — 해외 독자가 모르는 값이라 그 글 자체를 글로벌에 올리지 않는다.
    #    단 급등락 속보의 부가 지표 줄에 함께 붙은 김프 조각(`김치프리미엄 +1.08% · 공포탐욕 10`)은
    #    그 조각만 떼어내고 나머지 지표·본문은 그대로 보낸다. 김프 주제 글은 원문 그대로 돌아와 차단된다.
    hit = korea_only_topic(text)
    stripped_korea_only = ""
    if hit:
        cleaned = strip_korea_only_terms(text)
        cleaned_hit = korea_only_topic(cleaned)
        if cleaned_hit:
            return {"ok": False, "status": "skipped", "reason": REASON_KOREA_ONLY_TOPIC,
                    "match": hit, "stage": "source"}
        stripped_korea_only = hit
        text = cleaned

    # 2) 한글 이미지 — 영문임이 확인된 이미지만 사진으로 올린다. 아니면 사진을 떼고 글만.
    photo_dropped = ""
    if (photo_url or photo_path) and not english_photo_lang(photo_lang):
        photo_url, photo_path = None, None
        photo_dropped = REASON_KOREAN_IMAGE

    translated = translate_to_english(text, translate_fn=translate_fn)
    if not translated.get("ok"):
        return {"ok": False, "status": "skipped", "reason": "translate_failed",
                "error": translated.get("error")}
    # 3) 번역문에 한국 전용 지표가 살아나도 안 된다(번역기가 김치프리미엄을 영어로 옮긴 경우).
    hit = korea_only_topic(translated["text"])
    if hit:
        return {"ok": False, "status": "skipped", "reason": REASON_KOREA_ONLY_TOPIC,
                "match": hit, "stage": "translation",
                **({"photo_dropped": photo_dropped} if photo_dropped else {}),
                **({"stripped_korea_only": stripped_korea_only} if stripped_korea_only else {})}
    caption = _caption(translated["text"])

    if photo_url:
        result = send_photo(caption, photo_url=photo_url, post_fn=post_fn)
        if not result.get("ok") and photo_path:
            retry = send_photo(caption, photo_path=photo_path, post_fn=post_fn,
                               post_file_fn=post_file_fn)
            if retry.get("ok"):
                retry["fallback"] = "file_upload"
            result = retry
    elif photo_path:
        # 공개 URL 이 없는 배포 — 같은 이미지 파일을 직접 올린다.
        result = send_photo(caption, photo_path=photo_path, post_fn=post_fn,
                            post_file_fn=post_file_fn)
    else:
        result = send_message(caption, post_fn=post_fn)

    result.update({"provider": translated.get("provider"),
                   "caption": caption,
                   "truncated": caption != translated["text"],
                   "translate_errors": translated.get("errors") or []})
    if photo_dropped:
        result["photo_dropped"] = photo_dropped
    if stripped_korea_only:
        result["stripped_korea_only"] = stripped_korea_only
    return result


# ------------------------------------------------------------------------- CLI
def _print_status(info: dict) -> None:
    print(f"글로벌 텔레그램 미러: {'활성' if info.get('configured') else '미설정'}")
    if info.get("configured"):
        topic = info.get("thread_id")
        print(f"  채널   {info.get('chat_id')}" + (f" · 토픽 {topic}" if topic else " · 기본 토픽"))
        print(f"  번역기 {info.get('translator') or '없음'}"
              + (f" ({info.get('model')})" if info.get("translator") else ""))
        if not info.get("translator"):
            print("  ⚠ 번역기가 없어 미러를 건너뜁니다 — GEMINI_API_KEY(또는 OPENAI_API_KEY) 필요")
        print("  필터   한글 이미지는 사진 없이 글만 · 김치프리미엄 등 한국 전용 지표 글은 건너뜀"
              "(급등락 속보 부가 줄의 김프 조각은 제거 후 발송)")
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
