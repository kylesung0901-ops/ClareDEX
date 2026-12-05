"""외부 채널(텔레그램·쓰레드·인스타그램·네이버 블로그)로 나가는 링크에 UTM 을 붙인다.

운영자 '방문자 · 유입경로' 화면이 유입을 '직접 접속'으로 뭉뚱그리지 않으려면
SNS·블로그에서 우리 사이트로 오는 링크에 utm_source 가 붙어 있어야 한다.
규칙은 하나다.

- 우리 사이트(claredex.com) 주소에만 붙인다. 원문 출처(SEC·DART 등) 링크는 건드리지 않는다.
- 이미 utm_source 가 있으면 손대지 않는다(채널별 캠페인 링크를 운영자가 직접 만든 경우).
- 물음표·조각(#)이 이미 있어도 깨지지 않게 조립한다.

사용:
    utm.tag_url("https://www.claredex.com/", "telegram")
    → https://www.claredex.com/?utm_source=telegram&utm_medium=social
    utm.site_link("threads", path="/?alert=kimp_high")
    → https://www.claredex.com/?alert=kimp_high&utm_source=threads&utm_medium=social
"""
from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import config

# 우리 사이트로 인정하는 호스트(서브도메인 포함). 이 밖의 호스트는 그대로 둔다.
SITE_HOSTS = ("claredex.com", "www.claredex.com")

# 채널 이름 → utm_source. 값은 어드민 유입 채널 분류(db.SOURCE_UTM_RULES)와 맞춘다.
CHANNEL_SOURCES = {
    "telegram": "telegram",
    "telegram_bot": "telegram_bot",
    "threads": "threads",
    "instagram": "instagram",
    "naver_blog": "naver_blog",
    "editorial": "editorial",
}
DEFAULT_MEDIUM = "social"


def site_host(url: str | None) -> str:
    """URL 의 호스트(소문자). 상대 경로면 빈 문자열."""
    text = str(url or "").strip()
    if not text:
        return ""
    try:
        return (urlsplit(text).hostname or "").lower()
    except ValueError:
        return ""


def is_site_url(url: str | None) -> bool:
    """우리 사이트 주소인가(www 포함)."""
    host = site_host(url)
    if not host:
        return False
    return any(host == site or host.endswith("." + site) for site in SITE_HOSTS)


def tag_url(url: str | None, source: str, medium: str = DEFAULT_MEDIUM,
            campaign: str | None = None) -> str:
    """우리 사이트 주소에 utm_source·utm_medium(·utm_campaign)을 붙인다.

    - 우리 사이트가 아니거나 주소가 비어 있으면 그대로 돌려준다.
    - 이미 utm_source 가 있으면 그대로 둔다(운영자가 만든 캠페인 링크 보존).
    - campaign 을 주면 utm_campaign 도 함께 붙인다(글 id 또는 캠페인 이름).
    """
    text = str(url or "").strip()
    source = str(source or "").strip()
    if not text or not source or not is_site_url(text):
        return text
    try:
        parts = urlsplit(text)
    except ValueError:
        return text
    query = parse_qsl(parts.query, keep_blank_values=True)
    if any(key == "utm_source" for key, _ in query):
        return text
    query.append(("utm_source", source))
    if medium and not any(key == "utm_medium" for key, _ in query):
        query.append(("utm_medium", str(medium)))
    campaign = str(campaign or "").strip()
    if campaign and not any(key == "utm_campaign" for key, _ in query):
        query.append(("utm_campaign", campaign))
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", urlencode(query), parts.fragment))


def site_link(source: str, path: str = "/", medium: str = DEFAULT_MEDIUM,
              campaign: str | None = None) -> str:
    """우리 사이트 주소를 채널 태그와 함께 만든다. path 에 이미 물음표가 있어도 된다."""
    base = str(config.WEB_URL or "https://www.claredex.com/").rstrip("/")
    path = str(path or "/")
    if not path.startswith("/"):
        path = "/" + path
    return tag_url(base + path, source, medium, campaign=campaign)


def source_for(channel: str) -> str:
    """채널 이름을 utm_source 값으로 정규화한다(모르는 채널은 소문자 그대로)."""
    key = str(channel or "").strip().lower()
    return CHANNEL_SOURCES.get(key, key)


# ------------------------------------------------------------- 사이트 언급은 1회만
# 사용자 지적(2026-12-04): 본문과 링크에 claredex.com 이 여러 번 겹쳐 나오고
# "숫자는 claredex.com에서 3초마다 갱신됩니다" 같은 문장이 매번 붙었다.
# 규칙: 본문에서는 주소·브랜드 언급을 지우고, 글 맨 마지막에 링크 1개만 남긴다.
SITE_URL_RE = re.compile(r"(?:https?://)?(?:www\.)?claredex\.com(?:/[^\s)\]}>\"']*)?",
                         re.IGNORECASE)
BRAND_RE = re.compile(r"(?<![#\w])클레어덱스(?:\s*\.?com)?", re.IGNORECASE)
_TRAILING_PUNCT = " 	,·-—:/|()[]"


def count_site_mentions(text: str) -> int:
    """본문에 나온 claredex.com 언급 수(링크 포함)."""
    return len(SITE_URL_RE.findall(str(text or "")))


def strip_site_mentions(text: str) -> str:
    """본문에서 우리 주소·브랜드 언급을 걷어낸다(해시태그 #클레어덱스 는 남긴다).

    주소가 섞인 줄은 통째로 버린다 — "숫자는 claredex.com에서 3초마다 갱신됩니다" 처럼
    주소를 빼면 "숫자는 에서 3초마다…" 로 깨지는 CTA 줄을 남기지 않기 위해서다.
    """
    kept: list[str] = []
    for raw in str(text or "").split("\n"):
        line = raw.rstrip()
        if SITE_URL_RE.search(line):
            continue
        if BRAND_RE.search(line):
            line = BRAND_RE.sub("", line)
            line = re.sub(r"\s{2,}", " ", line).strip(_TRAILING_PUNCT)
            if len(re.sub(r"[^0-9A-Za-z가-힣]", "", line)) < 2:
                continue
        kept.append(line)
    text = "\n".join(kept)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def one_link(lines, link: str = "", *, tail=(), limit: int | None = None) -> str:
    """본문 줄 + (해시태그 같은 tail) + 맨 마지막 링크 1개로 글을 조립한다.

    본문에 섞인 주소·브랜드 언급은 먼저 지우고, 링크는 마지막에 한 번만 붙인다.
    `limit`(글자 수)을 넘으면 뒤쪽 본문 줄부터 덜어낸다 — 링크·tail 은 남긴다.
    """
    body = [strip_site_mentions(str(x)) for x in (lines or [])]
    while body and not body[0].strip():
        body.pop(0)
    while body and not body[-1].strip():
        body.pop()
    tail_lines = [strip_site_mentions(str(x)) for x in (tail or [])]
    tail_lines = [x for x in tail_lines if x.strip()]
    link = str(link or "").strip()

    def assemble(rows: list[str]) -> str:
        parts = list(rows)
        if tail_lines:
            parts += [""] + tail_lines
        if link:
            parts += ["", link]
        return "\n".join(parts).strip()

    text = assemble(body)
    while limit and len(text) > limit and len(body) > 1:
        body = body[:-1]
        text = assemble(body)
    return text
