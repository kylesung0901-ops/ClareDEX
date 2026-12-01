"""클레어덱스 온체인 인사이트 — 2개 소스 자동 수집 → 텔레그램·쓰레드 즉시 발행 + 릴스 재료.

사용자 요구(2026-12-01): "이 2개 사이트에서 매일매일 새로운 소식이 나와. 그 내용으로 진행해야 돼"
  1) `https://adlerinsight.substack.com/notes`      → `/api/v1/notes` JSON (차트 이미지 포함)
  2) `https://cryptoquant.com/ko/insights/quicktake` → 목록 HTML + 상세 페이지(og:image = 차트)

원칙
  - **출처는 밝히지 않는다.** 사이트·작성자·핸들·링크를 발행 문구에 절대 남기지 않는다
    (`strip_source_mentions` / `source_leaks`). 남으면 발행하지 않고 그 사실을 기록한다.
  - **짧고 핵심만.** 제목 1줄 + 데이터 2~3줄 + 시장 한 줄. ANTHROPIC_API_KEY·GEMINI_API_KEY 가
    있으면 LLM 으로 다듬고, 없으면 숫자·지표를 뽑아 한국어 템플릿으로 만든다(오프라인 동작).
  - **중복 금지.** `data/insights_seen.json` 의 ID 로 한 번만. 한 실행에서 최대 1건.
  - **실패해도 수집을 멈추지 않는다.** 모든 예외는 결과 dict 로 돌려준다.

CLI
    python3 insights_collector.py check            # 수집·중복 확인만 (발행 없음)
    python3 insights_collector.py fetch --json     # 두 소스에서 지금 무엇이 보이는지
    python3 insights_collector.py publish --dry-run # 발행 문구 미리보기(네트워크·상태 변경 없음)
    python3 insights_collector.py publish          # 새 인사이트 1건 텔레그램·쓰레드 발행
"""
from __future__ import annotations

import argparse
import hashlib
import html as html_lib
import http.cookiejar
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Sequence

import config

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
MAX_KEEP = 40                     # 캐시·중복 목록에 남기는 개수
SEEN_KEEP = 400
TEXT_LIMIT_THREADS = 470          # 쓰레드 500자 상한 — 여유 30자
CAPTION_LIMIT_TELEGRAM = 1000     # sendPhoto 캡션 1024자 상한 — 여유 24자
IMAGE_MAX_WIDTH = 1600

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
    image_url: str = ""
    image_path: str = ""
    summary: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "id": self.id, "source": self.source, "title": self.title, "body": self.body,
            "published_at": self.published_at, "url": self.url, "image_url": self.image_url,
            "image_path": self.image_path, "summary": self.summary,
        }

    @classmethod
    def from_dict(cls, raw: dict) -> "Insight":
        return cls(
            id=str(raw.get("id") or ""), source=str(raw.get("source") or ""),
            title=str(raw.get("title") or ""), body=str(raw.get("body") or ""),
            published_at=str(raw.get("published_at") or ""), url=str(raw.get("url") or ""),
            image_url=str(raw.get("image_url") or ""), image_path=str(raw.get("image_path") or ""),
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
        image = ""
        for attachment in comment.get("attachments") or []:
            if not isinstance(attachment, dict):
                continue
            if attachment.get("type") == "image" and attachment.get("imageUrl"):
                image = str(attachment["imageUrl"])
                break
        if not image:
            for attachment in comment.get("attachments") or []:
                if isinstance(attachment, dict) and attachment.get("type") == "post":
                    post = attachment.get("post") or {}
                    image = str(post.get("cover_image") or "")
                    if image:
                        break
        raw_id = str(comment.get("id") or item.get("entity_key") or "")
        if not raw_id:
            continue
        stamp = parse_iso(str(comment.get("date") or "")) or parse_iso(
            str((item.get("context") or {}).get("timestamp") or ""))
        out.append(Insight(id=_insight_id("n", raw_id), source="notes", title=_first_sentence(body),
                           body=body, published_at=_kst_iso(stamp), image_url=image))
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
        image = ""
        enclosure = item.find("enclosure")
        if enclosure is not None and enclosure.get("url"):
            image = str(enclosure.get("url"))
        if not image:
            match = re.search(r'<img[^>]+src="([^"]+)"', content, re.I) or \
                re.search(r'<img[^>]+src="([^"]+)"', description, re.I)
            if match:
                image = html_lib.unescape(match.group(1))
        stamp = parse_iso(item.findtext("pubDate") or "")
        key = link or title
        out.append(Insight(id=_insight_id("f", key), source="feed", title=title[:150],
                           body=body, published_at=_kst_iso(stamp), image_url=image))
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
    """상세 페이지에서 본문 전체와 차트 이미지(og:image)를 채운다. 실패하면 원본 그대로."""
    if insight.source.startswith("notes") or insight.source == "feed":
        return insight
    html = _detail_html(insight.url) if insight.url else ""
    if not html:
        return insight
    image = ""
    match = re.search(r'property="og:image"\s+content="([^"]+)"', html)
    if match:
        image = html_lib.unescape(match.group(1))
    if not image:
        match = re.search(r'https://img\.[^\s"\'<>]+\.(?:png|jpe?g|webp)', html)
        if match:
            image = match.group(0)
    article = re.search(r"<article[^>]*>(.*?)</article>", html, re.S)
    if article:
        paragraphs = re.findall(r'<p class="text-15r[^"]*"[^>]*>(.*?)</p>', article.group(1), re.S)
        text = "\n\n".join(_normalize_text(_strip_tags(p)) for p in paragraphs)
        if len(text) > len(insight.body):
            insight.body = text
    if image:
        insight.image_url = image
    return insight


def _slug(insight: Insight) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", insight.title.lower())[:32].strip("-") or "insight"
    return f"{base}-{insight.id}"


def download_image(insight: Insight, *, dest_dir: Path | None = None) -> Path | None:
    """차트 이미지를 public/media/insights 에 JPEG 로 내려받는다(공개 URL 로 그대로 쓴다)."""
    if not insight.image_url:
        return None
    dest_dir = Path(dest_dir or media_dir())
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = dest_dir / f"{_slug(insight)}.jpg"
    if target.is_file() and target.stat().st_size > 8_000:
        insight.image_path = str(target)
        return target
    try:
        raw = _http_get(insight.image_url, timeout=30,
                        headers={"Accept": "image/avif,image/webp,image/*,*/*;q=0.8",
                                 "Referer": insight.url or QUICKTAKE_URL})
    except Exception as exc:  # noqa: BLE001
        log(f"차트 이미지 내려받기 실패: {exc}")
        return None
    try:
        from PIL import Image

        with Image.open(io.BytesIO(raw)) as image:
            image = image.convert("RGB")
            width, height = image.size
            # 차트 하단에는 축 라벨·사이트 워터마크 띠가 붙는다 — 발행 이미지에서는 지운다.
            if height > 300 and width / max(1, height) > 1.1:
                image = image.crop((0, 0, width, int(height * 0.94)))
            width, height = image.size
            if width > IMAGE_MAX_WIDTH:
                height = max(1, int(height * IMAGE_MAX_WIDTH / width))
                image = image.resize((IMAGE_MAX_WIDTH, height), Image.LANCZOS)
            image.save(target, "JPEG", quality=88, optimize=True)
    except Exception as exc:  # noqa: BLE001
        log(f"차트 이미지 처리 실패: {exc}")
        return None
    if target.stat().st_size < 4_000:
        return None
    insight.image_path = str(target)
    return target


def media_url(path: str | Path) -> str:
    name = Path(path).name
    return f"{config.PUBLIC_BASE_URL.rstrip('/')}{MEDIA_URL_PREFIX}/{name}"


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
        lines.append(market_line or "숫자는 claredex.com에서 3초마다 갱신됩니다")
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
    lines = [summary["title"], ""] + _body_lines(summary)
    tail = ["", _safe_line(summary["takeaway"]), "", "claredex.com", HASHTAGS]
    text = "\n".join([x for x in lines + tail if x is not None]).strip()
    while len(text) > TEXT_LIMIT_THREADS and lines:
        lines = lines[:-1]
        text = "\n".join([x for x in lines + tail if x is not None]).strip()
    return text


def build_telegram_caption(summary: dict) -> str:
    body = [f"📊 {summary['title']}", ""]
    body += [f"• {line}" for line in _body_lines(summary)]
    body += ["", _safe_line(summary["takeaway"]), "", "claredex.com"]
    text = "\n".join(body).strip()
    if len(text) > CAPTION_LIMIT_TELEGRAM:
        text = text[:CAPTION_LIMIT_TELEGRAM].rstrip() + "…"
    return text


def prepare(insight: Insight, *, market: dict | None = None, download: bool = True) -> Insight:
    """상세 보강 → 차트 이미지 → 한국어 요약까지 한 번에."""
    enriched = enrich(insight)
    if download and not enriched.image_path:
        try:
            download_image(enriched)
        except Exception as exc:  # noqa: BLE001
            log(f"차트 준비 실패: {exc}")
    enriched.summary = summarize(enriched, market)
    return enriched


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
                      download: bool = True) -> dict:
    """새 인사이트 1건을 찾아 텔레그램·쓰레드에 바로 올린다(없으면 조용히 0건).

    collector.py 가 10~15분마다 부른다. 예외를 올리지 않는다.
    """
    now = now or config.now_kst()
    result: dict[str, Any] = {"ok": True, "checked": 0, "new": 0, "published": False,
                              "status": "idle", "reason": "", "summary": "", "dry_run": dry_run,
                              "ids": [], "channels": {}, "errors": []}
    try:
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

        limit = max_publish if max_publish is not None else max_publish_per_run()
        prepared: list[Insight] = []
        for candidate in candidates[:max(1, limit)]:
            prepared.append(prepare(candidate, market=market, download=download))
        lead = prepared[0]
        summary = lead.summary or summarize(lead, market)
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
                             "title": lead.title[:120]}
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
        handled = [item.id for item in candidates[:max(1, limit)]]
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
                                     for name, info in result["channels"].items())),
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
                       download: bool = True) -> dict | None:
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
            prepared = prepare(item, market=market, download=download)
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
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args(argv)

    if args.action == "fetch":
        items, errors = fetch_all(limit=args.limit)
        payload = {"count": len(items), "errors": errors,
                   "items": [{"id": i.id, "source": i.source, "published_at": i.published_at,
                              "title": i.title, "image": bool(i.image_url),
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
    result = check_and_publish(market=market, dry_run=args.dry_run or args.action == "check")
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
