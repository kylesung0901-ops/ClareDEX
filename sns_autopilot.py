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
import hashlib
import json
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Sequence

import config
import ig_reels_learn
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
    """속보 → 벤치마크 릴스식 제목 1~2줄 + 숫자 배지. (제목, 배지, 색)

    2026-12-14 — 고정 문구("오늘도 같이 맞은 우리" / "안 산 사람 손") 복붙을 없앴다.
    둘째 줄은 ① 그날 속보의 원인 키워드(FOMC·금리·해킹 …) ② 후킹 문구 로테이션으로 만든다.
    """
    kind = str(signal.get("kind") or "price")
    delta = sns_breaking._num(signal.get("observed"))  # noqa: SLF001
    cause = [str(x) for x in (signal.get("cause_keywords") or []) if str(x).strip()]
    if kind == "price":
        symbol = str(signal.get("symbol") or "BTC")
        name = sns_breaking.ASSET_KR.get(symbol, symbol)
        if delta is not None:
            down = delta < 0
            first = f"{name} {delta:+.2f}%" if down else f"{name} +{abs(delta):.2f}%"
            second = _price_hook(signal, cause, down)
            color = "red" if down else "blue"
            accent = f"{delta:+.2f}%" if down else f"+{abs(delta):.2f}%"
            return [first, second], accent, color
    if kind == "kimp" and delta is not None:
        second = _rotate(PRICE_HOOKS["kimp"], signal, suffix=str(abs(delta)))
        return [f"김프 {delta:+.1f}%", second], f"{delta:+.1f}%", "blue"
    title = str(signal.get("headline") or "").strip()
    if title:
        first, second = _issue_title(signal, title)
        badge = f"{delta:+.1f}%" if delta is not None else ""
        return [first, second], badge, "red" if (delta or 0) < 0 else "blue"
    return ([title], "", "blue")


# 숫자만 띄우지 않기 위한 후킹 문구 로테이션 — 같은 날 같은 사건이면 같은 문구, 사건이 바뀌면 바뀈다.
PRICE_HOOKS: dict[str, tuple[str, ...]] = {
    "down": ("왜 떨어졌는지 봤어?", "뉴스 보고 샀어야 했나", "손절 버튼 누구 눌렀어?",
             "내 계좌만 빨간 이유", "물타기 또 시작", "새벽에 깨어있는 이유"),
    "up": ("지금이라도 살까", "팔까 말까 3시간째", "초록불 보고 심장 뛴다",
           "내 계좌 드디어 초록", "익절 타이밍 놓친 사람?"),
    "kimp": ("국내가만 비싼 이유?", "역프되면 사야 하나", "같은 코인 다른 가격"),
    "issue": ("내 계좌는 왜?", "뉴스는 좋다는데", "이거 보고 나만 진상", "오늘도 나만 몰렀어"),
}


def _rotate(options: Sequence[str], seed_source: Any, *, suffix: str = "") -> str:
    """문구 회전 — 사건 키·제목·숫자로 고르므로 같은 사건은 같은 문구가 나온다."""
    if not options:
        return ""
    text = (f"{suffix}|" + "|".join(str(seed_source.get(k) or "") for k in
                                     ("key", "headline", "topic", "at", "symbol"))
            if isinstance(seed_source, dict) else f"{suffix}|{seed_source}")
    digest = hashlib.sha1(text.encode("utf-8")).digest()
    return str(options[int(digest[0]) % len(options)])


def _price_hook(signal: dict, cause: Sequence[str], down: bool) -> str:
    """±% 제목의 둘째 줄 — 원인 키워드가 있으면 그것으로, 없으면 한층 로테이션."""
    if cause:
        return f"{cause[0]} 때문?"[:22]
    return _rotate(PRICE_HOOKS["down" if down else "up"], signal)


def _issue_title(signal: dict, headline: str) -> tuple[str, str]:
    """공시·속보 제목 → 릴스 제목 1~2줄 + 후킹 둘째 줄."""
    clean = re.sub(r"\s+", " ", headline).strip()
    first = clean[:16]
    if len(clean) > 16:
        cut = clean[:16]
        space = cut.rfind(" ")
        if space >= 8:
            first = cut[:space]
    second = _rotate(PRICE_HOOKS["issue"], signal)
    return first, second


# --------------------------------------------- 3컷 이슈 상황극 대본 (LLM + 동적 템플릿)
# 2026-12-14 — 터진 릴스(51만·41만·25만) 문법은 그대로 두고, 고정 자막 한 줄을 반복하는 대신
#   그날 속보·최대이슈의 실제 내용으로 제목·3컷 자막·알약 배지·밈 검색어를 만든다.
#   GEMINI_API_KEY/GOOGLE_API_KEY(우선) 또는 OPENAI_API_KEY 가 있으면 LLM, 없거나 실패하면 템플릿.
STORY_TIMEOUT = 12.0
STORY_MODEL_GEMINI = "gemini-2.5-flash"
STORY_MODEL_OPENAI = "gpt-4o-mini"
STORY_CAPTION_MAX = 28
STORY_TITLE_MAX = 18

STORY_STYLES_PRICE = {
    "down": ("friend_vs_me", "scalper_me", "stock_vs_coin"),
    "up": ("fomo_me", "friend_vs_me", "stock_vs_coin"),
}
STORY_STYLES_ISSUE = ("news_vs_account", "stock_vs_coin", "friend_vs_me")

STORY_PROMPT = (
    "너는 한국 주식·코인 투자자용 인스타그램 릴스(9:16, 9초, 3컷) 대본 작가다. "
    "주어진 오늘의 속보 사실만 쓴다. 숫자·사실을 지어내지 않는다. "
    "투자자 1인칭 공감 상황극(나 vs 친구, 주식러 vs 코인러, 단타 시작한 나 등)으로 쓴다. "
    "주소·브랜드명·해시태그·투자권유 표현은 넣지 않는다. "
    "출력은 아래 JSON 만, 다른 글은 쓰지 않는다:\n"
    '{"title_lines": ["첫째 줄(16자 이내)", "둘째 줄(16자 이내)"], '
    '"scenes": [{"caption": "밈 자막(22자 이내)", "pill": "인물/대상(8자 이내)", '
    '"query": "GIPHY 영어 검색어"}, 3개], "hook_style": "friend_vs_me|stock_vs_coin|'
    'scalper_me|fomo_me|news_vs_account"}'
)


def story_provider() -> str:
    """대본 생성에 쓸 수 있는 모델 — 'gemini' | 'openai' | ''."""
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        if str(os.environ.get(name) or "").strip():
            return "gemini"
    if str(os.environ.get("OPENAI_API_KEY") or "").strip():
        return "openai"
    return ""


def _http_json(url: str, payload: dict, headers: dict | None = None,
               timeout: float = STORY_TIMEOUT) -> dict:
    import urllib.request

    request = urllib.request.Request(
        url, data=json.dumps(payload, ensure_ascii=False).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 — 고정 https
        return json.loads(response.read().decode("utf-8") or "{}")


def _gemini_story(prompt: str, *, http_json_fn=None) -> str:
    key = str(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{STORY_MODEL_GEMINI}:generateContent?key={key}")
    payload = {"contents": [{"parts": [{"text": STORY_PROMPT}, {"text": prompt}]}],
               "generationConfig": {"temperature": 0.8, "maxOutputTokens": 700,
                                    "responseMimeType": "application/json"}}
    data = (http_json_fn or _http_json)(url, payload, {})
    parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    return "".join(str(part.get("text") or "") for part in parts)


def _openai_story(prompt: str, *, http_json_fn=None) -> str:
    key = str(os.environ.get("OPENAI_API_KEY") or "").strip()
    payload = {"model": STORY_MODEL_OPENAI, "temperature": 0.8,
               "response_format": {"type": "json_object"},
               "messages": [{"role": "system", "content": STORY_PROMPT},
                            {"role": "user", "content": prompt}]}
    data = (http_json_fn or _http_json)("https://api.openai.com/v1/chat/completions", payload,
                                        {"Authorization": f"Bearer {key}"})
    return str(((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "")


def _story_brief(issue: dict, scene_query: str = "") -> str:
    """LLM 에 넘길 사실만 정리한 문장 — 없는 숫자를 지어내지 않게."""
    kind = str(issue.get("kind") or "").lower()
    headline = str(issue.get("headline") or "")
    delta = sns_breaking._num(issue.get("observed"))  # noqa: SLF001
    parts = [f"오늘 이슈: {headline or '(없음)'}"]
    if kind == "price" and delta is not None:
        symbol = str(issue.get("symbol") or "BTC")
        parts.append(f"자산: {sns_breaking.ASSET_KR.get(symbol, symbol)}")
        parts.append(f"등략: {delta:+.2f}%")
    cause = [str(x) for x in (issue.get("cause_keywords") or []) if str(x).strip()]
    if cause:
        parts.append("원인 키워드: " + ", ".join(cause))
    if issue.get("importance"):
        parts.append(f"중요도: {issue.get('importance')}")
    if scene_query:
        parts.append(f"첫 컷 밈 검색어 후보: {scene_query}")
    return " | ".join(parts)


def _clean_story(payload: Any, *, hook_style: str = "") -> dict | None:
    """LLM 응답 JSON → 검증된 story. 3컷·길이·금지 요소를 만족 못하면 None(폴백)."""
    if not isinstance(payload, dict):
        return None
    titles = [re.sub(r"\s+", " ", str(x)).strip() for x in (payload.get("title_lines") or [])]
    titles = [title[:24] for title in titles if title]
    if not titles or len(titles) > 2:
        return None
    raw_scenes = payload.get("scenes") or []
    if not isinstance(raw_scenes, list) or len(raw_scenes) < 3:
        return None
    scenes: list[dict] = []
    for item in raw_scenes[:3]:
        if not isinstance(item, dict):
            return None
        caption = re.sub(r"\s+", " ", str(item.get("caption") or "")).strip()
        if not caption or len(caption) > STORY_CAPTION_MAX:
            return None
        pill = re.sub(r"\s+", " ", str(item.get("pill") or "")).strip()[:12]
        scenes.append({"caption": caption, "pill": pill,
                       "query": str(item.get("query") or "").strip()[:60],
                       "labels": [{"text": pill, "pos": "mc", "style": "light"}] if pill else []})
    blob = " ".join(titles + [scene["caption"] for scene in scenes])
    if sns_breaking.check_copy(blob):       # 주소·브랜드·해시태그가 섞이면 통째로 버린다
        return None
    style = str(payload.get("hook_style") or hook_style or "").strip()
    return {"title_lines": titles, "scenes": scenes, "hook_style": style, "source": "llm"}


def _llm_story(issue: dict, *, hook_style: str, llm: Callable[[str], Any] | None = None,
               scene_query: str = "") -> dict | None:
    """LLM 3컷 대본 — 키가 없거나 호출·파싱이 실패하면 None 을 돌려 폴백하게 한다."""
    prompt = _story_brief(issue, scene_query)
    try:
        if llm is not None:
            raw = llm(prompt)
            payload = raw if isinstance(raw, dict) else _parse_story_json(str(raw))
        else:
            provider = story_provider()
            if provider == "gemini":
                payload = _parse_story_json(_gemini_story(prompt))
            elif provider == "openai":
                payload = _parse_story_json(_openai_story(prompt))
            else:
                return None
    except Exception as exc:  # noqa: BLE001 — 타임아웃·오류는 템플릿으로 넘긴다
        log(f"릴스 대본 LLM 실패 — 템플릿 폴백: {exc}")
        return None
    return _clean_story(payload, hook_style=hook_style)


def _parse_story_json(text: str) -> dict | None:
    body = str(text or "").strip()
    body = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", body).strip()
    if not body:
        return None
    try:
        parsed = json.loads(body)
    except json.JSONDecodeError:
        start, end = body.find("{"), body.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            parsed = json.loads(body[start:end + 1])
        except json.JSONDecodeError:
            return None
    return parsed if isinstance(parsed, dict) else None


ISSUE_CUT_INITIALS = ("방금 속보 떴다", "이거 보고 멈췄다", "또 뭐가 터진 거야", "뉴스부터 확인해")


def _display_kw(keyword: Any, text: Any) -> str:
    """키워드를 원문 표기 그대로 — 'fomc' → 'FOMC', '금리 인하' → '금리 인하'."""
    key = str(keyword or "").strip()
    body = str(text or "")
    if key and key.lower() in body.lower():
        start = body.lower().index(key.lower())
        return body[start:start + len(key)]
    if key.isascii() and key.isalpha() and len(key) <= 6:
        return key.upper()
    return key


def _short(text: Any, limit: int = 26) -> str:
    value = re.sub(r"\s+", " ", str(text or "")).strip()
    return value if len(value) <= limit else value[:limit - 1].rstrip() + "…"


def _template_story(issue: dict, *, hook_style: str, titles: Sequence[str],
                    accent: str, accent_color: str, scene_query: str = "") -> dict:
    """API 키가 없거나 LLM 이 실패해도 자연스러운 3컷 — 이슈·등략·원인을 녹인 동적 템플릿."""
    kind = str(issue.get("kind") or "").lower()
    delta = sns_breaking._num(issue.get("observed"))  # noqa: SLF001
    symbol = str(issue.get("symbol") or "BTC")
    name = sns_breaking.ASSET_KR.get(symbol, symbol)
    cause = [str(x) for x in (issue.get("cause_keywords") or []) if str(x).strip()]
    cause_first = cause[0] if cause else ""
    headline = _short(issue.get("headline") or "", 26)
    delta_text = f"{delta:+.2f}%" if delta is not None else ""
    down = (delta or 0) < 0
    mid_query = scene_query or ("panic" if down else "money rain")
    # 첫 컷 자막이 제목 첫째 줄과 똑같이 반복되지 않게 — 원인 키워드로 반응형 문구를 만든다.
    first_kw = _display_kw(cause[0], issue.get("headline")) if cause else ""
    first_cut = (f"{first_kw} 속보 떴다" if first_kw
                 else _rotate(ISSUE_CUT_INITIALS, issue))

    if hook_style == "number_only":
        cuts = [
            {"caption": _short(f"{name} {delta_text}"), "pill": "지금", "query": mid_query},
            {"caption": _short(f"{cause_first} 이슈" if cause_first else "오늘의 숫자"),
             "pill": "차트", "query": "chart"},
            {"caption": "숫자만 보면 이게 다야", "pill": "나", "query": "numbers"},
        ]
    elif kind == "price" and down:
        if hook_style == "stock_vs_coin":
            cuts = [
                {"caption": "주식은 버텼는데", "pill": "주식러", "query": "smug"},
                {"caption": _short(f"코인 {delta_text}에 멘탈 뽀개짐"), "pill": "코인러",
                 "query": mid_query},
                {"caption": "서로 안 부러운 척", "pill": "둘 다", "query": "this is fine"},
            ]
        elif hook_style == "scalper_me":
            cuts = [
                {"caption": "단타 시작한 지 3일", "pill": "나", "query": "thinking"},
                {"caption": _short(f"방금 추매했는데 {delta_text}"), "pill": "차트",
                 "query": mid_query},
                {"caption": "손절은 내일부터", "pill": "내 계좌", "query": "this is fine"},
            ]
        else:
            cuts = [
                {"caption": "친구: 어제 샀다더라", "pill": "친구", "query": "friends laughing"},
                {"caption": _short(f"{cause_first}에 다 같이 물렸지" if cause_first
                                   else f"{delta_text} 한 방에"), "pill": "나", "query": mid_query},
                {"caption": "장기투자니까 ㅇㅈ?", "pill": "내 계좌", "query": "this is fine"},
            ]
    elif kind == "price":
        if hook_style == "fomo_me":
            cuts = [
                {"caption": "친구: 너 팔았어?", "pill": "친구", "query": "friends laughing"},
                {"caption": _short(f"{cause_first}에 더 오를 듯" if cause_first
                                   else f"{delta_text} 보고 심장 뛰었어"), "pill": "나",
                 "query": mid_query},
                {"caption": "안 팔았어... 아직", "pill": "내 계좌", "query": "this is fine"},
            ]
        else:
            cuts = [
                {"caption": "오늘 살 걸 그랬나", "pill": "나", "query": "thinking"},
                {"caption": _short(f"{cause_first} 터지고 {delta_text}" if cause_first
                                   else f"{delta_text} 수직 상승"), "pill": "차트", "query": mid_query},
                {"caption": "왜 나만 없어", "pill": "내 계좌", "query": "crying"},
            ]
    else:
        if hook_style == "stock_vs_coin":
            cuts = [
                {"caption": first_cut, "pill": "속보", "query": mid_query or "wall street"},
                {"caption": "코인은 왜 반대로 가", "pill": "코인러", "query": "confused"},
                {"caption": "둘 다 사놓고 둘 다 물림", "pill": "나", "query": "this is fine"},
            ]
        elif hook_style == "friend_vs_me":
            cuts = [
                {"caption": first_cut, "pill": "속보", "query": mid_query or "wall street"},
                {"caption": "친구: 이거 호재라며", "pill": "친구", "query": "friends laughing"},
                {"caption": "내 계좌는 왜 빨간색", "pill": "내 계좌", "query": "crying"},
            ]
        else:
            cuts = [
                {"caption": first_cut, "pill": "속보", "query": mid_query or "wall street"},
                {"caption": _short(f"{cause_first}까지 겹쳤다" if cause_first
                                   else "호재라고 했는데"), "pill": "나", "query": "confused"},
                {"caption": "결국 나만 빨간색", "pill": "내 계좌", "query": "this is fine"},
            ]
    for cut in cuts:
        cut["labels"] = [{"text": cut.pop("pill"), "pos": "mc", "style": "light"}] if cut.get("pill") else []
    return {"title_lines": [str(x) for x in titles if str(x).strip()][:2],
            "scenes": cuts, "hook_style": hook_style, "source": "template",
            "accent": accent, "accent_color": accent_color}


def issue_story(issue: dict | None, market: dict | None, day, *, copy: dict | None = None,
                llm: Callable[[str], Any] | None = None, seed: str | None = None,
                weights: dict | None = None, hook_style: str | None = None,
                use_llm: bool = True) -> dict:
    """그날 속보·최대이슈 → 3컷 대본(story). LLM 우선, 실패하거나 키가 없으면 템플릿."""
    issue = issue or {}
    day = day or config.now_kst().date()
    titles, accent, accent_color = meme_title(issue)
    kind = str(issue.get("kind") or "").lower()
    delta = sns_breaking._num(issue.get("observed"))  # noqa: SLF001
    cause_text = " ".join(str(x) for x in (issue.get("cause_keywords") or [])) + " " + str(issue.get("headline") or "")
    import giphy_clips

    scene_query = giphy_clips.query_for_text(cause_text)
    candidates = (STORY_STYLES_PRICE["down"] if (delta or 0) < 0 else STORY_STYLES_PRICE["up"]) \
        if kind == "price" else STORY_STYLES_ISSUE
    style = hook_style or ig_reels_learn.pick_hook_style(
        list(candidates), weights=weights, seed=f"{day.isoformat()}|{issue.get('key') or issue.get('headline') or ''}|{seed or ''}")
    story = None
    injected = llm
    if injected is None and use_llm and story_provider():
        injected = None
    if use_llm and (injected is not None or story_provider()):
        story = _llm_story(issue, hook_style=style, llm=injected, scene_query=scene_query)
    if story is None:
        story = _template_story(issue, hook_style=style, titles=titles, accent=accent,
                                accent_color=accent_color, scene_query=scene_query)
    else:
        story["accent"] = accent
        story["accent_color"] = accent_color
        story.setdefault("accent", accent)
    story["issue_key"] = str(issue.get("key") or "")
    story["topic"] = str(issue.get("topic") or "")
    story["title_lines"] = [str(x) for x in (story.get("title_lines") or titles) if str(x).strip()][:2]
    return story


def _issue_context(issue: dict) -> list[str]:
    """시나리오·BGM 선택에 쓰는 태그 — 제목과 원인 키워드에서 뽑다."""
    context: list[str] = []
    headline = str(issue.get("headline") or "")
    for tag in ("공포탐욕", "김프", "FOMC", "한국은행", "급락", "급등", "숏", "ETF", "금리"):
        if tag.lower() in headline.lower():
            context.append(tag)
    for keyword in issue.get("cause_keywords") or []:
        text = str(keyword).strip()
        if text and text not in context:
            context.append(text)
    if str(issue.get("kind") or "") == "price":
        context.append("shock")
        delta = sns_breaking._num(issue.get("observed"))  # noqa: SLF001
        if delta is not None:
            context.append("급락" if delta < 0 else "급등")
    return context


def prepare_reels_script(issue: dict | None, market: dict | None, day, *,
                         recent_templates: Sequence[str] | None = None,
                         recent_memes: Sequence[str] | None = None,
                         recent_giphy: Sequence[str] | None = None,
                         template_id: str | None = None,
                         seed: str | None = None,
                         copy: dict | None = None,
                         story: dict | None = None,
                         llm: Callable[[str], Any] | None = None,
                         weights: dict | None = None,
                         use_learning: bool = True,
                         **_ignored) -> dict:
    """급속보·최대이슈 릴스 대본 — 벤치마크 3편 형식(제목·GIPHY 밈 3컷·알약 배지·한 줄 자막).

    고정 자막을 반복하지 않는다: 그날 이슈의 원인·등략·핵심 내용으로 제목 1~2줄과 3컷 자막·
    알약 배지·밈 검색어를 만든다(LLM 우선, 실패하면 동적 템플릿). 캡션은 링크·해시태그 없는 속보 본문.
    """
    issue = issue or {}
    day = day or config.now_kst().date()
    if weights is None and use_learning:
        try:
            weights = ig_reels_learn.pattern_weights()
        except Exception:  # noqa: BLE001 — 학습 장부를 못 읽어도 대본은 만든다
            weights = {}
    weights = weights or {}
    story = story if isinstance(story, dict) else issue_story(
        issue, market, day, copy=copy, llm=llm, seed=seed, weights=weights)
    titles = [str(x) for x in (story.get("title_lines") or []) if str(x).strip()][:2]
    accent = str(story.get("accent") or "")
    accent_color = str(story.get("accent_color") or "blue")
    context = _issue_context(issue)
    script = sns_studio.build_reels_script(
        day, market, template_id=template_id, recent_templates=recent_templates,
        recent_memes=recent_memes, recent_giphy=recent_giphy, context=context, seed=seed,
        title_lines=titles or None, accent=accent or None, accent_color=accent_color,
        story=story, hook_style=story.get("hook_style"),
        learning_weights=(weights or {}).get("template_id") or None)
    copy = copy or sns_breaking.build_copy(issue)
    lines = [str(line) for line in copy.get("lines") or [] if str(line).strip()]
    script["caption"] = "\n".join(lines)
    script["brand"] = ""
    script["breaking"] = True
    script["topic"] = str(issue.get("topic") or "")
    script["issue_key"] = str(issue.get("key") or "")
    script["bgm_weights"] = dict((weights or {}).get("bgm_track") or {})
    return script


def reel_stem(now: datetime) -> str:
    return f"reels_{now.strftime('%Y%m%d_%H%M')}"


# ----------------------------------------------------- 오늘의 최대이슈 (릴스 전용 경로)
def daily_issue(posts: Sequence[dict] | None = None, market: dict | None = None,
                now: datetime | None = None, *, insights: Sequence[dict] | None = None,
                exclude_keys: Sequence[str] = (), load_insights: bool = False) -> dict | None:
    """릴스 소재 — 급변＋±5% 가 있으면 그 속보, 없으면 그날 가장 큰 이슈(S/A급 속보·인사이트).

    ±5% 가격 급변이 없는 날에도 하루 최소 1편을 올릴 수 있게 하는 경로다.
    이미 쓴 사건이면 `exclude_keys` 로 걸러 다음 후보를 고른다(하루 중복 방지).
    """
    now = now or config.now_kst()
    if posts is None:
        posts = _db_posts(limit=40)
    posts = list(posts or [])
    exclude = {str(key) for key in (exclude_keys or []) if str(key).strip()}
    topic_weights: dict = {}
    try:  # 학습한 이슈별 성과 배수 — 잘 나온 소재를 먼저 고른다
        topic_weights = dict(ig_reels_learn.pattern_weights().get("topic") or {})
    except Exception:  # noqa: BLE001
        topic_weights = {}
    signal = sns_breaking.detect(market, posts, now)
    insights_loaded: list[dict] | None = list(insights) if insights else None
    if insights is None and load_insights:
        try:  # 캐시된 온체인 인사이트만 — 네트워크 수집은 하지 않는다
            import insights_collector

            fresh = insights_collector.freshest_for_reels(fetch=False, chart=False)
            insights_loaded = [fresh] if fresh else []
        except Exception as exc:  # noqa: BLE001
            log(f"인사이트 재료 확인 실패: {exc}")
            insights_loaded = []
    if signal is not None and str(signal.get("kind")) == "price" \
            and not signal.get("cause_keywords") and insights_loaded:
        # 속보에 원인이 없으면 온체인 인사이트에서라도 '왜'를 채운다.
        cause = sns_breaking.issue_cause(signal, posts, insights_loaded, now=now)
        if cause.get("keywords"):
            signal["cause_keywords"] = cause["keywords"]
            signal["cause_line"] = cause.get("text") or ""
            signal["cause_source"] = cause.get("source") or "insight"
    if signal is not None and str(signal.get("key") or "") not in exclude:
        return signal
    issue = sns_breaking.max_issue(posts, market, now, insights=insights_loaded,
                                  topic_weights=topic_weights)
    if issue is not None and str(issue.get("key") or "") in exclude:
        filtered = []
        for post in posts:
            ident = post.get("source_hash") or post.get("id") or str(post.get("title") or "")[:24]
            if f"reels:issue:{ident}" not in exclude:
                filtered.append(post)
        issue = sns_breaking.max_issue(filtered, market, now,
                                      insights=[i for i in (insights_loaded or [])
                                                if f"reels:issue:{i.get('id') or i.get('url') or ''}"
                                                not in exclude],
                                  topic_weights=topic_weights)
    return issue


def reels_issue_script(*, posts: Sequence[dict] | None = None, market: dict | None = None,
                       now: datetime | None = None, exclude_keys: Sequence[str] = (),
                       llm: Callable[[str], Any] | None = None,
                       load_insights: bool = True,
                       use_schedule_gate: bool = True) -> dict:
    """오늘의 최대이슈 → 릴스 대본 한 편(발행 없이 미리보기·검수 용도).

    급변도 최대이슈도 없으면 {ok: False, reason: 'no_issue'} 를 돌려준다.
    `use_schedule_gate` 면 오늘 이미 릴스로 쓴 이슈(sns_schedule 원장)는 건너뛴다.
    """
    now = now or config.now_kst()
    day = now.date()
    keys = [str(k) for k in (exclude_keys or []) if str(k).strip()]
    if use_schedule_gate:
        try:
            import sns_schedule

            keys += [key for key in sns_schedule.reels_issue_keys(now) if key not in keys]
        except Exception as exc:  # noqa: BLE001 — 게이트를 못 읽어도 대본은 만든다
            log(f"릴스 이슈 게이트 확인 실패: {exc}")
    issue = daily_issue(posts, market, now, exclude_keys=keys, load_insights=load_insights)
    if issue is None:
        return {"ok": False, "status": "empty", "reason": "no_issue",
                "summary": "오늘은 급변도 최대이슈도 없습니다 — 아무것도 올리지 않는다"}
    bundle = market_bundle(market, posts, live=False)
    copy = build_content(issue, bundle, day)
    script = prepare_reels_script(issue, bundle, day, copy=copy, llm=llm)
    return {"ok": True, "status": "ready", "issue": issue, "script": script,
            "reels_only": bool(issue.get("reels_only")),
            "summary": f"릴스 소재: {issue.get('headline') or issue.get('topic')}"}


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
        "title_lines": script.get("title_lines") or [],
        "hook_style": script.get("hook_style") or "",
        "topic": script.get("topic") or str(issue.get("topic") or ""),
        "issue_key": script.get("issue_key") or "",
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
    2026-12-24 사용자 지시 — 이미지는 그대로, 한국 채널의 모든 글(김치프리미엄 포함)을 영어로
    번역해 미러링한다. `photo_lang` 은 예전 시그니처와의 호환을 위해 받아만 두고 무시한다.
    미러 결과는 `global` 키에 담기고, 그 실패는 이 함수의 `ok`·`status` 를 바꾸지 않는다 — 한국어
    발송이 이미 나갔기 때문이다.
    글로벌 발송이 성공하면 `telegram_global_relay.mark_mirrored(text)` 로 본문 해시를 남긴다 —
    실시간 relay 가 같은 글(한국 채널 channel_post)을 10분 안에 또 올리지 않게 하는 중복 방지 훅이다.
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
    # 2026-12-24 사용자 지시: 이미지는 그대로, 모든 글을 영어로 번역해 미러링한다.
    result["global"] = _mirror_global(text, photo_url=photo_url, photo_path=photo_path,
                                      photo_lang=photo_lang)
    global_result = result.get("global") if isinstance(result.get("global"), dict) else {}
    if global_result.get("ok") and global_result.get("status") == "sent":
        _mark_global_mirrored(text)
    return result


def _mark_global_mirrored(text: str) -> None:
    """relay 중복 방지 훅 — sns_autopilot 이 글로벌로 이미 보낸 글의 해시를 기록한다(실패해도 조용히).

    서버 프로세스의 실시간 relay 가 한국 채널 channel_post 를 받아 같은 글을 또 올리지 않도록
    `telegram_global_relay.mark_mirrored` 로 본문 해시(TTL 10분)를 남긴다.
    """
    try:
        import telegram_global_relay

        telegram_global_relay.mark_mirrored(text)
    except Exception as exc:  # noqa: BLE001 — 중복 방지 훅 실패가 발송 결과를 바꾸지 않는다
        log(f"글로벌 미러 해시 기록 실패: {exc}")


def _mirror_global(text: str, *, photo_url: str | None = None,
                   photo_path: str | None = None,
                   photo_lang: str | None = None) -> dict:
    """글로벌 미러 — 어떤 예외도 한국어 발송 결과로 퍼지지 않게 여기서 닫는다.

    2026-12-24 사용자 지시: 이미지는 그대로(`photo_lang` 무시), 한국 채널의 모든 글을 가독성 있게
    영어로 번역해 미러링한다(2026-12-10 의 한글 이미지·김치프리미엄 차단은 이 지시로 대체).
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


def _global_summary(info: dict | None) -> dict:
    """글로벌 미러 결과의 짧은 요약 — 상태 파일 이력에 남길 값만(토큰·번역문·오류 원문 없음)."""
    data = info if isinstance(info, dict) else {}
    return {
        "ok": bool(data.get("ok")),
        "status": str(data.get("status") or ""),
        "reason": str(data.get("reason") or ""),
        "message_id": data.get("message_id"),
        "photo_dropped": str(data.get("photo_dropped") or ""),
        "stripped_korea_only": str(data.get("stripped_korea_only") or ""),
    }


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


def _record_reel_learning(result: dict, video: dict, video_meta: dict | None = None,
                          *, issue: dict | None = None, now: datetime | None = None) -> dict:
    """인스타 발행 성공(media_id 확보) → 조회수 학습 장부에 릴스 메타를 기록한다.

    학습 장부가 고장나도 발행은 되돌리지 않는다 — 조용히 건너뛰고 로그만 남긴다.
    """
    if not isinstance(result, dict) or not result.get("media_id"):
        return {"ok": False, "reason": "no_media_id"}
    meta = video_meta if isinstance(video_meta, dict) else {}
    issue = issue or {}
    try:
        return ig_reels_learn.record_published(
            media_id=str(result.get("media_id") or ""),
            published_at=(result.get("published_at") or result.get("at")
                         or config.iso_kst(now or config.now_kst())),
            template_id=str(meta.get("template_id") or video.get("template_id") or ""),
            hook_style=str(meta.get("hook_style") or video.get("hook_style") or ""),
            topic=str(meta.get("topic") or video.get("topic") or issue.get("topic") or ""),
            title_lines=list(meta.get("title_lines") or video.get("title_lines") or []),
            bgm_track=str(meta.get("bgm_track") or video.get("bgm_track") or ""),
            giphy_ids=list(meta.get("giphy_ids") or video.get("giphy_ids") or []),
            caption=str(video.get("caption") or ""),
            permalink=str(result.get("permalink") or ""))
    except Exception as exc:  # noqa: BLE001 — 학습 기록 실패가 발행을 막지 않는다
        log(f"릴스 학습 기록 실패 — 건너뜀: {exc}")
        return {"ok": False, "reason": "exception", "error": str(exc)}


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
                                            "bgm", "bgm_track", "panels", "hook_style",
                                            "title_lines", "topic", "issue_key")}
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
        _record_reel_learning(results["instagram"], video, video_meta, issue=issue, now=now)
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
                # 2026-12-24 지시 이후 글로벌 미러는 이미지를 그대로 올린다(photo_lang 은 호환용).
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
            telegram_result = results.get("telegram") or {}
            entry = {"at": config.iso_kst(now), "key": key,
                     "headline": signal.get("headline"),
                     "channels": {k: ((v or {}).get("status") or "") for k, v in results.items()},
                     "video": (video_meta or {}).get("path"),
                     "image": visual.get("path"),
                     "template_id": (video_meta or {}).get("template_id"),
                     "giphy_ids": (video_meta or {}).get("giphy_ids") or [],
                     # 글로벌 발송 여부를 서버에서 바로 추적 — 민감 정보 없는 짧은 요약만 남긴다.
                     "global": _global_summary(telegram_result.get("global")
                                               if isinstance(telegram_result, dict) else None)}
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
    reels_parser = sub.add_parser("reels", help="오늘의 최대이슈로 릴스 대본 미리보기")
    reels_parser.add_argument("--render", action="store_true", help="MP4 렌더까지(업로드 없음)")
    reels_parser.add_argument("--out", default="", help="MP4 출력 경로(기본 public/media/reels)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    if args.command == "reels":
        preview = reels_issue_script()
        if getattr(args, "render", False) and preview.get("ok"):
            now = config.now_kst()
            preview["video"] = generate_reel(
                preview["issue"], market_bundle(live=False), now.date(),
                out_dir=(Path(args.out) if args.out else None), stem=reel_stem(now))
        if args.json:
            print(json.dumps(preview, ensure_ascii=False, indent=2, default=str))
        else:
            script = preview.get("script") or {}
            print(preview.get("summary") or preview.get("reason") or "")
            print("제목: " + " / ".join(script.get("title_lines") or []))
            for scene in script.get("scenes") or []:
                pills = ", ".join(label.get("text", "") for label in scene.get("labels") or [])
                print(f"  · {scene.get('caption')}  [{pills}]  ({scene.get('giphy_query')})")
            print("캡션:\n" + str(script.get("caption") or ""))
        return 0 if preview.get("ok") else 1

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
