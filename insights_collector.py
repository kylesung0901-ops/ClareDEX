"""클레어덱스 온체인 인사이트 — 2개 소스 자동 수집 → 텔레그램·쓰레드 즉시 발행 + 릴스 재료.

사용자 요구(2026-12-01): "이 2개 사이트에서 매일매일 새로운 소식이 나와. 그 내용으로 진행해야 돼"
  1) `https://adlerinsight.substack.com/notes`      → `/api/v1/notes` JSON (본문)
  2) `https://cryptoquant.com/ko/insights/quicktake` → 목록 HTML + 상세 페이지(본문)

원칙
  - **출처는 밝히지 않는다.** 사이트·작성자·핸들·링크를 발행 문구에 절대 남기지 않는다
    (`strip_source_mentions` / `source_leaks`). 남으면 발행하지 않고 그 사실을 기록한다.
  - **짧고 핵심만.** 제목 1줄 + 데이터 2~3줄 + 시장 한 줄. ANTHROPIC_API_KEY·GEMINI_API_KEY 가
    있으면 LLM 으로 다듬고, 없으면 숫자·지표를 뽑아 한국어 템플릿으로 만든다(오프라인 동작).
  - **차트 이미지는 우리가 그린다.** 원문 차트(og:image)는 내려받지 않는다 — 숫자·방향만 읽어
    1080×1080 인포그래픽 카드를 Pillow 로 직접 렌더한다(`render_insight_chart`, 저작권 0).
  - **중복 금지.** `data/insights_seen.json` 의 ID 로 한 번만. 한 실행에서 최대 1건.
  - **하루 2건 · 진짜 중요한 정보만.** `sns_autopilot` 의 텔레그램·쓰레드 발행과 합산해
    하루 2건(INSIGHTS_DAILY_LIMIT), 최소 4시간 간격(INSIGHTS_COOLDOWN_HOURS)을 지킨다.
    후보 중 `score_insight` 점수가 가장 높은 1건만 올리고, 기준(INSIGHTS_MIN_SCORE, 기본 3점)
    미달인 단순 소감·잡담은 발행하지 않고 '본 것'으로만 남긴다.
  - **실패해도 수집을 멈추지 않는다.** 모든 예외는 결과 dict 로 돌려준다.

CLI
    python3 insights_collector.py check            # 수집·중복 확인만 (발행 없음)
    python3 insights_collector.py fetch --json     # 두 소스에서 지금 무엇이 보이는지
    python3 insights_collector.py publish --dry-run # 발행 문구 미리보기(네트워크·상태 변경 없음)
    python3 insights_collector.py publish          # 가장 중요한 새 인사이트 1건 텔레그램·쓰레드 발행
    python3 insights_collector.py publish --force  # 하루 상한·쿨다운 무시 (수동 점검)
    python3 insights_collector.py publish --json   # 판정 근거(점수·이유)까지 JSON 으로
"""
from __future__ import annotations

import argparse
import hashlib
import html as html_lib
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Sequence

import config
import utm

# --------------------------------------------------------------------------- 상수
SUBSTACK_NOTES_API = "https://adlerinsight.substack.com/api/v1/notes?limit={limit}"
SUBSTACK_FEED_URL = "https://adlerinsight.substack.com/feed"
QUICKTAKE_URL = "https://cryptoquant.com/ko/insights/quicktake"
QUICKTAKE_ORIGIN = "https://cryptoquant.com"
READER_PROXY = "https://r.jina.ai/"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")
# cryptoquant 는 평범한 urllib 요청을 403 으로 막는다. 브라우저가 보내는 헤더를 그대로 흉내 내고
# 쿠키(__cf_bm)를 재사용하면 200 으로 내려온다(같은 세션에서 두 번째 요청부터 안정적).
BROWSER_HEADERS = {
    "User-Agent": UA,
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Sec-Fetch-Dest": "document",
    "Upgrade-Insecure-Requests": "1",
    "sec-ch-ua": '"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
}

INSIGHTS_MEDIA_DIR = config.MEDIA_DIR / "insights"
MEDIA_URL_PREFIX = "/media/insights"


def media_dir() -> Path:
    """차트 저장 위치 — 테스트·다른 볼륨에서는 INSIGHTS_MEDIA_DIR 로 바꿀 수 있다."""
    return Path(os.environ.get("INSIGHTS_MEDIA_DIR") or INSIGHTS_MEDIA_DIR)
FRESH_HOURS_DEFAULT = 36          # 이보다 오래된 미발행 인사이트는 조용히 건너뛴다(밀린 숙제 방지)
INSIGHTS_MIN_SCORE_DEFAULT = 3    # 이보다 낮은 글은 '진짜 중요한 정보'가 아니므로 내보내지 않는다
INSIGHTS_DAILY_LIMIT_DEFAULT = 2  # 텔레그램·쓰레드 합산 하루 상한(sns_autopilot 과 같은 파일로 계산)
INSIGHTS_COOLDOWN_HOURS_DEFAULT = 4.0   # 두 건 사이 최소 간격
MIN_BODY_CHARS = 60               # 이보다 짧은 본문은 단순 소감·잡담으로 본다
MAX_KEEP = 40                     # 캐시·중복 목록에 남기는 개수
SEEN_KEEP = 400
TEXT_LIMIT_THREADS = 470          # 쓰레드 500자 상한 — 여유 30자
CAPTION_LIMIT_TELEGRAM = 1000     # sendPhoto 캡션 1024자 상한 — 여유 24자

# 출처 표기 금지 목록 — 발행 문구에 하나라도 남으면 그 글은 내보내지 않는다.
SOURCE_BANLIST: tuple[str, ...] = (
    "adlerinsight", "adler insight", "adler", "axel", "axaladlerjr", "axeladlerjr",
    "substack", "substack-post-media", "cryptoquant", "crypto quant", "cryptoquanter",
    "quicktake", "quick take", "크립토퀀트", "크립토 퀀트", "퀵테이크", "퀵 테이크",
    "애들러", "악셀", "서브스택", "모닝브리프", "morning brief", "weekly engine",
)
# 남겨도 되는 우리 브랜드/도메인 — 정리 단계에서 예외로 되돌린다.
ALLOWED_TOKENS = ("claredex.com", "claredex", "클레어덱스", "@claredex_kr")

HASHTAGS = "#온체인 #비트코인 #코인 #클레어덱스 #크립토"


# --------------------------------------------------------------------------- 환경
def _env_int(name: str, default: int) -> int:
    try:
        value = int(str(os.environ.get(name, "")).strip())
    except (TypeError, ValueError):
        return default
    return value if value >= 0 else default


def _env_float(name: str, default: float) -> float:
    try:
        value = float(str(os.environ.get(name, "")).strip())
    except (TypeError, ValueError):
        return default
    return value if value >= 0 else default


def seen_file() -> Path:
    return Path(os.environ.get("INSIGHTS_SEEN_FILE") or config.DATA_DIR / "insights_seen.json")


def cache_file() -> Path:
    return Path(os.environ.get("INSIGHTS_CACHE_FILE") or config.DATA_DIR / "insights_cache.json")


def fresh_hours() -> float:
    return _env_float("INSIGHTS_FRESH_HOURS", FRESH_HOURS_DEFAULT)


def max_publish_per_run() -> int:
    return max(1, _env_int("INSIGHTS_MAX_PUBLISH_PER_RUN", 1))


def min_score() -> int:
    """발행 최소 중요도 점수 — 기본 3점(핵심 키워드나 구체 수치가 있어야 한다)."""
    return _env_int("INSIGHTS_MIN_SCORE", INSIGHTS_MIN_SCORE_DEFAULT)


def daily_limit() -> int:
    return max(1, _env_int("INSIGHTS_DAILY_LIMIT", INSIGHTS_DAILY_LIMIT_DEFAULT))


def cooldown_hours() -> float:
    return _env_float("INSIGHTS_COOLDOWN_HOURS", INSIGHTS_COOLDOWN_HOURS_DEFAULT)


def log(message: str) -> None:
    print(f"[insights] {message}", flush=True)


# --------------------------------------------------------------------------- HTTP
_COOKIE_JAR = http.cookiejar.CookieJar()
_OPENER = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(_COOKIE_JAR))


def _http_get(url: str, *, timeout: float = 20.0, headers: dict | None = None,
              retries: int = 2, backoff: float = 2.0) -> bytes:
    """브라우저 헤더 + 쿠키 재사용 GET. 403/429 는 잠시 쉬었다 다시 한 번 더 시도한다."""
    merged = dict(BROWSER_HEADERS)
    merged.update(headers or {})
    last: Exception | None = None
    for attempt in range(max(1, retries + 1)):
        try:
            request = urllib.request.Request(url, headers=merged)
            with _OPENER.open(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code not in (403, 429, 500, 502, 503, 504) or attempt >= retries:
                raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = exc
            if attempt >= retries:
                raise
        time.sleep(backoff * (attempt + 1))
    raise last or RuntimeError(f"GET 실패: {url}")


def _http_get_text(url: str, **kwargs) -> str:
    return _http_get(url, **kwargs).decode("utf-8", "replace")


# --------------------------------------------------------------------------- 정리
def _strip_tags(value: str) -> str:
    text = re.sub(r"<br\s*/?>", "\n", value or "", flags=re.I)
    text = re.sub(r"</p>", "\n\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    return re.sub(r"[ \t]+", " ", text)


def _normalize_text(value: str) -> str:
    text = (value or "").replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "—")
    text = re.sub(r"<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


_URL_RE = re.compile(r"https?://[^\s)>\]]+", re.I)
_DOMAIN_RE = re.compile(
    r"\b(?:[a-z0-9][a-z0-9-]{0,62}\.)+(?:com|io|co|net|org|kr|ai|xyz|app|dev|link|me|so)\b", re.I)
_HANDLE_RE = re.compile(r"(?<![A-Za-z0-9_#])@[A-Za-z0-9_]{3,}")


def source_leaks(text: str) -> list[str]:
    """문구에 남은 출처 토큰·링크를 찾는다(테스트·검증용). 비어 있으면 깨끗하다."""
    value = text or ""
    found: list[str] = []
    lowered = value.lower()
    for token in SOURCE_BANLIST:
        pattern = r"\s*".join(re.escape(part) for part in token.split())
        if re.search(pattern, lowered):
            found.append(token)
    for match in _URL_RE.findall(value):
        if "claredex" not in match.lower():
            found.append(match)
    for match in _DOMAIN_RE.findall(value):
        if "claredex" not in match.lower() and match.lower() not in found:
            found.append(match)
    for match in _HANDLE_RE.findall(value):
        if match.lower() not in ("@claredex_kr",):
            found.append(match)
    return sorted(set(found))


def strip_source_mentions(text: str) -> str:
    """출처·작성자·링크를 지운다. 우리 브랜드(claredex)는 남긴다."""
    value = _normalize_text(text)
    value = _URL_RE.sub(" ", value)
    value = _DOMAIN_RE.sub(lambda m: m.group(0) if "claredex" in m.group(0).lower() else " ", value)
    value = _HANDLE_RE.sub(lambda m: m.group(0) if m.group(0).lower() == "@claredex_kr" else " ", value)
    for token in SOURCE_BANLIST:
        pattern = r"\s*".join(re.escape(part) for part in token.split())
        value = re.sub(pattern, " ", value, flags=re.I)
    value = re.sub(r"\(\s*\)", " ", value)
    value = re.sub(r"[ \t]{2,}", " ", value)
    value = re.sub(r"\s+([,.!?])", r"\1", value)
    value = re.sub(r"^[\s:·,-]+|[\s:·,-]+$", "", value)
    return re.sub(r"\n{3,}", "\n\n", value).strip()


# --------------------------------------------------------------------------- 자료형
@dataclass
class Insight:
    """한 건의 온체인 인사이트 — 원문은 영어, 발행 문구는 한국어."""

    id: str
    source: str
    title: str
    body: str
    published_at: str
    url: str = ""
    image_path: str = ""
    summary: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "id": self.id, "source": self.source, "title": self.title, "body": self.body,
            "published_at": self.published_at, "url": self.url,
            "image_path": self.image_path, "summary": self.summary,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "Insight":
        return cls(
            id=str(raw.get("id") or ""), source=str(raw.get("source") or ""),
            title=str(raw.get("title") or ""), body=str(raw.get("body") or ""),
            published_at=str(raw.get("published_at") or ""), url=str(raw.get("url") or ""),
            image_path=str(raw.get("image_path") or ""),
            summary=dict(raw.get("summary") or {}),
        )

    def age_hours(self, now: datetime | None = None) -> float:
        stamp = parse_iso(self.published_at)
        if stamp is None:
            return 10_000.0
        now = now or config.now_kst()
        return max(0.0, (now - stamp).total_seconds() / 3600.0)


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).strip().replace("Z", "+00:00")
    try:
        stamp = datetime.fromisoformat(text)
    except ValueError:
        for fmt in ("%a, %d %b %Y %H:%M:%S %z", "%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%d"):
            try:
                stamp = datetime.strptime(str(value).strip(), fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=config.KST)
    return stamp.astimezone(config.KST)


def _kst_iso(stamp: datetime | None) -> str:
    if stamp is None:
        return ""
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=config.KST)
    return stamp.astimezone(config.KST).isoformat(timespec="seconds")


def _first_sentence(body: str, limit: int = 150) -> str:
    flat = re.sub(r"\s+", " ", _normalize_text(body)).strip()
    if not flat:
        return ""
    match = re.match(r"(.{10,%d}?[.!?])\s" % limit, flat)
    if match:
        return match.group(1)
    return flat[:limit].rstrip(" ,;·—") + ("…" if len(flat) > limit else "")


def _insight_id(prefix: str, value: str) -> str:
    digest = hashlib.sha1(value.encode("utf-8")).hexdigest()[:10]
    return f"{prefix}-{digest}"


# --------------------------------------------------------------------------- 수집: 서브스택 노트
def _substack_notes(limit: int) -> list[Insight]:
    payload = json.loads(_http_get_text(SUBSTACK_NOTES_API.format(limit=limit),
                                        headers={"Accept": "application/json"}))
    items = payload.get("items") if isinstance(payload, dict) else []
    out: list[Insight] = []
    for item in items or []:
        comment = (item.get("comment") or item.get("context", {}).get("note") or {}) \
            if isinstance(item, dict) else {}
        body = _normalize_text(str(comment.get("body") or ""))
        if len(body) < 40:
            continue
        raw_id = str(comment.get("id") or item.get("entity_key") or "")
        if not raw_id:
            continue
        stamp = parse_iso(str(comment.get("date") or "")) or parse_iso(
            str((item.get("context") or {}).get("timestamp") or ""))
        out.append(Insight(id=_insight_id("n", raw_id), source="notes", title=_first_sentence(body),
                           body=body, published_at=_kst_iso(stamp)))
    return out


def _substack_feed(limit: int = 8) -> list[Insight]:
    import xml.etree.ElementTree as ET

    raw = _http_get_text(SUBSTACK_FEED_URL)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []
    out: list[Insight] = []
    for item in root.iter("item"):
        title = _normalize_text(item.findtext("title") or "")
        link = (item.findtext("link") or "").strip()
        description = item.findtext("description") or ""
        content = item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or description
        body = _normalize_text(_strip_tags(content))
        if len(body) < 40:
            body = _normalize_text(_strip_tags(description))
        if not title and not body:
            continue
        stamp = parse_iso(item.findtext("pubDate") or "")
        key = link or title
        out.append(Insight(id=_insight_id("f", key), source="feed", title=title[:150],
                           body=body, published_at=_kst_iso(stamp)))
    return [item for item in out[:limit] if item.body or item.title]


def fetch_substack(limit: int | None = None) -> list[Insight]:
    limit = limit if limit is not None else _env_int("INSIGHTS_SUBSTACK_LIMIT", 20)
    out: list[Insight] = []
    for loader in (lambda: _substack_notes(limit), lambda: _substack_feed(8)):
        try:
            out.extend(loader())
        except Exception as exc:  # noqa: BLE001 — 한 소스가 죽어도 다른 소스는 계속
            log(f"노트 수집 실패: {exc}")
    return out


# --------------------------------------------------------------------------- 수집: 크립토퀀트 퀵테이크
_QUICKTAKE_LINK_RE = re.compile(r'href="(/ko/insights/quicktake/([0-9a-zA-Z]{16,})-[^"]*)"')


def _parse_quicktake_list(html: str) -> list[Insight]:
    """목록 HTML(SSR·브라우저 DOM 동일 구조)에서 카드 단위로 뽑는다."""
    out: list[Insight] = []
    blocks = re.split(r'<li class="border-border-subtle', html or "")
    for block in blocks:
        link = _QUICKTAKE_LINK_RE.search(block)
        if not link:
            continue
        href, slug = link.group(1), link.group(2)
        title_match = re.search(r"<h2[^>]*>(.*?)</h2>", block, re.S)
        title = _normalize_text(_strip_tags(title_match.group(1))) if title_match else ""
        date_match = re.search(r'dateTime="([^"]+)"', block)
        stamp = parse_iso(date_match.group(1)) if date_match else None
        paragraphs = re.findall(r'<p class="text-15r[^"]*"[^>]*>(.*?)</p>', block, re.S)
        excerpt = _normalize_text(_strip_tags(paragraphs[-1])) if paragraphs else ""
        excerpt = re.sub(r"[…\.]{1,3}$", "", excerpt).strip()
        if not title:
            continue
        out.append(Insight(
            id=_insight_id("q", f"{QUICKTAKE_ORIGIN}{href}"), source="quicktake",
            title=title, body=excerpt, published_at=_kst_iso(stamp),
            url=f"{QUICKTAKE_ORIGIN}{href}",
        ))
    return out


def _quicktake_direct() -> list[Insight]:
    html = _http_get_text(QUICKTAKE_URL, timeout=25)
    return _parse_quicktake_list(html)


def _quicktake_browser() -> list[Insight]:
    """Playwright 헤드리스 크로미움 — Cloudflare 가 막는 환경의 두 번째 경로(도커에 설치됨)."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as play:
        browser = play.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        try:
            page = browser.new_page(user_agent=UA, locale="ko-KR",
                                    extra_http_headers={"Accept-Language": "ko-KR,ko;q=0.9"})
            page.goto(QUICKTAKE_URL, wait_until="domcontentloaded", timeout=45_000)
            page.wait_for_selector('a[href*="/insights/quicktake/"]', timeout=20_000)
            html = page.content()
        finally:
            browser.close()
    return _parse_quicktake_list(html)


_READER_ENTRY_RE = re.compile(
    r"\*?\s*[^\n]*?(?P<date>\d{4}-\d{2}-\d{2})\s*\n+\s*##\s*\[(?P<title>[^\]]+)\]\((?P<url>https://[^)]+/insights/quicktake/[^)]+)\)"
    r"\s*\n(?P<excerpt>[^\n]*)",
    re.S)


def _quicktake_reader() -> list[Insight]:
    """텍스트 리더 프록시 — 브라우저·직접 요청이 모두 막힐 때의 마지막 경로."""
    text = _http_get_text(READER_PROXY + QUICKTAKE_URL, timeout=45)
    out: list[Insight] = []
    for match in _READER_ENTRY_RE.finditer(text):
        url = match.group("url").strip()
        slug = re.search(r"/quicktake/([0-9a-zA-Z]{16,})", url)
        title = _normalize_text(match.group("title"))
        if not slug or not title:
            continue
        body = re.sub(r"[…\.]{1,3}$", "", _normalize_text(match.group("excerpt")))
        out.append(Insight(id=_insight_id("q", url), source="quicktake", title=title, body=body,
                           published_at=_kst_iso(parse_iso(match.group("date"))), url=url))
    return out


def fetch_quicktake(*, allow_browser: bool = True, allow_reader: bool = True) -> list[Insight]:
    routes: list[tuple[str, Callable[[], list[Insight]]]] = [("direct", _quicktake_direct)]
    if allow_browser:
        routes.append(("browser", _quicktake_browser))
    if allow_reader:
        routes.append(("reader", _quicktake_reader))
    for name, route in routes:
        try:
            items = route()
        except Exception as exc:  # noqa: BLE001 — 경로 하나가 막혀도 다음 경로
            log(f"퀵테이크 {name} 경로 실패: {exc}")
            continue
        if items:
            return items
    return []


# --------------------------------------------------------------------------- 상세·이미지
def _detail_html(url: str) -> str:
    try:
        return _http_get_text(url, timeout=25, headers={"Referer": QUICKTAKE_URL})
    except Exception:  # noqa: BLE001
        pass
    try:
        return _http_get_text(READER_PROXY + url, timeout=40, headers={"X-Return-Format": "html"})
    except Exception:  # noqa: BLE001
        return ""


def enrich(insight: Insight) -> Insight:
    """상세 페이지에서 본문 전체를 채운다. 차트 이미지(og:image)는 **가져오지 않는다**.

    원문 차트는 저작권이 있어 내려받지도, 잘라 쓰지도 않는다 — 카드는 우리가 직접 그린다.
    """
    if insight.source.startswith("notes") or insight.source == "feed":
        return insight
    html = _detail_html(insight.url) if insight.url else ""
    if not html:
        return insight
    article = re.search(r"<article[^>]*>(.*?)</article>", html, re.S)
    if article:
        paragraphs = re.findall(r'<p class="text-15r[^"]*"[^>]*>(.*?)</p>', article.group(1), re.S)
        text = "\n\n".join(_normalize_text(_strip_tags(p)) for p in paragraphs)
        if len(text) > len(insight.body):
            insight.body = text
    return insight


def _slug(insight: Insight) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", insight.title.lower())[:32].strip("-") or "insight"
    return f"{base}-{insight.id}"


def media_url(path: str | Path) -> str:
    name = Path(path).name
    return f"{config.PUBLIC_BASE_URL.rstrip('/')}{MEDIA_URL_PREFIX}/{name}"


# --------------------------------------------------------------------------- 자체 차트 렌더
# 원문(서드파티) 차트 이미지는 한 장도 내려받지도, 게시하지도 않는다(저작권).
# 인사이트의 숫자·방향만 읽어 1080×1080 카드로 우리가 직접 그린다 — 텔레그램 sendPhoto,
# 쓰레드 IMAGE, 릴스 2컷이 모두 이 한 장을 함께 쓴다.
CHART_SIZE = 1080
CHART_MARGIN = 72
CHART_BG = "#0B101B"          # Midnight Obsidian
CHART_PANEL = "#121A28"
CHART_PANEL_EDGE = "#243149"
CHART_TRACK = "#1B2436"
CHART_GOLD = "#F5C542"        # Champagne Gold
CHART_GOLD_DEEP = "#A07830"
CHART_CREAM = "#F6F2E6"
CHART_MUTED = "#8FA0B8"
CHART_EMERALD = "#3DDC97"
CHART_CRIMSON = "#FF5C6C"
CHART_BADGE = "CLAREDEX · ON-CHAIN BRIEF"

# 공포탐욕 구간 — 미터 색과 문구
FNG_BANDS: tuple[tuple[float, str, str], ...] = (
    (25.0, "극단적 공포", CHART_CRIMSON),
    (45.0, "공포", "#F0913F"),
    (55.0, "중립", CHART_GOLD),
    (75.0, "탐욕", "#58C98B"),
    (100.0, "극단적 탐욕", CHART_EMERALD),
)

_CHART_FONT_CANDIDATES = [
    "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "C:/Windows/Fonts/malgun.ttf",
]
_CHART_FONT_CACHE: dict[int, Any] = {}


def _chart_font(size: int):
    """한글 폰트(굵기 파일이 없으면 같은 색 테두리로 굵게 그린다)."""
    size = max(8, int(size))
    if size not in _CHART_FONT_CACHE:
        from PIL import ImageFont

        for path in _CHART_FONT_CANDIDATES:
            if Path(path).exists():
                _CHART_FONT_CACHE[size] = ImageFont.truetype(path, size)
                break
        else:
            raise RuntimeError("한글 폰트를 찾지 못했습니다. _CHART_FONT_CANDIDATES 에 경로를 추가하세요.")
    return _CHART_FONT_CACHE[size]


def _bold_text(draw, xy, text, font, fill, weight: int = 2, anchor: str | None = None):
    """굵은 글꼴 파일이 없어도 또렷하게 — 같은 색 테두리를 겹쳐 그린다."""
    draw.text(xy, text, font=font, fill=fill, anchor=anchor,
              stroke_width=weight, stroke_fill=fill)


def _tracked(draw, xy, text: str, font, fill, tracking: int = 3) -> float:
    """자간을 벌린 라벨(브랜드·배지용). 끝 x 를 돌려준다."""
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill)
        x += draw.textlength(ch, font=font) + tracking
    return x - tracking


def _wrap_chart(draw, text: str, font, max_width: int, max_lines: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in str(text).split(" "):
        trial = f"{current} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width:
            current = trial
            continue
        if current:
            lines.append(current)
        current = word
        while draw.textlength(current, font=font) > max_width and len(current) > 1:
            cut = len(current)
            while cut > 1 and draw.textlength(current[:cut], font=font) > max_width:
                cut -= 1
            lines.append(current[:cut])
            current = current[cut:]
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while draw.textlength(last + "…", font=font) > max_width and len(last) > 1:
            last = last[:-1]
        lines[-1] = last.rstrip() + "…"
    return lines


def _dashed(draw, start, end, fill, width: int = 2, dash: int = 8, gap: int = 7) -> None:
    (x0, y0), (x1, y1) = start, end
    total = max(abs(x1 - x0), abs(y1 - y0))
    if total <= 0:
        return
    step = 0
    while step < total:
        seg_end = min(total, step + dash)
        a = (x0 + (x1 - x0) * step / total, y0 + (y1 - y0) * step / total)
        b = (x0 + (x1 - x0) * seg_end / total, y0 + (y1 - y0) * seg_end / total)
        draw.line([a, b], fill=fill, width=width)
        step += dash + gap


def _diamond(draw, center, radius: float, fill) -> None:
    x, y = center
    draw.polygon([(x, y - radius), (x + radius, y), (x, y + radius), (x - radius, y)], fill=fill)


def _rgb(value: str) -> tuple[int, int, int]:
    text = str(value or "").lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    try:
        return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)
    except (ValueError, IndexError):
        return (245, 197, 66)


def _mix(color: str, base: str, ratio: float) -> tuple[int, int, int]:
    """색 두 개를 섞는다 — 불투명 캔버스 위의 '은은한 면'을 만들 때 쓴다."""
    ratio = max(0.0, min(1.0, ratio))
    a, b = _rgb(color), _rgb(base)
    return tuple(int(a[i] + (b[i] - a[i]) * ratio) for i in range(3))


# --------------------------------------------------------------------------- 카드용 숫자 읽기
def _chart_numbers(text: str) -> list[dict]:
    """본문에서 차트로 그릴 숫자만 순서대로 뽑는다(날짜·연도·단어 속 숫자는 건너뛴다)."""
    out: list[dict] = []
    month_re = re.compile(r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+$", re.I)
    for match in _NUMBER_RE.finditer(text or ""):
        raw = (match.group("num") or "").replace(",", "")
        if not raw:
            continue
        before = (text or "")[max(0, match.start() - 16):match.start()]
        after = (text or "")[match.end():match.end() + 10]
        if month_re.search(before) or re.match(r"\s*,\s*\d{4}\b", after):
            continue
        if re.fullmatch(r"\d{4}", raw) and 1900 <= float(raw) <= 2100:
            continue
        display, kind = _format_token(match)
        if not display:
            continue
        unit = (match.group("unit") or "").lower()
        try:
            value = float(raw) * (-1 if match.group("sign") else 1)
        except ValueError:
            continue
        if unit == "k":
            value *= 1_000
        elif unit in ("billion", "bn", "b"):
            value *= 1_000_000_000
        elif unit == "million":
            value *= 1_000_000
        out.append({"start": match.start(), "end": match.end(), "value": value,
                    "display": display, "kind": kind, "pct": unit in ("%", "percent")})
    return out


_ARROW_RE = re.compile(r"→|->|⟶|에서\s*$|에서\s")


def _chart_pair(text: str) -> tuple[dict, dict] | None:
    """'from A to B' / 'A → B' 처럼 두 시점의 같은 지표를 찾는다."""
    if not text:
        return None
    numbers = _chart_numbers(text)
    if len(numbers) < 2:
        return None
    for match in re.finditer(r"\bfrom\b(?P<a>.{0,70}?)\bto\b(?P<b>.{0,50})", text, re.I | re.S):
        a_span = (match.start("a"), match.end("a"))
        b_span = (match.start("b"), match.end("b"))
        a = next((n for n in numbers if a_span[0] <= n["start"] < a_span[1]), None)
        b = next((n for n in numbers if b_span[0] <= n["start"] < b_span[1]), None)
        if a and b and a["kind"] == b["kind"]:
            return a, b
    for left, right in zip(numbers, numbers[1:]):
        between = text[left["end"]:right["start"]]
        if left["kind"] == right["kind"] and len(between) <= 20 and _ARROW_RE.search(between):
            return left, right
    return None


_DATE_NEAR_RE = re.compile(r"\b(?P<month>[A-Z][a-z]{2,8})\.?\s+(?P<day>\d{1,2})\b")


def _near_date(text: str, token: dict) -> str:
    """숫자 옆의 날짜를 '11월 7일' 로 — 막대 아래 시점 라벨."""
    window = (text or "")[max(0, token["end"] - 6):token["end"] + 48]
    match = _DATE_NEAR_RE.search(window)
    if match:
        month = _MONTHS.get(match.group("month").lower())
        if month:
            return f"{month}월 {int(match.group('day'))}일"
    korean = re.search(r"(\d{1,2})월\s*(\d{1,2})일", window)
    if korean:
        return f"{int(korean.group(1))}월 {int(korean.group(2))}일"
    return ""


def _pct_of(text: str) -> float | None:
    match = re.search(r"[-−+]?\d+(?:\.\d+)?", str(text or ""))
    if not match:
        return None
    try:
        return abs(float(match.group(0).replace("−", "-")))
    except ValueError:
        return None


_MOVEMENT_RE = re.compile(
    r"(?P<word>down|fell|dropped|declined|slid|climbed|rose|gained|increased|decreased|improved|"
    r"reduced|expanded|jumped|plunged)\s+(?:by\s+|roughly\s+|about\s+|over\s+|to\s+)?"
    r"(?P<num>\d+(?:\.\d+)?)\s?%", re.I)
_MOVEMENT_DOWN = ("down", "fell", "dropped", "declined", "slid", "decreased", "reduced", "plunged")


def _movement_pcts(body: str) -> dict[float, str]:
    """'fell 27%' 처럼 움직임 동사가 붙은 퍼센트 — 비중(%)이 아니라 변화율이다."""
    out: dict[float, str] = {}
    for match in _MOVEMENT_RE.finditer(body or ""):
        korean = "하락" if match.group("word").lower() in _MOVEMENT_DOWN else "상승"
        out[round(float(match.group("num")), 2)] = korean
    return out


def _direction_color(sentiment: str) -> str:
    if sentiment in ("loss", "inflow"):
        return CHART_CRIMSON
    if sentiment in ("up", "outflow"):
        return CHART_EMERALD
    return CHART_GOLD


def _fng_band(value: float) -> tuple[str, str]:
    for limit, label, color in FNG_BANDS:
        if value <= limit:
            return label, color
    return FNG_BANDS[-1][1], FNG_BANDS[-1][2]


def _clean_card(value: Any, limit: int = 0) -> str:
    """카드에 그릴 모든 문구는 여기를 통과한다 — 출처·링크가 남으면 지우고, 남으면 비운다."""
    text = strip_source_mentions(str(value or ""))
    text = re.sub(r"\s{2,}", " ", text).strip()
    if source_leaks(text):
        return ""
    if limit and len(text) > limit:
        text = text[:limit].rstrip(" ,;·—") + "…"
    return text


def _clean_measure(value: float, display: str) -> str:
    """숫자는 앞의 '-' 를 살려서 다듬는다('109.6억 달러' 는 '−109.6억 달러' 로)."""
    match = re.match(r"\s*[-−+]?\s*([\d,.]+)\s*(.*)$", str(display or ""))
    if not match:
        return _clean_card(display, 16)
    unit = _clean_card(match.group(2), 8)
    sign = "-" if value < 0 else ""
    gap = " " if unit and unit[0].isascii() else ""
    return f"{sign}{match.group(1)}{gap}{unit}"


def _card_date(insight: dict) -> str:
    stamp = parse_iso(str(insight.get("published_at") or ""))
    if stamp is None:
        stamp = config.now_kst()
    return stamp.strftime("%Y.%m.%d")


def insight_chart_spec(insight: Insight | dict, summary: dict | None = None,
                       market: dict | None = None) -> dict:
    """인사이트 → 카드 사양(무엇을 어떤 그림으로 그릴지). 문구는 모두 출처 정리를 거친다."""
    data = insight.as_dict() if isinstance(insight, Insight) else dict(insight or {})
    summary = dict(summary or data.get("summary") or {})
    body = str(data.get("body") or "")
    raw_lines = [str(x) for x in (summary.get("lines") or []) if str(x).strip()][:3]
    title = _clean_card(summary.get("title") or data.get("title") or "온체인 지표", 44) or "온체인 지표"
    lines = [x for x in (_clean_card(raw, 80) for raw in raw_lines) if x]
    takeaway = _clean_card(summary.get("takeaway") or "", 74) or "숫자보다 방향이 먼저입니다"
    facts = extract_facts(body, limit=4) if body else []
    numbers = _chart_numbers(body) or _chart_numbers(" ".join(lines))
    pair = _chart_pair(body) or _chart_pair(" ".join(lines))
    label = next((_clean_card(fact.get("label"), 20) for fact in facts if fact.get("label")), "")
    note = next((_clean_card(fact.get("qualifier"), 26) for fact in facts if fact.get("qualifier")), "")
    if not note:
        # 본문·제목의 '~ 이후 최고/최저' 는 카드의 기준선이 된다.
        for source in (data.get("title") or "", body[:600], " ".join(raw_lines)):
            note = _clean_card(_qualifier(str(source)), 26)
            if note:
                break
    sentiment = _sentiment(body)
    values = (market or {}).get("values") if isinstance(market, dict) else None
    values = values if isinstance(values, dict) else (market or {})
    fng = values.get("fng") if isinstance(values, dict) else None
    if len(lines) < 2:
        market_line = _clean_card(_market_line(market), 40)
        if market_line and market_line not in lines:
            lines.append(market_line)

    spec: dict = {
        "title": title, "lines": lines[:3], "takeaway": takeaway, "date": _card_date(data),
        "badge": CHART_BADGE,
        "kind": "trend", "label": label or "핵심 지표", "note": note,
        "value_text": "", "unit": "", "pct": None, "bars": [], "band": "", "scale": None,
        "direction": "down" if sentiment in ("loss", "inflow") else "up",
        "delta_text": "", "delta_word": "", "window": "", "color": _direction_color(sentiment),
    }

    # '27% 하락' 같은 변화율을 '27% 비중'으로 잘못 그리지 않도록 사실 분류를 바로잡는다.
    moves = _movement_pcts(body)
    facts = [dict(fact) for fact in facts]
    for fact in facts:
        pct_value = _pct_of(fact.get("value"))
        if (fact.get("kind") == "level" and pct_value is not None
                and round(pct_value, 2) in moves):
            fact["kind"] = "change"
            fact["value"] = f"{_kr_num(pct_value)}% {moves[round(pct_value, 2)]}"

    level_pcts = [fact for fact in facts
                  if fact.get("kind") == "level" and _pct_of(fact.get("value")) is not None
                  and str(fact.get("value") or "").rstrip().endswith("%")]
    change_pcts = [fact for fact in facts
                   if fact.get("kind") == "change" and _pct_of(fact.get("value")) is not None]

    level_number = next((number for number in numbers
                         if number["kind"] in ("pct", "usd", "btc", "count")), None)

    if pair:
        first, second = pair
        a_value, b_value = float(first["value"]), float(second["value"])
        if a_value or b_value:
            negative = a_value < 0 or b_value < 0
            improving = abs(b_value) <= abs(a_value) if negative else b_value >= a_value
            change = (abs(b_value) / abs(a_value) - 1.0) * 100 if a_value else 0.0
            word = ("축소" if improving else "확대") if negative else ("증가" if improving else "감소")
            days = re.search(r"in\s+(?:just\s+|only\s+|about\s+)?(\d{1,3})\s+days?", body, re.I)
            window = f"{int(days.group(1))}일 만에" if days else ""
            spec.update({
                "kind": "compare",
                "label": label or "핵심 수치",
                "note": "",
                "bars": [{"text": _clean_measure(a_value, first["display"]), "value": a_value,
                          "date": _near_date(body, first) or "이전"},
                         {"text": _clean_measure(b_value, second["display"]), "value": b_value,
                          "date": _near_date(body, second) or "지금"}],
                "delta_text": f"{_kr_num(abs(round(change, 2)))}%",
                "delta_word": word, "window": window,
                "color": CHART_EMERALD if improving else CHART_CRIMSON,
            })
    elif level_pcts:
        fact = level_pcts[0]
        pct = _pct_of(fact.get("value")) or 0.0
        spec.update({"kind": "gauge", "pct": max(0.0, min(100.0, pct)),
                     "value_text": f"{_kr_num(pct)}%",
                     "label": _clean_card(fact.get("label"), 20) or label or "비중",
                     "color": _direction_color(sentiment)})
    elif len(change_pcts) >= 2 and len({_clean_card(f.get("label"), 20) for f in change_pcts if f.get("label")}) >= 2:
        bars = []
        for fact in change_pcts[:3]:
            bars.append({"text": _clean_card(fact.get("label"), 16) or "지표",
                         "value": _pct_of(fact.get("value")) or 0.0,
                         "date": _clean_card(fact.get("value"), 16)})
        pct_axis = all("%" in str(bar.get("date") or "") for bar in bars)
        spec.update({"kind": "bars", "bars": bars, "label": "지표 비교", "note": "",
                     "scale": 100.0 if pct_axis else None})
    elif change_pcts:
        fact = change_pcts[0]
        pct = _pct_of(fact.get("value")) or 0.0
        value_text = _clean_card(fact.get("value"), 18)
        word = next((w for w in ("하락", "감소", "축소", "상승", "증가", "확대", "개선") if w in value_text), "")
        down = word in ("하락", "감소", "축소")
        spec.update({"kind": "trend", "value_text": f"{_kr_num(pct)}%", "unit": word or "변화",
                     "pct": pct, "direction": "down" if down else "up",
                     "label": _clean_card(fact.get("label"), 20) or label or "변화율",
                     "color": CHART_CRIMSON if down else CHART_EMERALD})
    elif level_number is not None and (label or note):
        spec.update({"kind": "timeline",
                     "value_text": _clean_measure(level_number["value"], level_number["display"]),
                     "label": label or "핵심 수치", "note": note,
                     "direction": "down" if sentiment in ("loss", "inflow") else "up"})
    elif isinstance(fng, (int, float)):
        band_label, band_color = _fng_band(float(fng))
        spec.update({"kind": "meter", "value_text": f"{int(round(float(fng)))}",
                     "pct": max(0.0, min(100.0, float(fng))), "label": "공포탐욕지수",
                     "band": band_label, "color": band_color})
    elif level_number is not None or numbers:
        first = level_number or numbers[0]
        spec.update({"kind": "timeline",
                     "value_text": _clean_measure(first["value"], first["display"]),
                     "label": label or "핵심 수치", "note": note})
    return spec


def chart_strings(spec: dict) -> list[str]:
    """카드에 실제로 그려지는 모든 문구 — 출처 0건 검사용."""
    out = [spec.get("badge") or "", spec.get("title") or "", spec.get("takeaway") or "",
           spec.get("date") or "", spec.get("label") or "", spec.get("note") or "",
           spec.get("value_text") or "", spec.get("unit") or "", spec.get("delta_text") or "",
           spec.get("delta_word") or "", spec.get("band") or ""]
    out += [str(x) for x in spec.get("lines") or []]
    for bar in spec.get("bars") or []:
        out += [str(bar.get("text") or ""), str(bar.get("date") or "")]
    return [x for x in out if str(x).strip()]


# --------------------------------------------------------------------------- 카드 그리기
def _chart_backdrop():
    """남색 바탕 + 오른쪽 위 금빛 광원 — 카드마다 같은 결."""
    from PIL import Image, ImageDraw

    img = Image.new("RGB", (CHART_SIZE, CHART_SIZE), CHART_BG)
    draw = ImageDraw.Draw(img)
    for y in range(CHART_SIZE):
        t = y / (CHART_SIZE - 1)
        draw.line([(0, y), (CHART_SIZE, y)],
                  fill=(int(11 - 4 * t), int(16 - 5 * t), int(27 - 9 * t)))
    glow = Image.new("RGB", (CHART_SIZE, CHART_SIZE), (0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    for step in range(18, 0, -1):
        radius = int(640 * step / 18)
        amount = int(30 * (1 - step / 18))
        gdraw.ellipse([CHART_SIZE - 120 - radius, -260 - radius,
                       CHART_SIZE - 120 + radius, -260 + radius],
                      fill=(amount, int(amount * 0.78), int(amount * 0.28)))
    return Image.blend(img, glow, 0.55)


def _draw_header(draw, spec: dict, x0: int, x1: int) -> None:
    _diamond(draw, (x0 + 7, 71), 8, CHART_GOLD)
    end = _tracked(draw, (x0 + 28, 57), "CLAREDEX", _chart_font(21), CHART_CREAM, tracking=4)
    draw.text((end + 14, 62), "ON-CHAIN BRIEF", font=_chart_font(16), fill=CHART_MUTED)
    draw.text((x1, 60), spec.get("date") or "", font=_chart_font(17), fill=CHART_MUTED, anchor="ra")


def _draw_title(draw, spec: dict, x0: int, x1: int, top: int) -> int:
    """제목(최대 2줄) → 금색 룰. 다음 y 를 돌려준다."""
    width = x1 - x0
    size = 54
    lines: list[str] = []
    while size >= 38:
        font = _chart_font(size)
        lines = _wrap_chart(draw, spec.get("title") or "", font, width, 2)
        if len(lines) <= 2 and max((draw.textlength(line, font=font) for line in lines), default=0) <= width:
            break
        size -= 3
    font = _chart_font(size)
    y = top
    for line in lines:
        _bold_text(draw, (x0, y), line, font, CHART_CREAM, weight=1)
        y += int(size * 1.24)
    draw.rounded_rectangle([x0, y + 12, x0 + 56, y + 16], radius=2, fill=CHART_GOLD)
    return y + 46


def _draw_panel(draw, spec: dict, box: tuple[int, int, int, int]) -> None:
    """가운데 패널 — 종류별 그림(gauge/compare/trend/bars/meter/timeline)."""
    x0, y0, x1, y1 = box
    draw.rounded_rectangle([x0, y0, x1, y1], radius=26, fill=CHART_PANEL,
                           outline=CHART_PANEL_EDGE, width=1)
    px0, py0, px1, py1 = x0 + 34, y0 + 28, x1 - 34, y1 - 26
    kind = spec.get("kind") or "trend"
    color = spec.get("color") or CHART_GOLD

    # 라벨 줄
    draw.rounded_rectangle([px0, py0 + 3, px0 + 4, py0 + 21], radius=2, fill=CHART_GOLD)
    draw.text((px0 + 14, py0), spec.get("label") or "", font=_chart_font(21), fill=CHART_MUTED)
    note = spec.get("note") or ""
    if note and kind != "timeline":
        note_font = _chart_font(18)
        draw.text((px1, py0 + 3), note, font=note_font, fill=_mix(CHART_CREAM, CHART_PANEL, 0.55),
                  anchor="ra")

    if kind == "gauge":
        _draw_gauge(draw, spec, px0, py0, px1, py1, color)
    elif kind == "compare":
        _draw_compare(draw, spec, px0, py0, px1, py1, color)
    elif kind == "bars":
        _draw_bars(draw, spec, px0, py0, px1, py1, color)
    elif kind == "meter":
        _draw_meter(draw, spec, px0, py0, px1, py1, color)
    elif kind == "timeline":
        _draw_timeline(draw, spec, px0, py0, px1, py1, color)
    else:
        _draw_trend(draw, spec, px0, py0, px1, py1, color)


def _draw_gauge(draw, spec: dict, px0: int, py0: int, px1: int, py1: int, color: str) -> None:
    """0~100 비중 — 큰 숫자 + 눈금이 있는 가로 게이지(50% 기준선)."""
    pct = max(0.0, min(100.0, float(spec.get("pct") or 0.0)))
    top = py0 + max(26, int((py1 - py0 - 260) * 0.45))
    _bold_text(draw, (px0, top), spec.get("value_text") or "", _chart_font(84), CHART_GOLD,
               weight=2)
    track_y = top + 168
    track_h = 34
    draw.rounded_rectangle([px0, track_y, px1, track_y + track_h], radius=track_h // 2,
                           fill=CHART_TRACK)
    fill_w = int((px1 - px0) * pct / 100.0)
    if fill_w > 0:
        draw.rounded_rectangle([px0, track_y, px0 + max(track_h, fill_w), track_y + track_h],
                               radius=track_h // 2, fill=color)
    for index in range(11):
        x = px0 + int((px1 - px0) * index / 10)
        height = 12 if index % 5 == 0 else 7
        draw.line([(x, track_y - height - 6), (x, track_y - 6)],
                  fill=_mix(CHART_CREAM, CHART_PANEL, 0.7), width=1)
    mid = px0 + (px1 - px0) // 2
    _dashed(draw, (mid, track_y - 2), (mid, track_y + track_h + 2), CHART_BG, 3, 6, 5)
    for value, anchor in ((0, "la"), (50, "ma"), (100, "ra")):
        tx = px0 + int((px1 - px0) * value / 100.0)
        draw.text((tx, track_y + track_h + 14), f"{value}%", font=_chart_font(18),
                  fill=CHART_MUTED, anchor=anchor)


def _draw_compare(draw, spec: dict, px0: int, py0: int, px1: int, py1: int, color: str) -> None:
    """두 시점 비교 — 왼쪽에 변화율, 오른쪽에 같은 부호를 가진 두 막대."""
    delta_text = spec.get("delta_text") or ""
    _bold_text(draw, (px0, py0 + 32), delta_text, _chart_font(66), CHART_GOLD, weight=2)
    delta_w = draw.textlength(delta_text, font=_chart_font(66))
    _bold_text(draw, (px0 + delta_w + 14, py0 + 52), spec.get("delta_word") or "",
               _chart_font(28), spec.get("color") or CHART_GOLD, weight=1)
    draw.text((px0, py0 + 118), spec.get("window") or "두 시점 비교", font=_chart_font(18),
              fill=CHART_MUTED)

    bars = list(spec.get("bars") or [])[:2]
    if len(bars) < 2:
        return
    values = [float(bar.get("value") or 0.0) for bar in bars]
    max_abs = max((abs(value) for value in values), default=0.0) or 1.0
    left, right = px0 + 356, px1
    centers = [left + 78, right - 78]
    bar_w = 104
    area_top = py0 + 34
    area_bottom = py1 - 44
    draw.line([(left, area_bottom), (right, area_bottom)], fill=CHART_PANEL_EDGE, width=2)
    room = area_bottom - area_top - 40
    for index, (center, value) in enumerate(zip(centers, values)):
        height = max(12, int(room * abs(value) / max_abs))
        fill = color if index else _mix(CHART_CREAM, CHART_PANEL, 0.8)
        top = area_bottom - height
        draw.rounded_rectangle([center - bar_w // 2, top, center + bar_w // 2, area_bottom],
                               radius=12, fill=fill)
        draw.text((center, top - 12), bars[index].get("text") or "", font=_chart_font(21),
                  fill=CHART_CREAM, anchor="mb")
        draw.text((center, area_bottom + 12), bars[index].get("date") or "",
                  font=_chart_font(18), fill=CHART_MUTED, anchor="ma")


def _draw_bars(draw, spec: dict, px0: int, py0: int, px1: int, py1: int, color: str) -> None:
    """지표 2~3개 가로 막대 — 라벨·값과 함께."""
    bars = list(spec.get("bars") or [])[:3]
    if not bars:
        return
    values = [abs(float(bar.get("value") or 0.0)) for bar in bars]
    max_value = float(spec.get("scale") or max(values) or 1.0)
    label_w = 210
    top = py0 + 40
    row_h = int((py1 - top) / max(1, len(bars)))
    for index, bar in enumerate(bars):
        y = top + index * row_h
        draw.text((px0, y), bar.get("text") or "", font=_chart_font(20), fill=CHART_CREAM)
        draw.text((px1, y + 2), bar.get("date") or "", font=_chart_font(19), fill=CHART_GOLD,
                  anchor="ra")
        track_y = y + 34
        draw.rounded_rectangle([px0 + label_w, track_y, px1, track_y + 20], radius=10,
                               fill=CHART_TRACK)
        width = max(14, int((px1 - px0 - label_w) * values[index] / max_value))
        draw.rounded_rectangle([px0 + label_w, track_y, px0 + label_w + width, track_y + 20],
                               radius=10, fill=color if index == 0 else _mix(color, CHART_PANEL, 0.5))


def _draw_trend(draw, spec: dict, px0: int, py0: int, px1: int, py1: int, color: str) -> None:
    """변화율 — 큰 숫자 + 계단형 꺾은선으로 방향을 보여 준다."""
    value_text = spec.get("value_text") or ""
    _bold_text(draw, (px0, py0 + 32), value_text, _chart_font(74), CHART_GOLD, weight=2)
    value_w = draw.textlength(value_text, font=_chart_font(74))
    if spec.get("unit"):
        _bold_text(draw, (px0 + value_w + 14, py0 + 54), spec.get("unit") or "",
                   _chart_font(28), color, weight=1)
    down = (spec.get("direction") or "down") == "down"
    left, right = px0 + 320, px1 - 30
    top, bottom = py0 + 30, py1 - 52
    span = (bottom - top) * 0.8
    start_y = float(top) if down else float(bottom)
    step_x = (right - left) / 5
    step_y = (span / 5) * (1 if down else -1)
    points = [(left, int(start_y))]
    for step in range(1, 6):
        x = int(left + step_x * step)
        points.append((x, points[-1][1]))
        points.append((x, int(start_y + step_y * step)))
    draw.polygon(points + [(right, bottom), (left, bottom)],
                 fill=_mix(color, CHART_PANEL, 0.86))
    draw.line(points, fill=color, width=5, joint="curve")
    end_x, end_y = points[-1]
    draw.ellipse([end_x - 9, end_y - 9, end_x + 9, end_y + 9], fill=color)
    draw.text((left, bottom + 18), "시작", font=_chart_font(17), fill=CHART_MUTED)
    draw.text((right, bottom + 18), "지금", font=_chart_font(17), fill=CHART_GOLD, anchor="ra")


def _draw_meter(draw, spec: dict, px0: int, py0: int, px1: int, py1: int, color: str) -> None:
    """반원 게이지(공포탐욕·비율) — 5구간 호 + 바늘 + 큰 숫자."""
    import math

    height = py1 - py0
    radius = max(80, min(186, height - 112))
    cx = (px0 + px1) // 2
    cy = py0 + (height + radius) // 2
    lower = [0.0] + [band[0] for band in FNG_BANDS]
    box = [cx - radius, cy - radius, cx + radius, cy + radius]
    for index, (_limit, _label, band_color) in enumerate(FNG_BANDS):
        draw.arc(box, start=180 + lower[index] * 1.8, end=180 + lower[index + 1] * 1.8,
                 fill=_mix(band_color, CHART_PANEL, 0.62), width=30)
    pct = max(0.0, min(100.0, float(spec.get("pct") or 0.0)))
    for index, (limit, _label, band_color) in enumerate(FNG_BANDS):
        if pct <= limit:
            draw.arc(box, start=180 + lower[index] * 1.8, end=180 + limit * 1.8,
                     fill=band_color, width=30)
            break
    angle = math.radians(180 + pct * 1.8)
    needle = (cx + int((radius - 34) * math.cos(angle)), cy + int((radius - 34) * math.sin(angle)))
    draw.line([(cx, cy), needle], fill=CHART_GOLD, width=8)
    draw.ellipse([cx - 12, cy - 12, cx + 12, cy + 12], fill=CHART_GOLD)
    draw.ellipse([cx - 4, cy - 4, cx + 4, cy + 4], fill=CHART_PANEL)
    _bold_text(draw, (cx, cy - radius * 0.5), spec.get("value_text") or "", _chart_font(56),
               CHART_GOLD, weight=2, anchor="mm")
    draw.text((cx, cy - radius * 0.5 + 44), spec.get("band") or "", font=_chart_font(21),
              fill=color, anchor="mm")
    draw.text((cx - radius, cy + 24), "0", font=_chart_font(17), fill=CHART_MUTED, anchor="ma")
    draw.text((cx + radius, cy + 24), "100", font=_chart_font(17), fill=CHART_MUTED, anchor="ma")


def _draw_timeline(draw, spec: dict, px0: int, py0: int, px1: int, py1: int, color: str) -> None:
    """단일 수치 — 큰 숫자 + '지금'에 꽂힌 점선 타임라인."""
    height = py1 - py0
    top = py0 + max(24, (height - 170)) // 2
    _bold_text(draw, (px0, top), spec.get("value_text") or "", _chart_font(74), CHART_GOLD,
               weight=2)
    line_y = top + 132
    start_x = px0 + 12
    end_x = px1 - 18
    _dashed(draw, (start_x, line_y), (end_x - 16, line_y), _mix(CHART_CREAM, CHART_PANEL, 0.62),
            2, 9, 8)
    draw.ellipse([start_x - 7, line_y - 7, start_x + 7, line_y + 7],
                 fill=_mix(CHART_CREAM, CHART_PANEL, 0.45))
    draw.ellipse([end_x - 13, line_y - 13, end_x + 13, line_y + 13], fill=color)
    draw.ellipse([end_x - 5, line_y - 5, end_x + 5, line_y + 5], fill=CHART_PANEL)
    draw.text((start_x - 4, line_y + 20), spec.get("note") or "기준 시점",
              font=_chart_font(18), fill=CHART_MUTED)
    draw.text((end_x, line_y + 20), "지금", font=_chart_font(18), fill=CHART_GOLD, anchor="ra")


def _bullet_rows(draw, lines: list[str], width: int, max_rows: int = 4) -> list[str]:
    """불릿을 그리기 전에 줄 수를 먼저 센다 — 패널 높이를 정하는 데 쓴다."""
    rows: list[str] = []
    for line in list(lines)[:3]:
        if len(rows) >= max_rows:
            break
        wrapped = _wrap_chart(draw, line, _chart_font(26), width, 2)
        if len(rows) + len(wrapped) > max_rows:
            wrapped = wrapped[:max(1, max_rows - len(rows))]
        rows.extend(wrapped)
    return rows


def _draw_bullets(draw, rows: list[str], x0: int, top: int) -> int:
    y = top
    for row in rows:
        _diamond(draw, (x0 + 7, y + 15), 5, CHART_GOLD)
        draw.text((x0 + 26, y), row, font=_chart_font(26), fill=CHART_CREAM)
        y += 40
    return y


def _draw_takeaway(draw, text: str, x0: int, x1: int, top: int, height: int) -> None:
    draw.rounded_rectangle([x0, top, x1, top + height], radius=22,
                           fill=_mix(CHART_GOLD, CHART_BG, 0.94), outline=CHART_GOLD_DEEP, width=1)
    draw.rounded_rectangle([x0, top + 14, x0 + 5, top + height - 14], radius=2, fill=CHART_GOLD)
    font = _chart_font(27)
    lines = _wrap_chart(draw, "“" + (text or "") + "”", font, x1 - x0 - 76, 2)
    total = len(lines) * 34
    y = top + (height - total) // 2 - 2
    for line in lines:
        draw.text((x0 + 34, y), line, font=font, fill=CHART_CREAM)
        y += 34


def _draw_footer(draw, spec: dict, x0: int, x1: int) -> None:
    y = CHART_SIZE - 62
    draw.line([(x0, y - 22), (x1, y - 22)], fill=CHART_PANEL_EDGE, width=1)
    _tracked(draw, (x0, y), "CLAREDEX · ON-CHAIN BRIEF", _chart_font(16),
             _mix(CHART_GOLD, CHART_BG, 0.35), tracking=3)
    draw.text((x1, y - 1), "claredex.com", font=_chart_font(19), fill=CHART_GOLD, anchor="ra")


def render_insight_chart(insight: Insight | dict, summary: dict | None, out_path: str | Path,
                         market: dict | None = None) -> Path:
    """인사이트 하나 → 1080×1080 원본 인포그래픽 PNG. 원문 이미지는 쓰지 않는다."""
    from PIL import ImageDraw

    spec = insight_chart_spec(insight, summary, market)
    img = _chart_backdrop()
    draw = ImageDraw.Draw(img)

    x0, x1 = CHART_MARGIN, CHART_SIZE - CHART_MARGIN
    draw.rounded_rectangle([26, 26, CHART_SIZE - 27, CHART_SIZE - 27], radius=18,
                           outline="#1A2334", width=1)
    _draw_header(draw, spec, x0, x1)

    panel_top = _draw_title(draw, spec, x0, x1, 116)
    takeaway_h = 100
    takeaway_top = CHART_SIZE - 116 - takeaway_h

    # 불릿 줄 수를 먼저 세고, 남는 세로 공간은 그림(패널)이 가져간다 — 빈 자리를 남기지 않는다.
    rows = _bullet_rows(draw, spec.get("lines") or [], x1 - x0 - 34, 4)
    rows_h = len(rows) * 40
    spare = takeaway_top - 28 - panel_top - rows_h - 36
    preferred = {"gauge": 420, "compare": 430, "trend": 410, "bars": 340,
                 "meter": 410, "timeline": 380}.get(spec.get("kind"), 360)
    panel_h = max(260, min(preferred, spare))
    # 남는 세로 공간은 위아래로 조금씩 나눈다 — 아래만 비지 않게
    slack = spare - panel_h
    panel_top += max(0, min(56, slack // 3))
    panel_bottom = panel_top + panel_h
    gap = max(26, min(64, (takeaway_top - panel_bottom - rows_h) // 2))
    _draw_panel(draw, spec, (x0, panel_top, x1, panel_bottom))
    _draw_bullets(draw, rows, x0, panel_bottom + gap)
    _draw_takeaway(draw, spec.get("takeaway") or "", x0, x1, takeaway_top, takeaway_h)
    _draw_footer(draw, spec, x0, x1)

    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    img.save(target, "PNG", optimize=True)
    return target


def chart_path(insight: Insight, *, summary: dict | None = None, market: dict | None = None,
               dest_dir: Path | None = None) -> Path:
    """카드를 public/media/insights/<slug>.png 로 만들고 insight.image_path 에 남긴다."""
    folder = Path(dest_dir or media_dir())
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{_slug(insight)}.png"
    render_insight_chart(insight, summary or insight.summary, target, market)
    insight.image_path = str(target)
    return target


# --------------------------------------------------------------------------- 한국어 요약
_MONTHS = {"january": 1, "february": 2, "march": 3, "april": 4, "may": 5, "june": 6,
           "july": 7, "august": 8, "september": 9, "october": 10, "november": 11, "december": 12,
           "jan": 1, "feb": 2, "mar": 3, "apr": 4, "jun": 6, "jul": 7, "aug": 8, "sep": 9,
           "sept": 9, "oct": 10, "nov": 11, "dec": 12}

# (정규식, 한국어 지표명) — 앞에서부터 먼저 맞는 것을 쓴다
GLOSSARY: tuple[tuple[str, str], ...] = (
    (r"supply in loss", "손실 구간 물량"),
    (r"supply in profit", "이익 구간 물량"),
    (r"realized cap(?:italization)?", "실현 시총"),
    (r"realized price", "실현 가격"),
    (r"true market mean", "트루 마켓 평균가"),
    (r"active (?:supply )?cost basis", "활성 공급 원가"),
    (r"exchange whale ratio|whale ratio", "고래 거래 비중"),
    (r"exchange netflow|netflow", "거래소 순유입"),
    (r"open interest", "미결제약정"),
    (r"funding rate", "펀딩비"),
    (r"long/short ratio|long-short ratio", "롱숏 비율"),
    (r"long-term holders?", "장기 보유자"),
    (r"short-term holders?", "단기 보유자"),
    (r"stablecoin reserve|stablecoin", "스테이블코인 잔고"),
    (r"spot etf|etf flows?|etf", "ETF 자금"),
    (r"miner revenue|miners? revenue", "채굴자 수익"),
    (r"puell multiple", "푸엘 멀티플"),
    (r"spot cvd|cvd", "현물 CVD"),
    (r"net unrealized loss", "평가손실"),
    (r"extreme fear", "극단적 공포"),
    (r"exchange flows?", "거래소 입출금"),
    (r"sopr", "SOPR"),
    (r"mvrv", "MVRV"),
)

_NUMBER_RE = re.compile(
    r"(?<![A-Za-z0-9])(?P<sign>-|−)?\s?(?P<dollar>\$)?\s?(?P<num>\d[\d,]*(?:\.\d+)?)\s?"
    r"(?P<unit>%|percent|billion|million|bn|btc|days?|d\b|k\b|K\b|B\b)?", re.I)
_CHANGE_RE = re.compile(
    r"(?P<num>\d+(?:\.\d+)?)\s?%\s*(?P<kind>reduction|decrease|drop|decline|increase|growth|rise|expansion|improvement)",
    re.I)
_FROM_TO_RE = re.compile(r"from\s+(?P<a>[^,;]{1,24}?)\s+to\s+(?P<b>[^,;]{1,24})", re.I)
_CHANGE_KR = {"reduction": "축소", "decrease": "감소", "drop": "감소", "decline": "감소",
              "increase": "증가", "growth": "증가", "rise": "증가", "expansion": "확대",
              "improvement": "개선"}


def _kr_num(value: float) -> str:
    if value >= 10_000:
        return f"{value:,.0f}"
    if abs(value - round(value)) < 0.01:
        return f"{int(round(value)):,}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _kr_usd(value: float) -> str:
    sign = "-" if value < 0 else ""
    amount = abs(value)
    if amount >= 100_000_000:
        return f"{sign}{amount / 100_000_000:.1f}억 달러"
    if amount >= 10_000:
        return f"{sign}{amount / 10_000:,.0f}만 달러"
    return f"{sign}{amount:,.0f}달러"


def _format_token(match: re.Match) -> tuple[str, str]:
    """숫자 토큰 → (표시 문자열, 종류). 종류는 pct·usd·btc·count."""
    raw = match.group("num").replace(",", "")
    unit = (match.group("unit") or "").lower()
    sign = -1 if match.group("sign") else 1
    dollar = bool(match.group("dollar"))
    try:
        number = float(raw) * sign
    except ValueError:
        return "", ""
    if unit in ("%", "percent"):
        return f"{_kr_num(number)}%", "pct"
    if unit in ("k", "k\b"):
        scaled = number * 1000
        return (_kr_usd(scaled) if dollar else f"{_kr_num(scaled)}"), ("usd" if dollar else "count")
    if unit in ("billion", "bn", "b") or (dollar and abs(number) >= 1_000_000):
        scale = 1_000_000_000 if unit in ("billion", "bn", "b") else 1
        return _kr_usd(number * scale), "usd"
    if unit == "million":
        return _kr_usd(number * 1_000_000), "usd"
    if dollar:
        return _kr_usd(number), "usd"
    if unit.startswith("d"):
        return f"{_kr_num(number)}일", "days"
    if unit == "btc":
        return f"{_kr_num(number)} BTC", "btc"
    return _kr_num(number), "count"


def _format_value(match: re.Match) -> str:
    return _format_token(match)[0]


def _numbers_after(sentence: str, start: int, limit: int = 4,
                   max_distance: int = 30) -> list[tuple[str, str]]:
    """문장에서 라벨 뒤에 나오는 숫자들 — 단어 속 숫자(MA7d)·날짜·연도는 건너뛴다."""
    out: list[tuple[str, str]] = []
    month_re = re.compile(r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+$", re.I)
    for match in _NUMBER_RE.finditer(sentence, start):
        if out and match.start() - start > max_distance:
            break
        if not match.group("num"):
            continue
        raw = match.group("num").replace(",", "")
        before = sentence[max(0, match.start() - 14):match.start()]
        after = sentence[match.end():match.end() + 8]
        if month_re.search(before) or re.match(r"\s*,\s*\d{4}\b", after):
            continue
        if re.fullmatch(r"\d{4}", raw) and 1900 <= float(raw) <= 2100:
            continue
        value, kind = _format_token(match)
        if value:
            out.append((value, kind))
        if len(out) >= limit:
            break
    return out


def _format_period(text: str) -> str:
    """'the December 2018 capitulation — as BTC…' → '2018년 12월' (기간만 남긴다)."""
    value = _normalize_text(text)
    month_pattern = "|".join(sorted((re.escape(k) for k in _MONTHS), key=len, reverse=True))
    month = re.search(rf"\b({month_pattern})\.?\s+(\d{{4}})\b", value, re.I)
    if month:
        return f"{month.group(2)}년 {_MONTHS.get(month.group(1).lower(), 0)}월"
    year = re.search(r"\b(\d{4})\b", value)
    if year:
        return f"{year.group(1)}년"
    words = [w for w in re.findall(r"[A-Za-z가-힣]+", value) if len(w) > 2][:3]
    return " ".join(words)[:24]


def _qualifier(sentence: str) -> str:
    """'highest since December 2018' → '2018년 12월 이후 최고' 같은 꼬리말."""
    lowered = sentence.lower()
    highest = re.search(r"highest[^.]*?since\s+([^.;()—]+)", lowered)
    lowest = re.search(r"lowest[^.]*?since\s+([^.;()—]+)", lowered)
    if highest:
        return f"{_format_period(highest.group(1))} 이후 최고"
    if lowest:
        return f"{_format_period(lowest.group(1))} 이후 최저"
    peak = re.search(r"from\s+(?:its\s+)?([^.;()—]{3,30}?)\s+(?:high|peak|top)", lowered)
    if peak:
        return f"{_format_period(peak.group(1))} 고점 대비"
    either = re.search(r"since\s+([^.;()—]{4,30})", lowered)
    if either:
        return f"{_format_period(either.group(1))} 이후"
    drop = re.search(r"(?:down|fell|dropped|declined|slid|lower)\s+(?:by\s+)?(\d+(?:\.\d+)?)\s?%", lowered)
    if drop:
        return f"{_kr_num(float(drop.group(1)))}% 하락"
    rise = re.search(r"(?:up|rose|gained|higher|climbed|jumped)\s+(?:by\s+)?(\d+(?:\.\d+)?)\s?%", lowered)
    if rise:
        return f"{_kr_num(float(rise.group(1)))}% 상승"
    change = _CHANGE_RE.search(sentence)
    if change:
        return f"{_kr_num(float(change.group('num')))}% {_CHANGE_KR.get(change.group('kind').lower(), '변화')}"
    return ""


def _sentences(body: str) -> list[str]:
    flat = _normalize_text(body)
    parts = re.split(r"(?<=[.!?])\s+|\n+", flat)
    return [p.strip() for p in parts if len(p.strip()) > 12]


def _label_in(sentence: str) -> tuple[str, int]:
    """문장에서 가장 먼저 나오는 지표(한국어 이름, 위치)를 찾는다."""
    best: tuple[str, int] = ("", -1)
    for pattern, label in GLOSSARY:
        match = re.search(pattern, sentence, re.I)
        if not match:
            continue
        if best[1] == -1 or match.start() < best[1]:
            best = (label, match.start())
    return best


def _sentence_facts(sentence: str) -> list[dict]:
    """문장 하나 → 지표/숫자 사실 1~2개."""
    label, position = _label_in(sentence)
    out: list[dict] = []
    if label:
        numbers = _numbers_after(sentence, max(0, position))
        if numbers:
            value = numbers[0][0]
            pair = _FROM_TO_RE.search(sentence)
            if pair and len(numbers) >= 2:
                value = f"{numbers[0][0]} → {numbers[1][0]}"
            out.append({"label": label, "value": value, "kind": "level",
                        "qualifier": _qualifier(sentence)})
    change = _CHANGE_RE.search(sentence)
    if change:
        value = f"{_kr_num(float(change.group('num')))}% {_CHANGE_KR.get(change.group('kind').lower(), '변화')}"
        if not any(fact["value"] == value for fact in out):
            out.append({"label": label, "value": value, "kind": "change",
                        "qualifier": _qualifier(sentence)})
    if not out:
        move = re.search(r"(?:down|fell|dropped|declined|slid)\s+(?:by\s+|roughly\s+|about\s+)?(\d+(?:\.\d+)?)\s?%"
                         r"|(\d+(?:\.\d+)?)\s?%\s+(?:drop|decline|down|loss)", sentence, re.I)
        if move and not re.search(r"\d+%\s+of", sentence, re.I):
            value = f"{_kr_num(float(move.group(1) or move.group(2)))}% 하락"
            out.append({"label": "", "value": value, "kind": "change",
                        "qualifier": _qualifier(sentence)})
    return out


def extract_facts(body: str, limit: int = 3) -> list[dict]:
    """본문에서 (지표, 숫자, 꼬리말) 묶음을 뽑는다 — LLM 없이도 쓸 수 있는 최소한의 재료."""
    sentences = _sentences(body)
    facts: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    labels: set[str] = set()
    changes: set[str] = set()
    for index, sentence in enumerate(sentences):
        for fact in _sentence_facts(sentence):
            label, kind = fact["label"], fact["kind"]
            if not fact["value"]:
                continue
            if label and kind == "level" and label in labels:
                continue
            if label and kind == "change" and label in changes:
                continue
            key = (label, fact["value"], kind)
            if key in seen:
                continue
            seen.add(key)
            if label and kind == "level":
                labels.add(label)
            if label and kind == "change":
                changes.add(label)
            if not fact["qualifier"]:
                # 꼬리말은 다음 문장에 오는 경우가 많다("Its highest level since December 2018")
                for follow in sentences[index + 1:index + 3]:
                    qualifier = _qualifier(follow)
                    if qualifier:
                        fact = {**fact, "qualifier": qualifier}
                        break
            facts.append(fact)
        if len(facts) >= limit + 1:
            break
    # 지표 이름이 없는 숫자는 지표 붙은 사실이 하나도 없을 때만 쓴다
    if any(fact["label"] for fact in facts):
        facts = [fact for fact in facts if fact["label"]]
    else:
        facts = facts[:1]   # 지표 이름 없는 숫자는 하나만 — 맥락 없는 줄을 늘리지 않는다
    # 지표 이름이 없어도 '58% 하락' 같은 핵심 숫자 하나는 살린다
    if not facts:
        for sentence in sentences[:4]:
            numbers = _numbers_after(sentence, 0)
            share = next(((value, kind) for value, kind in numbers if kind == "pct"), None)
            if share:
                facts.append({"label": "", "value": share[0], "kind": "change",
                              "qualifier": _qualifier(sentence)})
                break
    return facts[:limit]


def _price_line(body: str) -> str:
    """가격 문장만 골라 'BTC 59,900달러 부근' — 금액·지표 숫자를 가격으로 오인하지 않는다."""
    found = ""
    for match in re.finditer(r"\$\s?(\d[\d,]*(?:\.\d+)?)\s?(k|K)?", body or ""):
        context = body[max(0, match.start() - 30):match.end() + 24].lower()
        if not re.search(r"btc|bitcoin", context):
            continue
        if not re.search(r"trades?|trading|price|closes?|closed|near|around|at\s+about", context):
            continue
        raw = match.group(1).replace(",", "")
        try:
            value = float(raw)
        except ValueError:
            continue
        if (match.group(2) or "").lower() == "k":
            value *= 1000
        if value < 1000:
            continue
        found = f"BTC {value:,.0f}달러 부근"   # 마지막(가장 최근) 가격을 쓴다
    return found


def _sentiment(body: str) -> str:
    text = (body or "").lower()
    if any(word in text for word in ("loss", "underwater", "drawdown", "capitulation", "sell-off",
                                     "selling", "pain", "fear")):
        return "loss"
    if any(word in text for word in ("inflow", "deposit", "reserve contraction", "sell pressure")):
        return "inflow"
    if any(word in text for word in ("outflow", "withdraw", "accumulat")):
        return "outflow"
    if any(word in text for word in ("growth", "improved", "recovery", "rise", "rally")):
        return "up"
    return "neutral"


_POV_LINES = {
    "loss": "내 계좌도 같이 물렸습니다",
    "inflow": "내 계좌만 조용합니다",
    "outflow": "내 계좌는 아직 안 팔았습니다",
    "up": "내 계좌는 아직입니다",
    "neutral": "내 계좌는 어디쯤일까",
}


def _takeaway(body: str, facts: Sequence[dict] | None = None) -> str:
    labels = " ".join(str(fact.get("label") or "") for fact in (facts or []))
    text = (body or "").lower()
    if "손실 구간 물량" in labels:
        if "exhaustion" in text or "bottom" in text:
            return "투매가 끝나가는 자리 — 반등 확인 전엔 성급한 판단은 금물"
        return "손실이 커질수록 매도 여력은 줄어듭니다"
    if "고래 거래 비중" in labels:
        return "큰손 움직임은 가격보다 한발 먼저 나타납니다"
    if "미결제약정" in labels:
        return "포지션이 쌓일수록 변동성이 커지는 구간입니다"
    if "ETF 자금" in labels:
        return "ETF 자금은 크기보다 방향과 지속성이 중요합니다"
    if "스테이블코인 잔고" in labels:
        return "대기 자금이 줄면 반등 연료도 같이 줄어듭니다"
    if "채굴자 수익" in labels:
        return "채굴자 수익이 눌리면 공급 압력이 따라옵니다"
    if "거래소 순유입" in labels or "거래소 입출금" in labels:
        return "거래소로 코인이 몰리면 단기 매도 압력이 커집니다"
    if "capitulation" in text or "exhaustion" in text:
        return "투매가 끝나가는 자리 — 반등 확인 전엔 성급한 판단은 금물"
    if "inflow" in text or "deposit" in text:
        return "거래소로 코인이 몰리면 단기 매도 압력이 커집니다"
    if "outflow" in text or "withdraw" in text:
        return "거래소에서 코인이 빠지면 매도 압력이 줄어드는 신호입니다"
    if "open interest" in text:
        return "포지션이 쌓일수록 변동성이 커지는 구간입니다"
    if "etf" in text:
        return "ETF 자금은 크기보다 방향과 지속성이 중요합니다"
    if "stablecoin" in text:
        return "대기 자금이 줄면 반등 연료도 같이 줄어듭니다"
    if "whale" in text:
        return "큰손 움직임은 가격보다 한발 먼저 나타납니다"
    if "miner" in text:
        return "채굴자 수익이 눌리면 공급 압력이 따라옵니다"
    return "숫자보다 방향이 먼저입니다"


def _title_from_facts(facts: Sequence[dict], body: str, title: str) -> str:
    if facts:
        change = next((fact for fact in facts if fact["kind"] == "change" and fact["label"]), None)
        first = change or facts[0]
        label = first["label"] or _asset_name(body) or "핵심 지표"
        return f"{label} {first['value']}"
    topic = _topic_title(body)
    if topic:
        return topic
    text = f"{title} {body}".lower()
    asset = _asset_name(body)
    drop = re.search(r"down\s+(?:roughly\s+)?(\d+(?:\.\d+)?)\s?%|(\d+(?:\.\d+)?)\s?%\s+(?:drop|decline|down)", text)
    if drop and asset:
        value = drop.group(1) or drop.group(2)
        return f"{asset} {_kr_num(float(value))}% 하락"
    if "underwater" in text or "loss" in text:
        return "비트코인 절반이 물속"
    if "bottom" in text:
        return "바닥 논쟁 다시 점화"
    if "etf" in text:
        return "ETF 자금 방향 전환"
    if "whale" in text:
        return "고래가 움직였다"
    if "stablecoin" in text:
        return "스테이블코인 잔고 변화"
    return "온체인 지표가 바뀌었습니다"


# 숫자 없이 문장으로만 온 노트를 위한 주제 사전 — 그대로 옮기지 않고 한국어 주제로만 쓴다
TOPIC_WORDS: tuple[tuple[str, str], ...] = (
    (r"inflation|cpi|pce", "인플레"),
    (r"bank failure|bank collapse", "은행 파산"),
    (r"tariffs?", "관세"),
    (r"rate (?:cut|hike)|fomc|fed", "금리"),
    (r"etf", "ETF"),
    (r"halving", "반감기"),
    (r"extreme fear|fear", "공포"),
    (r"liquidations?", "청산"),
    (r"ethereum|eth\b", "이더리움"),
    (r"altcoins?|altseason", "알트코인"),
    (r"stablecoin", "스테이블코인"),
    (r"institutions?|corporate treasury", "기관"),
)


def _topic_title(body: str) -> str:
    text = (body or "").lower()
    topics: list[str] = []
    for pattern, korean in TOPIC_WORDS:
        if re.search(pattern, text) and korean not in topics:
            topics.append(korean)
        if len(topics) >= 2:
            break
    if not topics:
        return ""
    return "·".join(topics) + " 한 주"


def _fear_days(body: str) -> str:
    match = re.search(r"(\d{1,3})\s+(?:straight\s+)?days?\s+in\s+(extreme\s+fear|fear|greed|extreme\s+greed)",
                      body or "", re.I)
    if not match:
        return ""
    word = re.sub(r"\s+", "", match.group(2).lower())
    korean = {"extremefear": "극단적 공포", "fear": "공포", "greed": "탐욕",
              "extremegreed": "극단적 탐욕"}.get(word, "공포")
    return f"{int(match.group(1))}일째 {korean}"


def _asset_name(body: str) -> str:
    """본문에 가장 많이 나오는 자산 이름(BTC/ETH/BNB/XRP/SOL)."""
    text = (body or "").lower()
    aliases = (("BTC", ("bitcoin", "btc")), ("ETH", ("ethereum", "eth")),
               ("BNB", ("bnb",)), ("XRP", ("xrp",)), ("SOL", ("solana", "sol")))
    best, score = "", 0
    for name, keys in aliases:
        count = sum(text.count(key) for key in keys)
        if count > score:
            best, score = name, count
    return best


def _market_line(market: dict | None) -> str:
    values = (market or {}).get("values") if isinstance(market, dict) else None
    values = values or market or {}
    parts: list[str] = []
    fng = values.get("fng")
    kimp = values.get("kimp_pct")
    if isinstance(fng, (int, float)):
        parts.append(f"공포탐욕 {int(fng)}")
    if isinstance(kimp, (int, float)):
        parts.append(f"김프 {kimp:+.2f}%")
    return " · ".join(parts)


def summarize(insight: Insight | dict, market: dict | None = None) -> dict:
    """한 인사이트 → 짧은 한국어 요약. LLM 키가 있으면 다듬고, 없으면 결정적 템플릿."""
    data = insight.as_dict() if isinstance(insight, Insight) else dict(insight or {})
    llm = _llm_summary(data, market)
    if llm:
        llm["engine"] = llm.get("engine") or "llm"
        return _finalize_summary(llm, data)
    facts = extract_facts(data.get("body") or "")
    body = data.get("body") or ""
    title_ko = _title_from_facts(facts, body, data.get("title") or "")
    lines: list[str] = []
    for fact in facts:
        base = f"{fact['label']} {fact['value']}".strip() if fact["label"] else fact["value"]
        if fact["qualifier"] and fact["qualifier"] not in base and fact["qualifier"] not in title_ko:
            base = f"{base} — {fact['qualifier']}"
        if base.startswith(title_ko):
            # 제목과 같은 말을 반복하지 않는다 — 꼬리말만 남겨 한 줄로
            rest = base[len(title_ko):].lstrip(" —").strip()
            base = f"{rest} 수준" if rest else ""
        if not base or base == title_ko:
            continue
        if any(base in line or fact["value"] in line for line in lines):
            continue
        lines.append(base)
    fear_days = _fear_days(body)
    if fear_days and not any("일째" in line for line in lines) and len(lines) < 3:
        lines.append(fear_days)
    price = _price_line(body)
    if price and not any("BTC" in line for line in lines) and len(lines) < 3:
        lines.append(price)
    if not lines:
        market_line = _market_line(market)
        lines.append(market_line or "오늘 숫자는 3초마다 바뀝니다")
    sentiment = _sentiment(body)
    qualifier = ""
    for fact in facts:
        if fact["qualifier"] and fact["qualifier"] not in title_ko and len(fact["qualifier"]) <= 24:
            qualifier = fact["qualifier"]
            break
    if not qualifier:
        qualifier = next((fact["value"] for fact in facts
                          if fact["label"] and len(fact["value"]) <= 18
                          and fact["value"] not in title_ko), "숫자가 먼저 말합니다")
    hook_lines = [title_ko, qualifier, _POV_LINES.get(sentiment, _POV_LINES["neutral"])]
    return _finalize_summary({
        "title": title_ko,
        "hook_lines": hook_lines,
        "lines": lines[:3],
        "takeaway": _takeaway(data.get("body") or "", facts),
        "engine": "template",
    }, data)


def _finalize_summary(summary: dict, data: dict) -> dict:
    """출처를 지우고 길이·모양을 맞춘다 — 어떤 경로(LLM·템플릿)로 만들어도 같은 규칙."""
    title = strip_source_mentions(str(summary.get("title") or ""))[:48] or "온체인 지표"
    hook_lines = [strip_source_mentions(str(x))[:28] for x in (summary.get("hook_lines") or []) if str(x).strip()]
    lines = [strip_source_mentions(str(x))[:96] for x in (summary.get("lines") or []) if str(x).strip()]
    takeaway = strip_source_mentions(str(summary.get("takeaway") or ""))[:90]
    if not hook_lines:
        hook_lines = [title]
    if not lines:
        lines = [title]
    if not takeaway:
        takeaway = _takeaway(data.get("body") or "")
    return {
        "title": title,
        "hook_lines": hook_lines[:3],
        "lines": lines[:3],
        "takeaway": takeaway,
        "engine": summary.get("engine") or "template",
        "insight_id": str(data.get("id") or ""),
    }


# --------------------------------------------------------------------------- LLM (선택)
LLM_PROMPT = (
    "너는 한국 코인 뉴스 계정의 카피라이터다. 아래 영어 온체인 분석을 한국어로 짧게 압축한다.\n"
    "규칙:\n"
    "- 출처·사이트명·작성자·핸들·링크를 절대 쓰지 않는다. 원문에 있어도 옮기지 않는다.\n"
    "- title: 20자 이내 한 줄 핵심.\n"
    "- hook_lines: 10~16자 3줄 (첫 줄은 title, 둘째 줄은 숫자·비교, 셋째 줄은 '내 계좌' 1인칭 한 줄).\n"
    "- lines: 데이터 2~3줄. 숫자는 원문 값 그대로(%·달러·BTC).\n"
    "- takeaway: 시장 해석 한 줄(투자 권유 금지).\n"
    'JSON 만 출력: {{"title": "...", "hook_lines": ["...","...","..."], "lines": ["...","..."], "takeaway": "..."}}\n\n'
    "제목: {title}\n본문:\n{body}"
)


def _llm_api_key() -> tuple[str, str]:
    anthropic = str(os.environ.get("ANTHROPIC_API_KEY", "")).strip()
    if anthropic:
        return "anthropic", anthropic
    gemini = str(os.environ.get("GEMINI_API_KEY", "")).strip()
    if gemini:
        return "gemini", gemini
    return "", ""


def _post_json(url: str, payload: dict, headers: dict, timeout: float = 40.0) -> dict:
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST",
                                     headers={"Content-Type": "application/json", **headers})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def _llm_summary(data: dict, market: dict | None = None) -> dict | None:
    provider, key = _llm_api_key()
    if not provider:
        return None
    prompt = LLM_PROMPT.format(title=(data.get("title") or "")[:300],
                               body=(data.get("body") or "")[:3500])
    try:
        if provider == "anthropic":
            model = str(os.environ.get("INSIGHTS_LLM_MODEL") or "claude-3-5-haiku-latest")
            response = _post_json(
                "https://api.anthropic.com/v1/messages",
                {"model": model, "max_tokens": 700, "temperature": 0.4,
                 "messages": [{"role": "user", "content": prompt}]},
                {"x-api-key": key, "anthropic-version": "2023-06-01"})
            blocks = response.get("content") or []
            text = "".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict))
        else:
            model = str(os.environ.get("INSIGHTS_LLM_MODEL") or "gemini-2.0-flash")
            response = _post_json(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
                f"?key={urllib.parse.quote(key)}",
                {"contents": [{"parts": [{"text": prompt}]}],
                 "generationConfig": {"temperature": 0.4, "maxOutputTokens": 700}},
                {})
            candidates = response.get("candidates") or []
            parts = ((candidates[0] or {}).get("content") or {}).get("parts") if candidates else []
            text = "".join(str(p.get("text") or "") for p in (parts or []) if isinstance(p, dict))
    except Exception as exc:  # noqa: BLE001 — LLM 이 죽어도 템플릿으로 계속
        log(f"LLM 요약 실패({provider}) — 템플릿 사용: {exc}")
        return None
    match = re.search(r"\{.*\}", text or "", re.S)
    if not match:
        return None
    try:
        parsed = json.loads(match.group(0))
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict) or not parsed.get("lines"):
        return None
    return {
        "title": str(parsed.get("title") or ""),
        "hook_lines": [str(x) for x in (parsed.get("hook_lines") or [])][:3],
        "lines": [str(x) for x in (parsed.get("lines") or [])][:3],
        "takeaway": str(parsed.get("takeaway") or ""),
        "engine": f"llm:{provider}",
    }


# --------------------------------------------------------------------------- 발행 문구
def _safe_line(text: str) -> str:
    return strip_source_mentions(str(text or "")).strip()


def _body_lines(summary: dict) -> list[str]:
    """제목과 같은 말을 반복하지 않는 본문 줄."""
    title = str(summary.get("title") or "")
    lines: list[str] = []
    for raw in (summary.get("lines") or [])[:3]:
        line = _safe_line(raw)
        if not line:
            continue
        if title and line.startswith(title):
            line = line[len(title):].lstrip(" —-").strip()
        if line and line != title and line not in lines:
            lines.append(line)
    return lines


def build_threads_text(summary: dict) -> str:
    """쓰레드 본문 — 제목·본문·한 줄 결론 뒤에 우리 링크는 **맨 마지막 한 번만**.

    본문에 섞인 claredex.com·브랜드 언급과 해시태그 줄의 중복 링크는 `utm.one_link` 가 걷어낸다.
    """
    lines = [summary["title"], ""] + _body_lines(summary)
    tail = [_safe_line(summary["takeaway"]), HASHTAGS]
    return utm.one_link(lines, utm.site_link("threads"), tail=tail, limit=TEXT_LIMIT_THREADS)


def build_telegram_caption(summary: dict) -> str:
    body = [f"📊 {summary['title']}", ""] + [f"• {line}" for line in _body_lines(summary)]
    tail = [_safe_line(summary["takeaway"])]
    return utm.one_link(body, utm.site_link("telegram"), tail=tail,
                        limit=CAPTION_LIMIT_TELEGRAM)


def prepare(insight: Insight, *, market: dict | None = None, chart: bool = True) -> Insight:
    """상세 보강 → 한국어 요약 → 우리가 그린 카드까지 한 번에."""
    enriched = enrich(insight)
    enriched.summary = summarize(enriched, market)
    # 예전에 내려받아 둔 원문 차트(.jpg)는 쓰지 않는다 — 카드(.png)가 없으면 새로 그린다.
    if chart and not str(enriched.image_path or "").lower().endswith(".png"):
        try:
            chart_path(enriched, summary=enriched.summary, market=market)
        except Exception as exc:  # noqa: BLE001
            log(f"카드 렌더 실패: {exc}")
    return enriched


# --------------------------------------------------------------------------- 중요도 선별
# "진짜 중요한 정보만" — 시장을 움직이는 키워드·구체 수치·극단 신호가 있어야 발행한다.
# 하나도 걸리지 않는 단순 소감·잡담은 점수가 모자라 그대로 걸러진다.
CORE_KEYWORDS: tuple[tuple[str, str], ...] = (
    (r"whale[s]?", "고래"),
    (r"고래", "고래"),
    (r"institution(?:s|al)?", "기관"),
    (r"기관", "기관"),
    (r"\betfs?\b", "ETF"),
    (r"exchang(?:e|es)", "거래소"),
    (r"거래소", "거래소"),
    (r"stablecoin[s]?", "스테이블코인"),
    (r"스테이블\s?코인", "스테이블코인"),
    (r"liquidat(?:ion|ions|ed|ing|e)", "청산"),
    (r"청산", "청산"),
    (r"\bloss(?:es)?\b|\bunderwater\b|\bcapitulat(?:e|ed|ion)\b", "손실 구간"),
    (r"손실", "손실 구간"),
    (r"\bsopr\b", "SOPR"),
    (r"\bmvrv\b", "MVRV"),
    (r"\blth\b|\blong[\s-]?term holders?\b", "장기 보유자(LTH)"),
    (r"\bsth\b|\bshort[\s-]?term holders?\b", "단기 보유자(STH)"),
    (r"\bfomc\b", "FOMC"),
    (r"\bfed\b|\bfederal reserve\b", "연준"),
    (r"연준", "연준"),
    (r"\b(?:rate cut|rate hike|interest rate)[s]?\b", "금리"),
    (r"금리", "금리"),
    (r"\bopen interest\b", "미결제약정"),
    (r"미결제약정", "미결제약정"),
    (r"\bfunding rates?\b", "펀딩비"),
    (r"\bnet ?flows?\b", "순유입·순유출"),
    (r"\breserves?\b", "보유량·준비금"),
    (r"\bminers?\b|\bmining\b", "채굴자"),
    (r"공포탐욕|\bfear (?:and|&) greed\b|\bextreme fear\b|\bgreed index\b", "공포탐욕"),
    (r"\binflation\b|인플레이션|물가|\bcpi\b", "물가·인플레이션"),
    (r"\btariffs?\b|관세", "관세"),
    (r"\brecession\b|침체", "침체"),
)

EXTREME_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"\brecord (?:high|low)\b|\ball[\s-]?time (?:high|low)\b", "역대 최고/최저"),
    (r"최고치|최저치|사상 최고|사상 최저|역대", "최고/최저"),
    (r"\b(?:highest|lowest) (?:level )?since\b", "이후 처음"),
    (r"이후 (?:처음|최고|최저)", "이후 처음"),
    (r"\bfor the first time\b", "이후 처음"),
    (r"\bsurg(?:e|ed|es|ing)\b|\bspik(?:e|ed|es|ing)\b|\bsoar(?:e|ed|es|ing)\b", "급증"),
    (r"\bplung(?:e|ed|es|ing)\b|\bcrash(?:ed|es|ing)?\b|\bcollaps(?:e|ed|es|ing)\b", "급감·붕괴"),
    (r"\bbreak(?:s|ing)? (?:above|below|through)\b|\bbreache[sd]?\b", "돌파"),
    (r"급증|급감|폭등|폭락|돌파|붕괴", "급변"),
)

_PCT_RE = re.compile(r"[-+]?\d+(?:\.\d+)?\s?%")
_MONEY_RE = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:k|m|b|bn|billion|million|trillion))?", re.I)
_QTY_RE = re.compile(r"\d[\d,]*(?:\.\d+)?\s?[kmb]?\s?(?:btc|eth)\b", re.I)


def _insight_text(insight: Insight | dict, summary: dict | None = None) -> str:
    title = str(getattr(insight, "title", "") or (insight.get("title") if isinstance(insight, dict) else "") or "")
    body = str(getattr(insight, "body", "") or (insight.get("body") if isinstance(insight, dict) else "") or "")
    text = f"{title}\n{body}"
    if summary:
        parts = [str(summary.get("title") or "")]
        parts += [str(x) for x in (summary.get("lines") or [])]
        parts += [str(x) for x in (summary.get("hook_lines") or [])]
        text += "\n" + "\n".join(parts)
    return text


def score_insight(insight: Insight | dict, summary: dict | None = None) -> tuple[int, list[str]]:
    """인사이트 한 건의 중요도 점수(0~10)와 그 근거.

    가점
      · 핵심 시장 키워드(고래·기관·ETF·거래소·스테이블코인·청산·손실·SOPR·MVRV·LTH/STH·
        연준·금리·FOMC·미결제약정·펀딩비·순유입·보유량·채굴자): 키워드 1개 +2, 최대 +4
      · 구체 수치(달러·BTC 수량·% 변화): 1개 +1, 2개 이상 +2 / |변동| 10% 이상이면 +2 더
      · 극단 신호(최고/최저·이후 처음·돌파·붕괴·급증/급감): +2
    감점
      · 본문이 MIN_BODY_CHARS(60자) 미만인 단순 소감·잡담: -2
    기준(min_score(), 기본 3점)에 못 미치면 발행하지 않는다.
    """
    text = _insight_text(insight, summary)
    low = text.lower()
    body = str(getattr(insight, "body", "") or (insight.get("body") if isinstance(insight, dict) else "") or "")
    score = 0
    reasons: list[str] = []

    keywords: list[str] = []
    for pattern, label in CORE_KEYWORDS:
        if label not in keywords and re.search(pattern, low):
            keywords.append(label)
    if keywords:
        points = min(2 * len(keywords), 4)
        score += points
        reasons.append(f"핵심 키워드 {len(keywords)}개({', '.join(keywords[:3])}) +{points}")

    values: set[str] = set()
    big_move = 0.0
    for match in _PCT_RE.finditer(text):
        values.add("pct:" + re.sub(r"\s", "", match.group(0)))
        try:
            big_move = max(big_move, abs(float(re.sub(r"[^\d.+-]", "", match.group(0)))))
        except ValueError:
            continue
    for match in _MONEY_RE.finditer(text):
        values.add("money:" + re.sub(r"\s", "", match.group(0).lower()))
    for match in _QTY_RE.finditer(text):
        values.add("qty:" + re.sub(r"\s", "", match.group(0).lower()))
    if values:
        points = 2 if len(values) >= 2 else 1
        score += points
        reasons.append(f"구체 수치 {len(values)}개 +{points}")
    if big_move >= 10:                     # 10% 이상 큰 폭 변동은 그 자체로 뉴스다
        score += 2
        reasons.append(f"{big_move:.2f}% 큰 폭 변동 +2")

    extremes: list[str] = []
    for pattern, label in EXTREME_PATTERNS:
        if label not in extremes and re.search(pattern, low):
            extremes.append(label)
    if extremes:
        score += 2
        reasons.append(f"극단 신호({', '.join(extremes[:2])}) +2")

    if len(re.sub(r"\s+", " ", body).strip()) < MIN_BODY_CHARS:
        score -= 2
        reasons.append("본문이 너무 짧음 -2")
    score = max(0, score)
    if not reasons:
        reasons.append("구체 수치·핵심 키워드 없음")
    return score, reasons


# --------------------------------------------------------------------------- 중복 상태
def load_seen(path: str | Path | None = None) -> dict:
    target = Path(path) if path else seen_file()
    state = {"version": 1, "ids": [], "last_check": None, "last_publish": None, "history": []}
    if target.exists():
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                state.update(raw)
        except (json.JSONDecodeError, OSError):
            pass
    if not isinstance(state.get("ids"), list):
        state["ids"] = []
    if not isinstance(state.get("history"), list):
        state["history"] = []
    return state


def save_seen(state: dict, path: str | Path | None = None) -> Path:
    target = Path(path) if path else seen_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    state["ids"] = list(dict.fromkeys(str(x) for x in state.get("ids") or []))[-SEEN_KEEP:]
    state["history"] = list(state.get("history") or [])[-30:]
    target.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


# --------------------------------------------------------------------------- 캐시
def load_cache(path: str | Path | None = None) -> list[Insight]:
    target = Path(path) if path else cache_file()
    if not target.exists():
        return []
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    items = raw.get("insights") if isinstance(raw, dict) else raw
    out: list[Insight] = []
    for entry in items or []:
        if isinstance(entry, dict) and entry.get("id"):
            out.append(Insight.from_dict(entry))
    return out


def save_cache(insights: Sequence[Insight], path: str | Path | None = None,
               now: datetime | None = None) -> Path:
    target = Path(path) if path else cache_file()
    target.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(insights, key=lambda item: item.published_at or "", reverse=True)[:MAX_KEEP]
    payload = {"version": 1, "updated_at": _kst_iso(now or config.now_kst()),
               "insights": [item.as_dict() for item in ordered]}
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def fetch_all(*, limit: int | None = None) -> tuple[list[Insight], list[str]]:
    """두 소스를 모두 확인하고 최신순으로 돌려준다. (인사이트, 오류 메시지)"""
    errors: list[str] = []
    items: list[Insight] = []
    for name, loader in (("notes", lambda: fetch_substack(limit)), ("quicktake", fetch_quicktake)):
        try:
            items.extend(loader())
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{name}: {exc}")
    unique: dict[str, Insight] = {}
    for item in items:
        if item.id and item.id not in unique:
            unique[item.id] = item
    ordered = sorted(unique.values(), key=lambda item: item.published_at or "", reverse=True)
    return ordered, errors


# --------------------------------------------------------------------------- 일일 상한·쿨다운
def sns_state_file() -> Path:
    """`sns_autopilot` 상태 파일 — 텔레그램·쓰레드를 합산해 세기 위해 같은 파일을 읽는다."""
    return Path(os.environ.get("SNS_AUTOPILOT_STATE_FILE") or
                config.DATA_DIR / "sns_autopilot_state.json")


def _load_json(path: str | Path) -> dict:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return raw if isinstance(raw, dict) else {}


def own_published_today(state: dict, now: datetime) -> list[datetime]:
    """`insights_collector` 자신이 오늘 올린 시각들."""
    day = now.date()
    stamps: list[datetime] = []
    for entry in state.get("history") or []:
        if not isinstance(entry, dict):
            continue
        stamp = parse_iso(entry.get("at"))
        if stamp is not None and stamp.date() == day:
            stamps.append(stamp)
    return stamps


def sns_published_today(now: datetime, state: dict | None = None) -> list[datetime]:
    """`sns_autopilot` 이 오늘 텔레그램·쓰레드에 올린 횟수(묶음 단위) — 두 채널 동시 발행은 1건."""
    state = _load_json(sns_state_file()) if state is None else state
    day = now.date()
    entries_today = 0
    stamps: list[datetime] = []
    for entry in state.get("history") or []:
        if not isinstance(entry, dict):
            continue
        stamp = parse_iso(entry.get("at"))
        if stamp is None or stamp.date() != day:
            continue
        entries_today += 1
        channels = entry.get("channels") or {}
        if channels.get("threads") == "published" or channels.get("telegram") == "published":
            stamps.append(stamp)
    if not entries_today and state.get("date") == day.isoformat():
        count = int(state.get("count") or 0)       # history 가 잘렸을 때의 보루
        stamp = parse_iso(state.get("last_post_at")) or now
        stamps = [stamp] * max(0, count)
    return stamps


def daily_publish_count(state: dict, now: datetime) -> int:
    """오늘 텔레그램·쓰레드에 나간 총 건수 — 인사이트 발행분 + autopilot 발행분."""
    return len(own_published_today(state, now)) + len(sns_published_today(now))


def last_publish_at(state: dict, now: datetime | None = None) -> datetime | None:
    """가장 최근 텔레그램·쓰레드 발행 시각(인사이트·autopilot 중 늦은 쪽) — 날짜 경계도 넘어간다."""
    stamps = [stamp for stamp in (parse_iso(state.get("last_publish")),
                                  parse_iso(_load_json(sns_state_file()).get("last_post_at"))) if stamp]
    if now is not None:
        stamps += own_published_today(state, now) + sns_published_today(now)
    return max(stamps) if stamps else None


def cooldown_left(state: dict, now: datetime) -> int:
    """마지막 발행 후 남은 쿨다운(초). 지났거나 발행 이력이 없으면 0."""
    last = last_publish_at(state, now)
    if last is None:
        return 0
    left = (last + timedelta(hours=cooldown_hours())) - now
    return max(0, int(left.total_seconds()))


# --------------------------------------------------------------------------- 발행
def _publishers() -> dict[str, Callable[..., dict]]:
    def telegram(text: str, photo_url: str | None = None) -> dict:
        import sns_autopilot

        return sns_autopilot.publish_telegram(text, photo_url=photo_url)

    def threads(text: str, image_url: str | None = None) -> dict:
        import sns_autopilot

        return sns_autopilot.publish_threads(text, image_url=image_url)

    return {"telegram": telegram, "threads": threads}


def check_and_publish(*, market: dict | None = None, now: datetime | None = None,
                      dry_run: bool = False, state_path: str | Path | None = None,
                      cache_path: str | Path | None = None,
                      publishers: dict[str, Callable[..., dict]] | None = None,
                      fetch: Callable[[], tuple[list[Insight], list[str]]] | None = None,
                      max_publish: int | None = None,
                      chart: bool = True, force: bool = False,
                      gate: dict | None = None) -> dict:
    """새 인사이트 중 **가장 중요한 1건**을 골라 텔레그램·쓰레드에 바로 올린다.

    collector.py 가 10~15분마다 부른다. 예외를 올리지 않는다.
    `gate`(sns_schedule.evaluate 결과)를 받으면 그 판정을 먼저 따릅니다 — 슬롯이 닫혔거나
    20시가 지났으면 수집도 하지 않고, 하루 상한·쿨다운은 게이트가 두 모듈 합산으로 봅니다.
    하루 상한(기본 2건, sns_autopilot 과 합산)과 최소 간격(4시간)을 지키고,
    중요도 점수(min_score(), 기본 3점) 미달인 글은 발행하지 않고 '본 것'으로만 남긴다.
    `force=True`(CLI `--force`)는 상한·쿨다운을 우회해 수동 점검에 쓴다.
    """
    now = now or config.now_kst()
    result: dict[str, Any] = {"ok": True, "checked": 0, "new": 0, "published": False,
                              "status": "idle", "reason": "", "summary": "", "dry_run": dry_run,
                              "ids": [], "channels": {}, "errors": [], "scores": []}
    try:
        if gate is not None and not force and not dry_run:
            result["gate"] = {"mode": gate.get("mode"), "reason": gate.get("reason")}
            if gate.get("mode") not in ("general", "breaking"):
                result.update({"status": "skipped", "reason": gate.get("reason") or "gate_closed",
                               "summary": f"발행 게이트: {gate.get('summary') or '지금은 발행 시간이 아님'}"})
                return result
        # 하루 상한·쿨다운 — 이미 찼으면 수집도 하지 않고 즉시 종료한다(네트워크·상태 변화 없음).
        existing = load_seen(state_path)
        result["today_count"] = daily_publish_count(existing, now)
        result["daily_limit"] = daily_limit()
        result["cooldown_left_s"] = cooldown_left(existing, now)
        if not force and not dry_run and gate is None:
            if result["today_count"] >= daily_limit():
                result.update({"status": "skipped", "reason": "daily_limit",
                               "summary": (f"오늘 이미 {result['today_count']}건 발행"
                                           f"(상한 {daily_limit()}건) — 더 올리지 않는다")})
                return result
            if result["cooldown_left_s"] > 0:
                result.update({"status": "skipped", "reason": "cooldown",
                               "summary": (f"쿨다운 {result['cooldown_left_s'] // 60}분 남음 "
                                           f"(최소 {cooldown_hours():g}시간 간격)")})
                return result

        items, errors = (fetch or fetch_all)()
        result["errors"] = list(errors)
        result["checked"] = len(items)
        if items:
            try:
                save_cache(items, cache_path, now)
            except OSError as exc:
                result["errors"].append(f"cache: {exc}")

        state = load_seen(state_path)
        known = set(str(x) for x in state.get("ids") or [])
        fresh_window = fresh_hours()
        unseen = [item for item in items if item.id not in known]
        stale = [item for item in unseen if item.age_hours(now) > fresh_window]
        candidates = [item for item in unseen if item.age_hours(now) <= fresh_window]
        result["new"] = len(candidates)
        result["ids"] = [item.id for item in candidates[:5]]

        # 오래된 미발행분은 조용히 '본 것'으로 처리해 밀린 숙제를 쏟아내지 않는다.
        if stale and not dry_run:
            state["ids"] = list(state.get("ids") or []) + [item.id for item in stale]
            state["last_check"] = _kst_iso(now)
            save_seen(state, state_path)

        if not candidates:
            if not dry_run:
                state["last_check"] = _kst_iso(now)
                save_seen(state, state_path)
            result.update({"status": "skipped", "reason": "no_new_insight",
                           "summary": f"새 인사이트 없음 ({result['checked']}건 확인)"})
            return result

        # 진짜 중요한 정보만 — 모든 후보를 점수화하고 그중 최상위 1건만 발행한다.
        threshold = min_score()
        evaluated: list[tuple[int, list[str], Insight]] = []
        for candidate in candidates:
            score, reasons = score_insight(candidate)
            evaluated.append((score, reasons, candidate))
        result["scores"] = [{"id": item.id, "score": score, "reasons": reasons}
                             for score, reasons, item in evaluated]
        qualified = [row for row in evaluated if row[0] >= threshold]
        qualified.sort(key=lambda row: (row[0], row[2].published_at or ""), reverse=True)
        low = [item.id for score, _, item in evaluated if score < threshold]
        result["ids"] = [item.id for _, _, item in qualified[:5]]
        result["low_importance"] = len(low)
        # 기준 미달 글은 '본 것'으로 기록해 매 실행마다 다시 평가·로그하지 않는다(상태 변화 없음 in dry_run).
        if low and not dry_run:
            state["ids"] = list(state.get("ids") or []) + low
            state["last_check"] = _kst_iso(now)
            save_seen(state, state_path)
        if not qualified:
            result.update({"status": "skipped", "reason": "low_importance",
                           "summary": (f"중요도 기준({threshold}점) 미달 {len(low)}건"
                                       " — 발행하지 않음")})
            return result

        limit = max_publish if max_publish is not None else max_publish_per_run()
        chosen = qualified[:max(1, limit)]
        prepared: list[Insight] = []
        for _, _, candidate in chosen:
            prepared.append(prepare(candidate, market=market, chart=chart))
        lead = prepared[0]
        result["score"] = chosen[0][0]
        result["reasons"] = chosen[0][1]
        summary = lead.summary or summarize(lead, market)
        # 같은 지표 키(공포탐욕·김프·청산·BTC 급등락 …)는 하루 한 번만 — 두 모듈 합산.
        if gate is not None and not force:
            try:
                import sns_schedule

                topic = sns_schedule.topic_of(summary.get("title"), summary.get("takeaway"),
                                              " ".join(summary.get("lines") or []))
                if topic and sns_schedule.topic_blocked(topic, now,
                                                        (gate or {}).get("state_file")):
                    handled = [item.id for _, _, item in chosen]
                    state = load_seen(state_path)
                    state["ids"] = list(state.get("ids") or []) + handled
                    state["last_check"] = _kst_iso(now)
                    save_seen(state, state_path)
                    result.update({"status": "skipped", "reason": "repeat_topic",
                                   "summary": (f"오늘 같은 지표({topic})를 이미 발행 — "
                                               "다음 소식으로 넘긴다")})
                    return result
            except Exception as exc:  # noqa: BLE001 — 중복 판정 실패가 발행을 막지 않게
                log(f"지표 중복 판정 실패: {exc}")
        threads_text = build_threads_text(summary)
        telegram_text = build_telegram_caption(summary)
        leaks = source_leaks(threads_text) + source_leaks(telegram_text) + source_leaks(
            "\n".join(summary.get("hook_lines") or []) + "\n" + summary.get("title", ""))
        result["texts"] = {"threads": threads_text, "telegram": telegram_text,
                           "title": summary.get("title"), "lines": summary.get("lines"),
                           "takeaway": summary.get("takeaway"), "engine": summary.get("engine"),
                           "hook_lines": summary.get("hook_lines")}
        result["image_url"] = media_url(lead.image_path) if lead.image_path else ""
        result["insight"] = {"id": lead.id, "source": lead.source, "published_at": lead.published_at,
                             "title": lead.title[:120], "score": chosen[0][0],
                             "reasons": chosen[0][1]}
        # 같은 슬롯에서 인스타 릴스를 이어 올릴 수 있게 준비된 인사이트를 넘긴다.
        result["prepared"] = lead.as_dict()
        if leaks:
            result.update({"ok": False, "status": "blocked", "reason": "source_leak",
                           "summary": f"출처 표기 감지로 발행 중단: {', '.join(leaks[:4])}"})
            log(result["summary"])
            return result
        if dry_run:
            result.update({"status": "dry_run", "summary": "dry-run — 발행 문구만 확인"})
            return result

        handlers = dict(_publishers())
        handlers.update(publishers or {})
        channels: dict[str, dict] = {}
        photo_url = result["image_url"] or None
        try:
            channels["telegram"] = handlers["telegram"](telegram_text, photo_url)
        except TypeError:  # 사진 인자를 모르는 대체 구현(테스트·구버전)
            channels["telegram"] = handlers["telegram"](telegram_text)
        except Exception as exc:  # noqa: BLE001
            channels["telegram"] = {"ok": False, "status": "error", "error": str(exc)}
        try:
            channels["threads"] = handlers["threads"](threads_text, photo_url)
        except TypeError:
            channels["threads"] = handlers["threads"](threads_text)
        except Exception as exc:  # noqa: BLE001
            channels["threads"] = {"ok": False, "status": "error", "error": str(exc)}
        result["channels"] = {name: {k: value.get(k) for k in
                                     ("ok", "status", "reason", "error", "photo", "missing")}
                              for name, value in channels.items()}
        published = any(info.get("ok") for info in channels.values())
        skipped_only = all(info.get("status") == "skipped" for info in channels.values())
        # 아무 채널도 설정되지 않았으면 상태를 소모하지 않고 조용히 종료한다(다음 실행에 재시도).
        if skipped_only and not published:
            missing = sorted({name for info in channels.values() for name in (info.get("missing") or [])})
            result.update({"status": "skipped", "reason": "no_credentials", "missing": missing,
                           "summary": "발행 채널 자격증명 없음 — " + ", ".join(missing)})
            return result
        # 어느 채널이든 올라갔으면 같은 실행에서 처리한 후보를 모두 '본 것'으로 남긴다.
        handled = [item.id for _, _, item in chosen]
        state = load_seen(state_path)
        state["ids"] = list(state.get("ids") or []) + handled
        state["last_check"] = _kst_iso(now)
        if published:
            state["last_publish"] = _kst_iso(now)
            state["history"] = (list(state.get("history") or []) + [{
                "at": _kst_iso(now), "id": lead.id, "source": lead.source,
                "title": summary.get("title"),
                "channels": {name: info.get("status") for name, info in result["channels"].items()},
                "image": bool(photo_url),
            }])[-30:]
        save_seen(state, state_path)
        result.update({
            "published": published,
            "status": "published" if published else "failed",
            "reason": "" if published else "channels_failed",
            "summary": (f"{summary.get('title')} · "
                        + " · ".join(f"{name} {info.get('status')}"
                                     for name, info in result["channels"].items())
                        + f" · 중요도 {chosen[0][0]}점"),
        })
        return result
    except Exception as exc:  # noqa: BLE001 — 자동화가 수집·서버를 멈추지 않게
        log(f"인사이트 처리 예외: {exc}")
        result.update({"ok": False, "status": "error", "reason": "exception", "error": str(exc),
                       "summary": f"예외로 중단: {exc}"})
        return result


# --------------------------------------------------------------------------- 릴스 재료
def freshest_for_reels(*, recent_ids: Sequence[str] | None = None,
                       cache_path: str | Path | None = None,
                       fetch: bool = False, market: dict | None = None,
                       chart: bool = True) -> dict | None:
    """릴스에 쓸 가장 신선한 인사이트 — 최근 릴스에 쓴 ID 는 피한다."""
    recent = {str(x) for x in (recent_ids or [])}
    items = load_cache(cache_path)
    if not items and fetch:
        items, _ = fetch_all(limit=8)
    for item in sorted(items, key=lambda entry: entry.published_at or "", reverse=True):
        if item.id in recent:
            continue
        if item.age_hours() > fresh_hours() * 3:   # 너무 오래된 재료는 릴스에 쓰지 않는다
            continue
        try:
            prepared = prepare(item, market=market, chart=chart)
        except Exception as exc:  # noqa: BLE001
            log(f"릴스 재료 준비 실패: {exc}")
            continue
        return prepared.as_dict()
    return None


# --------------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="온체인 인사이트 수집·발행")
    parser.add_argument("action", nargs="?", default="check",
                        choices=["check", "fetch", "publish", "status"])
    parser.add_argument("--json", action="store_true", help="결과를 JSON 으로 출력")
    parser.add_argument("--dry-run", action="store_true", help="발행 문구만 만들고 네트워크 발행 없음")
    parser.add_argument("--force", action="store_true",
                        help="하루 상한·쿨다운을 무시하고 발행(수동 점검용)")
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args(argv)

    if args.action == "fetch":
        items, errors = fetch_all(limit=args.limit)
        payload = {"count": len(items), "errors": errors,
                   "items": [{"id": i.id, "source": i.source, "published_at": i.published_at,
                              "title": i.title, "chart": bool(i.image_path),
                              "body": i.body[:200]} for i in items[:12]]}
        print(json.dumps(payload, ensure_ascii=False, indent=2) if args.json else
              "\n".join(f"{i.published_at} [{i.source}] {i.title[:70]}" for i in items[:12]))
        return 0 if items else 1

    if args.action == "status":
        state = load_seen()
        cached = load_cache()
        print(json.dumps({"seen": len(state.get("ids") or []),
                          "last_check": state.get("last_check"),
                          "last_publish": state.get("last_publish"),
                          "cache": len(cached),
                          "history": state.get("history")[-3:]}, ensure_ascii=False, indent=2))
        return 0

    market: dict = {}
    try:
        import sns_studio

        market = sns_studio.market_snapshot("live" if not args.dry_run else "cache")
    except Exception:  # noqa: BLE001
        market = {}
    result = check_and_publish(market=market, dry_run=args.dry_run or args.action == "check",
                               force=args.force)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        print(result.get("summary") or result.get("reason"))
        texts = result.get("texts") or {}
        if texts:
            print("\n--- 쓰레드 ---\n" + str(texts.get("threads")))
            print("\n--- 텔레그램 ---\n" + str(texts.get("telegram")))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
