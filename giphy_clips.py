"""GIPHY 밈 클립 — 검색·내려받기·캐시.

릴스 씬을 **움직이는 밈 영상**으로 채운다. GIPHY 공식 API 키(`GIPHY_API_KEY`)가 있으면
그걸 쓰고, 없으면 giphy.com 검색 페이지에서 클립 ID 를 뽑아 `i.giphy.com/<id>.mp4` 로
내려받는다(둘 다 의존성 없는 표준 라이브러리). 내려받은 클립은 `assets/memes/giphy_cache/`
에 ID 기준으로 캐시되고, index.json 에 검색어·길이·해상도를 남긴다.

원칙:
- 렌더를 절대 막지 않는다. 네트워크가 없거나 GIPHY 가 응답하지 않으면 조용히 빈 목록.
- 한 번의 렌더에서 새로 받는 검색어 수를 제한한다(`max_queries`) — 발행 지연 방지.
- 같은 클립 반복 금지: `recent` 로 넘어온 ID 는 후보에서 뒤로 밀린다.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

BASE_DIR = Path(__file__).resolve().parent
CACHE_DIR = BASE_DIR / "assets" / "memes" / "giphy_cache"
INDEX_PATH = CACHE_DIR / "index.json"
FRAMES_DIR = BASE_DIR / "data" / "sns_assets" / "giphy_frames"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")
SEARCH_URL = "https://giphy.com/search/{slug}"
MEDIA_URL = "https://i.giphy.com/{id}.mp4"
API_URL = "https://api.giphy.com/v1/gifs/search"
MEDIA_RE = re.compile(
    r"https://media\d?\.giphy\.com/media/(?:v1\.[A-Za-z0-9]+/)?([A-Za-z0-9]{6,})/giphy\.(?:mp4|gif)")

# 씬 태그 → GIPHY 검색어. 앞에서부터 맞는 것 하나를 쓴다(한국어 태그도 매칭된다).
# 2026-12-09 사용자 지시: "밈 영상도 계속 다른 것으로" — 코인·매크로 키워드(btc·eth·급등·급락·공포·
# etf·청산·금리)까지 검색어로 매핑해 한 쿼리만 반복하지 않게 넓혔다. 다만 기존 기본 응답은 그대로다
# (query_for_tags(["panic"]) == "panic" — 회귀 테스트 유지).
MOOD_QUERIES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("btc", "bitcoin", "비트코인", "crypto", "coin"), "bitcoin"),
    (("eth", "ethereum", "이더리움", "이더"), "ethereum"),
    (("pump", "surge", "rally", "bullish", "급등", "상승장"), "stonks"),
    (("dump", "crash", "plunge", "급락", "폭락", "liquidat", "청산"), "crash"),
    (("etf", "fomc", "fed", "cpi", "macro", "금리", "매크로"), "wall street"),
    (("panic", "anxiety", "anxious"), "panic"),
    (("scream", "screaming", "yell"), "screaming"),
    (("fight", "argue", "yelling"), "arguing"),
    (("sad", "crying", "loss", "regret", "depressed"), "crying"),
    (("fear", "scared", "nervous", "공포", "fng"), "scared"),
    (("shock", "surprise", "surprised", "reveal"), "shocked"),
    (("wait", "waiting", "long", "boring"), "waiting"),
    (("deadpan", "fire", "calm", "chill"), "this is fine"),
    (("greed", "money", "rich", "hype"), "money"),
    (("praise", "celebration", "win"), "leonardo dicaprio cheers"),
    (("office", "meeting", "work", "monday"), "office work"),
    (("phone", "texting", "scrolling"), "texting"),
    (("night", "tired", "insomnia"), "tired"),
    (("subway", "train", "commute"), "subway"),
    (("awkward", "sideeye", "smile"), "awkward"),
    (("chart", "flat", "trading", "stock"), "stock market"),
    (("smart", "logic", "thinking"), "thinking"),
    (("sneaky", "peek", "eye"), "peeking"),
    (("friends", "two", "people"), "friends laughing"),
    (("short", "squeeze", "exit", "switch", "alt"), "running"),
    (("hold", "zen", "patience"), "waiting meme"),
)

# 기본 검색어별 변형 — 같은 쿼리 하나만 계속 쓰지 않도록 날짜·시드에 따라 돌려 쓴다.
# (variant_seed 없이 부를 때는 예전과 같은 기본 검색어를 그대로 돌려준다 — 회귀 테스트 유지)
QUERY_VARIANTS: dict[str, tuple[str, ...]] = {
    "bitcoin": ("bitcoin", "crypto", "btc"),
    "ethereum": ("ethereum", "eth", "crypto"),
    "stonks": ("stonks", "stock going up", "money rain"),
    "crash": ("crash", "stock market crash", "falling"),
    "wall street": ("wall street", "trading floor", "finance"),
    "panic": ("panic", "panicking", "anxiety", "shocked"),
    "screaming": ("screaming", "yelling", "freaking out"),
    "arguing": ("arguing", "fighting", "debate"),
    "crying": ("crying", "sad", "tears", "disappointed"),
    "scared": ("scared", "nervous", "sweating"),
    "shocked": ("shocked", "surprised", "mind blown"),
    "waiting": ("waiting", "waiting meme", "clock ticking"),
    "this is fine": ("this is fine", "fire", "everything is fine"),
    "money": ("money", "cash", "rich", "money rain"),
    "leonardo dicaprio cheers": ("leonardo dicaprio cheers", "applause", "celebration"),
    "office work": ("office work", "monday", "bored at work"),
    "texting": ("texting", "phone scrolling", "typing"),
    "tired": ("tired", "sleepy", "insomnia"),
    "subway": ("subway", "train", "commute"),
    "awkward": ("awkward", "side eye", "smile"),
    "stock market": ("stock market", "trading", "chart"),
    "thinking": ("thinking", "hmm", "confused math"),
    "peeking": ("peeking", "side eye", "looking"),
    "friends laughing": ("friends laughing", "laughing", "two friends"),
    "running": ("running", "running away", "escape"),
    "waiting meme": ("waiting meme", "waiting", "clock"),
    "funny reaction": ("funny reaction", "reaction", "shocked reaction", "laughing"),
}

# 뉴스·시그널 제목 키워드 → 밈 검색어 (릴스 가운데 컷에 쓴다)
SIGNAL_QUERIES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("비트코인", "bitcoin", "btc"), "bitcoin"),
    (("이더리움", "이더", "ethereum", "eth"), "ethereum"),
    (("급등", "상승", "랠리", "반등", "숏스퀴즈"), "stonks"),
    (("급락", "폭락", "하락", "청산", "crash", "dump"), "crash"),
    (("공포탐욕", "공포", "공포지수", "fear"), "scared"),
    (("etf", "금리", "fomc", "fed", "cpi", "매크로"), "wall street"),
)

DEFAULT_QUERY = "funny reaction"


@dataclass(frozen=True)
class Clip:
    id: str
    path: Path
    query: str = ""
    duration: float = 0.0
    width: int = 0
    height: int = 0
    source: str = ""

    @property
    def tags(self) -> tuple[str, ...]:
        return tuple(self.query.split())

    def as_dict(self) -> dict:
        return {"id": self.id, "file": self.path.name, "query": self.query,
                "duration": self.duration, "width": self.width, "height": self.height,
                "source": self.source}


def api_key() -> str:
    return str(os.environ.get("GIPHY_API_KEY", "")).strip()


def _get(url: str, timeout: float = 12.0) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - 공개 URL
        return response.read()


def _probe(path: Path) -> dict:
    try:
        import sns_studio

        info = sns_studio.probe_media(path)
    except Exception:  # noqa: BLE001
        return {}
    return info or {}


def _valid_clip(path: Path) -> dict | None:
    """진짜 재생 가능한 MP4 인지 확인 — HTML 오류 페이지나 0바이트를 거른다."""
    try:
        if not path.is_file() or path.stat().st_size < 20_000:
            return None
        head = path.read_bytes()[:12]
        if b"ftyp" not in head:
            return None
    except OSError:
        return None
    info = _probe(path)
    if not info.get("video_codec") or not info.get("width") or not info.get("height"):
        return None
    duration = float(info.get("duration") or 0.0)
    if duration < 0.4 or duration > 40:
        return None
    if info["width"] < 180 or info["height"] < 160:
        return None
    return {"duration": round(duration, 2), "width": int(info["width"]),
            "height": int(info["height"]), "video_codec": info.get("video_codec", "")}


def _base_query(tags: Iterable[str] | None) -> str:
    wanted = [str(t).lower() for t in (tags or ())]
    for keys, query in MOOD_QUERIES:
        if any(tag in keys for tag in wanted):
            return query
    for tag in wanted:
        for keys, query in MOOD_QUERIES:
            # 짧은 키(eth·btc·fng)는 부분 일치에 걸리기 쉬워 정확히 같을 때만 쓴다
            if any((len(k) >= 4 and (k in tag or tag in k)) or tag == k for k in keys):
                return query
    return DEFAULT_QUERY


def vary_query(query: str, variant_seed: str = "") -> str:
    """같은 태그·대본이라도 회차마다 다른 검색어를 쓰게 한다.

    `variant_seed` 가 없으면 입력 그대로 — 기존 호출부·테스트 동작을 바꾸지 않는다.
    """
    base = str(query or "").strip()
    options = QUERY_VARIANTS.get(base) or ()
    if not variant_seed or len(options) <= 1:
        return base
    digest = hashlib.sha1(f"{variant_seed}|{base}".encode("utf-8")).digest()
    return options[int.from_bytes(digest[:4], "big") % len(options)]


def query_for_tags(tags: Iterable[str] | None, variant_seed: str = "") -> str:
    return vary_query(_base_query(tags), variant_seed)


def query_for_text(text: str) -> str:
    """제목·시그널 문구에서 밈 검색어를 찾는다 (btc·급등·급락·공포·etf·금리·청산 등).

    맞는 키워드가 없으면 빈 문자열 — 호출부는 원래 쿼리를 그대로 쓴다.
    """
    low = str(text or "").lower()
    if not low.strip():
        return ""
    for keys, query in SIGNAL_QUERIES:
        for key in keys:
            if key.lower() in low:
                return query
    return ""


def search_ids(query: str, limit: int = 16, timeout: float = 12.0) -> list[str]:
    """GIPHY 에서 클립 ID 목록. API 키가 있으면 공식 API, 없으면 공개 검색 페이지.

    `limit` 을 넉넉히(16~24) 받아야 한 쿼리에서 늘 앞순위 몇 개만 돌려쓰지 않는다.
    실제 내려받는 수는 fetch_for_query 가 제한한다.
    """
    limit = max(1, int(limit))
    ids: list[str] = []
    key = api_key()
    if key:
        try:
            url = (f"{API_URL}?api_key={urllib.parse.quote(key)}&q={urllib.parse.quote(query)}"
                   f"&limit={max(1, min(limit, 24))}&rating=pg-13&lang=en")
            payload = json.loads(_get(url, timeout).decode("utf-8", "replace"))
            for item in payload.get("data") or []:
                gid = str(item.get("id") or "")
                if gid:
                    ids.append(gid)
            if ids:
                return ids[:limit]
        except (urllib.error.URLError, TimeoutError, ValueError, OSError):
            pass
    slug = urllib.parse.quote(query.replace(" ", "-").lower())
    try:
        html = _get(SEARCH_URL.format(slug=slug), timeout).decode("utf-8", "replace")
    except (urllib.error.URLError, TimeoutError, OSError):
        return []
    seen: list[str] = []
    for gid in MEDIA_RE.findall(html):
        if gid not in seen:
            seen.append(gid)
        if len(seen) >= limit:
            break
    return seen


def _read_index() -> dict:
    try:
        raw = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
        return dict(raw.get("clips") or {}) if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_index(clips: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    payload = {"version": 1, "source": "https://giphy.com", "clips": clips}
    INDEX_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def cached_clips() -> list[Clip]:
    """이미 내려받아 둔 클립 (네트워크 없음)."""
    clips: list[Clip] = []
    for gid, entry in _read_index().items():
        path = CACHE_DIR / str(entry.get("file") or f"{gid}.mp4")
        if path.is_file() and path.stat().st_size > 20_000:
            clips.append(Clip(id=gid, path=path, query=str(entry.get("query") or ""),
                              duration=float(entry.get("duration") or 0.0),
                              width=int(entry.get("width") or 0),
                              height=int(entry.get("height") or 0),
                              source=str(entry.get("source") or "")))
    clips.sort(key=lambda c: (c.query, c.id))
    return clips


def download_clip(gif_id: str, query: str = "") -> Clip | None:
    """클립 하나를 내려받아 캐시하고 Clip 을 돌려준다. 실패하면 None."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f"{gif_id}.mp4"
    index = _read_index()
    if path.is_file():
        meta = index.get(gif_id) or {}
        check = {"duration": float(meta.get("duration") or 0.0),
                 "width": int(meta.get("width") or 0), "height": int(meta.get("height") or 0)}
        if check["duration"] and check["width"]:
            return Clip(id=gif_id, path=path, query=str(meta.get("query") or query),
                        duration=check["duration"], width=check["width"],
                        height=check["height"], source=str(meta.get("source") or ""))
    url = MEDIA_URL.format(id=gif_id)
    try:
        raw = _get(url, timeout=15.0)
    except (urllib.error.URLError, TimeoutError, OSError):
        return None
    tmp = path.with_suffix(".part")
    try:
        tmp.write_bytes(raw)
        checked = _valid_clip(tmp)
        if not checked:
            tmp.unlink(missing_ok=True)
            return None
        tmp.replace(path)
    except OSError:
        tmp.unlink(missing_ok=True)
        return None
    index[gif_id] = {"file": path.name, "query": query, "source": url,
                     "added_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), **checked}
    _write_index(index)
    return Clip(id=gif_id, path=path, query=query, duration=checked["duration"],
                width=checked["width"], height=checked["height"], source=url)


def fetch_for_query(query: str, limit: int = 6, *, exclude: Iterable[str] = (),
                    timeout: float = 12.0) -> list[Clip]:
    """검색어 하나로 클립 여러 개를 확보한다(캐시 우선).

    후보 ID 는 넉넉히(limit×3, 최소 18) 받아 `exclude`(최근 사용)를 걸러 내고 남은 것 중
    앞에서부터 `limit` 개를 내려받는다 — 같은 쿼리에서 늘 같은 3~4개만 돌려쓰던 문제를 막는다.
    """
    skip = {str(x) for x in exclude}
    have = [c for c in cached_clips() if c.query == query and c.id not in skip]
    if len(have) >= limit:
        return have[:limit]
    got: list[Clip] = list(have)
    for gid in search_ids(query, limit=max(limit * 3, 18), timeout=timeout):
        if gid in skip or any(c.id == gid for c in got):
            continue
        clip = download_clip(gid, query=query)
        if clip is not None and clip.id not in skip:
            got.append(clip)
        if len(got) >= limit:
            break
        time.sleep(0.2)
    return got


def ensure_for_queries(queries: Sequence[str], *, limit: int = 6, exclude: Iterable[str] = (),
                       max_queries: int = 3, timeout: float = 12.0) -> list[Clip]:
    """여러 검색어를 훑어 쓸 만한 클립을 모은다(한 번에 max_queries 개까지만)."""
    skip = {str(x) for x in exclude}
    results: list[Clip] = []
    tried = 0
    for query in dict.fromkeys(q for q in queries if q):
        if tried >= max_queries:
            break
        tried += 1
        results.extend(fetch_for_query(query, limit=limit, exclude=skip | {c.id for c in results},
                                       timeout=timeout))
    return results


def pick_clip(clips: Sequence[Clip], *, prefer_query: str = "", exclude: Iterable[str] = (),
              seed: str = "") -> Clip | None:
    """씬 하나에 쓸 클립. 최근 사용분은 먼저 걷어내고, 남은 후보 안에서 골고루 고른다.

    후보 목록 자체를 해시에 넣어, 새 클립이 캐시에 쌓이면 선택도 같이 달라진다
    (같은 3개만 영원히 돌려쓰는 일 방지). seed 가 같고 후보가 같으면 같은 선택.
    """
    if not clips:
        return None
    skipped = {str(x) for x in exclude}
    fresh = [c for c in clips if c.id not in skipped]
    pool = fresh or list(clips)
    if prefer_query:
        matching = [c for c in pool if c.query == prefer_query]
        pool = matching or pool
    pool = sorted(pool, key=lambda c: c.id)
    key = "|".join((str(seed), str(prefer_query), str(len(clips)),
                    ",".join(c.id for c in pool)))
    digest = hashlib.sha1(key.encode("utf-8")).digest()
    return pool[int.from_bytes(digest[:4], "big") % len(pool)]


# ------------------------------------------------------------------ 프레임 추출
FRAME_PIPELINE_VERSION = "v2"   # 필터 체인을 바꾸면 올린다 (기존 프레임 캐시 무효화용)


def frame_cache_dir(clip: Clip, fps: int = 15) -> Path:
    return FRAMES_DIR / f"{clip.id}@{fps}{FRAME_PIPELINE_VERSION}"


def extract_frames(clip: Clip, *, fps: int = 15, size: int = 1080,
                   max_seconds: float = 4.0) -> dict | None:
    """클립을 정사각 프레임 시퀀스(JPEG)로 뽑아 캐시한다.

    세로/가로 비율이 달라도 잘리지 않게: 배경은 꽉 채워 블러, 전경은 원본 비율 유지.
    """
    out_dir = frame_cache_dir(clip, fps)
    meta_path = out_dir / "meta.json"
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            count = int(meta.get("count") or 0)
            if count and (out_dir / f"{count - 1:04d}.jpg").is_file():
                return {"dir": str(out_dir), "fps": fps, "count": count,
                        "clip_duration": float(meta.get("clip_duration") or 0.0),
                        "size": int(meta.get("size") or size)}
        except (OSError, ValueError):
            pass
    try:
        import sns_studio

        ff = sns_studio.ffmpeg_path()
    except Exception:  # noqa: BLE001
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.jpg"):
        stale.unlink(missing_ok=True)
    seconds = max(0.6, min(max_seconds, clip.duration or max_seconds))
    # 정사각에 가까운 클립만 꽉 채워 자르고, 가로로 긴 클립(밈 대부분)은 원본 비율 그대로
    # 넣고 남는 자리를 같은 영상의 블러로 채운다 — 인물/자막이 잘리지 않는다.
    aspect = (clip.width / clip.height) if clip.height else 1.0
    # 저해상 GIF 를 1080 으로 키우면 흐려지므로 가벼운 언샤프 + 대비로 또렷하게
    sharp = "unsharp=5:5:0.7:5:5:0.0,eq=contrast=1.04:saturation=1.06"
    if aspect <= 1.12:
        vf = (f"fps={fps},scale={size}:{size}:force_original_aspect_ratio=increase,"
              f"crop={size}:{size},{sharp}")
    else:
        vf = (
            f"fps={fps},split[bg][fg];"
            f"[bg]scale={size}:{size}:force_original_aspect_ratio=increase,"
            f"crop={size}:{size},boxblur=26:2[b];"
            f"[fg]scale={size}:{size}:force_original_aspect_ratio=decrease,{sharp}[f];"
            f"[b][f]overlay=(W-w)/2:(H-h)/2"
        )
    cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-t", f"{seconds:.3f}",
           "-i", str(clip.path), "-vf", vf, "-q:v", "3",
           str(out_dir / "%04d.jpg")]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
    except (subprocess.SubprocessError, OSError):
        return None
    if proc.returncode != 0:
        return None
    frames = sorted(out_dir.glob("[0-9][0-9][0-9][0-9].jpg"))
    if not frames:
        return None
    meta = {"clip_duration": round(seconds, 3), "fps": fps, "count": len(frames), "size": size}
    meta_path.write_text(json.dumps(meta), encoding="utf-8")
    return {"dir": str(out_dir), "fps": fps, "count": len(frames),
            "clip_duration": seconds, "size": size}


def summary() -> dict:
    clips = cached_clips()
    return {"dir": str(CACHE_DIR), "count": len(clips),
            "queries": sorted({c.query for c in clips if c.query}),
            "api_key": bool(api_key()),
            "ids": [c.id for c in clips]}
