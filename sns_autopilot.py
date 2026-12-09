"""클레어덱스 SNS 오토파일럿 — **긴급속보 전용** 3채널 발행.

사용자 지시(2026-12-04 17:48)
  "완전 급속보일때만 올리는것이고"
  "계속 클레어덱스 홈페이지 주소 같이 올리면서 … 이런 프레젠테이션 화면같은거 올리지 말라니까"
  "사람들이 정말 궁금한것만 가독성있게 만들고 이미지도 완전 새롭게 만들어서 올려줘
   이미 툴에 있는거 숫자만 바꿔서 하지 말록"

동작
  1) `sns_schedule`(게이트)이 긴급속보라고 판정한 사건 하나를 받는다.
  2) 본문은 `sns_breaking.build_copy` — 사실 3~4줄, 주소·해시태그·브랜드 홍보 없음.
  3) 이미지는 `sns_breaking.render_visual` — 그 속보의 실제 분봉(업비트 30분봉)을 받아
     움직임 구간·저점·현재가를 표시한 새 차트. 고정 카드 템플릿에 숫자만 바꾸지 않는다.
  4) 텔레그램(사진) + 쓰레드(사진) + 인스타 릴스(같은 차트를 가운데 컷으로) 세 채널 동시.
  5) 같은 사건 키는 다시 올리지 않는다. 일반·랜덤 발행 경로는 없다.

토큰이 하나도 없으면 영상 생성·발행 없이 "no_credentials" 로 끝난다(상태도 바꾸지 않음).

CLI
    python3 sns_autopilot.py status
    python3 sns_autopilot.py check
    python3 sns_autopilot.py run --dry-run            # 발행 없이 본문·이미지 미리보기
    python3 sns_autopilot.py run --dry-run --with-video
"""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Sequence

import config
import ig_reels_publish
import sns_breaking
import sns_studio
import telegram_global
import utm

THREADS_GRAPH = "https://graph.threads.net/v1.0"
TELEGRAM_API = "https://api.telegram.org"

POSTED_KEYS_KEEP = 40
HISTORY_KEEP = 30
LOCK_STALE_MINUTES = 45

CHANNEL_ENVS = {
    "threads": ("THREADS_ACCESS_TOKEN",),
    "telegram": ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHANNEL_ID"),
    "instagram": ("INSTAGRAM_ACCESS_TOKEN", "IG_USER_ID"),
}

REEL_TEMPLATE_KEEP = 8
# 2026-12-09 사용자 지시("밈 영상도 계속 다른 것으로") — 이력이 24개뿐이라 같은 밈이 금방 다시 나왔다.
# 최근 60개(릴스 20편분)를 기억해 중복을 막는다. GIPHY ID·정지 밈 모두 같은 길이로 둔다.
REEL_MEME_KEEP = 60
# BGM 트랙 이력 — 라이브러리 5종을 적어도 한 바퀴는 기억해 같은 트랙이 연속으로 나오지 않게.
REEL_BGM_KEEP = 10


# ------------------------------------------------------------------- 환경·경로
def log(message: str) -> None:
    print(f"[autopilot] {message}", flush=True)


def state_file() -> Path:
    return Path(os.environ.get("SNS_AUTOPILOT_STATE_FILE") or
                config.DATA_DIR / "sns_autopilot_state.json")


# ------------------------------------------------------------------------ 상태
def empty_state() -> dict:
    return {
        "version": 2,
        "date": "",
        "last_post_at": None,
        "posted_keys": [],
        "history": [],
        "last_result": None,
        # 릴스 반복 방지 — 최근 쓴 템플릿 / 정지 밈 / GIPHY 클립 ID / BGM 트랙
        "recent_reel_templates": [],
        "recent_meme_assets": [],
        "recent_giphy_ids": [],
        "recent_bgm_tracks": [],
    }


def load_state(path: str | Path | None = None) -> dict:
    target = Path(path) if path else state_file()
    state = empty_state()
    if target.exists():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                state.update(raw)
        except (json.JSONDecodeError, OSError):
            pass
    for key, default in empty_state().items():
        state.setdefault(key, default)
    for key in ("posted_keys", "history", "recent_reel_templates",
                "recent_meme_assets", "recent_giphy_ids", "recent_bgm_tracks"):
        if not isinstance(state.get(key), list):
            state[key] = []
    return state


def save_state(state: dict, path: str | Path | None = None) -> Path:
    target = Path(path) if path else state_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(target)
    return target


def normalize_state(state: dict, now: datetime) -> dict:
    state["date"] = now.date().isoformat()
    return state


# ------------------------------------------------------------------ 시장 묶음
def _db_posts(limit: int = 12) -> list[dict]:
    try:
        import db

        with db.session() as conn:
            return db.list_posts(conn, limit=limit)
    except Exception:  # noqa: BLE001
        return []


def market_bundle(market: dict | None = None, posts: Sequence[dict] | None = None,
                  live: bool = True) -> dict:
    """collector 가 넘긴 시세든, 새로 모은 시세든 릴스가 쓰는 형태로 맞춘다."""
    if not market:
        try:
            bundle = dict(sns_studio.market_snapshot("live" if live else "cache"))
        except Exception as exc:  # noqa: BLE001
            log(f"시세 묶음 생성 실패: {exc}")
            bundle = {}
    else:
        bundle = dict(market)
    bundle.setdefault("posts", list(posts or []))
    if "events" not in bundle:
        try:
            bundle["events"] = config.load_calendar().get("events") or []
        except Exception:  # noqa: BLE001
            bundle["events"] = []
    return bundle


# ------------------------------------------------------------------ 본문 생성
def build_content(issue: dict | None, market: dict | None, day=None) -> dict:
    """속보 하나의 쓰레드·텔레그램·릴스 본문 — `sns_breaking.build_copy` 그대로.

    주소·UTM·해시태그·브랜드 홍보를 붙이지 않는다(사용자 지시). `issue` 는 급속보 신호다.
    """
    issue = issue or {}
    rows: list[dict] = []
    if str(issue.get("kind") or "") != "post":
        rows = sns_breaking.candles(str(issue.get("symbol") or "BTC"), fetch=False)
    stats = sns_breaking._series_stats(rows)   # noqa: SLF001 — 같은 패키지 내부 헬퍼
    copy = sns_breaking.build_copy(issue, stats=stats)
    banned = sns_studio.check_threads_text(copy["threads"])
    return {
        "threads": {"text": copy["threads"], "format_id": "breaking", "format_name": "급속보",
                    "char_count": len(copy["threads"]), "banned_hits": banned,
                    "problems": sns_breaking.check_copy(copy["threads"])},
        "telegram": {"text": copy["telegram"], "char_count": len(copy["telegram"]),
                     "banned_hits": banned,
                     "problems": sns_breaking.check_copy(copy["telegram"])},
        "format": {"id": "breaking", "name": "급속보", "weekday": ""},
        "lines": copy["lines"],
    }


# ------------------------------------------------------------------ 릴스 대본
def _accepts_kwarg(func: Callable[..., Any], name: str) -> bool:
    import inspect

    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return False
    if name in signature.parameters:
        return True
    return any(param.kind == inspect.Parameter.VAR_KEYWORD for param in signature.parameters.values())


def meme_title(signal: dict) -> tuple[list[str], str, str]:
    """속보 → 벤치마크 릴스식 제목 1~2줄 + 숫자 배지. (제목, 배지, 색)"""
    kind = str(signal.get("kind") or "price")
    delta = sns_breaking._num(signal.get("observed"))  # noqa: SLF001
    if kind == "price":
        symbol = str(signal.get("symbol") or "BTC")
        name = sns_breaking.ASSET_KR.get(symbol, symbol)
        if delta is not None and delta < 0:
            return ([f"{name} -{abs(delta):.2f}%", "오늘도 같이 맞은 우리"],
                    f"{delta:+.2f}%", "red")
        if delta is not None:
            return ([f"{name} +{abs(delta):.2f}%", "안 산 사람 손"], f"+{abs(delta):.2f}%",
                    "blue")
    if kind == "kimp" and delta is not None:
        return ([f"김프 {delta:+.1f}%", "국내가가 더 비싸다고?"], f"{delta:+.1f}%", "blue")
    title = str(signal.get("headline") or "").strip()
    if len(title) > 14:
        cut = title[:14]
        return ([cut, title[14:26]], "", "blue")
    return ([title], "", "blue")


def prepare_reels_script(issue: dict | None, market: dict | None, day, *,
                         recent_templates: Sequence[str] | None = None,
                         recent_memes: Sequence[str] | None = None,
                         recent_giphy: Sequence[str] | None = None,
                         template_id: str | None = None,
                         seed: str | None = None,
                         copy: dict | None = None,
                         **_ignored) -> dict:
    """급속보 릴스 대본 — 벤치마크 3편 형식(제목·GIPHY 밈 3컷·알약 배지·한 줄 자막).

    실데이터는 제목과 배지에만 얹는다(예: "비트코인 -8.53%" / "-8.53%").
    밈·자막은 시나리오 그대로 두고, 캡션은 링크·해시태그 없는 속보 본문이다.
    """
    issue = issue or {}
    day = day or config.now_kst().date()
    titles, accent, accent_color = meme_title(issue)
    context: list[str] = []
    headline = str(issue.get("headline") or "")
    for tag in ("공포탐욕", "김프", "FOMC", "한국은행", "급락", "급등", "숏"):
        if tag in headline:
            context.append(tag)
    if issue.get("kind") == "price":
        context.append("shock")
    script = sns_studio.build_reels_script(
        day, market, template_id=template_id, recent_templates=recent_templates,
        recent_memes=recent_memes, recent_giphy=recent_giphy, context=context, seed=seed,
        title_lines=titles, accent=accent or None, accent_color=accent_color)
    copy = copy or sns_breaking.build_copy(issue)
    lines = [str(line) for line in copy.get("lines") or [] if str(line).strip()]
    script["caption"] = "\n".join(lines)
    script["brand"] = ""
    script["breaking"] = True
    return script


def reel_stem(now: datetime) -> str:
    return f"reels_{now.strftime('%Y%m%d_%H%M')}"


def generate_reel(issue: dict | None, market: dict | None, day, *,
                  out_dir: str | Path | None = None, stem: str | None = None,
                  fps: int | None = None, duration: float | None = None,
                  recent_templates: Sequence[str] | None = None,
                  recent_memes: Sequence[str] | None = None,
                  recent_giphy: Sequence[str] | None = None,
                  recent_bgm: Sequence[str] | None = None,
                  seed: str | None = None,
                  template_id: str | None = None,
                  copy: dict | None = None) -> dict:
    """급속보 릴스 MP4 를 public/media/reels 에 만든다. 실패해도 예외를 올리지 않는다."""
    out_dir = Path(out_dir) if out_dir else config.REELS_MEDIA_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = stem or reel_stem(config.now_kst())
    out = out_dir / f"{stem}.mp4"
    thumb = config.DATA_DIR / "reels" / "thumbs" / f"{stem}_thumb.png"
    thumb.parent.mkdir(parents=True, exist_ok=True)
    script = prepare_reels_script(issue, market, day, recent_templates=recent_templates,
                                  recent_memes=recent_memes, recent_giphy=recent_giphy,
                                  template_id=template_id, seed=seed, copy=copy)
    kwargs: dict[str, Any] = {}
    if fps:
        kwargs["fps"] = int(fps)
    if duration:
        kwargs["duration"] = float(duration)
    bgm_kwargs: dict[str, Any] = {}
    if _accepts_kwarg(sns_studio.generate_reels_video, "recent_bgm"):
        bgm_kwargs["recent_bgm"] = list(recent_bgm or [])
    try:
        info = sns_studio.generate_reels_video(out, script=script, market_data=market, date=day,
                                               thumbnail_path=thumb, **kwargs, **bgm_kwargs)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": "error", "reason": "render_failed", "error": str(exc),
                "path": str(out), "caption": script.get("caption", "")}
    return {
        "ok": bool(info.get("ok")),
        "status": "rendered" if info.get("ok") else "error",
        "path": str(out),
        "thumbnail": str(thumb),
        "url": ig_reels_publish.public_video_url(out),
        "caption": script.get("caption", ""),
        "duration": info.get("duration"),
        "size_bytes": info.get("size_bytes"),
        "image_source": info.get("image_source"),
        "image_models": info.get("image_models") or [],
        "image_errors": info.get("image_errors") or [],
        "hook": script.get("hook"),
        "punch_data": script.get("punch_data"),
        "punch_line": script.get("punch_line"),
        "template_id": info.get("template_id") or script.get("template_id"),
        "giphy_ids": info.get("giphy_ids") or [],
        "meme_ids": info.get("meme_ids") or [],
        "scene_sources": info.get("scene_sources") or [],
        "audio_ok": info.get("audio_ok"),
        "audio_levels": info.get("audio_levels") or {},
        "bgm": info.get("bgm") or {},
        "bgm_track": info.get("bgm_track") or "",
        "panels": info.get("panels") or [],
    }


# -------------------------------------------------------------------- 채널 게시
# v75 — 본문은 건드리지 않고 '답글·인라인 버튼' 1줄로만 사이트 유입을 만든다.
#   사용자 지시(2026-12-04): 본문에 주소를 도배하지 않는다. 링크는 본문 밖에서 1번.
CTA_TARGETS = {
    "signup": ("/signup.html", "차트 캡처 1장으로 내 포지션 진단 · 무료 전자책"),
    "position": ("/#position", "차트 캡처 1장으로 내 포지션 진단"),
    "post": ("/", "방금 뜬 속보의 과거 사례 1일·3일 보기"),
}


def cta_enabled() -> bool:
    """설정 SNS_DIRECT_CTA=0·off 면 답글·버튼을 붙이지 않는다(기본 켜짐)."""
    raw = os.environ.get("SNS_DIRECT_CTA")
    if raw is None:
        return True
    return str(raw).strip().lower() not in ("0", "false", "off", "no")


def direct_cta(channel: str, signal: dict | None = None) -> dict | None:
    """채널별 직행 CTA 한 줄 — utm_source·utm_medium 을 붙인 우리 사이트 주소.

    SNS_DIRECT_CTA_TARGET=signup|position|post 로 목적지를 고른다(기본: 글 번호가 있으면 그 글,
    없으면 가입 화면). 설정이 꺼져 있으면 None.
    """
    if not cta_enabled():
        return None
    signal = signal or {}
    post_id = str(signal.get("post_id") or (signal.get("post") or {}).get("id") or "").strip()
    target = str(os.environ.get("SNS_DIRECT_CTA_TARGET") or "").strip().lower()
    if target not in CTA_TARGETS:
        target = "post" if post_id.isdigit() else "signup"
    path, label = CTA_TARGETS[target]
    if target == "post" and post_id.isdigit():
        path = f"/p/{post_id}"
    try:
        url = utm.site_link(utm.source_for(channel), path, campaign="breaking")
    except Exception as exc:  # noqa: BLE001 — 링크를 못 만들면 CTA 만 뺀다
        log(f"직행 CTA 링크 생성 실패: {exc}")
        return None
    return {"text": label, "label": label, "url": url, "target": target}


def readiness() -> dict:
    """발행에 필요한 환경변수가 준비됐는지(값은 노출하지 않는다)."""
    result = {}
    for channel, names in CHANNEL_ENVS.items():
        missing = [name for name in names if not str(os.environ.get(name, "")).strip()]
        result[channel] = {"ready": not missing, "missing": missing}
    return result


def any_ready(ready: dict | None = None) -> bool:
    ready = ready or readiness()
    return any(info["ready"] for info in ready.values())


def _missing_channels() -> list[str]:
    missing: list[str] = []
    for channel in readiness().values():
        missing.extend(channel["missing"])
    return missing


def publish_threads(text: str, *, token: str | None = None, user_id: str | None = None,
                    opener: ig_reels_publish.Opener | None = None,
                    sleep: Callable[[float], None] = time.sleep,
                    attempts: int = 3, image_url: str | None = None,
                    reply_to: str | None = None) -> dict:
    """Threads 게시(컨테이너 생성 → 게시). 토큰이 없으면 skipped.

    `image_url`(공개 URL) 을 주면 media_type=IMAGE 로 사진·차트와 글을 함께 올린다.
    `reply_to`(게시물 id) 를 주면 그 글의 답글로 올린다 — CTA 1줄을 본문과 분리한다.
    """
    token = (token if token is not None else os.environ.get("THREADS_ACCESS_TOKEN", "")).strip()
    if not token:
        return {"ok": False, "status": "skipped", "reason": "missing_credentials",
                "missing": ["THREADS_ACCESS_TOKEN"]}
    opener = opener or ig_reels_publish.default_opener
    try:
        uid = (user_id if user_id is not None else os.environ.get("THREADS_USER_ID", "")).strip()
        if not uid:
            me = opener("GET", f"{THREADS_GRAPH}/me", {"fields": "id", "access_token": token})
            uid = str(me.get("id") or "")
        if not uid:
            return {"ok": False, "status": "error", "reason": "unknown_user_id",
                    "error": "Threads 사용자 ID 를 확인하지 못했습니다"}
        params: dict[str, Any] = {"text": text, "access_token": token}
        if image_url:
            params.update({"media_type": "IMAGE", "image_url": image_url})
        else:
            params["media_type"] = "TEXT"
        if reply_to:
            params["reply_to_id"] = str(reply_to)
        creation = opener("POST", f"{THREADS_GRAPH}/{uid}/threads", params)
        creation_id = str(creation.get("id") or "")
        if not creation_id:
            return {"ok": False, "status": "error", "reason": "container_failed",
                    "response": creation}
        last_error = ""
        for attempt in range(1, max(1, attempts) + 1):
            try:
                published = opener("POST", f"{THREADS_GRAPH}/{uid}/threads_publish", {
                    "creation_id": creation_id, "access_token": token})
            except Exception as exc:  # noqa: BLE001
                last_error = str(exc)
                if attempt < attempts:
                    sleep(5)
                    continue
                return {"ok": False, "status": "error", "reason": "publish_failed",
                        "creation_id": creation_id, "error": last_error, "attempts": attempt}
            post_id = str(published.get("id") or "")
            return {"ok": bool(post_id), "status": "published" if post_id else "error",
                    "reason": "" if post_id else "publish_failed", "creation_id": creation_id,
                    "post_id": post_id or None, "attempts": attempt,
                    "media_type": params["media_type"], "image_url": image_url or None,
                    "reply_to": str(reply_to) if reply_to else None}
        return {"ok": False, "status": "error", "reason": "publish_failed", "error": last_error}
    except Exception as exc:  # noqa: BLE001
        payload = exc.as_dict() if isinstance(exc, ig_reels_publish.GraphError) else {}
        return {"ok": False, "status": "error", "reason": "threads_failed",
                "error": str(exc), **payload}


def publish_telegram(text: str, *, token: str | None = None, chat_id: str | None = None,
                     opener: ig_reels_publish.Opener | None = None,
                     photo_url: str | None = None, photo_path: str | None = None,
                     photo_lang: str | None = None,
                     button: dict | None = None) -> dict:
    """텔레그램 채널 게시. 토큰·채널 ID 가 없으면 skipped.

    `photo_url`(공개 이미지 URL) 이 있으면 sendPhoto 로 사진+캡션을 한 번에 올린다.
    한국어 발송이 성공하면 **영어 번역 글**을 글로벌 채널에도 미러링한다(`telegram_global.mirror`).
    다만 글로벌은 해외 독자용이라 **한글 이미지는 올리지 않는다** — `photo_lang` 이 `"en"` 으로
    확인된 영문 이미지만 사진으로 가고, 그 밖(기본값·`ko`)은 사진을 떼고 영어 글만 간다.
    김치프리미엄 같은 한국 전용 지표가 든 글은 글로벌에 아예 나가지지 않는다(2026-12-10 사용자 지시).
    미러 결과는 `global` 키에 담기고, 그 실패는 이 함수의 `ok`·`status` 를 바꾸지 않는다 — 한국어
    발송이 이미 나갔기 때문이다.
    `button`({"text", "url"}) 이 있으면 본문에 주소를 쓰지 않고 인라인 버튼으로만 링크한다.
    """
    token = (token if token is not None else os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip()
    chat_id = (chat_id if chat_id is not None else os.environ.get("TELEGRAM_CHANNEL_ID", "")).strip()
    missing = [name for name, value in (("TELEGRAM_BOT_TOKEN", token),
                                        ("TELEGRAM_CHANNEL_ID", chat_id)) if not value]
    if missing:
        return {"ok": False, "status": "skipped", "reason": "missing_credentials", "missing": missing}
    opener = opener or ig_reels_publish.default_opener
    # 2026-12-07 사용자 요청: 텔레그램에는 속보 사실 글(과 이미지)만 올린다 — 면책 문구 꼬리표 없음.
    text = str(text or "").rstrip()
    if photo_url:
        method, payload = "sendPhoto", {"chat_id": chat_id, "photo": photo_url, "caption": text}
    else:
        method, payload = "sendMessage", {"chat_id": chat_id, "text": text,
                                         "disable_web_page_preview": "false"}
    if button and str(button.get("url") or "").strip():
        payload["reply_markup"] = json.dumps({
            "inline_keyboard": [[{"text": str(button.get("text") or "자세히 보기"),
                                  "url": str(button["url"])}]]}, ensure_ascii=False)
    try:
        response = opener("POST", f"{TELEGRAM_API}/bot{token}/{method}", payload)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": "error", "reason": "telegram_failed", "error": str(exc)}
    if not response.get("ok"):
        description = response.get("description") or "telegram 응답 ok=false"
        return {"ok": False, "status": "error", "reason": "telegram_failed", "error": description,
                "method": method}
    message = response.get("result") or {}
    result = {"ok": True, "status": "published", "message_id": message.get("message_id"),
              "chat": (message.get("chat") or {}).get("username") or chat_id,
              "photo": bool(photo_url), "method": method}
    # 해외용 글로벌 텔레그램(영어) 미러 — 설정이 없으면 스스로 skip 하고 아무 것도 하지 않는다.
    # 한국어 차트는 photo_lang 을 넘기지 않아(=한글 이미지) 글로벌에는 사진 없이 영어 글만 간다.
    result["global"] = _mirror_global(text, photo_url=photo_url, photo_path=photo_path,
                                      photo_lang=photo_lang)
    return result


def _mirror_global(text: str, *, photo_url: str | None = None,
                   photo_path: str | None = None,
                   photo_lang: str | None = None) -> dict:
    """글로벌 미러 — 어떤 예외도 한국어 발송 결과로 퍼지지 않게 여기서 닫는다.

    2026-12-10 사용자 지시: 글로벌은 영어만 보는 해외권 채널이다 — 한글 이미지(`photo_lang` 이
    `"en"` 이 아님)는 사진을 떼고, 김치프리미엄 같은 한국 전용 지표 글이면 통째로 건너뛴다.
    """
    try:
        return telegram_global.mirror(text, photo_url=photo_url, photo_path=photo_path,
                                      photo_lang=photo_lang)
    except Exception as exc:  # noqa: BLE001 — 이미 나간 한국어 발송을 되돌리지 않는다
        log(f"글로벌 미러 실패: {exc}")
        return {"ok": False, "status": "skipped", "reason": "mirror_error",
                "error": f"{type(exc).__name__}: {exc}"[:200]}


# ----------------------------------------------------------------------- 잠금
class _FileLock:
    """같은 순간 두 실행이 겹쳐 두 번 올리는 것만 막는다(오래된 잠금은 스스로 푼다)."""

    def __init__(self, path: Path | None = None, stale_minutes: int = LOCK_STALE_MINUTES) -> None:
        self.path = Path(path) if path else config.DATA_DIR / "sns_autopilot.lock"
        self.stale_seconds = stale_minutes * 60
        self.acquired = False

    def __enter__(self) -> "_FileLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"pid": os.getpid(), "at": config.iso_kst()}, ensure_ascii=False)
        for attempt in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(payload)
                self.acquired = True
                return self
            except FileExistsError:
                try:
                    age = time.time() - self.path.stat().st_mtime
                except OSError:
                    age = 0
                if attempt == 0 and age > self.stale_seconds:
                    try:
                        self.path.unlink()
                    except OSError:
                        pass
                    continue
                self.acquired = False
                return self
        return self

    def __exit__(self, *exc_info) -> None:
        if self.acquired:
            try:
                self.path.unlink()
            except OSError:
                pass


def _result_brief(result: dict) -> dict:
    keys = ("ok", "status", "reason", "error", "post_id", "message_id", "media_id",
            "permalink", "creation_id", "missing", "video_url", "path", "attempts", "global")
    brief = {k: result.get(k) for k in keys if result.get(k) not in (None, "", [], {})}
    return brief


def _published_any(results: dict) -> bool:
    return any((r or {}).get("ok") and (r or {}).get("status") == "published"
               for r in results.values())


def _summary(results: dict) -> str:
    labels = {"threads": "쓰레드", "telegram": "텔레그램", "instagram": "인스타"}
    parts = []
    for key, label in labels.items():
        res = results.get(key) or {}
        status = res.get("status") or "skipped"
        if res.get("ok") and status == "published":
            parts.append(f"{label} 발행")
        elif status == "skipped":
            parts.append(f"{label} 생략")
        elif res.get("ok"):
            parts.append(f"{label} {status}")
        else:
            parts.append(f"{label} 실패")
    return " · ".join(parts)


# -------------------------------------------------------------------- 실행 본체
def _remember_reel(state: dict, video_meta: dict) -> None:
    """최근 쓴 템플릿·밈·GIPHY 클립을 상태에 남긴다(다음 릴스가 겹치지 않게)."""
    if not video_meta:
        return
    if video_meta.get("template_id"):
        templates = [t for t in (state.get("recent_reel_templates") or [])
                     if t != video_meta["template_id"]]
        templates.append(str(video_meta["template_id"]))
        state["recent_reel_templates"] = templates[-REEL_TEMPLATE_KEEP:]
    memes = list(state.get("recent_meme_assets") or [])
    for mid in video_meta.get("meme_ids") or []:
        if mid and mid in memes:
            memes.remove(mid)
        memes.append(str(mid))
    state["recent_meme_assets"] = [m for m in memes if m][-REEL_MEME_KEEP:]
    giphies = list(state.get("recent_giphy_ids") or [])
    for gid in video_meta.get("giphy_ids") or []:
        if gid and gid in giphies:
            giphies.remove(gid)
        giphies.append(str(gid))
    state["recent_giphy_ids"] = [g for g in giphies if g][-REEL_MEME_KEEP:]
    tracks = list(state.get("recent_bgm_tracks") or [])
    for name in video_meta.get("bgm_tracks") or ([video_meta.get("bgm_track")]
                                                  if video_meta.get("bgm_track") else []):
        if name and name in tracks:
            tracks.remove(name)
        if name:
            tracks.append(str(name))
    state["recent_bgm_tracks"] = [t for t in tracks if t][-REEL_BGM_KEEP:]


def _reel_step(*, issue: dict, bundle: dict, day, now: datetime, state: dict,
               ready: dict, publishers: dict[str, Callable[..., dict]],
               video_dir: str | Path | None, render_video: Callable[..., dict] | None,
               copy: dict, want_video: bool,
               fallback_caption: str = "") -> tuple[dict[str, dict], dict | None]:
    """릴스 MP4 렌더 + 인스타 업로드 — 한 사이클의 ③단계. 실패해도 예외를 올리지 않는다."""
    results: dict[str, dict] = {}
    if not want_video:
        results["instagram"] = {"ok": False, "status": "skipped", "reason": "video_disabled"}
        return results, None
    try:  # bind mount 로 빈 public/media/reels 여도 렌더·업로드 전에 만든다
        ig_reels_publish.ensure_media_dir(video_dir or config.REELS_MEDIA_DIR)
    except OSError as exc:  # noqa: BLE001
        log(f"릴스 디렉터리 생성 실패: {exc}")
    render = render_video or generate_reel
    render_kwargs: dict[str, Any] = {"copy": copy}
    if not _accepts_kwarg(render, "copy"):
        render_kwargs = {}
    if _accepts_kwarg(render, "recent_bgm"):
        render_kwargs["recent_bgm"] = list(state.get("recent_bgm_tracks") or [])
    if _accepts_kwarg(render, "seed"):
        # 2026-12-09: 회차(시각)를 시드로 넣어 같은 날 여러 편을 올려도 밈·검색어가 겹치지 않게
        render_kwargs["seed"] = now.strftime("%Y%m%d%H%M")
    video = render(
        issue, bundle, day,
        out_dir=video_dir or config.REELS_MEDIA_DIR, stem=reel_stem(now),
        recent_templates=state.get("recent_reel_templates"),
        recent_memes=state.get("recent_meme_assets"),
        recent_giphy=state.get("recent_giphy_ids"),
        **render_kwargs)
    video_meta = {k: video.get(k) for k in ("ok", "status", "path", "url", "error",
                                            "size_bytes", "image_source", "image_models",
                                            "template_id", "giphy_ids", "meme_ids",
                                            "scene_sources", "audio_ok", "audio_levels",
                                            "bgm", "bgm_track", "panels")}
    bgm_name = str(video.get("bgm_track") or (video.get("bgm") or {}).get("track") or "")
    log(f"릴스 렌더: {video.get('status')} · 이미지 {video.get('image_source') or '?'}"
        f" · BGM {bgm_name or 'synth'}")
    if video.get("ok") and ready.get("instagram", {}).get("ready"):
        publish_ig = publishers.get("instagram") or ig_reels_publish.publish_reels_to_instagram
        try:
            staged = ig_reels_publish.stage_video(video["path"], video_dir or config.REELS_MEDIA_DIR)
            results["instagram"] = publish_ig(staged, video.get("caption") or fallback_caption)
        except Exception as exc:  # noqa: BLE001
            results["instagram"] = {"ok": False, "status": "error", "error": str(exc)}
        log(f"인스타: {results['instagram'].get('status')} "
            f"{results['instagram'].get('error') or results['instagram'].get('media_id') or ''}".strip())
    elif video.get("ok"):
        results["instagram"] = {"ok": False, "status": "skipped",
                                "reason": "missing_credentials",
                                "missing": (ready.get("instagram") or {}).get("missing") or [],
                                "video": video.get("path")}
    else:
        results["instagram"] = {"ok": False, "status": "error", "reason": "render_failed",
                                "error": video.get("error")}
    return results, video_meta


def empty_run_result(day, now: datetime, *, status: str = "skipped", reason: str = "",
                     summary: str = "") -> dict:
    return {"ok": True, "posted": False, "status": status, "reason": reason, "detail": "",
            "date": day.isoformat(), "now": config.iso_kst(now), "issue": None,
            "channels": {}, "texts": {}, "video": None, "image": None,
            "dry_run": False, "summary": summary}


def _visual_for(signal: dict, *, now: datetime, size: tuple[int, int] = sns_breaking.VISUAL_SIZE,
                stem: str = "", fetch: bool = True, ai: bool | None = None) -> dict:
    """그 속보의 실시세 차트를 새로 그린다(고정 카드 아님)."""
    folder = sns_breaking.media_dir()
    name = f"{stem or ('breaking_' + now.strftime('%Y%m%d_%H%M'))}" \
           f"_{str(signal.get('topic') or 'x')}.png"
    try:
        return sns_breaking.render_visual(signal, now=now, out_path=folder / name, size=size,
                                          fetch=fetch, ai_backdrop=ai)
    except Exception as exc:  # noqa: BLE001 — 그림이 없어도 글은 나간다
        log(f"속보 이미지 렌더 실패: {exc}")
        return {"path": "", "public_url": "", "stats": {}, "error": str(exc)}


def run(*, force: bool = False, dry_run: bool = False, with_video: bool | None = None,
        ignore_cooldown: bool = False, posts: Sequence[dict] | None = None,
        market: dict | None = None, now: datetime | None = None,
        state_path: str | Path | None = None, use_lock: bool = True,
        publish_map: dict[str, Callable[..., dict]] | None = None,
        render_video: Callable[..., dict] | None = None,
        video_dir: str | Path | None = None,
        breaking: bool = False,
        gate: dict | None = None,
        signal: dict | None = None,
        visual_fetch: bool = True) -> dict:
    """급속보 하나를 세 채널로 발행한다. 급속보가 아니면 아무것도 하지 않는다.

    `dry_run` 은 네트워크·상태를 건드리지 않고 본문과 새 이미지만 만들어 보여 준다.
    어떤 실패에서도 예외를 올리지 않는다 — collector 안에서 불려도 수집을 멈추지 않는다.
    """
    now = now or config.now_kst()
    day = now.date()
    path = Path(state_path) if state_path else state_file()
    if market is None:
        try:
            market = sns_studio.market_snapshot("cache" if dry_run else "live")
        except Exception as exc:  # noqa: BLE001
            log(f"시세 확인 실패 — 급변 없이 진행: {exc}")
            market = {}
    if signal is None:
        signal = sns_breaking.detect(market, posts, now)
    if signal is None:
        return {**empty_run_result(day, now, reason="no_breaking_signal",
                                   summary="급속보 아님 — 아무것도 올리지 않는다"),
                "dry_run": dry_run}
    if gate is not None and not dry_run and not force and gate.get("mode") not in ("breaking", ""):
        return {**empty_run_result(day, now, reason=gate.get("reason") or "gate_closed",
                                   summary=f"발행 게이트: {gate.get('summary') or ''}"),
                "dry_run": dry_run}
    if not breaking and not dry_run and not force:
        return {**empty_run_result(day, now, reason="breaking_only",
                                   summary="급속보 전용 — 일반 발행은 하지 않는다"),
                "dry_run": dry_run}

    state = normalize_state(load_state(path), now)
    key = str(signal.get("key") or "")
    if key and key in set(state.get("posted_keys") or []) and not force:
        return {**empty_run_result(day, now, reason="duplicate_event",
                                   summary="이미 올린 사건 — 다시 올리지 않는다"),
                "issue": signal, "dry_run": dry_run}

    ready = readiness()
    if not dry_run and not any_ready(ready):
        return {**empty_run_result(day, now, reason="no_credentials",
                                   summary="발행 채널 자격증명 없음"),
                "issue": signal, "channel_readiness": ready, "dry_run": dry_run}

    bundle = market_bundle(market, posts, live=not dry_run)
    content = build_content(signal, bundle, day)
    result: dict[str, Any] = {**empty_run_result(day, now, status="skipped"),
                              "issue": signal, "texts": content,
                              "channel_readiness": ready, "dry_run": dry_run,
                              "breaking": True}

    # ---- 새 이미지(쓰레드·텔레그램용 4:5 + 릴스 가운데 컷용 1:1)
    stamp = f"breaking_{now.strftime('%Y%m%d_%H%M')}"
    visual = _visual_for(signal, now=now, stem=stamp, fetch=visual_fetch)
    result["image"] = {"path": visual.get("path"), "url": visual.get("public_url"),
                       "stats": visual.get("stats")}
    problem = sns_breaking.check_copy(content["threads"]["text"])
    if problem:
        return {**result, "status": "blocked", "reason": "copy_not_clean",
                "summary": f"본문에 남으면 안 되는 것: {', '.join(problem)}"}

    if dry_run:
        result.update({"status": "dry_run", "summary": "dry-run — 네트워크·상태 변경 없음"})
        preview = {ch: direct_cta(ch, signal) for ch in ("threads", "telegram")}
        if any(preview.values()):
            result["cta_preview"] = {k: v for k, v in preview.items() if v}
        if with_video:
            video = generate_reel(signal, bundle, day, out_dir=video_dir or config.REELS_MEDIA_DIR,
                                  stem=reel_stem(now), copy=content)
            result["video"] = {k: video.get(k) for k in ("ok", "status", "path", "error",
                                                          "image_source", "duration")}
        return result

    lock = _FileLock(config.DATA_DIR / "sns_autopilot.lock") if use_lock else None
    if lock is not None:
        lock.__enter__()
        if not lock.acquired:
            return {**result, "status": "skipped", "reason": "locked",
                    "summary": "다른 발행 실행이 진행 중입니다"}
    try:
        state = normalize_state(load_state(path), now)
        if key and key in set(state.get("posted_keys") or []) and not force:
            return {**result, "status": "skipped", "reason": "duplicate_event",
                    "summary": "이미 올린 사건 — 다시 올리지 않는다"}

        publishers: dict[str, Callable[..., dict]] = {"threads": publish_threads,
                                                      "telegram": publish_telegram}
        publishers.update(publish_map or {})
        image_url = visual.get("public_url") or ""
        results: dict[str, dict] = {}
        ctas: dict[str, dict] = {}

        if ready["threads"]["ready"]:
            try:
                kwargs = {"image_url": image_url} if image_url else {}
                results["threads"] = publishers["threads"](content["threads"]["text"], **kwargs)
            except TypeError:
                results["threads"] = publishers["threads"](content["threads"]["text"])
            except Exception as exc:  # noqa: BLE001
                results["threads"] = {"ok": False, "status": "error", "error": str(exc)}
            log(f"쓰레드: {results['threads'].get('status')} {results['threads'].get('error') or ''}".strip())
            # v75 — 본문은 그대로 두고, 답글 1줄로 직행 CTA(utm)를 붙인다.
            cta = direct_cta("threads", signal)
            if cta and results["threads"].get("ok") and results["threads"].get("post_id"):
                try:
                    reply = publishers["threads"](f"{cta['text']} → {cta['url']}",
                                                  reply_to=results["threads"]["post_id"])
                    ctas["threads"] = _result_brief(reply)
                    log(f"쓰레드 답글 CTA: {reply.get('status')} {cta['url']}")
                except Exception as exc:  # noqa: BLE001 — CTA 실패는 발행을 되돌리지 않는다
                    ctas["threads"] = {"ok": False, "status": "error", "error": str(exc)}
                    log(f"쓰레드 답글 CTA 실패: {exc}")
        else:
            results["threads"] = {"ok": False, "status": "skipped", "reason": "missing_credentials",
                                  "missing": ready["threads"]["missing"]}

        if ready["telegram"]["ready"]:
            try:
                # 글로벌 미러가 공개 URL 로 실패하면 같은 PNG 파일을 올릴 수 있게 경로도 넘긴다.
                # 이 그림은 한국어 라벨 차트라 글로벌에는 사진으로 못 간다 — photo_lang="ko" 로 확실히 막는다.
                kwargs = {}
                if image_url:
                    kwargs["photo_url"] = image_url
                    kwargs["photo_lang"] = str(visual.get("lang") or "ko")
                if (visual.get("path") or "") and image_url:
                    kwargs["photo_path"] = visual["path"]
                # v75 — 본문은 그대로, 인라인 버튼 1개로만 사이트 유입을 만든다.
                cta = direct_cta("telegram", signal)
                if cta:
                    kwargs["button"] = {"text": cta["label"], "url": cta["url"]}
                results["telegram"] = publishers["telegram"](content["telegram"]["text"], **kwargs)
            except TypeError:
                results["telegram"] = publishers["telegram"](content["telegram"]["text"])
            except Exception as exc:  # noqa: BLE001
                results["telegram"] = {"ok": False, "status": "error", "error": str(exc)}
            log(f"텔레그램: {results['telegram'].get('status')} {results['telegram'].get('error') or ''}".strip())
        else:
            results["telegram"] = {"ok": False, "status": "skipped", "reason": "missing_credentials",
                                   "missing": ready["telegram"]["missing"]}

        want_video = True if (with_video is None or with_video) else False
        reel_results, video_meta = _reel_step(
            issue=signal, bundle=bundle, day=day, now=now, state=state, ready=ready,
            publishers=publishers, video_dir=video_dir, render_video=render_video,
            copy=content, want_video=want_video,
            fallback_caption=content["threads"]["text"])
        results.update(reel_results)
        result["video"] = video_meta
        result["channels"] = {k: _result_brief(v) for k, v in results.items()}
        if ctas:
            result["cta"] = ctas
        result["summary"] = _summary(results)
        if _published_any(results):
            state = normalize_state(load_state(path), now)
            state["last_post_at"] = config.iso_kst(now)
            keys = list(state.get("posted_keys") or [])
            if key and key not in keys:
                keys.append(key)
            state["posted_keys"] = keys[-POSTED_KEYS_KEEP:]
            _remember_reel(state, video_meta or {})
            entry = {"at": config.iso_kst(now), "key": key,
                     "headline": signal.get("headline"),
                     "channels": {k: ((v or {}).get("status") or "") for k, v in results.items()},
                     "video": (video_meta or {}).get("path"),
                     "image": visual.get("path"),
                     "template_id": (video_meta or {}).get("template_id"),
                     "giphy_ids": (video_meta or {}).get("giphy_ids") or []}
            state["history"] = (list(state.get("history") or []) + [entry])[-HISTORY_KEEP:]
            state["last_result"] = entry
            save_state(state, path)
            result.update({"posted": True, "status": "published"})
        else:
            reasons = {str((info or {}).get("reason") or "failed") for info in results.values()}
            if reasons <= {"missing_credentials", "video_disabled"}:
                result.update({"status": "skipped", "reason": "no_credentials"})
            else:
                result.update({"status": "failed", "reason": "all_channels_failed"})
        return result
    except Exception as exc:  # noqa: BLE001 — 자동화가 수집·서버를 멈추지 않게
        log(f"발행 중 예외: {exc}")
        return {**result, "ok": False, "posted": False, "status": "failed",
                "reason": "exception", "error": str(exc), "summary": f"예외로 중단: {exc}"}
    finally:
        if lock is not None:
            lock.__exit__(None, None, None)


# ------------------------------------------------------------------ 상태 조회
def status(now: datetime | None = None, state_path: str | Path | None = None) -> dict:
    now = now or config.now_kst()
    path = Path(state_path) if state_path else state_file()
    state = normalize_state(load_state(path), now)
    ready = readiness()
    return {
        "ok": True,
        "now": config.iso_kst(now),
        "date": state.get("date"),
        "last_post_at": state.get("last_post_at"),
        "posted_keys": (state.get("posted_keys") or [])[-8:],
        "history": (state.get("history") or [])[-3:],
        "recent_reel_templates": (state.get("recent_reel_templates") or [])[-8:],
        "recent_giphy_ids": (state.get("recent_giphy_ids") or [])[-12:],
        "recent_meme_assets": (state.get("recent_meme_assets") or [])[-12:],
        "recent_bgm_tracks": (state.get("recent_bgm_tracks") or [])[-8:],
        "schedule": _schedule_status(),
        "channels": ready,
        "global_mirror": telegram_global.status(),
        "instagram": ig_reels_publish.check_setup(),
        "reels_dir": str(config.REELS_MEDIA_DIR),
        "public_base_url": config.PUBLIC_BASE_URL,
        "state_file": str(path),
    }


def _schedule_status() -> dict:
    """발행 게이트 현황 — 실패해도 상태 조회를 막지 않는다."""
    try:
        import sns_schedule

        return sns_schedule.status()
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)[:120]}


def _print_status(info: dict) -> None:
    print(f"급속보 전용 · 마지막 발행: {info.get('last_post_at') or '—'}")
    schedule = info.get("schedule") or {}
    if schedule:
        print(f"게이트: {schedule.get('mode')} · {schedule.get('reason')} — {schedule.get('summary')}")
    for channel, label in (("threads", "쓰레드"), ("telegram", "텔레그램"), ("instagram", "인스타")):
        state = (info.get("channels") or {}).get(channel) or {}
        print(f"  {label:<4} " + ("준비됨" if state.get("ready")
                                  else "미설정: " + ", ".join(state.get("missing") or [])))
    mirror = info.get("global_mirror") or {}
    if mirror.get("configured"):
        topic = f" · 토픽 {mirror['thread_id']}" if mirror.get("thread_id") else ""
        translator = mirror.get("translator") or "번역기 없음"
        print(f"  글로벌  활성 {mirror.get('chat_id')}{topic} · {translator} · 한글 이미지 차단·김프 글 건너뜀")
    else:
        print("  글로벌  미설정 (TELEGRAM_GLOBAL_BOT_TOKEN 없음)")
    if info.get("posted_keys"):
        print("최근 사건 키: " + ", ".join(info["posted_keys"][-4:]))


def _print_run(result: dict) -> None:
    print(f"판정: {result.get('status')} · {result.get('reason') or ''} {result.get('detail') or ''}".rstrip())
    texts = result.get("texts") or {}
    if texts.get("threads"):
        print("\n--- 쓰레드 ---")
        print(texts["threads"]["text"])
    if texts.get("telegram") and result.get("status") == "dry_run":
        print("\n--- 텔레그램 ---")
        print(texts["telegram"]["text"])
    image = result.get("image") or {}
    if image.get("path"):
        print("\n--- 이미지 ---")
        print(image.get("path"))
    if result.get("channels"):
        print("\n--- 채널 결과 ---")
        for key, value in result["channels"].items():
            print(f"  {key}: {value}")
    if result.get("summary"):
        print(f"\n요약: {result['summary']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ClareDEX SNS 오토파일럿 (급속보 전용)")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("status", help="마지막 발행·채널 설정 상태")
    sub.add_parser("check", help="발행 준비 상태만 확인")
    run_parser = sub.add_parser("run", help="급속보 판정 후 3채널 발행")
    run_parser.add_argument("--force", action="store_true",
                            help="같은 사건이어도 다시 발행(수동 점검)")
    run_parser.add_argument("--dry-run", action="store_true", help="네트워크·상태 변경 없이 미리보기")
    run_parser.add_argument("--with-video", action="store_true", help="dry-run 에서도 MP4 렌더")
    run_parser.add_argument("--ignore-cooldown", action="store_true", help="(호환용, 무시됨)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.command in ("status", "check", None):
        info = status()
        if args.json:
            print(json.dumps(info, ensure_ascii=False, indent=2))
        else:
            _print_status(info)
        return 0 if (args.command != "check" or any(c.get("ready") for c in info["channels"].values())) else 1

    result = run(force=getattr(args, "force", False), dry_run=getattr(args, "dry_run", False),
                 with_video=(True if getattr(args, "with_video", False) else None),
                 breaking=True)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        _print_run(result)
    return 0 if result.get("status") in ("published", "dry_run", "skipped") else 1


if __name__ == "__main__":
    raise SystemExit(main())
