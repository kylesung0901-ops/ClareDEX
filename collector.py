"""ClareDEX v2 실시간 수집기.

1차 공식·무료 소스만 사용한다.
  - 미 연준 보도자료 RSS          https://www.federalreserve.gov/feeds/press_all.xml
  - 미 SEC EDGAR submissions API  https://data.sec.gov/submissions/CIK##########.json
  - 업비트 시세                   https://api.upbit.com/v1/ticker
  - 바이낸스/Binance.US/Coinbase  (지역 차단 시 다음 소스로 자동 전환, 응답에 실제 소스 표기)
  - OKX 롱숏 계정 비율
  - 공포탐욕지수                  https://api.alternative.me/fng/
  - USD/KRW 일별 고시환율         https://open.er-api.com/v6/latest/USD
  - OpenDART / 한국은행 ECOS      .env 에 키가 있을 때만 동작

원칙: 원문에 없는 숫자를 만들지 않는다. 모든 글은 source_url 과 KST verified_at 을 남긴다.

추가 소스(2026-11-27)
  - 공식 거시·경제 RSS 4종: 한국은행 보도자료, 미 BEA, 미 노동부, 미 SEC 보도자료
    (content.RSS_SOURCES — 실측으로 HTTP 200·XML 파싱·최신 항목이 확인된 피드만 등록)
  - 시장 급변 속보: collect_market() 의 관측값이 기준선을 넘으면 그 자리에서 속보 글 생성
    (BTC/ETH 전일 종가 대비 ±3%, 김프 +3.0% 이상·-0.5% 이하, 공포탐욕 15 이하·75 이상)
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

import config

config.load_env()

import content  # noqa: E402
import db  # noqa: E402
import macro_results  # noqa: E402
import thumbnail  # noqa: E402

# 공포탐욕 직전 상태 — 매일 같은 구간에서 속보를 다시 올리지 않기 위한 기록(JSON 한 줄).
FNG_STATE_PATH = config.DATA_DIR / "fng_state.json"

# v89: 크론(collect.sh)과 어드민 '지금 수집 실행'이 겹치면 같은 수집을 두 번 돌려
#   상태 파일·시세 캐시가 서로를 덮어쓴다. 실행 중 표시(pid·시각)를 파일로 남겨 겹침을 막는다.
#   한 실행이 이보다 오래 걸리면 죽은 실행으로 보고 락을 회수한다(최대 단계 3 × 420초보다 길게).
COLLECT_LOCK_PATH = config.DATA_DIR / "collector.lock"
COLLECT_LOCK_STALE_SECONDS = 1800


def _pid_alive(pid: int) -> bool:
    """그 PID 가 아직 살아 있는가(권한이 없어도 존재하면 살아 있는 것으로 본다)."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _lock_is_stale(path: Path) -> bool:
    """남아 있는 실행 락을 회수해도 되는가.

    · 락을 쓴 프로세스가 살아 있지 않으면(=중간에 죽었으면) 바로 회수한다.
      (프로세스가 죽으면 같은 파일을 쓰는 어드민에는 ‘실행 중’만 남았다.)
    · PID 를 확인할 수 없을 때는 나이로 판단한다(최대 단계 3×420초보다 길게).
    """
    try:
        age = time.time() - path.stat().st_mtime
    except OSError:
        return True
    if age > COLLECT_LOCK_STALE_SECONDS:
        return True
    try:
        pid = int(json.loads(path.read_text(encoding="utf-8")).get("pid") or 0)
    except Exception:  # noqa: BLE001 — 내용이 이상한 락은 나이로만 판단한다
        return False
    if pid <= 0 or pid == os.getpid():
        return False
    return not _pid_alive(pid)


def acquire_run_lock() -> bool:
    """수집 실행 락 — 이미 다른 실행이 돌고 있으면 False.

    크론과 어드민이 동시에 부르면 한쪽만 수집한다. 남은 락이 오래된(죽은) 실행이면 회수한다.
    """
    CONFIG_DIR = COLLECT_LOCK_PATH.parent
    try:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        fd = os.open(str(COLLECT_LOCK_PATH), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
    except FileExistsError:
        if not _lock_is_stale(COLLECT_LOCK_PATH):
            return False
        try:
            COLLECT_LOCK_PATH.unlink()
        except OSError:
            return False
        try:
            fd = os.open(str(COLLECT_LOCK_PATH), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except OSError:
            return False
    except OSError:
        # 락 파일을 만들 수 없는 환경(읽기 전용 등)에서는 수집을 막지 않는다.
        return True
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps({"pid": os.getpid(), "started_at": config.iso_kst(),
                             "cwd": str(config.BASE_DIR)}, ensure_ascii=False))
    return True


def release_run_lock() -> None:
    try:
        COLLECT_LOCK_PATH.unlink()
    except OSError:
        pass


def run_lock_age() -> float | None:
    """지금 남아 있는 실행 락의 나이(초) — 없으면 None(어드민이 '실행 중 · 경과' 표시에 쓴다)."""
    try:
        return max(0.0, time.time() - COLLECT_LOCK_PATH.stat().st_mtime)
    except OSError:
        return None


class FetchError(RuntimeError):
    pass


def log(msg: str) -> None:
    print(msg, flush=True)


def http_get(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: int = config.HTTP_TIMEOUT,
    retries: int = 2,
) -> bytes:
    hdrs = {
        "User-Agent": config.HTTP_USER_AGENT,
        "Accept": "*/*",
        "Accept-Language": "en-US,en;q=0.9,ko;q=0.8",
    }
    hdrs.update(headers or {})
    last: Exception | None = None
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
                if resp.headers.get("Content-Encoding") == "gzip":
                    data = gzip.decompress(data)
                return data
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(1.2 * (attempt + 1))
                continue
            raise FetchError(f"HTTP {exc.code} {exc.reason}") from exc
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt < retries:
                time.sleep(1.0 * (attempt + 1))
                continue
    raise FetchError(str(last))


def http_json(url: str, headers: dict[str, str] | None = None, timeout: int = config.HTTP_TIMEOUT) -> object:
    raw = http_get(url, headers=headers, timeout=timeout)
    return json.loads(raw.decode("utf-8-sig"))


def decode_html(raw: bytes) -> str:
    """HTML 바이트를 문서가 선언한 문자셋으로 읽는다.

    DART 공시 원문은 같은 서버에서도 UTF-8 문서와 EUC-KR(MS949) 문서가 섞여 내려온다.
    문자셋을 무시하고 UTF-8 로 읽으면 한글이 깨져 본문 수치 문장이 사라진다.
    """
    head = raw[:4096].decode("ascii", "ignore").lower()
    match = re.search(r'charset=["\']?([\w-]+)', head)
    charset = (match.group(1) if match else "utf-8").lower()
    if charset in ("euc-kr", "euc_kr", "ks_c_5601-1987", "ms949", "cp949", "ksc5601"):
        charset = "cp949"
    try:
        return raw.decode(charset, "replace")
    except LookupError:
        return raw.decode("utf-8", "replace")


# ------------------------------------------------------------------ 원문 본문 읽기
# 제목만으로 요약을 만들면 소스별 상용구밖에 남지 않는다(2026-12-01 사용자 지적).
# 발행 전에 원문 페이지에서 실제 문장·수치를 읽고, 못 읽으면 글을 자동 발행하지 않는다.

ARTICLE_TEXT_LIMIT = 4000
ARTICLE_FETCH_ENABLED = str(os.environ.get("CLAREDEX_FETCH_ARTICLE", "1")).strip().lower() not in (
    "0", "false", "no", "off")
_ARTICLE_CACHE: dict[str, str] = {}
_ARTICLE_FETCHED = {"count": 0}


def _strip_tags(fragment: str) -> str:
    import html as _html
    import re as _re

    text = _re.sub(r"(?is)<(script|style|noscript|svg|form)[^>]*>.*?</\1>", " ", fragment)
    text = _re.sub(r"(?is)<br\s*/?>|</p>|</div>|</li>", " ", text)
    text = _re.sub(r"(?is)<[^>]+>", " ", text)
    text = _html.unescape(text)
    return _re.sub(r"[ \t\u00a0]+", " ", text).strip()


JUNK_PATTERNS = (
    r"<!--.*?-->",
    r"-->",
    r"Skip to main content",
    r"An official website of the United States Government",
    r"Official websites use \.gov .*?secure websites\.",
    r"Here's how you know .*?safely connected to an official website\.",
    r"For release at \d{1,2}:\d{2}\s*[ap]\.m\.\s*(?:EST|EDT|CST|CDT|MST|MDT|PST|PDT)",
    r"\bShare\b",
    r"\bToggle Dropdown Menu\b",
    r"\bSkip to\b",
    r"\bBack to Home\b",
)


def _clean_article_junk(text: str, title: str = "") -> str:
    """본문이 아닌 화면 조각(메뉴·공유 버튼·발표 시각 배지)을 걷어 낸다."""
    import re as _re

    cleaned = text or ""
    for pattern in JUNK_PATTERNS:
        cleaned = _re.sub(pattern, " ", cleaned, flags=_re.I | _re.S)
    cleaned = _re.sub(r"\s+", " ", cleaned).strip()
    # 앞머리의 날짜(예: November 25, 2026)와 제목이 본문 앞에 한 번 더 붙는 경우를 덜어 낸다.
    cleaned = _re.sub(r"^(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s*\d{4}\s*", "", cleaned)
    if title:
        head = _re.sub(r"\s+", " ", title).strip()
        if head and cleaned.lower().startswith(head.lower()[:60]):
            cleaned = cleaned[len(head):].strip()
    # 기관명 나열이 제목 뒤에 길게 붙으면 본문 판단을 흐린다(3개 기관까지 줄인다).
    return cleaned.strip()


def extract_article_text(html_text: str, title: str = "") -> str:
    """원문 HTML 에서 본문만 남긴다(사이트별 본문 컨테이너 → 없으면 문단 → 메타 설명).

    네비게이션·푸터가 섞이면 수치 추출이 엉뚱한 값을 집으므로, 본문 컨테이너를 먼저 찾는다.
    """
    import re as _re

    text = html_text or ""
    containers = (
        r'<div[^>]+class="[^"]*dbdata[^"]*"[^>]*>(.*?)</div>',   # 한국은행 보도자료 본문
        r'<div[^>]+id="article"[^>]*>(.*)',                      # 연준 보도자료
        r'<article[^>]*>(.*?)</article>',
        r'<main[^>]*>(.*?)</main>',
    )
    body = ""
    for pattern in containers:
        found = _re.search(pattern, text, _re.I | _re.S)
        if found:
            body = found.group(1)
            break
    if not body:
        paragraphs = _re.findall(r"(?is)<p[^>]*>(.*?)</p>", text)
        kept = [p for p in paragraphs if len(_strip_tags(p)) >= 60]
        body = " ".join(kept)
    if not body:
        # SEC 공시(XBRL XHTML)처럼 <p>/<article> 없이 div·span 만 쓰는 문서.
        # 화면에 숨긴 XBRL 헤더(맥락·단위)는 본문이 아니므로 먼저 걷어 낸다.
        without_hidden = _re.sub(r'(?is)<div[^>]+style="[^"]*display:\s*none[^"]*"[^>]*>.*?</div>', " ", text)
        without_hidden = _re.sub(r"(?is)<ix:header>.*?</ix:header>", " ", without_hidden)
        inside = _re.search(r"(?is)<body[^>]*>(.*)</body>", without_hidden)
        body = inside.group(1) if inside else ""
    if not body:
        meta = _re.search(r'<meta[^>]+name="description"[^>]+content="([^"]*)"', text, _re.I)
        body = meta.group(1) if meta else ""

    # 기사 끝 꼬리표(연락처·최종 수정·저작권)는 본문이 아니다.
    cleaned = _strip_tags(body)
    for cut in ("Media Contacts:", "Last Update:", "Last update:", "저작권자", "무단전재",
                "본 저작물은", "이 보도자료는"):
        position = cleaned.find(cut)
        if position > 80:
            cleaned = cleaned[:position]
    cleaned = _clean_article_junk(_re.sub(r"\s+", " ", cleaned).strip(), title)
    return cleaned[:ARTICLE_TEXT_LIMIT]


def fetch_article_text(url: str, refresh: bool = False, title: str = "") -> str:
    """원문 URL 본문 텍스트. 실패하면 빈 문자열(발행 보류 사유가 된다)."""
    url = str(url or "").strip()
    if not url or not ARTICLE_FETCH_ENABLED:
        return ""
    cache_key = f"{url}|{title[:40]}"
    if not refresh and cache_key in _ARTICLE_CACHE:
        return _ARTICLE_CACHE[cache_key]
    text = ""
    try:
        try:
            raw = http_get(url, timeout=max(10, config.HTTP_TIMEOUT - 5))
        except FetchError:
            # RSS 링크가 http 로만 적힌 사이트(미 노동부 등)는 https 로 다시 시도한다.
            if url.startswith("http://"):
                raw = http_get("https://" + url[len("http://"):], timeout=max(10, config.HTTP_TIMEOUT - 5))
            else:
                raise
        if raw and raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        text = extract_article_text(raw.decode("utf-8", "replace"), title=title)
    except Exception as exc:  # noqa: BLE001 — 본문을 못 읽어도 수집은 계속한다
        log(f"[원문] 본문 읽기 실패 {url[:80]}: {exc}")
        text = ""
    _ARTICLE_CACHE[cache_key] = text
    _ARTICLE_FETCHED["count"] += 1
    time.sleep(0.15)  # 원문 서버에 부담을 주지 않는다
    return text


# P0-4: 미 노동부(dol.gov) 보도자료 페이지가 403 을 돌려줄 때 쓰는 공식 대체 경로.
#   고용·물가는 BLS(미 노동통계국)가 1차 원문이다 — 같은 통계의 공식 발표 페이지로 읽는다.
#   robots: 두 사이트 모두 공개 보도자료 페이지이며, 초당 1회 미만으로 요청한다.
BLS_ALT_RELEASES = (
    (re.compile(r"employment situation|nonfarm payroll", re.I),
     "https://www.bls.gov/news.release/empsit.nr0.htm"),
    (re.compile(r"consumer price index|\bCPI\b", re.I),
     "https://www.bls.gov/news.release/cpi.nr0.htm"),
    (re.compile(r"producer price index|\bPPI\b", re.I),
     "https://www.bls.gov/news.release/ppi.nr0.htm"),
    (re.compile(r"job openings and labor turnover|\bJOLTS\b", re.I),
     "https://www.bls.gov/news.release/jlt.nr0.htm"),
    (re.compile(r"employment cost index|\bECI\b", re.I),
     "https://www.bls.gov/news.release/eci.nr0.htm"),
    (re.compile(r"real earnings", re.I),
     "https://www.bls.gov/news.release/realer.nr0.htm"),
)


def dol_alternative_urls(title: str) -> list[str]:
    """미 노동부 보도자료 제목 → 공식 대체 원문(BLS 발표 페이지) 후보."""
    text = str(title or "")
    urls: list[str] = []
    for pattern, url in BLS_ALT_RELEASES:
        if pattern.search(text) and url not in urls:
            urls.append(url)
    return urls


def fetch_rss_article(source_key: str, item: dict) -> str:
    """RSS 항목 본문 — 원문이 막혔을 때 공식 대체 경로를 순서대로 시도한다."""
    title = str(item.get("title") or "")
    body = fetch_article_text(item.get("link") or "", title=title)
    if body:
        return body
    if source_key == "dol":
        for alt in dol_alternative_urls(title):
            body = fetch_article_text(alt, title=title, refresh=True)
            if body:
                log(f"[DOL] 원문 403/차단 → 공식 대체 경로 본문 사용: {alt}")
                return body
        log("[DOL] 원문·대체 경로 모두 읽지 못함 — '본문 확인 중'으로 보류")
    return ""


def sec_document_url(company: dict, filing: dict) -> str:
    """SEC 공시의 실제 본문 문서(primary document) 주소."""
    doc = str(filing.get("primaryDocument") or "").strip()
    if not doc:
        return ""
    try:
        cik_int = str(int(str(company.get("cik") or "0")))
    except ValueError:
        return ""
    nodash = str(filing.get("accessionNumber") or "").replace("-", "")
    if not nodash:
        return ""
    return f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{nodash}/{doc}"


# ------------------------------------------------------------------ 연준


# 시장과 무관한 행사·수상 소식은 타임라인에서 제외한다(수집은 하되 발행하지 않음).
FED_IRRELEVANT = (
    "college fed challenge",
    "winners",
    "obituary",
    "in memoriam",
    "holiday schedule",
)


def fetch_fed(limit: int = 5) -> list[dict]:
    raw = http_get("https://www.federalreserve.gov/feeds/press_all.xml")
    root = ET.fromstring(raw.decode("utf-8-sig", errors="replace"))
    items = []
    skipped = 0
    for node in root.findall(".//item"):
        title = (node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        pub = (node.findtext("pubDate") or "").strip()
        if not title or not link:
            continue
        if any(k in title.lower() for k in FED_IRRELEVANT):
            skipped += 1
            continue
        try:
            published = config.kst_from_utc_string(pub)
        except Exception:
            published = None
        items.append({"title": title, "link": link, "published_kst": published})
    items.sort(key=lambda x: x["published_kst"] or datetime.min.replace(tzinfo=config.KST), reverse=True)
    log(f"[Fed] RSS {len(items)}건 수신 · 최신 {min(limit, len(items))}건 사용" + (f" · 비시장성 {skipped}건 제외" if skipped else ""))
    return items[:limit]


# ------------------------------------------------------------------ SEC


def sec_index_url(company: dict, filing: dict) -> str:
    """SEC 공시 파일 목록(index) 주소 — 전환조건 같은 Exhibit 을 찾는 입구."""
    try:
        cik_int = str(int(str(company.get("cik") or "0")))
    except ValueError:
        return ""
    nodash = str(filing.get("accessionNumber") or "").replace("-", "")
    if not nodash:
        return ""
    return f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{nodash}/{filing.get('accessionNumber')}-index.htm"


def fetch_sec_exhibit(company: dict, filing: dict) -> str:
    """8-K 의 Exhibit 4.1(사채 조건)·99.1(실적 보도자료) 본문 — 전환가액·매출 표가 여기에 있다."""
    if str(filing.get("form") or "") != "8-K":
        return ""
    index = sec_index_url(company, filing)
    if not index:
        return ""
    try:
        page = decode_html(http_get(index, headers={"User-Agent": config.SEC_USER_AGENT}))
    except Exception as exc:  # noqa: BLE001
        log(f"[SEC] Exhibit 목록 실패 {company.get('ticker')}: {exc}")
        return ""
    links = re.findall(r'href="([^"]+\.htm)"', page)
    wanted: list[str] = []
    for priority in ("ex4-1", "ex99-1", "ex4-2", "ex99-2"):
        for link in links:
            if priority in link.lower() and link not in wanted:
                wanted.append(link)
    if not wanted:
        return ""
    path = wanted[0]
    url = path if path.startswith("http") else "https://www.sec.gov" + path
    try:
        body = extract_article_text(decode_html(http_get(url, headers={"User-Agent": config.SEC_USER_AGENT})))
    except Exception as exc:  # noqa: BLE001
        log(f"[SEC] Exhibit 본문 실패 {company.get('ticker')}: {exc}")
        return ""
    time.sleep(0.15)
    return body[:ARTICLE_TEXT_LIMIT]


def fetch_sec(limit_per_company: int = 2, forms: tuple[str, ...] = ("8-K", "10-Q", "10-K")) -> list[tuple[dict, dict]]:
    out: list[tuple[dict, dict]] = []
    for company in content.SEC_COMPANIES:
        url = f"https://data.sec.gov/submissions/CIK{company['cik']}.json"
        try:
            data = http_json(url, headers={"User-Agent": config.SEC_USER_AGENT})
        except FetchError as exc:
            log(f"[SEC] {company['ticker']} 실패: {exc}")
            continue
        recent = (data or {}).get("filings", {}).get("recent", {})  # type: ignore[union-attr]
        keys = ["form", "filingDate", "reportDate", "acceptanceDateTime", "accessionNumber",
                "primaryDocument", "primaryDocDescription", "items", "act", "fileNumber"]
        taken = 0
        for i, form in enumerate(recent.get("form", [])):
            if form not in forms:
                continue
            filing = {k: (recent.get(k) or [None] * (i + 1))[i] for k in keys}
            filing["index_url"] = sec_index_url(company, filing)
            out.append((company, filing))
            taken += 1
            if taken >= limit_per_company:
                break
        log(f"[SEC] {company['name']} ({company['ticker']}) 최근 {taken}건 수신")
        time.sleep(0.2)  # SEC 권장 초당 10회 이하
    return out


# ------------------------------------------------------------------ 공식 거시·경제 RSS


def fetch_rss(source_key: str, limit: int = 5) -> list[dict]:
    """content.RSS_SOURCES 의 피드 1개를 읽어 최신 항목만 돌려준다. 비시장성 항목은 버린다."""
    src = content.RSS_SOURCES[source_key]
    limit = int(src.get("limit") or limit)   # 피드별 상한(예: SEC 보도자료 3건)
    raw = http_get(src["url"])
    root = ET.fromstring(raw.decode("utf-8-sig", errors="replace"))
    items: list[dict] = []
    skipped = 0
    for node in root.findall(".//item"):
        title = (node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        pub = (node.findtext("pubDate") or "").strip()
        if not title or not link:
            continue
        if content.rss_skip(source_key, title):
            skipped += 1
            continue
        try:
            published = config.kst_from_utc_string(pub) if pub else None
        except Exception:
            published = None
        items.append({"source": source_key, "title": title, "link": link, "published_kst": published})
    items.sort(key=lambda x: x["published_kst"] or datetime.min.replace(tzinfo=config.KST), reverse=True)
    log(f"[RSS:{source_key}] {src['name']} RSS {len(items)}건 수신 · 최신 {min(limit, len(items))}건 사용"
        + (f" · 비시장성 {skipped}건 제외" if skipped else ""))
    return items[:limit]


# ------------------------------------------------------------------ 금감원 DART 국내 공시
# 1) DART_API_KEY 가 있으면 OpenDART(list.json)로 접수번호·회사명·공시명·접수일을 받는다.
# 2) 키가 없어도 금감원 '오늘의 공시' RSS 로 같은 항목(시장·회사명·공시명·접수번호·공시 시각 KST)을
#    받을 수 있다 — 키 없이도 국내 공시가 실제로 흐른다.
# 본문은 공시 뷰어(main.do → report/viewer.do)에서 문단·수치를 읽는다. 못 읽으면 초안으로 보류.

DART_RSS_ITEM_LIMIT = 60
DART_MAJOR_LIMIT = 6      # 한 번에 본문까지 읽을 중요 공시 수(원문 서버 부담 제한)
# 이번 실행의 OpenDART 결과(왜 0건인지) — 상태 화면 표시용. 키 값은 담지 않는다.
DART_LAST_RUN: dict = {"mode": "unknown", "reason": "아직 실행 전"}
DART_TITLE_RE = re.compile(r"^\(([^)]*)\)\s*(.+?)\s+-\s+(.+)$")


def fetch_dart_api(limit: int = 3) -> list[dict]:
    """OpenDART list.json — DART_API_KEY(또는 OPENDART_API_KEY)가 있을 때만.

    P0-4: 이번 실행이 0건인 이유(키 없음·주말/공휴일·쿼터·응답 오류)를 모듈 변수에 남겨
    수집기 상태 화면이 '건너뜀' 대신 이유를 보여 줄 수 있게 한다. 키 값은 절대 로그·상태에 넣지 않는다.
    """
    global DART_LAST_RUN
    key = config.dart_api_key()
    if not key:
        DART_LAST_RUN = {"mode": "no-key", "reason": "DART_API_KEY 미설정 — 공식 RSS 로 대체"}
        return []
    bgn = (config.now_kst() - timedelta(days=7)).strftime("%Y%m%d")
    url = (
        "https://opendart.fss.or.kr/api/list.json"
        f"?crtfc_key={key}&bgn_de={bgn}&pblntf_ty=A&page_count={max(limit, 10)}&page_no=1&sort=date&sort_mth=desc"
    )
    try:
        data = http_json(url, timeout=20)
    except Exception as exc:  # noqa: BLE001
        DART_LAST_RUN = {"mode": "api", "reason": f"요청 실패: {str(exc)[:120]}"}
        log(f"[OpenDART] 요청 실패: {exc}")
        return []
    status_code = str(data.get("status"))  # type: ignore[union-attr]
    if status_code != "000":
        # 010 키 오류 · 011 쿼터 초과 · 013 조회 결과 없음 · 020 요청 한도 등
        DART_LAST_RUN = {"mode": "api", "reason": f"응답 status={status_code} {data.get('message') or ''}".strip()}
        log(f"[OpenDART] 응답 상태 {status_code} {data.get('message')}")  # type: ignore[union-attr]
        return []
    rows = (data.get("list") or [])[:limit]  # type: ignore[union-attr]
    for row in rows:
        row["link"] = config.DART_REPORT_URL.format(rcept_no=row.get("rcept_no") or "")
    DART_LAST_RUN = {"mode": "api", "reason": f"정상 · {len(rows)}건", "rows": len(rows)}
    log(f"[OpenDART] 최근 공시 {len(rows)}건 수신")
    return rows


def parse_dart_rss(xml_text: str, limit: int = DART_RSS_ITEM_LIMIT) -> list[dict]:
    """'오늘의 공시' RSS XML → 공시 항목 목록(테스트에서도 같은 파서를 쓴다)."""
    root = ET.fromstring(xml_text)
    items: list[dict] = []
    for node in root.findall(".//item"):
        title = (node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        market = (node.findtext("category") or "").strip()
        pub = (node.findtext("pubDate") or "").strip()
        if not title:
            continue
        match = DART_TITLE_RE.match(title)
        if match:
            market = match.group(1).strip() or market
            corp, report = match.group(2).strip(), match.group(3).strip()
        elif " - " in title:
            corp, report = [part.strip() for part in title.split(" - ", 1)]
        else:
            corp, report = "", title
        rcept = re.search(r"rcpNo=(\d+)", link)
        try:
            published = config.kst_from_utc_string(pub) if pub else None
        except Exception:  # noqa: BLE001
            published = None
        items.append({
            "corp_name": corp,
            "report_nm": report,
            "rcept_no": rcept.group(1) if rcept else "",
            "rcept_dt": (rcept.group(1)[:8] if rcept else (published.strftime("%Y%m%d") if published else "")),
            "market": market,
            "link": config.DART_REPORT_URL.format(rcept_no=rcept.group(1)) if rcept else link,
            "published_kst": published,
        })
        if len(items) >= limit:
            break
    return items


def fetch_dart_rss(limit: int = DART_RSS_ITEM_LIMIT, timeout: int | None = None) -> list[dict]:
    """금감원 DART '오늘의 공시' RSS — 제목이 '(시장)회사 - 공시명' 형태로 들어온다.

    `timeout` 은 관리자 화면의 즉시 점검처럼 응답이 길어지면 안 되는 곳에서 짧게 넘긴다.
    """
    raw = http_get(config.DART_RSS_URL, headers={"Accept": "application/rss+xml, application/xml;q=0.9, */*;q=0.8"},
                   timeout=timeout or config.HTTP_TIMEOUT)
    items = parse_dart_rss(decode_html(raw), limit=limit)
    log(f"[DART] 오늘의 공시 RSS {len(items)}건 수신")
    return items


def dart_report_text(rcept_no: str) -> str:
    """공시 원문 뷰어 본문 텍스트. 실패하면 빈 문자열(⇒ 초안 보류 사유)."""
    rcept_no = re.sub(r"\D", "", str(rcept_no or ""))
    if not rcept_no:
        return ""
    headers = {"Referer": "https://dart.fss.or.kr/"}
    try:
        page = http_get(config.DART_MAIN_URL.format(rcept_no=rcept_no), headers=headers)
    except Exception as exc:  # noqa: BLE001
        log(f"[DART] 공시 화면 읽기 실패 {rcept_no}: {exc}")
        return ""
    main_html = decode_html(page)
    # 뷰어가 처음 여는 문서 호출: viewDoc("<rcpNo>", "<dcmNo>", "<eleId>", "<offset>", "<length>", "<dtd>", "")
    call = re.search(
        r'viewDoc\(\s*"%s"\s*,\s*"(\d+)"\s*,\s*"(\d*)"\s*,\s*"(\d*)"\s*,\s*"(\d*)"\s*,\s*"([\w.]+)"' % re.escape(rcept_no),
        main_html,
    )
    if not call:
        log(f"[DART] 공시 뷰어 문서 번호를 찾지 못함 {rcept_no}")
        return ""
    dcm, ele, offset, length, dtd = call.groups()
    viewer_url = (f"{config.DART_VIEWER_URL}?rcpNo={rcept_no}&dcmNo={dcm}&eleId={ele or 0}"
                  f"&offset={offset or 0}&length={length or 0}&dtd={dtd}")
    try:
        viewer = http_get(viewer_url, headers=headers, retries=1)
    except Exception as exc:  # noqa: BLE001
        log(f"[DART] 공시 본문 읽기 실패 {rcept_no}: {exc}")
        return ""
    text = _clean_article_junk(_strip_tags(decode_html(viewer)))
    time.sleep(0.25)  # 원문 서버에 부담을 주지 않는다
    return text[:ARTICLE_TEXT_LIMIT]


def _dart_same_type_12m(conn, corp: str) -> int | None:
    """이 회사의 최근 12개월 단일판매·공급계약 공시 건수(맥락 문장용)."""
    if conn is None or not corp:
        return None
    try:
        since = config.iso_kst(config.now_kst() - timedelta(days=365))
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM posts WHERE source_name = '금감원 DART'"
            " AND title LIKE ? AND COALESCE(published_at, verified_at) >= ?",
            (f"{corp}%단일판매%", since),
        ).fetchone()
        return int(row["n"] or 0) if row else 0
    except Exception:  # noqa: BLE001
        return None


def collect_dart_posts(verified_at: str, api_limit: int = 3,
                       major_limit: int = DART_MAJOR_LIMIT,
                       conn=None) -> tuple[list[dict], str]:
    """국내 공시 글 목록 + 수집 상태. 키가 있으면 OpenDART, 없으면 공식 RSS 로 동작한다."""
    rows: list[dict] = []
    origin = "rss"
    if config.dart_api_key():
        rows = fetch_dart_api(limit=api_limit)
        origin = "api"
    if not rows:
        all_rows = fetch_dart_rss()
        rows = [row for row in all_rows if content.dart_is_major(row.get("report_nm") or "")][:major_limit]
        origin = "rss"
    posts: list[dict] = []
    read = 0
    for row in rows:
        body = dart_report_text(row.get("rcept_no") or "")
        read += 1 if body else 0
        same_type = (_dart_same_type_12m(conn, str(row.get("corp_name") or ""))
                     if content.dart_type_of(row.get("report_nm") or "") == "dart-supply" else None)
        posts.append(content.dart_post(row, verified_at, source_text=body, same_type_12m=same_type))
    if rows:
        status = f"ok ({origin} {len(rows)}건 · 본문 {read}건)"
    else:
        # P0-4: 0건의 이유를 구분한다 — 주말·공휴일(접수 없음) / 키 없음(RSS 0건) / API 오류.
        now = config.now_kst()
        weekend = now.weekday() >= 5
        api_reason = str(DART_LAST_RUN.get("reason") or "")
        if origin == "api":
            status = f"none (OpenDART 0건 · {api_reason})"
        elif weekend:
            status = "none (주말 — DART 접수 없음 · 다음 영업일 확인)"
        else:
            status = f"none (중요 공시 없음 · {api_reason or 'RSS 0건'})"
    log(f"[DART] {status}")
    return posts, status


# 이번 실행의 ECOS 결과 — 키 미설정/오류/성공을 구분해 상태 화면에 보인다(키 값은 담지 않는다).
ECOS_LAST_RUN: dict = {"status": "unknown", "reason": "아직 실행 전"}


def fetch_ecos() -> dict | None:
    global ECOS_LAST_RUN
    key = os.environ.get("ECOS_API_KEY", "").strip()
    if not key:
        # P0-4: '건너뜀'이 아니라 키 미설정이라는 오류 상태로 표시한다(운영 화면에서 빨간 배지).
        ECOS_LAST_RUN = {"status": "no-key", "reason": "ECOS_API_KEY 미설정"}
        log("[ECOS] ECOS_API_KEY 미설정 — 수집 불가 (한국은행 기준금리 수집은 키 발급 후 활성화)")
        return None
    today = config.now_kst()
    start = (today - timedelta(days=400)).strftime("%Y%m%d")
    end = today.strftime("%Y%m%d")
    url = f"https://ecos.bok.or.kr/api/StatisticSearch/{key}/json/kr/1/10/722Y001/D/{start}/{end}"
    try:
        data = http_json(url, timeout=20)
    except Exception as exc:  # noqa: BLE001
        ECOS_LAST_RUN = {"status": "fail", "reason": f"요청 실패: {str(exc)[:120]}"}
        log(f"[ECOS] 요청 실패: {exc}")
        return None
    rows = data.get("StatisticSearch", {}).get("row", []) if isinstance(data, dict) else []
    if not rows:
        ECOS_LAST_RUN = {"status": "fail", "reason": "응답에 기준금리 시계열 없음"}
        log("[ECOS] 응답에 기준금리 시계열이 없습니다 — 수집 실패")
        return None
    last = rows[-1]
    ECOS_LAST_RUN = {"status": "ok", "time": last.get("TIME"), "value": last.get("DATA_VALUE")}
    log(f"[ECOS] 한국은행 기준금리 {last.get('TIME')} = {last.get('DATA_VALUE')}% (출처: 한국은행 ECOS)")
    return last


# ------------------------------------------------------------------ 거래소 공지 (업비트 · 빗썸 · 바이낸스)
# 2026-12-02 실측: 빗썸·바이낸스 공식 피드는 어디서나 응답하고, 업비트 공지 API(api-manager)는
# 국내 회선에서만 열린다(해외 데이터센터 IP 는 Cloudflare 403). 그래서 업비트는 실패를 기록하고
# 나머지 거래소 수집을 계속한다 — 한 곳이 막혀도 피드는 멈추지 않는다.

EXCHANGE_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.8",
}
UPBIT_HEADERS = dict(EXCHANGE_HEADERS, Referer="https://upbit.com/", Origin="https://upbit.com")
EXCHANGE_NOTICE_LIMIT = 4      # 거래소당 한 번에 글 후보로 담을 공지 수(최신순)
BINANCE_DETAIL_LIMIT = 8       # 본문까지 읽을 바이낸스 공지 수


def _kst(value: str) -> datetime | None:
    text = (value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=config.KST)
    return dt.astimezone(config.KST)


def parse_upbit_notices(payload: object, category: str = "") -> list[dict]:
    """업비트 announcements 응답 → 공지 목록.

    응답 모양: {"success": true, "data": {"notices": [{"id", "title", "listed_at", "category"}]}}
    """
    notices = ((payload or {}).get("data") or {}).get("notices") or []  # type: ignore[union-attr]
    out: list[dict] = []
    for row in notices:
        notice_id = row.get("id")
        title = str(row.get("title") or "").strip()
        if not title or notice_id is None:
            continue
        out.append({
            "exchange": "upbit",
            "notice_id": notice_id,
            "title": title,
            "url": config.UPBIT_NOTICE_URL.format(id=notice_id),
            "published_kst": _kst(str(row.get("listed_at") or row.get("first_listed_at") or "")),
            "category": str(row.get("category") or category),
        })
    return out


def fetch_upbit_notices(per_category: int = 20) -> list[dict]:
    """업비트 공지사항 — 카테고리 trade(거래)·wallet(입출금)·maintenance(점검)."""
    out: list[dict] = []
    errors: list[str] = []
    for category in config.UPBIT_NOTICE_CATEGORIES:
        url = (f"{config.UPBIT_ANNOUNCEMENTS_URL}?category={category}&os=web"
               f"&page=1&per_page={per_category}")
        try:
            data = http_json(url, headers=UPBIT_HEADERS, timeout=15)
        except Exception as exc:  # noqa: BLE001 — 카테고리 하나가 막혀도 나머지를 본다
            errors.append(f"{category}: {exc}")
            continue
        out.extend(parse_upbit_notices(data, category))
    if errors:
        log(f"[업비트] 카테고리 실패: {'; '.join(errors)[:200]}")
    if not out and errors:
        raise FetchError("업비트 공지 API 접근 실패 — " + "; ".join(errors)[:240])
    log(f"[업비트] 공지 {len(out)}건 수신")
    return out


def parse_bithumb_notices(rows: object) -> list[dict]:
    """빗썸 공지 JSON(배열) → 공지 목록"""
    items = rows if isinstance(rows, list) else ((rows or {}).get("data") or [])  # type: ignore[union-attr]
    out: list[dict] = []
    for row in items:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        try:
            published = datetime.strptime(str(row.get("published_at") or ""),
                                          "%Y-%m-%d %H:%M:%S").replace(tzinfo=config.KST)
        except ValueError:
            published = _kst(str(row.get("published_at") or ""))
        out.append({
            "exchange": "bithumb",
            "notice_id": str(row.get("pc_url") or "").rsplit("/", 1)[-1],
            "title": title,
            "url": str(row.get("pc_url") or "").strip(),
            "published_kst": published,
            "category": ", ".join(str(c) for c in (row.get("categories") or [])),
        })
    return out


def fetch_bithumb_notices() -> list[dict]:
    """빗썸 공지 — 공식 JSON 피드(최신 5건, 공지 시각 KST)."""
    out = parse_bithumb_notices(http_json(config.BITHUMB_NOTICE_API, headers=EXCHANGE_HEADERS, timeout=15))
    log(f"[빗썸] 공지 {len(out)}건 수신")
    return out


def _binance_title_date(title: str) -> datetime | None:
    match = re.search(r"(\d{4}-\d{2}-\d{2})\s*[)\]]?\s*$", title or "")
    if not match:
        return None
    try:
        return datetime.strptime(match.group(1), "%Y-%m-%d").replace(tzinfo=config.KST)
    except ValueError:
        return None


def _binance_body_text(raw: object) -> str:
    """바이낸스 공지 본문(JSON 노드 트리)에서 사람이 읽는 텍스트만 뽑는다."""
    data: object = raw
    if isinstance(raw, str):
        try:
            data = json.loads(raw)
        except Exception:  # noqa: BLE001 — HTML 이나 평문이면 그대로 벗긴다
            return _strip_tags(raw)
    pieces: list[str] = []

    def walk(node: object) -> None:
        if isinstance(node, dict):
            if node.get("node") == "text" and node.get("text"):
                pieces.append(str(node["text"]))
            for child in node.get("child") or []:  # type: ignore[union-attr]
                walk(child)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(data)
    return re.sub(r"\s+", " ", " ".join(pieces)).strip()


def fetch_binance_notice_body(code: str, item: dict | None = None) -> str:
    """바이낸스 공지 1건의 본문 · 게시 시각(ms) — 실패하면 빈 문자열."""
    if not code:
        return ""
    try:
        data = http_json(f"{config.BINANCE_ARTICLE_DETAIL_API}?articleCode={code}",
                         headers=EXCHANGE_HEADERS, timeout=15)
    except Exception as exc:  # noqa: BLE001
        log(f"[바이낸스] 본문 읽기 실패 {code[:12]}: {exc}")
        return ""
    body = (data or {}).get("data") or {}  # type: ignore[union-attr]
    published_ms = str(body.get("publishDate") or "").strip()  # type: ignore[union-attr]
    if item is not None and published_ms.isdigit():
        try:
            item["published_kst"] = datetime.fromtimestamp(
                int(published_ms) / 1000, tz=timezone.utc).astimezone(config.KST)
        except Exception:  # noqa: BLE001
            pass
    return _binance_body_text(body.get("body"))[:ARTICLE_TEXT_LIMIT]  # type: ignore[union-attr]


BINANCE_CATALOG_LABELS = {48: "신규 상장", 161: "상장폐지", 157: "점검·네트워크"}


def parse_binance_articles(articles: object, catalog: int = 0) -> list[dict]:
    """바이낸스 공지 목록 응답 → 공지 목록(제목 끝 날짜를 게시 시각으로 쓴다)."""
    out: list[dict] = []
    for row in articles if isinstance(articles, list) else []:
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()
        code = str(row.get("code") or "").strip()
        if not title or not code:
            continue
        out.append({
            "exchange": "binance",
            "notice_id": str(row.get("id") or code),
            "code": code,
            "title": title,
            "url": config.BINANCE_ARTICLE_URL.format(code=code),
            "published_kst": _binance_title_date(title),
            "category": BINANCE_CATALOG_LABELS.get(catalog, ""),
            "catalog": catalog,
        })
    return out


def fetch_binance_notices(per_catalog: int = 20, detail_limit: int = BINANCE_DETAIL_LIMIT) -> list[dict]:
    """바이낸스 공지 — 신규 상장(48)·상장폐지(161)·점검·네트워크(157) 카탈로그만 본다."""
    candidates: list[dict] = []
    seen_codes: set[str] = set()
    for catalog in config.BINANCE_NOTICE_CATALOGS:
        url = (f"{config.BINANCE_ARTICLE_LIST_API}?catalogId={catalog}"
               f"&pageNo=1&pageSize={per_catalog}")
        try:
            data = http_json(url, headers=EXCHANGE_HEADERS, timeout=15)
        except Exception as exc:  # noqa: BLE001
            log(f"[바이낸스] 카탈로그 {catalog} 실패: {exc}")
            continue
        articles = ((data or {}).get("data") or {}).get("articles") or []  # type: ignore[union-attr]
        for item in parse_binance_articles(articles, catalog):
            if item["code"] in seen_codes:      # 같은 공지가 여러 카탈로그에 올라온다
                continue
            seen_codes.add(item["code"])
            candidates.append(item)
    candidates.sort(key=lambda c: c["published_kst"] or datetime.min.replace(tzinfo=config.KST),
                    reverse=True)
    # 본문·게시 시각은 시장 영향이 큰 공지만 읽는다(요청 수 제한).
    # 제목에 날짜가 없는 공지(대부분 가장 최근 글)는 날짜 있는 것보다 뒤로 밀리므로 먼저 상세를 읽어
    # 실제 게시 시각·수치를 받아 온다 — '공지 시각 미확인' 글을 만들지 않는다.
    matching = [c for c in candidates
                if content.exchange_notice_kind(c["title"], c.get("category") or "")]
    undated = [c for c in matching if not c["published_kst"]][:detail_limit]
    dated = [c for c in matching if c["published_kst"]][:detail_limit]
    picked = undated + dated
    for item in picked:
        item["source_text"] = fetch_binance_notice_body(item["code"], item)
        time.sleep(0.15)
    log(f"[바이낸스] 공지 {len(candidates)}건 수신 · 본문 {len(picked)}건")
    return candidates


# ------------------------------------------------------------------ 시장 지표


def _upbit() -> dict:
    data = http_json("https://api.upbit.com/v1/ticker?markets=KRW-BTC,KRW-ETH")
    out = {}
    for row in data:  # type: ignore[union-attr]
        out[row["market"]] = row
    return out


def _usd_btc() -> dict:
    """바이낸스 → 바이낸스US → 코인베이스 순으로 시도. 실제로 성공한 소스를 그대로 표기."""
    try:
        d = http_json("https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT", timeout=8)
        if d.get("price"):
            return {"price": float(d["price"]), "source": "Binance", "url": "https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT"}
    except Exception as exc:  # noqa: BLE001
        log_throttled("binance_451", f"[Binance] 사용 불가({exc}) — 대체 소스로 전환")
    try:
        d = http_json("https://api.binance.us/api/v3/ticker/price?symbol=BTCUSDT", timeout=8)
        if d.get("price"):
            return {"price": float(d["price"]), "source": "Binance.US", "url": "https://api.binance.us/api/v3/ticker/price?symbol=BTCUSDT"}
    except Exception as exc:  # noqa: BLE001
        log(f"[Binance.US] 실패: {exc}")
    d = http_json("https://api.coinbase.com/v2/prices/BTC-USD/spot", timeout=8)
    return {
        "price": float(d["data"]["amount"]),  # type: ignore[index]
        "source": "Coinbase",
        "url": "https://api.coinbase.com/v2/prices/BTC-USD/spot",
    }


# ---------------------------------------------------------------- 파생지표 (PR #42)
# 바이낸스 USDⓈ-M 무기한 선물의 펀딩비·미결제약정을 1순위로 본다(브리프 지정 원문).
# 이 서버·일부 지역에서 451(지역 제한)이 오면 OKX BTC-USDT 무기한 스왑으로 넘어가고,
# 실제로 응답한 소스를 그대로 표기한다. 둘 다 실패하면 값을 만들지 않고 오류만 남긴다.
BINANCE_FUNDING_URL = "https://fapi.binance.com/fapi/v1/premiumIndex?symbol=BTCUSDT"
BINANCE_OI_URL = "https://fapi.binance.com/fapi/v1/openInterest?symbol=BTCUSDT"
OKX_FUNDING_URL = "https://www.okx.com/api/v5/public/funding-rate?instId=BTC-USDT-SWAP"
OKX_OI_URL = "https://www.okx.com/api/v5/public/open-interest?instId=BTC-USDT-SWAP"


def _kst_from_ms(ms: object) -> str | None:
    """밀리초 타임스탬프 → KST ISO. 비어 있거나 깨졌으면 None(추측하지 않는다)."""
    text = str(ms or "").strip()
    if not text.isdigit():
        return None
    try:
        return config.iso_kst(datetime.fromtimestamp(int(text) / 1000, tz=timezone.utc))
    except Exception:  # noqa: BLE001
        return None


def _funding_rate() -> dict:
    """BTC 무기한 선물 펀딩비(%). 바이낸스 → OKX 순. 두 곳 다 안 되면 예외."""
    errors: list[str] = []
    try:
        d = http_json(BINANCE_FUNDING_URL, timeout=8)
        rate = float(d["lastFundingRate"])  # type: ignore[index]
        return {
            "rate_pct": rate * 100,
            "source": "Binance USDⓈ-M 선물",
            "url": BINANCE_FUNDING_URL,
            "next_at": _kst_from_ms(d.get("nextFundingTime")),  # type: ignore[union-attr]
            "as_of": config.iso_kst(),
        }
    except Exception as exc:  # noqa: BLE001
        errors.append(f"Binance {exc}")
        log_throttled("funding_451", f"[펀딩비] 바이낸스 실패({exc}) — OKX로 전환")
    try:
        d = http_json(OKX_FUNDING_URL, timeout=8)
        row = d["data"][0]  # type: ignore[index]
        return {
            "rate_pct": float(row["fundingRate"]) * 100,
            "source": "OKX BTC-USDT 무기한",
            "url": OKX_FUNDING_URL,
            "next_at": _kst_from_ms(row.get("fundingTime")),
            "as_of": config.iso_kst(),
        }
    except Exception as exc:  # noqa: BLE001
        errors.append(f"OKX {exc}")
    raise FetchError(" · ".join(errors))


def _open_interest() -> dict:
    """BTC 무기한 선물 미결제약정(BTC 수량 · USD 환산). 바이낸스 → OKX 순."""
    errors: list[str] = []
    try:
        d = http_json(BINANCE_OI_URL, timeout=8)
        oi = float(d["openInterest"])  # type: ignore[index]
        return {
            "btc": oi,
            "usd": None,
            "source": "Binance USDⓈ-M 선물",
            "url": BINANCE_OI_URL,
            "as_of": _kst_from_ms(d.get("time")) or config.iso_kst(),  # type: ignore[union-attr]
        }
    except Exception as exc:  # noqa: BLE001
        errors.append(f"Binance {exc}")
        log_throttled("oi_451", f"[미결제약정] 바이낸스 실패({exc}) — OKX로 전환")
    try:
        d = http_json(OKX_OI_URL, timeout=8)
        row = d["data"][0]  # type: ignore[index]
        oi = float(row.get("oiCcy") or 0)
        usd = float(row["oiUsd"]) if row.get("oiUsd") else None
        if oi <= 0:
            raise ValueError("oiCcy 없음")
        return {
            "btc": oi,
            "usd": usd,
            "source": "OKX BTC-USDT 무기한",
            "url": OKX_OI_URL,
            "as_of": _kst_from_ms(row.get("ts")) or config.iso_kst(),
        }
    except Exception as exc:  # noqa: BLE001
        errors.append(f"OKX {exc}")
    raise FetchError(" · ".join(errors))


def _usd_eth() -> dict:
    """ETH/USD — 바이낸스 공개 미러 → OKX → 업비트÷환율 순. 성공한 소스를 그대로 표기한다."""
    try:
        d = http_json("https://data-api.binance.vision/api/v3/ticker/price?symbol=ETHUSDT", timeout=8)
        if d.get("price"):
            return {"price": float(d["price"]), "source": "Binance 공개 미러"}
    except Exception as exc:  # noqa: BLE001
        log(f"[ETH/USD] 바이낸스 미러 실패: {exc}")
    try:
        d = http_json("https://www.okx.com/api/v5/market/ticker?instId=ETH-USDT", timeout=8)
        row = (d.get("data") or [{}])[0]
        if row.get("last"):
            return {"price": float(row["last"]), "source": "OKX"}
    except Exception as exc:  # noqa: BLE001
        log(f"[ETH/USD] OKX 실패: {exc}")
    raise FetchError("ETH/USD 시세를 확인하지 못했습니다.")


def market_snapshot() -> dict:
    """발표 후 복기용 한 시점 시세 — BTC/ETH(USD) · USD/KRW · 김프.

    실패한 항목은 값을 넣지 않는다(추측 금지). source 에 실제로 성공한 소스를 남긴다.
    """
    snap: dict = {"as_of": config.iso_kst(), "sources": [], "errors": {}}
    upbit = {}
    try:
        upbit = _upbit()
    except Exception as exc:  # noqa: BLE001
        snap["errors"]["upbit"] = str(exc)
    try:
        btc = _usd_btc()
        snap["btc_usd"] = float(btc["price"])
        snap["sources"].append(btc["source"])
    except Exception as exc:  # noqa: BLE001
        snap["errors"]["btc_usd"] = str(exc)
    try:
        eth = _usd_eth()
        snap["eth_usd"] = float(eth["price"])
        snap["sources"].append(eth["source"])
    except Exception as exc:  # noqa: BLE001
        snap["errors"]["eth_usd"] = str(exc)
    try:
        fx = _usdkrw()
        snap["usdkrw"] = float(fx["value"])
        snap["sources"].append(fx["source"])
    except Exception as exc:  # noqa: BLE001
        snap["errors"]["usdkrw"] = str(exc)
    btc_row = upbit.get("KRW-BTC") or {}
    if btc_row.get("trade_price") and snap.get("btc_usd") and snap.get("usdkrw"):
        snap["kimp_pct"] = round((float(btc_row["trade_price"]) /
                                   (snap["btc_usd"] * snap["usdkrw"]) - 1) * 100, 2)
        snap["sources"].append("업비트")
    elif btc_row.get("trade_price"):
        snap["btc_krw"] = float(btc_row["trade_price"])
    snap["source"] = " · ".join(dict.fromkeys(snap["sources"])) or None
    return snap


def _long_short() -> dict:
    url = "https://www.okx.com/api/v5/rubik/stat/contracts/long-short-account-ratio?ccy=BTC&period=1H"
    d = http_json(url, timeout=8)
    row = d["data"][0]  # type: ignore[index]
    ratio = float(row[1])
    long_pct = ratio / (1 + ratio) * 100
    ts = datetime.fromtimestamp(int(row[0]) / 1000, tz=timezone.utc).astimezone(config.KST)
    return {
        "ratio": ratio,
        "long_pct": long_pct,
        "short_pct": 100 - long_pct,
        "source": "OKX",
        "url": url,
        "as_of": config.iso_kst(ts),
        "period": "1H",
    }


def _fng() -> dict:
    # limit=2: 오늘 지수 + 전일 지수. 구간(15 이하 / 75 이상)이 바뀐 날만 속보를 만들기 위한
    # 직전 값으로 쓴다(매일 같은 구간에서 같은 속보를 다시 올리지 않는다).
    d = http_json("https://api.alternative.me/fng/?limit=2", timeout=8)
    rows = d["data"]  # type: ignore[index]
    row = rows[0]
    labels = {
        "Extreme Fear": "극단적 공포",
        "Fear": "공포",
        "Neutral": "중립",
        "Greed": "탐욕",
        "Extreme Greed": "극단적 탐욕",
    }
    ts = datetime.fromtimestamp(int(row["timestamp"]), tz=timezone.utc).astimezone(config.KST)
    out = {
        "value": int(row["value"]),
        "label_en": row["value_classification"],
        "label": labels.get(row["value_classification"], row["value_classification"]),
        "source": "Alternative.me",
        "url": "https://api.alternative.me/fng/?limit=1",
        "as_of": config.iso_kst(ts),
    }
    if len(rows) > 1:
        try:
            prev = rows[1]
            pts = datetime.fromtimestamp(int(prev["timestamp"]), tz=timezone.utc).astimezone(config.KST)
            out["prev_value"] = int(prev["value"])
            out["prev_as_of"] = config.iso_kst(pts)
        except Exception:  # noqa: BLE001 — 전일 값이 없어도 오늘 지수는 발행한다
            pass
    return out


def _usdkrw() -> dict:
    d = http_json("https://open.er-api.com/v6/latest/USD", timeout=8)
    return {
        "value": float(d["rates"]["KRW"]),  # type: ignore[index]
        "source": "exchangerate-api (일별 고시)",
        "url": "https://open.er-api.com/v6/latest/USD",
        "as_of": d.get("time_last_update_utc", ""),  # type: ignore[union-attr]
    }


# ---------------------------------------------------------------- 느리게 바뀌는 지표 캐시 (PR #51)
# 화면이 3초마다 /api/market 을 부른다. 가격·김프는 매번 새로 받되, 펀딩비·미결제약정·롱숏·공포탐욕·환율은
# 바깥 API 에 부담을 주지 않도록 몇 초~몇 분 묶어 둔다. 실패하면 마지막 정상값을 그대로 쓴다.
_SLOW_CACHE: dict[str, tuple[float, object]] = {}

_LOG_AT: dict[str, float] = {}


def log_throttled(key: str, message: str, every: float = 300.0) -> None:
    """3초 갱신에서 같은 경고가 로그를 덮지 않게 5분에 한 번만 남긴다."""
    now = time.time()
    if now - _LOG_AT.get(key, 0.0) < every:
        return
    _LOG_AT[key] = now
    log(message)



def _slow_cached(key: str, fn, ttl: float = 60.0):
    now = time.time()
    hit = _SLOW_CACHE.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    try:
        value = fn()
    except Exception:  # noqa: BLE001 — 마지막 정상값이 있으면 화면을 멈추지 않는다
        if hit:
            _SLOW_CACHE[key] = (now, hit[1])   # 실패 직후 연속 재시도로 API 를 두드리지 않게
            return hit[1]
        raise
    _SLOW_CACHE[key] = (now, value)
    return value


def collect_market() -> dict:
    """실시간 지표 묶음. 일부 실패해도 성공한 항목만 담아 반환한다.

    PR #51: 화면이 3초마다 이 함수를 부른다. 느리게 바뀌는 지표(펀딩비·미결제약정·롱숏·공포탐욕·환율)는
    _slow_cached 로 묶어 두어, 바깥 API 를 3초마다 두드리지 않으면서도 가격·김프는 매번 새로 받는다.
    """
    now = config.iso_kst()
    items: list[dict] = []
    errors: dict[str, str] = {}
    values: dict[str, float] = {}

    upbit = {}
    try:
        upbit = _upbit()
    except Exception as exc:  # noqa: BLE001
        errors["upbit"] = str(exc)
        log(f"[업비트] 실패: {exc}")

    btc = upbit.get("KRW-BTC")
    if btc:
        values["btc_krw"] = float(btc["trade_price"])
        # P1 정보 카드 — 급변 글의 '전일 종가'와 '24시간 고저' 기준.
        for src_key, out_key in (("prev_closing_price", "btc_prev_close"),
                                 ("high_price", "btc_high_24h"),
                                 ("low_price", "btc_low_24h")):
            if isinstance(btc.get(src_key), (int, float)):
                values[out_key] = float(btc[src_key])
        items.append({
            "key": "btc_krw",
            "label": "BTC/KRW",
            "value": float(btc["trade_price"]),
            "display": config.fmt_krw(float(btc["trade_price"])),
            "delta": round(float(btc["signed_change_rate"]) * 100, 2),
            "delta_unit": "%",
            "source": "업비트",
            "source_url": "https://api.upbit.com/v1/ticker?markets=KRW-BTC,KRW-ETH",
            "as_of": config.iso_kst(datetime.strptime(btc["trade_date_kst"] + btc["trade_time_kst"], "%Y%m%d%H%M%S").replace(tzinfo=config.KST)),
        })
    eth = upbit.get("KRW-ETH")
    if eth:
        values["eth_krw"] = float(eth["trade_price"])
        for src_key, out_key in (("prev_closing_price", "eth_prev_close"),
                                 ("high_price", "eth_high_24h"),
                                 ("low_price", "eth_low_24h")):
            if isinstance(eth.get(src_key), (int, float)):
                values[out_key] = float(eth[src_key])
        items.append({
            "key": "eth_krw",
            "label": "ETH/KRW",
            "value": float(eth["trade_price"]),
            "display": config.fmt_krw(float(eth["trade_price"])),
            "delta": round(float(eth["signed_change_rate"]) * 100, 2),
            "delta_unit": "%",
            "source": "업비트",
            "source_url": "https://api.upbit.com/v1/ticker?markets=KRW-BTC,KRW-ETH",
            "as_of": now,
        })

    usd = None
    try:
        usd = _slow_cached("btc_usd", _usd_btc, ttl=4.0)
        values["btc_usd"] = usd["price"]
        items.append({
            "key": "btc_usd",
            "label": "BTC/USD",
            "value": usd["price"],
            "display": f"${usd['price']:,.0f}",
            "source": usd["source"],
            "source_url": usd["url"],
            "as_of": now,
        })
    except Exception as exc:  # noqa: BLE001
        errors["btc_usd"] = str(exc)
        log(f"[BTC/USD] 실패: {exc}")

    fx = None
    try:
        fx = _slow_cached("usdkrw", _usdkrw, ttl=20.0)
        values["usdkrw"] = fx["value"]
        items.append({
            "key": "usdkrw",
            "label": "USD/KRW",
            "value": round(fx["value"], 2),
            "display": f"{fx['value']:,.1f}원",
            "source": fx["source"],
            "source_url": fx["url"],
            "as_of": fx["as_of"],
        })
    except Exception as exc:  # noqa: BLE001
        errors["usdkrw"] = str(exc)
        log(f"[USD/KRW] 실패: {exc}")

    if btc and usd and fx:
        premium = (float(btc["trade_price"]) / (usd["price"] * fx["value"]) - 1) * 100
        values["kimchi_premium"] = premium
        items.insert(2, {
            "key": "kimchi_premium",
            "label": "김치프리미엄",
            "value": round(premium, 2),
            "display": f"{premium:+.2f}%",
            "delta": round(premium, 2),
            "delta_unit": "%",
            "source": f"업비트·{usd['source']}·USD/KRW",
            "source_url": "https://www.claredex.com/",
            "as_of": now,
            "note": "업비트 BTC 원화가 ÷ (BTC/USD × USD/KRW) − 1",
        })

    try:
        fr = _slow_cached("funding", _funding_rate, ttl=60.0)
        values["funding_pct"] = round(fr["rate_pct"], 4)
        funding_note = "8시간 정산"
        if fr.get("next_at"):
            try:
                funding_note = ("8시간 정산 · 다음 정산 "
                                + config.fmt_kst(config.parse_kst(fr["next_at"]), "%m/%d %H:%M")
                                + " KST")
            except Exception:  # noqa: BLE001 — 시각 표기만 빠지고 펀딩비는 내보낸다
                funding_note = "8시간 정산"
        items.append({
            "key": "funding_rate",
            "label": "BTC 펀딩비",
            "value": round(fr["rate_pct"], 4),
            "display": f"{fr['rate_pct']:+.4f}%",
            "source": fr["source"],
            "source_url": fr["url"],
            "as_of": fr["as_of"],
            "next_at": fr.get("next_at"),
            "note": funding_note,
        })
    except Exception as exc:  # noqa: BLE001 — 실패하면 값을 넣지 않는다(추측 금지)
        errors["funding_rate"] = str(exc)
        log(f"[펀딩비] 실패: {exc}")

    try:
        oi = _slow_cached("open_interest", _open_interest, ttl=60.0)
        values["open_interest_btc"] = round(oi["btc"], 2)
        if oi.get("usd"):
            values["open_interest_usd"] = round(float(oi["usd"]), 0)
        items.append({
            "key": "open_interest",
            "label": "BTC 미결제약정",
            "value": round(oi["btc"], 2),
            "display": f"{oi['btc']:,.0f} BTC",
            "source": oi["source"],
            "source_url": oi["url"],
            "as_of": oi["as_of"],
            "note": (f"약 ${float(oi['usd']) / 1e9:,.2f}B · BTC 수량 기준" if oi.get("usd")
                     else "BTC 수량 기준"),
        })
    except Exception as exc:  # noqa: BLE001
        errors["open_interest"] = str(exc)
        log(f"[미결제약정] 실패: {exc}")

    try:
        ls = _slow_cached("long_short", _long_short, ttl=60.0)
        values["long_pct"] = ls["long_pct"]
        items.append({
            "key": "long_short",
            "label": "BTC 롱/숏",
            "value": round(ls["ratio"], 2),
            "display": f"{ls['long_pct']:.0f} : {ls['short_pct']:.0f}",
            "source": f"{ls['source']} 계정 비율",
            "source_url": ls["url"],
            "as_of": ls["as_of"],
            "note": "롱 계정 ÷ 숏 계정 = " + f"{ls['ratio']:.2f}",
        })
    except Exception as exc:  # noqa: BLE001
        errors["long_short"] = str(exc)
        log(f"[롱숏] 실패: {exc}")

    try:
        fng = _slow_cached("fng", _fng, ttl=120.0)
        values["fear_greed"] = fng["value"]
        fng_item = {
            "key": "fear_greed",
            "label": "공포탐욕",
            "value": fng["value"],
            "display": f"{fng['value']} · {fng['label']}",
            "source": fng["source"],
            "source_url": fng["url"],
            "as_of": fng["as_of"],
        }
        if fng.get("prev_value") is not None:
            fng_item["prev_value"] = fng["prev_value"]
            fng_item["prev_as_of"] = fng.get("prev_as_of")
        items.append(fng_item)
    except Exception as exc:  # noqa: BLE001
        errors["fear_greed"] = str(exc)
        log(f"[공포탐욕] 실패: {exc}")

    order = ["btc_krw", "btc_usd", "kimchi_premium", "fear_greed", "long_short",
             "funding_rate", "open_interest", "usdkrw", "eth_krw"]
    items.sort(key=lambda x: order.index(x["key"]) if x["key"] in order else 99)

    payload = {
        "ok": len(items) >= 3,
        "stale": False,
        "generated_at": now,
        "items": items,
        "values": values,
        "errors": errors,
    }
    return payload


def save_market_cache(payload: dict) -> None:
    config.ensure_dirs()
    tmp = config.MARKET_CACHE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(config.MARKET_CACHE_PATH)
    log(f"[캐시] {config.MARKET_CACHE_PATH} 저장 ({len(payload.get('items', []))}개 지표)")


# ------------------------------------------------------------------ 지표 조건 알림

ALERT_MESSAGE_PREFIX = "[클레어덱스 비상벨]"


def alert_metric_values(market_payload: dict | None) -> dict[str, float]:
    """collect_market() 결과에서 지표 조건 알림 지표만 꺼낸다.

    · kimp_pct  ← values.kimchi_premium (없으면 items 의 kimchi_premium 값)
    · fng       ← values.fear_greed (없으면 items 의 fear_greed 값)
    · long_pct  ← values.long_pct (items 의 long_short 값은 롱/숏 비율이라 쓰지 않는다)
    """
    out: dict[str, float] = {}
    if not isinstance(market_payload, dict):
        return out
    values = market_payload.get("values") or {}
    items = {i.get("key"): i for i in market_payload.get("items") or [] if isinstance(i, dict)}

    def pick(keys: list[str], item_key: str | None = None) -> float | None:
        for key in keys:
            raw = values.get(key)
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                return float(raw)
        if item_key:
            raw = (items.get(item_key) or {}).get("value")
            if isinstance(raw, (int, float)) and not isinstance(raw, bool):
                return float(raw)
        return None

    for metric, got in (
        ("kimp_pct", pick(["kimp_pct", "kimchi_premium"], "kimchi_premium")),
        ("fng", pick(["fng", "fear_greed"], "fear_greed")),
        ("long_pct", pick(["long_pct"])),
        ("funding_pct", pick(["funding_pct"], "funding_rate")),
    ):
        if got is not None:
            out[metric] = got
    return out


def alert_condition_met(observed: float, operator: str, threshold: float) -> bool:
    if operator == ">=":
        return observed >= threshold
    if operator == "<=":
        return observed <= threshold
    return False


def alert_cooldown_left(rule: dict, now: datetime | None = None) -> int:
    """쿨다운이 남은 초. 아직 발송 이력이 없거나 시각이 깨졌으면 0."""
    last = rule.get("last_triggered_at")
    if not last:
        return 0
    try:
        last_dt = config.parse_kst(str(last))
    except Exception:  # noqa: BLE001
        return 0
    now = now or config.now_kst()
    elapsed = (now - last_dt).total_seconds()
    if elapsed < 0:  # 미래 시각은 기록 오류로 보고 쿨다운을 걸지 않는다
        return 0
    minutes = int(rule.get("cooldown_minutes") or config.ALERT_COOLDOWN_MINUTES)
    return max(0, int(minutes * 60 - elapsed))


# 야간(22:00–07:00 KST) 알림 — 회원이 '내 알림 설정'에서 끄면 그 시간대에는 보내지 않고 기록만 남긴다.
# 회원으로 등록되지 않은 번호·기본값은 지금까지처럼 받는다(기본 동작을 바꾸지 않는다).
QUIET_START_HOUR = 22
QUIET_END_HOUR = 7


def is_quiet_hours(when: datetime | None = None) -> bool:
    """지금이 야간 구간(22:00–07:00 KST)인지."""
    hour = (when or config.now_kst()).hour
    return hour >= QUIET_START_HOUR or hour < QUIET_END_HOUR


def is_quiet_hours_for(conn, phone: str | None, when: datetime | None = None) -> bool:
    """회원이 정한 조용 시간(기본 22:00–07:00 KST)인지 — 끈 회원·비회원은 False(지금처럼 발송)."""
    window = db.member_quiet_window(conn, phone)
    if not window:
        return False
    return db.in_quiet_window(window, (when or config.now_kst()).strftime("%H:%M"))


def send_telegram_mirror(conn, member: dict | None, text: str, kind: str,
                         reference: str | None = None, now: datetime | None = None) -> bool:
    """텔레그램을 연결한 회원에게 같은 알림을 한 번 더 보낸다(설정 안 됐으면 조용히 건너뜀).

    발송·기록은 push_service.mirror_telegram 한 곳에서 한다(속보 푸시도 같은 함수를 쓴다).
    """
    import push_service  # 순환 임포트 방지

    return push_service.mirror_telegram(conn, member, text, kind, reference, now)


def _push_alert(conn, phone: str, message: str, kind: str = "market_alert",
                reference: str | None = None, now: datetime | None = None,
                member: dict | None = None) -> dict:
    """기존 알림 1건을 웹 푸시로만 보낸다(문자 발송 없음).

    `send_fn` 훅과 같은 모양({"ok", "sent", "test_mode", "no_subscription"})을 돌려줘
    호출한 쪽이 발송 결과·사유를 그대로 기록할 수 있게 한다.
    """
    import push_service  # 순환 임포트 방지

    payload = push_service.build_alert_payload(
        message, kind=kind,
        url="/#alerts" if kind != "digest" else "/#breaking",
        tag=f"claredex-{kind}",
    )
    outcome = push_service.send_alert_to_phone(conn, phone, payload)
    ok = bool(outcome.get("sent"))
    channel = "web_push"
    if ok:
        send_telegram_mirror(conn, member, message, kind, reference, now)
    elif outcome.get("no_subscription") and member and str(member.get("telegram_chat_id") or "").strip():
        # P0-3 폴백: 이 기기 푸시 구독이 없어도 텔레그램을 연결한 회원이면 그 대화로 한 번 보낸다.
        #   (mirror_telegram 은 자기 발송 기록을 스스로 남긴다 — 여기서 또 남기지 않는다)
        if send_telegram_mirror(conn, member, message, kind, reference, now):
            ok = True
            channel = "telegram"
    # P0-3: 발송 기록은 여기(호출자)에서 1줄만 남겼다 — 예전에는 _push_alert 와 evaluate 가
    #   각각 남겨 같은 알림이 두 줄로 보였다. 이제 발송 1회 = 이력 1줄.
    status = "sent" if ok else ("no_subscription" if outcome.get("no_subscription") else "failed")
    db.log_delivery(
        conn, channel=channel, kind=kind, status=status, phone=phone,
        user_id=(member or {}).get("id"), reference=reference, detail=message,
        when=now, delivered_at=config.iso_kst(now) if ok else None,
    )
    return {"ok": ok, "sent": ok, "test_mode": False, "channel": channel,
            "no_subscription": bool(outcome.get("no_subscription")),
            "fallback": channel == "telegram",
            "subscriptions": outcome.get("total"), "failed": outcome.get("failed")}


def dispatch_daily_digests(conn, now: datetime | None = None, send_fn=None) -> dict:
    """하루 한 번 요약 모드 회원의 쌓인 알림을 아침(08:00 KST) 웹 푸시 한 통으로 보낸다.

    문자(SMS)는 보내지 않는다 — 이 기기에서 켜 둔 웹 푸시 구독으로만 나간다.
    """
    now = now or config.now_kst()
    result = {"ok": True, "sent": 0, "failed": 0, "groups": 0, "skipped": None}
    if now.hour != db.DELIVERY_DIGEST_HOUR:
        result["skipped"] = "not_window"
        return result
    since = config.iso_kst(now - timedelta(hours=48))
    groups = db.queued_digest_groups(conn, since)
    result["groups"] = len(groups)
    # 48시간이 지나도록 보내지 못한 묶음은 '놓침'으로 남긴다(보낸 것처럼 바꾸지 않는다).
    expired = conn.execute(
        "UPDATE alert_deliveries SET status = 'missed',"
        " detail = COALESCE(detail, '') || ' · 48시간 안에 보내지 못했습니다'"
        " WHERE status = 'digest_queued' AND created_at < ?", (since,))
    if expired.rowcount:
        conn.commit()
    if not groups:
        return result
    import push_service  # 순환 임포트 방지

    for group in groups:
        items = group.get("items") or []
        head = f"[클레어덱스 아침 요약] 밤사이 알림 {len(items)}건"
        details = [str(i.get("detail") or "") for i in items if i.get("detail")]
        message = " · ".join([head] + details[:3]) if details else head
        payload = push_service.build_alert_payload(
            message, kind="digest", url="/#breaking", tag="claredex-digest")
        try:
            outcome = push_service.send_alert_to_phone(conn, group["phone"], payload, send_fn=send_fn)
        except Exception as exc:  # noqa: BLE001
            outcome = {"ok": False, "sent": 0, "failed": 1, "error": str(exc)}
        ok = bool(outcome.get("sent"))
        channel = "web_push"
        if not ok and outcome.get("no_subscription"):
            # P0-3: 푸시 구독이 없는 회원도 텔레그램을 연결해 두었으면 아침 요약을 그 대화로 보낸다.
            member = db.get_user_by_phone(conn, group["phone"])
            if send_telegram_mirror(conn, member, message, "digest", f"digest:{len(items)}", now):
                ok = True
                channel = "telegram"
        status = "sent" if ok else ("no_subscription" if outcome.get("no_subscription") else "failed")
        db.mark_digest_sent(conn, group["ids"], "digest_sent" if ok else "missed",
                            delivered_at=config.iso_kst(now) if ok else None)
        db.log_delivery(conn, channel=channel, kind="digest", status=status,
                        phone=group["phone"], user_id=group.get("user_id"),
                        reference=f"digest:{len(items)}", detail=message, when=now,
                        delivered_at=config.iso_kst(now) if ok else None)
        if ok:
            result["sent"] += 1
        else:
            result["failed"] += 1
    log(f"[아침 요약] {result['sent']}건 발송(묶음 {result['groups']} · 실패 {result['failed']})")
    return result


def format_alert_message(rule: dict, observed: float, when: datetime | None = None) -> str:
    """문자에 그대로 들어가는 1줄 경보."""
    metric = rule.get("metric") or ""
    operator = rule.get("operator") or ">="
    symbol = "≥" if operator == ">=" else "≤"
    when = when or config.now_kst()
    return (
        f"{ALERT_MESSAGE_PREFIX} {config.alert_metric_label(metric)} "
        f"{config.fmt_alert_value(metric, observed)} {symbol} "
        f"{config.fmt_alert_value(metric, rule.get('threshold'))} 조건 도달 · "
        f"{config.fmt_kst(when, '%m-%d %H:%M')} KST"
    )


def evaluate_market_alerts(conn, market_payload: dict | None, send_fn=None,
                            now: datetime | None = None) -> dict:
    """활성 지표 조건 알림 규칙과 현재 지표를 비교해 조건 도달 시 웹 푸시를 보낸다.

    · 문자(SMS)는 보내지 않는다 — 회원이 이 기기에서 켜 둔 웹 푸시로만 나간다.
    · send_fn(phone, text) 는 테스트용 발송 훅이며, 기본은 `_push_alert`(웹 푸시) 이다.
    · 쿨다운(cooldown_minutes, 기본 360분) 안의 같은 규칙은 다시 보내지 않는다.
    · 발송에 성공했을 때만 last_triggered_at 을 갱신한다. 실패는 alert_logs 에 남긴다.
    """
    now = now or config.now_kst()
    default_push = send_fn is None
    if default_push:
        def send_fn(phone: str, text: str) -> dict:  # 웹 푸시 전용 (문자 없음)
            member = None
            try:
                member = db.get_user_by_phone(conn, phone)
            except Exception:  # noqa: BLE001
                member = None
            return _push_alert(conn, phone, text, kind="market_alert", now=now, member=member)

    observed_all = alert_metric_values(market_payload)
    rules = db.list_active_alert_rules(conn)
    result: dict = {
        "ok": True, "checked": 0, "matched": 0, "sent": 0, "test_mode": 0,
        "skipped_cooldown": 0, "skipped_quiet": 0, "digest_queued": 0, "failed": 0,
        "no_subscription": 0, "missing_metrics": [], "triggers": [],
    }
    missing: set[str] = set()
    for rule in rules:
        metric = rule.get("metric") or ""
        observed = observed_all.get(metric)
        if observed is None:
            missing.add(metric)
            continue
        result["checked"] += 1
        if not alert_condition_met(observed, rule.get("operator") or "", float(rule["threshold"])):
            continue
        result["matched"] += 1
        left = alert_cooldown_left(rule, now)
        if left > 0:
            result["skipped_cooldown"] += 1
            result["triggers"].append({
                "rule_id": rule["id"], "phone": rule["phone"], "metric": metric,
                "observed": observed, "status": "cooldown", "cooldown_left": left,
            })
            continue

        message = format_alert_message(rule, observed, now)
        member = None
        try:
            if rule.get("user_id"):
                member = db.get_user_by_id(conn, int(rule["user_id"]))
        except Exception:  # noqa: BLE001
            member = None
        # 하루 한 번 요약 모드: 지금 보내지 않고 아침 묶음에 쌓아 둔다(버리지 않는다).
        if db.member_delivery_mode(conn, rule["phone"]) == "daily_digest":
            db.queue_digest_delivery(
                conn, phone=rule["phone"], channel="web_push", kind="market_alert",
                reference=f"rule:{rule['id']}", detail=message,
                user_id=(member or {}).get("id"), when=now,
            )
            db.mark_alert_rule_triggered(conn, int(rule["id"]), config.iso_kst(now))
            result["digest_queued"] += 1
            result["triggers"].append({
                "rule_id": rule["id"], "phone": rule["phone"], "metric": metric,
                "observed": observed, "status": "digest_queued", "message": message,
            })
            continue
        # 조용 시간(기본 22:00–07:00 KST)을 정한 회원은 그 시간에 보내지 않고 사유를 남긴다.
        if is_quiet_hours_for(conn, rule["phone"], now):
            result["skipped_quiet"] += 1
            db.log_alert_delivery(
                conn, int(rule["id"]), rule["phone"], metric, observed, message,
                "quiet_hours", config.iso_kst(now),
            )
            db.log_delivery(conn, channel="web_push", kind="market_alert", status="quiet_hours",
                            phone=rule["phone"], user_id=(member or {}).get("id"),
                            reference=f"rule:{rule['id']}", detail=message, when=now)
            result["triggers"].append({
                "rule_id": rule["id"], "phone": rule["phone"], "metric": metric,
                "observed": observed, "status": "quiet_hours", "message": message,
            })
            continue
        try:
            sent = send_fn(rule["phone"], message)
        except Exception as exc:  # noqa: BLE001 — 한 건 실패가 전체 평가를 멈추지 않는다
            sent = {"ok": False, "error": str(exc)}
        if isinstance(sent, bool):
            sent = {"ok": sent, "sent": sent}
        sent = sent if isinstance(sent, dict) else {"ok": False, "error": "발송 결과를 확인할 수 없습니다."}
        ok = bool(sent.get("ok"))
        no_subscription = bool(sent.get("no_subscription"))
        if ok:
            status = "sent"
            db.mark_alert_rule_triggered(conn, int(rule["id"]), config.iso_kst(now))
            result["sent"] += 1
        elif no_subscription:
            # 이 번호로 켜 둔 웹 푸시가 없다 — 1분 루프마다 다시 판정하지 않게 쿨다운을 걸고 사유를 남긴다.
            status = "no_subscription"
            db.mark_alert_rule_triggered(conn, int(rule["id"]), config.iso_kst(now))
            result["no_subscription"] += 1
        else:
            status = "failed"
            result["failed"] += 1
        db.log_alert_delivery(
            conn, int(rule["id"]), rule["phone"], metric, observed, message, status,
            config.iso_kst(now),
        )
        # 기본 경로(_push_alert)는 자기 발송 기록을 1줄 남긴다 — 여기서 또 남기지 않는다(중복 이력 방지).
        if not default_push:
            db.log_delivery(conn, channel="web_push", kind="market_alert", status=status,
                            phone=rule["phone"], user_id=(member or {}).get("id"),
                            reference=f"rule:{rule['id']}", detail=message, when=now,
                            delivered_at=config.iso_kst(now) if status == "sent" else None)
        if status == "sent" and not default_push:
            # 테스트 훅으로 보낸 경우에도 텔레그램 사본은 같은 규칙으로 보낸다
            # (기본 웹 푸시 경로는 _push_alert 안에서 이미 보냈다 — 두 번 보내지 않는다)
            send_telegram_mirror(conn, member, message, "market_alert",
                                 f"rule:{rule['id']}", now)
        result["triggers"].append({
            "rule_id": rule["id"], "phone": rule["phone"], "metric": metric,
            "observed": observed, "status": status, "message": message,
        })
    result["missing_metrics"] = sorted(missing)
    log(
        f"[비상벨] 활성 규칙 {len(rules)}개 · 판정 {result['checked']}개 · 조건 도달 {result['matched']}개 "
        f"· 발송 {result['sent']}건 · 푸시 미연결 {result['no_subscription']}건 "
        f"· 쿨다운 {result['skipped_cooldown']}건 · 야간 보류 {result['skipped_quiet']}건 "
        f"· 아침 묶음 {result['digest_queued']}건 · 실패 {result['failed']}건"
    )
    return result


# ------------------------------------------------------------------ 글 저장


def _is_fresh(published_iso: str | None, verified_iso: str) -> bool:
    if not published_iso:
        return False
    try:
        return (config.parse_kst(verified_iso) - config.parse_kst(published_iso)) <= timedelta(hours=24)
    except Exception:
        return False


def _coin_daily_candles(symbol: str = "BTC", count: int = 200) -> list[dict]:
    """업비트 일봉 — 급변 글의 '과거 같은 크기 하락 뒤 24시간 분포' 계산용(공개 시세)."""
    url = f"https://api.upbit.com/v1/candles/days?market=KRW-{symbol}&count={min(max(count, 30), 200)}"
    data = http_json(url, timeout=15)
    return list(data) if isinstance(data, list) else []


def coin_history(symbol: str, stage: int, rise: bool = False) -> dict | None:
    """과거 같은 크기(±stage%) 이상 움직인 날의 다음 날 변동 분포(우리 캔들 데이터)."""
    try:
        candles = _coin_daily_candles(symbol)
    except Exception as exc:  # noqa: BLE001 — 실패하면 과거 기록을 표시하지 않는다(지어내지 않음)
        log(f"[{symbol}] 과거 분포 계산용 일봉 실패: {exc}")
        return None
    changes: list[float] = []
    for i in range(1, len(candles) - 1):
        today, prev = candles[i], candles[i - 1]
        try:
            day_change = (float(today["trade_price"]) / float(prev["trade_price"]) - 1) * 100
            next_change = (float(candles[i - 1]["trade_price"]) / float(today["trade_price"]) - 1) * 100
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            continue
        if (day_change >= stage) if rise else (day_change <= -stage):
            changes.append(next_change)
    return content.card_schema.coin_drop_history(changes)


def record_fng_daily(conn, payload: dict | None) -> None:
    """공포탐욕지수 일별 값 저장 — 구간 체류 일수·이후 7일 분포의 표본이 된다."""
    item = _fng_item(payload)
    if not item:
        return
    day = content.daily_index_day(item.get("as_of")) or config.now_kst().date().isoformat()
    try:
        value = float(item.get("value"))
    except (TypeError, ValueError):
        return
    try:
        db.upsert_metric_daily(conn, "fear_greed", day, value, str(item.get("source") or "Alternative.me"))
    except Exception as exc:  # noqa: BLE001
        log(f"[공포탐욕] 일별 저장 실패: {exc}")


def _fng_bucket(value: float) -> tuple[float, float]:
    if value <= 10:
        return (-1, 10)
    if value <= 25:
        return (11, 25)
    if value <= 45:
        return (26, 45)
    if value <= 55:
        return (46, 55)
    if value <= 75:
        return (56, 75)
    return (76, 101)


def fng_band_stats(conn, value: float) -> dict:
    """이 구간에 있었던 과거 일수와 그 뒤 7일 BTC 분포(우리 기록 + 공개 일봉으로만 계산)."""
    low, high = _fng_bucket(value)
    rows = db.list_metric_daily(conn, "fear_greed", 365)
    in_band = [r for r in rows if low <= float(r["value"]) <= high]
    out = {"days": len(in_band) if rows else None, "next7": None}
    if not in_band:
        return out
    try:
        candles = _coin_daily_candles("BTC", 200)
    except Exception:  # noqa: BLE001
        return out
    closes: dict[str, float] = {}
    order: list[str] = []
    for candle in reversed(candles):
        day = str(candle.get("candle_date_time_kst") or "")[:10]
        try:
            closes[day] = float(candle["trade_price"])
            order.append(day)
        except (KeyError, TypeError, ValueError):
            continue
    changes: list[float] = []
    for row in in_band:
        day = str(row.get("date_kst"))
        if day not in closes:
            continue
        try:
            idx = order.index(day)
        except ValueError:
            continue
        if idx + 7 >= len(order):
            continue
        later = closes[order[idx + 7]]
        if closes[day]:
            changes.append((later / closes[day] - 1) * 100)
    if len(changes) >= 5:
        ordered = sorted(changes)
        mid = len(ordered) // 2
        median = ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2
        out["next7"] = {"n": len(changes), "median": round(median, 2),
                        "min": round(min(changes), 2), "max": round(max(changes), 2),
                        "up": sum(1 for c in changes if c > 0),
                        "down": sum(1 for c in changes if c < 0),
                        "period": f"{rows[0]['date_kst']}~{rows[-1]['date_kst']}" if rows else None}
    return out


def apply_quality_gate(conn, posts: list[dict]) -> dict[str, int]:
    """글마다 품질 점수·경고를 계산해 발행/초안을 정한다.

    같은 문장이 여러 글에 반복되는지는 DB 전체 글 + 이번에 들어온 글을 함께 세서 판단한다.
    """
    existing = db.list_posts(conn, limit=240, include_hidden=True)
    repeat_counts = content.sentence_repeat_counts(existing + posts)
    summary = {"published": 0, "draft": 0}
    for post in posts:
        report = content.evaluate_quality(post, repeat_counts=repeat_counts)
        flags = list(report["flags"])
        # P1 정보 카드 품질 게이트 — 차단 사유 8종. 카드가 없는 옛 글에는 적용하지 않는다.
        card_flags: list[dict] = []
        if post.get("card"):
            card_flags = content.card_schema.gate(post["card"], post)
            post["card_flags"] = card_flags
            for item in card_flags:
                if item["code"] not in flags:
                    flags.append(item["code"])
        post["quality_score"] = report["score"]
        post["quality_flags"] = flags
        post["status"] = "draft" if card_flags else content.quality_gate(post)
        summary[post["status"]] = summary.get(post["status"], 0) + 1
        if post["status"] == "draft":
            log(f"  · 초안 보류 [{post['quality_score']}점] {post['title'][:52]} "
                f"— {', '.join(content.QUALITY_FLAG_LABELS.get(f, f) for f in report['flags'])}")
    return summary


def store_posts(conn, posts: list[dict], max_new: int | None = None) -> tuple[list[dict], int, int]:
    """새 글을 저장한다. max_new 가 있으면 그 수만큼만 저장하고 나머지는 다음 실행으로 미룬다."""
    quality = apply_quality_gate(conn, posts)
    log(f"[품질] 발행 {quality.get('published', 0)}건 · 초안 보류 {quality.get('draft', 0)}건")
    new_posts: list[dict] = []
    duplicates = 0
    deferred = 0
    for post in posts:
        post.setdefault("created_at", config.iso_kst())
        post["is_member_early"] = _is_fresh(post.get("published_at"), post["verified_at"])
        if max_new is not None and len(new_posts) >= max_new:
            deferred += 1
            continue
        post_id, created = db.insert_post(conn, post)
        if not created:
            duplicates += 1
            continue
        row = dict(post, id=post_id)
        image_path = thumbnail.render(row)
        rel = f"/images/posts/{post_id}.png"
        conn.execute("UPDATE posts SET image_path = ? WHERE id = ?", (rel, post_id))
        conn.commit()
        new_posts.append(dict(row, image_path=rel))
        state = "초안" if post.get("status") == "draft" else "공개"
        log(f"  + [{post_id}] {post['source_grade']} · {state} | {post['title'][:60]} → {image_path.name}")
    return new_posts, duplicates, deferred


def _fng_item(payload: dict | None) -> dict | None:
    """collect_market() 결과에서 공포탐욕 item 만 꺼낸다."""
    for item in (payload or {}).get("items") or []:
        if isinstance(item, dict) and item.get("key") == "fear_greed":
            return item
    return None


def fng_band(value: object) -> str:
    """공포탐욕 구간 — fear(15 이하) · greed(75 이상) · neutral(그 사이)."""
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return ""
    if number <= content.SHOCK_FNG_LOW:
        return "fear"
    if number >= content.SHOCK_FNG_HIGH:
        return "greed"
    return "neutral"


FNG_BAND_LABELS = {"fear": "극단적 공포 구간(15 이하)", "greed": "극단적 탐욕 구간(75 이상)",
                   "neutral": "중립 구간(16~74)"}

# 공포탐욕이 구간에서 **벗어난** 날의 속보 — 시장_shock_signals 는 기준선을 넘은 값만 보므로,
# '15 이하 → 16 이상' 처럼 기준선을 빠져나오는 순간은 여기서 따로 만든다.
FNG_EXIT_RULES = {
    "exit_fear": {"id": "fng_fear_exit", "kind": "fng", "item": "fear_greed", "field": "value",
                  "op": ">=", "threshold": content.SHOCK_FNG_LOW + 1,
                  "suffix": "극단적 공포 구간 이탈",
                  "conclusion_phrase": "극단적 공포 구간(15 이하)을 벗어났"},
    "exit_greed": {"id": "fng_greed_exit", "kind": "fng", "item": "fear_greed", "field": "value",
                   "op": "<=", "threshold": content.SHOCK_FNG_HIGH - 1,
                   "suffix": "극단적 탐욕 구간 이탈",
                   "conclusion_phrase": "극단적 탐욕 구간(75 이상)을 벗어났"},
}


def load_fng_state() -> dict:
    """직전에 관측한 공포탐욕 상태(value · 지수 날짜 · 구간 · 그 이전 상태)."""
    try:
        data = json.loads(FNG_STATE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001 — 상태 파일이 없거나 깨져도 수집은 계속한다
        return {}


def save_fng_state(value: float, day: str, band: str, prev: dict | None = None) -> None:
    """관측 상태를 원자적으로 남긴다(다음 실행이 '구간이 바뀌었나'를 판단하는 근거)."""
    payload = {"value": int(round(float(value))), "day": day, "band": band,
               "observed_at": config.iso_kst(), "prev": prev or {}}
    try:
        FNG_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = FNG_STATE_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(FNG_STATE_PATH)
    except Exception as exc:  # noqa: BLE001
        log(f"[공포탐욕] 상태 저장 실패: {exc}")


def fng_baseline(item: dict | None) -> tuple[str, str]:
    """직전 구간과 그 근거 — 상태 파일 → 전일 지수(API) 순서. 모르면 ("", "")."""
    item = item or {}
    day = content.daily_index_day(item.get("as_of")) or ""
    state = load_fng_state()
    state_day = str(state.get("day") or "")
    if state and state.get("band"):
        if day and state_day and state_day >= day:
            # 같은 지수를 이미 오늘 봤다 → 그 직전 기록이 기준이다.
            prev = state.get("prev") or {}
            if prev.get("band"):
                return str(prev["band"]), f"직전 지수 {int(prev.get('value'))} ({prev.get('day')})"
            return "", ""
        return str(state["band"]), f"직전 관측 {int(state.get('value'))} ({state_day})"
    prev_value = item.get("prev_value")
    if isinstance(prev_value, (int, float)) and not isinstance(prev_value, bool):
        return fng_band(prev_value), f"전일 지수 {int(prev_value)}"
    return "", ""


def fng_transition(item: dict | None) -> tuple[str, str]:
    """(변화, 설명) — enter_fear · exit_fear · enter_greed · exit_greed · hold · ""(직전 미상)."""
    item = item or {}
    band = fng_band(item.get("value"))
    if not band:
        return "", "지수 없음"
    prev, how = fng_baseline(item)
    if not prev:
        return "", "직전 상태 미상"
    if prev == band:
        return "hold", f"{FNG_BAND_LABELS[band]} 유지 · {how}"
    if band == "fear":
        return "enter_fear", f"{FNG_BAND_LABELS['fear']} 진입 · {how}"
    if band == "greed":
        return "enter_greed", f"{FNG_BAND_LABELS['greed']} 진입 · {how}"
    return f"exit_{prev}", f"{FNG_BAND_LABELS[prev]} 이탈 · {how}"


def record_fng_observation(payload: dict | None, conn=None) -> dict:
    """이번 실행에서 본 지수를 상태로 남긴다(지수 날짜가 바뀌면 이전 값을 prev 로 보존).

    구간 이동 글을 만들어야 하는 날인데 그 글이 아직 DB 에 없으면(발행 상한으로 밀렸거나 저장 실패)
    상태를 넘기지 않는다 — 다음 실행이 같은 이동을 다시 시도한다.
    """
    item = _fng_item(payload)
    if not item:
        return {}
    value = item.get("value")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return {}
    day = content.daily_index_day(item.get("as_of")) or ""
    band = fng_band(value)
    change, _ = fng_transition(item)
    due_rule = {"enter_fear": "fng_fear", "enter_greed": "fng_greed",
                "exit_fear": "fng_fear_exit", "exit_greed": "fng_greed_exit"}.get(change)
    if conn is not None and due_rule:
        try:
            saved = db.shock_post_exists(conn, day, due_rule, title_prefix="공포탐욕지수")
        except Exception:  # noqa: BLE001
            saved = True  # 확인 실패로 상태를 멈춰 영원히 재시도하지는 않는다
        if not saved:
            log("[공포탐욕] 구간 이동 글이 아직 저장되지 않아 상태를 넘기지 않습니다(다음 실행 재시도)")
            return {}
    state = load_fng_state()
    state_day = str(state.get("day") or "")
    if state and state_day == day and day:
        save_fng_state(float(value), day, band, prev=state.get("prev") or {})
    else:
        prev = {"value": state.get("value"), "day": state_day, "band": state.get("band")} if state else {}
        save_fng_state(float(value), day, band, prev=prev)
    return {"value": int(round(float(value))), "day": day, "band": band}


def fng_exit_signals(payload: dict | None) -> list[dict]:
    """구간을 벗어난 날에만 만드는 '구간 이동' 신호 1건(없으면 빈 목록)."""
    item = _fng_item(payload)
    if not item:
        return []
    change, why = fng_transition(item)
    rule = FNG_EXIT_RULES.get(change)
    value = item.get("value")
    if not rule or isinstance(value, bool) or not isinstance(value, (int, float)):
        return []
    return [{"rule": rule, "item": item, "observed": float(value),
             "values": (payload or {}).get("values") or {}, "detail": why}]


def filter_shock_signals(conn, signals: list[dict], today: str | None = None) -> tuple[list[dict], str]:
    """발행할 급변 신호만 남긴다.

    · 공포탐욕지수는 하루 1번(UTC 00:00 = KST 09:00) 갱신되는 지표다. '오늘(KST)' 지수가
      아니면 발행하지 않는다. 자정 직후 실행이 전날 09:00 지수를 오늘 글로 올려
      15시간 빠른 시각이 되던 문제와, 같은 지수를 두 날짜로 중복 발행하던 문제를 함께 막는다.
    · 공포탐욕은 **구간(15 이하 · 75 이상)이 바뀐 날만** 속보를 만든다. 같은 구간이 이어지는
      날에 같은 속보를 매일 다시 올리지 않는다(구간 이동 글은 fng_exit_signals 가 따로 만든다).
    · 같은 날 같은 조건의 글(예전 키 형식 포함)이 이미 있으면 건너뛴다.

    돌려주는 값: (남길 신호, 건너뛴 이유 요약)
    """
    day = today or config.now_kst().date().isoformat()
    kept: list[dict] = []
    skipped: list[str] = []
    for signal in signals:
        rule = signal.get("rule") or {}
        item = signal.get("item") or {}
        if rule.get("kind") == "fng":
            index_day = content.daily_index_day(item.get("as_of"))
            if index_day != day:
                skipped.append(f"{rule.get('id')}(지수 {index_day or '?'} · 오늘 갱신 전)")
                continue
            change, why = fng_transition(item)
            if change == "hold":
                skipped.append(f"{rule.get('id')}({why})")
                continue
            try:
                if db.shock_post_exists(conn, index_day, str(rule.get("id")),
                                        title_prefix="공포탐욕지수"):
                    skipped.append(f"{rule.get('id')}(오늘 지수 이미 발행)")
                    continue
            except Exception:  # noqa: BLE001 — 중복 검사 실패가 수집을 멈추지 않는다
                pass
        kept.append(signal)
    return kept, ", ".join(skipped)


def run(fed_limit: int = 5, sec_limit: int = 2, collect_market_too: bool = True,
        max_new: int | None = None, rss_limit: int = 5) -> dict:
    """수집 1회 — 크론·어드민이 같이 불러도 한 번만 돌도록 실행 락을 먼저 잡는다.

    락을 못 잡으면 아무 것도 건드리지 않고 skipped 를 돌려준다(상태 파일은 부른 쪽이 기록).
    """
    if not acquire_run_lock():
        log("[수집] 다른 실행이 이미 진행 중입니다 — 이번 호출은 건너뜁니다.")
        return {
            "new": 0, "drafts": 0, "published": 0, "duplicates": 0, "deferred": 0,
            "max_new": max_new, "total": None,
            "source_status": {"run": "skip (다른 실행 진행 중)"},
            "skipped": "already_running",
        }
    try:
        return _run_once(fed_limit=fed_limit, sec_limit=sec_limit,
                         collect_market_too=collect_market_too, max_new=max_new,
                         rss_limit=rss_limit)
    finally:
        release_run_lock()


def _run_once(fed_limit: int = 5, sec_limit: int = 2, collect_market_too: bool = True,
              max_new: int | None = None, rss_limit: int = 5) -> dict:
    config.ensure_dirs()
    db.init_db()
    verified_at = config.iso_kst()
    conn = db.connect()

    posts: list[dict] = []
    source_status: dict[str, str] = {}

    try:
        fed_items = fetch_fed(limit=fed_limit)
        for item in fed_items:
            body = fetch_article_text(item["link"], title=item.get("title") or "")
            posts.append(content.fed_post(item, verified_at, source_text=body))
        source_status["fed"] = f"ok ({len(fed_items)})"
    except Exception as exc:  # noqa: BLE001
        source_status["fed"] = f"fail: {exc}"
        log(f"[Fed] 수집 실패: {exc}")

    try:
        sec_items = fetch_sec(limit_per_company=sec_limit)
        for company, filing in sec_items:
            body = fetch_article_text(sec_document_url(company, filing))
            exhibit = fetch_sec_exhibit(company, filing)
            posts.append(content.sec_post(company, filing, verified_at, source_text=body,
                                          exhibit_text=exhibit))
        source_status["sec"] = f"ok ({len(sec_items)})"
    except Exception as exc:  # noqa: BLE001
        source_status["sec"] = f"fail: {exc}"
        log(f"[SEC] 수집 실패: {exc}")

    try:
        dart_posts, dart_status = collect_dart_posts(verified_at, conn=conn)
        posts.extend(dart_posts)
        source_status["dart"] = dart_status
    except Exception as exc:  # noqa: BLE001
        source_status["dart"] = f"fail: {exc}"
        log(f"[DART] 수집 실패: {exc}")

    try:
        ecos_last = fetch_ecos()
        if ecos_last:
            source_status["ecos"] = (f"ok (기준금리 {ecos_last.get('DATA_VALUE')}% · "
                                     f"{ecos_last.get('TIME')})")
        else:
            ecos_state = ECOS_LAST_RUN.get("status") or "fail"
            # 키 없음도 '건너뜀'이 아니라 고쳐야 할 상태(no-key)로 보인다.
            source_status["ecos"] = f"{ecos_state}: {ECOS_LAST_RUN.get('reason') or '수집 실패'}"
    except Exception as exc:  # noqa: BLE001
        source_status["ecos"] = f"fail: {exc}"

    # 공식 거시·경제 RSS 4종 — 피드 하나가 실패해도 나머지는 그대로 수집한다.
    for source_key in content.RSS_SOURCES:
        status_key = f"rss_{source_key}"
        try:
            rss_items = fetch_rss(source_key, limit=rss_limit)
            for item in rss_items:
                body = fetch_rss_article(source_key, item)
                posts.append(content.rss_post(source_key, item, verified_at, source_text=body))
            source_status[status_key] = f"ok ({len(rss_items)})"
        except Exception as exc:  # noqa: BLE001
            source_status[status_key] = f"fail: {exc}"
            log(f"[RSS:{source_key}] 수집 실패: {exc}")

    # 거래소 공지 — 업비트·빗썸·바이낸스. 한 곳이 막혀도 나머지는 그대로 수집한다.
    for exchange, fetcher in (("upbit", fetch_upbit_notices),
                              ("bithumb", fetch_bithumb_notices),
                              ("binance", fetch_binance_notices)):
        try:
            notices = fetcher()
            picked = [notice for notice in notices
                      if content.exchange_notice_kind(notice.get("title") or "",
                                                      notice.get("category") or "")]
            picked.sort(key=lambda n: n.get("published_kst")
                        or datetime.min.replace(tzinfo=config.KST), reverse=True)
            picked = picked[:EXCHANGE_NOTICE_LIMIT]
            for notice in picked:
                posts.append(content.exchange_notice_post(
                    notice, verified_at, source_text=notice.get("source_text") or ""))
            source_status[exchange] = (
                f"ok ({len(notices)}건 · 채택 {len(picked)})" if notices else "none")
        except Exception as exc:  # noqa: BLE001
            source_status[exchange] = f"fail: {exc}"
            log(f"[{exchange}] 공지 수집 실패: {exc}")

    # 시장 지표를 먼저 모아 급변 속보까지 글 목록에 넣은 뒤에 저장한다.
    # (속보·공시가 한 실행의 발행 상한(max_new) 안에서 가장 최근 글로 먼저 나가도록)
    market_payload = None
    if collect_market_too:
        try:
            market_payload = collect_market()
            save_market_cache(market_payload)
            source_status["market"] = f"ok ({len(market_payload['items'])})"
        except Exception as exc:  # noqa: BLE001
            source_status["market"] = f"fail: {exc}"
            log(f"[시장 지표] 수집 실패: {exc}")
        if market_payload:
            try:
                record_fng_daily(conn, market_payload)
            except Exception as exc:  # noqa: BLE001
                log(f"[공포탐욕] 일별 기록 실패: {exc}")
            try:
                shock_signals = content.market_shock_signals(market_payload)
                # 공포탐욕: 구간을 벗어난 날은 기준선 신호가 아니라 '이탈' 글을 만든다.
                shock_signals = shock_signals + fng_exit_signals(market_payload)
                kept, skipped = filter_shock_signals(conn, shock_signals)
                day = config.now_kst().date().isoformat()
                applied: list[str] = []      # 새로 만든 글
                upgraded: list[str] = []     # 단계가 올라 기존 글을 갱신한 것
                for signal in kept:
                    rule = signal.get("rule") or {}
                    if rule.get("kind") == "price":
                        symbol = str(rule.get("symbol") or "BTC")
                        observed = float(signal.get("observed") or 0)
                        direction = "drop" if observed < 0 else "rise"
                        stage = content.card_schema.coin_stage(observed)
                        existing = db.find_shock_post(conn, day, symbol, direction)
                        if existing:
                            old_stage = int((existing.get("card") or {}).get("stage") or 0)
                            if stage <= old_stage:
                                skipped = ", ".join(filter(None, [skipped,
                                          f"{rule.get('id')}(이미 ±{old_stage}% 단계)"]))
                                continue
                            # 단계 상승 — 새 글 대신 기존 글을 갱신하고 타임라인을 남긴다.
                            old_card = existing.get("card") or {}
                            signal["timeline"] = list(old_card.get("timeline") or []) + [{
                                "when_kst": str((signal.get("item") or {}).get("as_of") or verified_at),
                                "what": f"±{old_stage}% → ±{stage}% ({observed:+.2f}%)",
                                "value": observed}]
                            signal["history"] = old_card.get("history")
                            post = content.market_shock_post(signal, verified_at)
                            violations = content.card_schema.gate(post.get("card"), post)
                            if violations:
                                skipped = ", ".join(filter(None, [skipped,
                                          f"{rule.get('id')}(단계 갱신 게이트 실패: {violations[0]['code']})"]))
                                continue
                            db.update_shock_post(
                                conn, int(existing["id"]), title=post["title"],
                                conclusion=post["conclusion"], summary_lines=post["summary_lines"],
                                key_numbers=post["key_numbers"], market_impact=post["market_impact"],
                                importance=post["importance"], card=post["card"],
                                tags=post["tags"], source_url=post.get("source_url"),
                                published_at=post.get("published_at"))
                            refresh_share_card(conn, int(existing["id"]))
                            upgraded.append(f"{rule.get('id')}(±{old_stage}→±{stage})")
                            log(f"[급변 속보] #{existing['id']} 단계 갱신 ±{old_stage}% → ±{stage}%")
                            continue
                        signal["history"] = coin_history(symbol, stage, rise=observed > 0)
                    elif rule.get("kind") == "fng":
                        try:
                            signal["fng_stats"] = fng_band_stats(
                                conn, float((signal.get("item") or {}).get("value") or 50))
                        except Exception as exc:  # noqa: BLE001
                            log(f"[공포탐욕] 구간 통계 실패: {exc}")
                    posts.append(content.market_shock_post(signal, verified_at))
                    applied.append(str(rule.get("id") or ""))
                done = ", ".join(filter(None, [", ".join(applied),
                                               ("갱신 " + ", ".join(upgraded)) if upgraded else ""]))
                source_status["shock"] = (
                    f"ok ({done})" if done else (f"none ({skipped})" if skipped else "none")
                )
                if applied:
                    log("[급변 속보] " + ", ".join(
                        f"{s['rule']['id']}={s['observed']:+.2f}" for s in kept
                        if s["rule"]["id"] in applied))
                if skipped:
                    log(f"[급변 속보] 건너뜀 — {skipped}")
            except Exception as exc:  # noqa: BLE001
                source_status["shock"] = f"fail: {exc}"
                log(f"[급변 속보] 생성 실패: {exc}")
        else:
            source_status["shock"] = "skip (시세 없음)"
    else:
        source_status["shock"] = "skip (--no-market)"

    # 매크로 결과 글 — 발표가 지난 S 일정(BLS 고용·CPI, Fed 성명)에 원문 값을 받아 붙인다.
    try:
        macro_posts = macro_results.collect(conn, verified_at)
        if macro_posts:
            posts.extend(macro_posts)
        source_status["macro_results"] = (
            f"ok ({len(macro_posts)})" if macro_posts else
            f"none ({macro_results.LAST_RUN.get('reason') or '발표 결과 없음'})")
    except Exception as exc:  # noqa: BLE001 — 매크로 실패가 다른 수집을 막지 않는다
        source_status["macro_results"] = f"fail: {exc}"
        log(f"[macro] 결과 글 생성 실패: {exc}")

    # 최신순 정렬 후 저장 (오래된 것부터 넣어 id 가 시간순이 되도록)
    # max_new 가 있으면 "가장 최근에 나온 새 글"부터 그 수만큼만 발행한다.
    posts.sort(key=lambda p: p.get("published_at") or p["verified_at"])
    if max_new is not None:
        posts = list(reversed(posts))
    new_posts, duplicates, deferred = store_posts(conn, posts, max_new=max_new)

    # 공포탐욕 직전 상태를 넘긴다 — 내일 같은 구간이면 속보를 다시 올리지 않는다.
    # (구간 이동 글이 저장되지 않았으면 상태를 넘기지 않아 다음 실행이 다시 시도한다)
    if market_payload:
        try:
            record_fng_observation(market_payload, conn=conn)
        except Exception as exc:  # noqa: BLE001
            log(f"[공포탐욕] 상태 갱신 실패: {exc}")

    # 카드 백필(1회차) — P1 카드 배포 전에 쌓인 국내 공시 글에 정보 카드를 한 번에 몇 건씩 채운다.
    # 원문을 못 읽거나 게이트를 통과하지 못한 글은 그대로 두고, 다음 실행이 이어서 시도한다.
    try:
        backfill = backfill_cards(conn)
        if backfill["checked"]:
            reasons = " · ".join(f"{k} {v}" for k, v in sorted(backfill["reasons"].items()))
            source_status["cards"] = (f"filled {backfill['filled']} / checked {backfill['checked']}"
                                      f" · skip {backfill['skipped']}" + (f" ({reasons})" if reasons else "")
                                      + f" · fail {backfill['failed']} · 대기 {backfill['queue']}"
                                      + (f" · 공개 {backfill['promoted']}" if backfill.get("promoted") else ""))
    except Exception as exc:  # noqa: BLE001 — 백필 실패가 수집·발행을 막지 않는다
        source_status["cards"] = f"fail: {exc}"
        log(f"[카드 백필] 실패: {exc}")

    # 문구 교체(3회차) — 배포 전 글에 남은 '영향을 줄 수 있습니다' 상용구를 확인 항목으로 바꾼다.
    # 10분마다 60건씩, 글에 남은 값만 쓴다(없는 수치를 만들지 않는다).
    try:
        wording = rewrite_vague_impact(conn)
        if wording["checked"]:
            source_status["wording"] = (f"rewritten {wording['rewritten']} / checked {wording['checked']}"
                                        f" · skip {wording['skipped']} · left {wording['left']}")
        elif wording["left"]:
            source_status["wording"] = f"left {wording['left']} · wait (다음 실행 재시도)"
    except Exception as exc:  # noqa: BLE001 — 문구 교체 실패가 수집·발행을 막지 않는다
        source_status["wording"] = f"fail: {exc}"
        log(f"[문구 교체] 실패: {exc}")

    # 같은 공시 두 글(5회차 B-20) — 접수문(카드 없음)이 카드문과 겹치면 접수문을 숨긴다(삭제 아님).
    try:
        dedupe = db.dedupe_dart_posts(conn)
        if dedupe["hidden"]:
            source_status["dedupe"] = f"hidden {dedupe['hidden']} / checked {dedupe['checked']}"
    except Exception as exc:  # noqa: BLE001 — 중복 정리가 수집을 막지 않는다
        source_status["dedupe"] = f"fail: {exc}"
        log(f"[공시 중복] 실패: {exc}")

    # 원문 영어 줄 제거(4회차 B-19) — SEC·보도자료 글의 요약에 섞인 영어 문장을 걷어 낸다.
    try:
        english = rewrite_english_facts(conn)
        if english["checked"]:
            source_status["english"] = (f"rewritten {english['rewritten']} / checked {english['checked']}"
                                        f" · left {english['left']}")
        elif english["left"]:
            source_status["english"] = f"left {english['left']} · wait"
    except Exception as exc:  # noqa: BLE001 — 영어 줄 정리 실패가 수집을 막지 않는다
        source_status["english"] = f"fail: {exc}"
        log(f"[영문 요약] 실패: {exc}")

    # 공유 카드(OG) 신선도 — 백필·단계 갱신으로 제목·결론·수치가 바뀐 글만 다시 그린다.
    # 배포 직후에는 기존 카드가 모두 옛 디자인이므로 10분마다 12장씩 새 카드로 바뀐다.
    try:
        cards = refresh_share_cards(conn, limit=40, days=14)
        if cards["checked"]:
            source_status["sharecards"] = (f"refreshed {cards['refreshed']} / checked {cards['checked']}"
                                           f" · kept {cards['skipped']} · fail {cards['failed']}")
    except Exception as exc:  # noqa: BLE001 — 카드 갱신 실패가 수집을 멈추지 않는다
        source_status["sharecards"] = f"fail: {exc}"
        log(f"[공유 카드] 실패: {exc}")

    # 초안(draft)으로 보류한 글은 푸시·SNS 로 내보내지 않는다 — 공개된 글만 나간다.
    published_posts = [p for p in new_posts if p.get("status") != "draft"]
    if len(published_posts) != len(new_posts):
        log(f"[품질] 초안 {len(new_posts) - len(published_posts)}건은 알림·SNS 발행에서 제외")

    if published_posts:
        # 새로 발행된 S/A등급 속보는 이 사이트의 웹 푸시 구독자에게만 보낸다(PR #35 · 문자 없음).
        # 푸시 쪽 예외가 전체 수집을 멈추지 않게 따로 감싸고, 결과는 수집 상태에 남긴다.
        try:
            import push_service

            push_total = {"sent": 0, "failed": 0, "expired": 0, "skipped_preference": 0, "quiet_hours": 0}
            for item in published_posts:
                outcome = push_service.broadcast_breaking_post(conn, item)
                for key in push_total:
                    push_total[key] += int(outcome.get(key) or 0)
            source_status["push"] = (
                f"sent {push_total['sent']} · fail {push_total['failed']} "
                f"· expired {push_total['expired']} · pref {push_total['skipped_preference']} "
                f"· quiet {push_total['quiet_hours']}"
            )
            if push_total["sent"]:
                log(f"[웹 푸시] 발송 {push_total['sent']}건 · 만료 {push_total['expired']}건")
        except Exception as exc:  # noqa: BLE001
            source_status["push"] = f"fail: {exc}"
            log(f"[웹 푸시] 발송 실패: {exc}")

    if collect_market_too:
        # 시세 수집 직후 지표 조건 알림 판정. 알림 쪽 예외가 전체 수집을 멈추지 않게 따로 감싼다.
        if market_payload:
            try:
                alert_result = evaluate_market_alerts(conn, market_payload)
                source_status["alerts"] = (
                    f"sent {alert_result['sent']} · test {alert_result['test_mode']} "
                    f"· cooldown {alert_result['skipped_cooldown']} · fail {alert_result['failed']}"
                )
            except Exception as exc:  # noqa: BLE001
                source_status["alerts"] = f"fail: {exc}"
                log(f"[비상벨] 판정 실패: {exc}")
        else:
            source_status["alerts"] = "skip (시세 없음)"

    # SNS 발행은 하나의 게이트에서 한 번만 (`sns_schedule.run_cycle`).
    #   · **급속보 전용** — 일반 글·랜덤 슬롯 발행은 없다(2026-12-04 사용자 지시).
    #   · BTC/ETH 24시간 ±5% · 김프 급변 · S급 긴급 속보만 텔레그램+쓰레드+릴스로 즉시.
    #   · 같은 지표는 하루 한 번, 급속보끼리도 최소 30분 간격.
    #   · 온체인 인사이트(insights_collector)는 SNS 로 나가지 않는다.
    # 어떤 실패도 수집을 멈추지 않는다.
    sns_on = str(os.environ.get("SNS_AUTOPILOT_ENABLED", "1")).strip().lower() \
        not in ("0", "false", "no", "off")
    if sns_on:
        try:
            import sns_schedule

            cycle = sns_schedule.run_cycle(market=market_payload, posts=published_posts)
            gate = cycle.get("gate") or {}
            source_status["sns"] = (f"{gate.get('mode') or cycle.get('mode')} · "
                                    f"{(cycle.get('summary') or '')[:140]}").strip(" ·")
            if cycle.get("insights") is not None:
                insight_result = cycle["insights"]
                source_status["insights"] = (insight_result.get("summary")
                                             or insight_result.get("reason") or "")[:160]
            if cycle.get("autopilot") is not None:
                auto = cycle["autopilot"]
                source_status["autopilot"] = (auto.get("summary") or auto.get("reason") or "")[:160]
            if cycle.get("published"):
                log(f"[sns] {cycle.get('summary')}")
            else:
                log(f"[sns] {cycle.get('summary')}")
        except Exception as exc:  # noqa: BLE001 — SNS 실패가 수집을 멈추지 않는다
            source_status["sns"] = f"fail: {exc}"
            log(f"[sns] 실패: {exc}")

    # 아침 국내 공시 요약(3회차 B-17) — 06~11시 슬롯에 하루 1건. 급속보가 아니라 요약이므로
    # 웹 푸시·SNS 발행 뒤에 만든다(푸시·SNS 로 나가지 않는다).
    try:
        import digest as digest_mod

        digest_result = digest_mod.publish_due(conn)
        source_status["digest"] = (
            f"{digest_result.get('reason') or '-'}"
            + (f" · {digest_result['day']} {digest_result['total']}건" if digest_result.get("day") else "")
            + (f" · #{digest_result['post_id']}" if digest_result.get("post_id") and digest_result.get("created") else "")
        )
        if digest_result.get("created"):
            log(f"[공시 요약] {digest_result['day']} {digest_result['total']}건 → #{digest_result['post_id']}")
    except Exception as exc:  # noqa: BLE001 — 요약 실패가 수집을 막지 않는다
        source_status["digest"] = f"fail: {exc}"
        log(f"[공시 요약] 실패: {exc}")

    total = db.count_posts(conn)
    log("")
    log("=" * 72)
    draft_count = sum(1 for p in new_posts if p.get("status") == "draft")
    log(f"수집 완료 · 신규 {len(new_posts)}건(초안 {draft_count}건) · 중복/기존 {duplicates}건 · DB 전체 {total}건"
        + (f" · 다음 실행으로 {deferred}건 미룸" if deferred else ""))
    for key, status in source_status.items():
        log(f"  - {key:<12} {status}")
    log("=" * 72)
    conn.close()
    return {
        "new": len(new_posts),
        "drafts": draft_count,
        "published": len(published_posts),
        "duplicates": duplicates,
        "deferred": deferred,
        "max_new": max_new,
        "total": total,
        "source_status": source_status,
        "market": market_payload,
    }


def rewrite_vague_impact(conn, limit: int = 60) -> dict:
    """'영향을 줄 수 있습니다' 상용구를 '확인할 것' 사실 문장으로 바꾼다(3회차 B-04).

    새로 쓰는 글은 템플릿에서 이미 확인 항목을 쓰지만, 배포 전에 쌓인 글에는 전망성 상용구가
    남아 있다. 글에 남은 제목·출처·접수 시각·카드로만 다시 쓰고(없는 수치를 만들지 않음),
    수집기가 10분마다 limit 건씩 이어서 처리한다.
    """
    result: dict = {"checked": 0, "rewritten": 0, "skipped": 0, "failed": 0, "left": 0}
    try:
        candidates = db.vague_impact_candidates(conn, limit=limit)
    except Exception as exc:  # noqa: BLE001 — 문구 교체 실패가 수집을 막지 않는다
        result["failed"] += 1
        log(f"[문구 교체] 대상 조회 실패: {exc}")
        return result

    for post in candidates:
        result["checked"] += 1
        try:
            text = content.impact_check_line(post)
        except Exception as exc:  # noqa: BLE001
            result["failed"] += 1
            log(f"[문구 교체] #{post.get('id')} 생성 실패: {exc}")
            continue
        if not text or "영향을 줄 수" in text:
            result["skipped"] += 1
            continue
        if db.apply_impact_wording(conn, int(post["id"]), text):
            result["rewritten"] += 1
        else:
            result["skipped"] += 1
    try:
        result["left"] = db.vague_impact_count(conn)
    except Exception:  # noqa: BLE001
        result["left"] = -1
    return result


def backfill_cards(conn, limit: int = 5, days: int = 10, state_path=None) -> dict:
    """카드가 없는 최근 국내 공시 글에 정보 카드를 채운다(1회차 카드 백필).

    P1 카드 v1 은 발행 시점에만 카드를 붙였다. 그래서 배포 전에 쌓인 국내 공시 글은
    결론이 접수 안내 문장 그대로 남아 있다. DART 원문을 다시 읽어 숫자·맥락 카드를 만들고,
    품질 게이트를 통과한 카드만 저장한다(게이트 실패·원문 못 읽음은 건드리지 않는다).

    4회차: 건너뛴 글을 상태 파일에 적어 **대기열이 앞에서 막히지 않게** 한다. 예전에는
    카드로 만들 수 없는 유형(회사분할·소송·전환청구권 행사 등)이 최신 5건을 차지하면
    매 실행마다 그 5건만 다시 보고 끝나, 뒤에 쌓인 수주·유상증자·자사주 글까지 내려가지
    못했다(라이브 `filled 0 / checked 5 · skip 5` 고정).
    """
    import card as card_schema  # 순환 임포트 방지(카드 모듈은 표 파싱만 한다)

    result: dict = {"checked": 0, "filled": 0, "skipped": 0, "failed": 0, "reasons": {},
                    "excluded": 0, "queue": 0, "promoted": 0}

    def skip(reason: str, post_id=None) -> None:
        result["skipped"] += 1
        result["reasons"][reason] = int(result["reasons"].get(reason, 0)) + 1
        if post_id is not None:
            remember_skip(state, post_id, reason)

    path = _backfill_state_path(state_path)
    state = _load_backfill_state(path)
    excluded = _backfill_excluded_ids(state)
    result["excluded"] = len(excluded)

    try:
        candidates = db.card_backfill_candidates(conn, days=days, limit=limit,
                                                 exclude_ids=excluded)
    except Exception as exc:  # noqa: BLE001 — 백필 실패가 수집을 막지 않는다
        result["failed"] += 1
        log(f"[카드 백필] 대상 조회 실패: {exc}")
        return result

    for post in candidates:
        result["checked"] += 1
        try:
            url = str(post.get("source_url") or "")
            match = re.search(r"rcpNo=(\d+)", url)
            if not match:
                skip("no_rcept_no", post.get("id"))
                continue
            tags = [str(t).strip() for t in (post.get("tags") or []) if str(t).strip()]
            title = str(post.get("title") or "").strip()
            corp = tags[0] if tags else title.split(" ")[0]
            report = title[len(corp):].strip() if title.startswith(corp) else title
            if not report or card_schema.dart_type(report) is None:
                skip("unsupported_type", post.get("id"))
                continue
            body = dart_report_text(match.group(1))
            if not body.strip():
                skip("no_body", post.get("id"))
                continue
            published = str(post.get("published_at") or post.get("verified_at") or "")
            rcept_dt = published[:10].replace("-", "") or match.group(1)[:8]
            card_obj, level, _key = card_schema.dart_card(
                {"corp_name": corp, "report_nm": report, "rcept_no": match.group(1),
                 "rcept_dt": rcept_dt, "link": url},
                body, str(post.get("verified_at") or config.iso_kst()))
            violations = card_schema.gate(card_obj, post)
            if violations:
                skip("gate:" + str(violations[0].get("code")), post.get("id"))
                continue
            updated = content.with_card(dict(post), card_obj, level)
            wrote = db.apply_card_backfill(
                conn, int(post["id"]),
                conclusion=str(updated.get("conclusion") or ""),
                key_numbers=list(updated.get("key_numbers") or []),
                summary_lines=list(updated.get("summary_lines") or []),
                market_impact=str(updated.get("market_impact") or ""),
                importance=str(updated.get("importance") or "B"),
                affected_assets=list(updated.get("affected_assets") or []),
                card=card_obj)
            if not wrote:
                skip("already_carded", post.get("id"))
                continue
            result["filled"] += 1
            state.pop(str(post.get("id")), None)
            # v89: 카드만 채우고 초안으로 남기면 초안이 계속 쌓인다.
            #   카드 게이트에서만 막혔던 초안이고 새 카드가 게이트를 통과했으면 바로 공개한다.
            gate_codes = set(card_schema.GATE_LABELS)
            other_flags = [f for f in (post.get("quality_flags") or [])
                           if str(f) not in gate_codes and not str(f).startswith("gate:")]
            if (str(post.get("status") or "") == "draft" and not other_flags
                    and db.promote_gated_post(conn, int(post["id"]))):
                result["promoted"] += 1
                log(f"[카드 백필] #{post['id']} 초안 → 공개 (카드 게이트 통과)")
            log(f"[카드 백필] #{post['id']} {corp} — {card_obj.get('one_line')}")
        except Exception as exc:  # noqa: BLE001 — 한 건 실패가 나머지를 막지 않는다
            result["failed"] += 1
            remember_skip(state, post.get("id"), "error")
            log(f"[카드 백필] #{post.get('id')} 실패: {exc}")
        time.sleep(0.3)  # 원문 서버에 부담을 주지 않는다
    _save_backfill_state(path, state)
    try:
        result["queue"] = db.card_backfill_pending(conn, days=days,
                                                   exclude_ids=_backfill_excluded_ids(state))
    except Exception:  # noqa: BLE001
        result["queue"] = -1
    return result


# ---------------------------------------------------------------- 카드 백필 대기열 상태
# 건너뛴 글을 적어 두지 않으면, 카드로 만들 수 없는 최신 글이 대기열 맨 앞을 영원히 막는다.
CARD_BACKFILL_STATE_NAME = "card_backfill_state.json"
CARD_BACKFILL_RETRY_HOURS = 72          # 게이트·본문 실패는 사흘 뒤 다시
CARD_BACKFILL_UNSUPPORTED_HOURS = 24 * 30   # 카드 지원 유형이 아닌 공시는 한 달
CARD_BACKFILL_STATE_KEEP_HOURS = 24 * 60    # 상태 파일은 두 달만 남긴다


def _backfill_state_path(path: Path | str | None = None) -> Path:
    if path is not None:
        return Path(path)
    raw = (os.environ.get("CLAREDEX_CARD_BACKFILL_STATE") or "").strip()
    if raw:
        return Path(raw)
    # DB 옆에 둔다 — 테스트가 임시 DB 로 갈아 끼우면 상태 파일도 같이 격리된다.
    return Path(config.DB_PATH).with_name(CARD_BACKFILL_STATE_NAME)


def _load_backfill_state(path: Path | str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return {str(k): v for k, v in data.items() if isinstance(v, dict)}
    except FileNotFoundError:
        return {}
    except Exception as exc:  # noqa: BLE001 — 상태 파일이 깨져도 백필은 계속
        log(f"[카드 백필] 상태 파일 읽기 실패: {exc}")
    return {}


def _save_backfill_state(path: Path | str, state: dict) -> None:
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(path) + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=1, sort_keys=True)
        os.replace(tmp, path)
    except Exception as exc:  # noqa: BLE001 — 상태 저장 실패가 수집을 막지 않는다
        log(f"[카드 백필] 상태 파일 쓰기 실패: {exc}")


def remember_skip(state: dict, post_id, reason: str, when=None) -> None:
    """건너뛴 글과 사유·시각을 상태에 적는다."""
    if post_id in (None, ""):
        return
    when = when or config.now_kst()
    state[str(post_id)] = {"reason": str(reason or "unknown"), "at": config.iso_kst(when)}
    # 오래된 기록은 버려 파일이 무한히 자라지 않게 한다.
    cutoff = when - timedelta(hours=CARD_BACKFILL_STATE_KEEP_HOURS)
    for key in [k for k, v in state.items() if str((v or {}).get("at") or "") < config.iso_kst(cutoff)]:
        state.pop(key, None)


def _backfill_excluded_ids(state: dict, now=None) -> list[int]:
    """지금은 다시 시도하지 않을 글 id — 사유별 유예 기간이 지나면 대기열로 돌아온다."""
    now = now or config.now_kst()
    out: list[int] = []
    for key, entry in state.items():
        try:
            post_id = int(key)
        except (TypeError, ValueError):
            continue
        reason = str((entry or {}).get("reason") or "")
        hours = (CARD_BACKFILL_UNSUPPORTED_HOURS if reason == "unsupported_type"
                 else CARD_BACKFILL_RETRY_HOURS)
        try:
            at = datetime.fromisoformat(str((entry or {}).get("at") or ""))
        except ValueError:
            continue
        if (now - at).total_seconds() < hours * 3600:
            out.append(post_id)
    return out


def rewrite_english_facts(conn, limit: int = 40, days: int = 14) -> dict:
    """3줄 요약·핵심 수치에 섞인 영어 원문 문장을 걷어 낸다(4회차 B-19).

    새 글은 fact_or_figure() 가 한국어 사실 문장만 쓰지만, 이미 저장된 글에는 원문 영어 문장이
    남아 있다(예: 아마존 8-K `(the “Company”) completed …`). 한글이 없는 줄을 빼고,
    남은 줄이 결론뿐이면 원문 표기 수치 한 줄을 앞에 붙인다(없는 수치를 만들지 않는다).
    """
    result: dict = {"checked": 0, "rewritten": 0, "skipped": 0, "left": 0}
    try:
        candidates = db.english_fact_candidates(conn, limit=limit, days=days)
    except Exception as exc:  # noqa: BLE001 — 재작성 실패가 수집을 막지 않는다
        log(f"[영문 요약] 대상 조회 실패: {exc}")
        return result
    for post in candidates:
        result["checked"] += 1
        old_summary = [str(x) for x in (post.get("summary_lines") or [])]
        old_numbers = [str(x) for x in (post.get("key_numbers") or [])]
        summary = [line for line in old_summary if not db.is_english_fact_line(line)]
        numbers = [line for line in old_numbers if not db.is_english_fact_line(line)]
        if not summary:
            result["skipped"] += 1
            continue
        figure = content.english_figure_line(" ".join(
            [str(x) for x in old_summary + old_numbers if db.is_english_fact_line(x)]))
        # 결론·영향 자산 줄만 남았다면 원문 수치 한 줄을 결론 아래에 둔다(빈 요약 방지).
        fact_lines = [line for line in summary if not line.startswith("영향 자산")]
        if figure and len(fact_lines) < 2:
            summary = [summary[0], figure] + summary[1:]
        if not numbers and figure:
            numbers = [figure]
        if summary == old_summary and numbers == old_numbers:
            result["skipped"] += 1
            continue
        if db.apply_summary_rewrite(conn, int(post["id"]), summary_lines=summary,
                                    key_numbers=numbers, old_summary=old_summary,
                                    old_numbers=old_numbers):
            result["rewritten"] += 1
            log(f"[영문 요약] #{post['id']} 원문 영어 줄 제거")
        else:
            result["skipped"] += 1
    try:
        result["left"] = db.english_fact_count(conn, days=days)
    except Exception:  # noqa: BLE001
        result["left"] = -1
    return result


# ---------------------------------------------------------------- 공유 카드(OG) 신선도
# 글을 저장할 때 만든 이미지(public/images/posts/{id}.png)를 SNS·메신저 미리보기(og:image)가 쓴다.
# 급변 단계 갱신·카드 백필처럼 글의 제목·결론·수치가 바뀌면 이미지의 숫자가 실제 글과 어긋난다
# (예: 글이 -10.48% 인데 카드에는 -3.10%). 그래서 글 내용의 지문을 남겨 두고, 달라진 글만 다시 그린다.
SHARE_CARDS_STATE_PATH = config.DATA_DIR / "share_cards_state.json"


def _share_state_path(path: Path | str | None = None) -> Path:
    if path is not None:
        return Path(path)
    raw = (os.environ.get("CLAREDEX_SHARE_CARDS_STATE") or "").strip()
    return Path(raw) if raw else SHARE_CARDS_STATE_PATH


def share_card_digest(post: dict) -> str:
    """공유 카드에 실제로 그려지는 값만 골라 지문을 만든다(글자만 바뀌어도 다시 그린다)."""
    post = dict(post or {})
    for key in ("summary_lines", "key_numbers"):   # DB row 를 그대로 넘겨도 같은 지문이 나오게
        if isinstance(post.get(key), str):
            try:
                post[key] = json.loads(post[key])
            except Exception:  # noqa: BLE001
                post[key] = []
    if isinstance(post.get("card"), str):
        try:
            post["card"] = json.loads(post["card"]) if post["card"] else None
        except Exception:  # noqa: BLE001
            post["card"] = None
    card = post.get("card") if isinstance(post.get("card"), dict) else {}
    payload = {
        "title": str(post.get("title") or ""),
        "conclusion": thumbnail._conclusion_line(post),
        "numbers": thumbnail._number_lines(post, limit=2),
        "importance": str(post.get("importance") or ""),
        "source": str(post.get("source_name") or ""),
        "grade": str(post.get("source_grade") or ""),
        "verified_at": str(post.get("verified_at") or ""),
        "one_line": str((card or {}).get("one_line") or ""),
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def refresh_share_cards(conn, limit: int = 12, days: int = 10,
                        state_path: Path | str | None = None) -> dict:
    """최근 글의 공유 카드 중 내용이 바뀌었거나 파일이 없는 것만 다시 그린다.

    한 번에 limit 건만(수집 주기를 막지 않는다). 지문이 같으면 아무것도 하지 않는다.
    실패는 그 글만 건너뛰고 다음 실행이 다시 시도한다 — 수집·발행을 멈추지 않는다.
    """
    result = {"checked": 0, "refreshed": 0, "skipped": 0, "failed": 0}
    path = _share_state_path(state_path)
    try:
        state = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if not isinstance(state, dict):
            state = {}
    except Exception:  # noqa: BLE001 — 상태 파일이 깨져도 다시 그리면 된다
        state = {}

    try:
        since = config.iso_kst(config.now_kst() - timedelta(days=max(1, days)))
        rows = conn.execute(
            "SELECT id, title, category, source_name, source_grade, verified_at, importance,"
            " summary_lines, key_numbers, conclusion, card, image_path"
            "  FROM posts WHERE COALESCE(status, 'published') = 'published'"
            "    AND COALESCE(published_at, verified_at) >= ?"
            "  ORDER BY COALESCE(published_at, verified_at) DESC LIMIT 400",
            (since,)).fetchall()
    except Exception as exc:  # noqa: BLE001
        result["failed"] += 1
        log(f"[공유 카드] 대상 조회 실패: {exc}")
        return result

    for row in rows:
        post = dict(row)
        for key in ("summary_lines", "key_numbers"):
            raw = post.get(key)
            if isinstance(raw, str):
                try:
                    post[key] = json.loads(raw)
                except Exception:  # noqa: BLE001
                    post[key] = []
        if isinstance(post.get("card"), str):
            try:
                post["card"] = json.loads(post["card"]) if post["card"] else None
            except Exception:  # noqa: BLE001
                post["card"] = None
        result["checked"] += 1
        digest = share_card_digest(post)
        image = config.IMAGE_DIR / f"{post['id']}.png"
        if state.get(str(post["id"])) == digest and image.exists():
            result["skipped"] += 1
            continue
        if result["refreshed"] >= limit:
            result["skipped"] += 1
            continue
        try:
            thumbnail.render(post)
            conn.execute("UPDATE posts SET image_path = ? WHERE id = ?",
                         (f"/images/posts/{post['id']}.png", int(post["id"])))
            conn.commit()
            state[str(post["id"])] = digest
            result["refreshed"] += 1
        except Exception as exc:  # noqa: BLE001 — 한 장 실패가 나머지를 막지 않는다
            result["failed"] += 1
            log(f"[공유 카드] #{post['id']} 실패: {exc}")

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        log(f"[공유 카드] 상태 저장 실패: {exc}")
    return result


def refresh_share_card(conn, post_id: int) -> bool:
    """글 1건의 공유 카드를 즉시 다시 그린다(급변 단계 갱신 직후 — 숫자가 어긋난 채 공유되지 않게)."""
    row = db.get_post(conn, int(post_id))
    if not row:
        return False
    try:
        thumbnail.render(row)
        state_path = _share_state_path()
        try:
            state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
        except Exception:  # noqa: BLE001
            state = {}
        state[str(post_id)] = share_card_digest(row)
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        return True
    except Exception as exc:  # noqa: BLE001
        log(f"[공유 카드] #{post_id} 즉시 갱신 실패: {exc}")
        return False


def dispatch_event_reminders(conn, now: datetime | None = None, send_fn=None) -> dict:
    """공식 일정 '발표 10분 전' 예약을 웹 푸시로 보낸다(PR #42).

    1분 주기 cron(--alerts-only)에서 같이 돈다. 문자는 보내지 않는다 — 비용이 드는 발송은
    회원이 직접 켜 둔 푸시 구독으로만 한다. 보낸 예약은 sent_at 에 기록해 다시 보내지 않는다.
    구독이 없어 못 보낸 경우는 sent_at 을 비워 두고, 유예 시간 안에 푸시를 켜면 그때 보낸다.
    """
    import push_service  # 순환 임포트 방지

    now = now or config.now_kst()
    # 선점(claim)으로 서버 스레드와 cron 이 같은 예약을 두 번 보내지 않게 한다.
    due = db.claim_due_event_reminders(conn, now)
    result = {"checked": len(due), "sent": 0, "no_subscription": 0, "failed": 0, "items": []}
    for reminder in due:
        outcome = push_service.send_event_reminder(conn, reminder, send_fn)
        if outcome.get("sent"):
            db.mark_event_reminder_sent(conn, int(reminder["id"]), config.iso_kst(now))
            result["sent"] += 1
        else:
            # 구독이 없거나 발송이 실패하면 다시 대기로 되돌려 유예 시간 안에 재시도한다.
            db.release_event_reminder(conn, int(reminder["id"]))
            if outcome.get("code") == "not_subscribed":
                result["no_subscription"] += 1
            else:
                result["failed"] += 1
        result["items"].append({
            "event_id": reminder.get("event_id"), "phone": reminder.get("phone"),
            "ok": bool(outcome.get("sent")), "code": outcome.get("code"),
        })
    return result


def run_alerts_only() -> dict:
    """시세만 조회해 지표 조건 알림을 판정한다(글 수집·발행 없음).

    비상벨을 1분 주기로 확인하려면 cron 에서 `python collector.py --alerts-only` 를 돌린다.
    """
    config.ensure_dirs()
    db.init_db()
    payload = None
    try:
        payload = collect_market()
        save_market_cache(payload)
    except Exception as exc:  # noqa: BLE001
        log(f"[시장 지표] 수집 실패: {exc}")
    conn = db.connect()
    try:
        result = evaluate_market_alerts(conn, payload or {})
        reminders = dispatch_event_reminders(conn)
    finally:
        conn.close()
    return {"market": bool(payload), "alerts": result, "event_reminders": reminders}


def main() -> int:
    parser = argparse.ArgumentParser(description="ClareDEX v2 공식 원문 수집기")
    parser.add_argument("--fed-limit", type=int, default=5)
    parser.add_argument("--sec-limit", type=int, default=2)
    parser.add_argument("--rss-limit", type=int, default=5,
                        help="공식 RSS 피드당 한 번에 가져올 최신 항목 수")
    parser.add_argument("--no-market", action="store_true")
    parser.add_argument("--alerts-only", action="store_true",
                        help="시세만 조회해 지표 조건 알림을 판정한다(비상벨 전용 cron 용)")
    parser.add_argument("--max-new", type=int, default=None,
                        help="한 번에 발행할 신규 글 수 (10~15분 주기 cron 은 5)")
    args = parser.parse_args()
    if args.alerts_only:
        result = run_alerts_only()
        return 0 if result["market"] else 1
    result = run(fed_limit=args.fed_limit, sec_limit=args.sec_limit,
                 collect_market_too=not args.no_market, max_new=args.max_new,
                 rss_limit=args.rss_limit)
    return 0 if result["total"] else 1


if __name__ == "__main__":
    sys.exit(main())
