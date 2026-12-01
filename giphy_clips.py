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

# 씬 태그 → GIPHY 검색어. 앞에서부터 맞는 것 하나를 쓴다(한국어 태그는 매칭 안 됨).
MOOD_QUERIES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("panic", "anxiety", "anxious"), "panic"),
    (("scream", "screaming", "yell"), "screaming"),
    (("fight", "argue", "yelling"), "arguing"),
    (("sad", "crying", "loss", "regret", "depressed"), "crying"),
    (("fear", "scared", "nervous"), "scared"),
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


def query_for_tags(tags: Iterable[str] | None) -> str:
    wanted = [str(t).lower() for t in (tags or ())]
    for keys, query in MOOD_QUERIES:
        if any(tag in keys for tag in wanted):
            return query
    for tag in wanted:
        for keys, query in MOOD_QUERIES:
            if any(k in tag or tag in k for k in keys):
                return query
    return DEFAULT_QUERY


def search_ids(query: str, limit: int = 8, timeout: float = 12.0) -> list[str]:
    """GIPHY 에서 클립 ID 목록. API 키가 있으면 공식 API, 없으면 공개 검색 페이지."""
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
    """검색어 하나로 클립 여러 개를 확보한다(캐시 우선)."""
    skip = {str(x) for x in exclude}
    have = [c for c in cached_clips() if c.query == query and c.id not in skip]
    if len(have) >= limit:
        return have[:limit]
    got: list[Clip] = list(have)
    for gid in search_ids(query, limit=limit + 2, timeout=timeout):
        if gid in skip or any(c.id == gid for c in got):
            continue
        clip = download_clip(gid, query=query)
        if clip is not None:
            got.append(clip)
        if len(got) >= limit:
            break
        time.sleep(0.2)
    return got


def ensure_for_queries(queries: Sequence[str], *, limit: int = 4, exclude: Iterable[str] = (),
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
    """씬 하나에 쓸 클립. 최근 사용분은 피하고, 같은 seed 면 같은 선택."""
    if not clips:
        return None
    import hashlib

    skipped = {str(x) for x in exclude}
    fresh = [c for c in clips if c.id not in skipped]
    pool = fresh or list(clips)
    if prefer_query:
        matching = [c for c in pool if c.query == prefer_query]
        pool = matching or pool
    digest = hashlib.sha1(f"{seed}|{prefer_query}".encode("utf-8")).digest()
    return pool[int(digest[0]) % len(pool)]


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
