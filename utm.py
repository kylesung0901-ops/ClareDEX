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

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import config

# 우리 사이트로 인정하는 호스트(서브도메인 포함). 이 밖의 호스트는 그대로 둔다.
SITE_HOSTS = ("claredex.com", "www.claredex.com")

# 채널 이름 → utm_source. 값은 어드민 유입 채널 분류(db.SOURCE_UTM_RULES)와 맞춘다.
CHANNEL_SOURCES = {
    "telegram": "telegram",
    "threads": "threads",
    "instagram": "instagram",
    "naver_blog": "naver_blog",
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


def tag_url(url: str | None, source: str, medium: str = DEFAULT_MEDIUM) -> str:
    """우리 사이트 주소에 utm_source·utm_medium 을 붙인다.

    - 우리 사이트가 아니거나 주소가 비어 있으면 그대로 돌려준다.
    - 이미 utm_source 가 있으면 그대로 둔다(운영자가 만든 캠페인 링크 보존).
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
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", urlencode(query), parts.fragment))


def site_link(source: str, path: str = "/", medium: str = DEFAULT_MEDIUM) -> str:
    """우리 사이트 주소를 채널 태그와 함께 만든다. path 에 이미 물음표가 있어도 된다."""
    base = str(config.WEB_URL or "https://www.claredex.com/").rstrip("/")
    path = str(path or "/")
    if not path.startswith("/"):
        path = "/" + path
    return tag_url(base + path, source, medium)


def source_for(channel: str) -> str:
    """채널 이름을 utm_source 값으로 정규화한다(모르는 채널은 소문자 그대로)."""
    key = str(channel or "").strip().lower()
    return CHANNEL_SOURCES.get(key, key)
