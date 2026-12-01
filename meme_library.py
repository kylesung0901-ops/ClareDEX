"""릴스용 밈(meme) 자산 서재 — `assets/memes/` 를 읽고, 골라 쓰고, 돌려 쓴다.

사용자의 히트 릴스는 느린 AI 풍경이 아니라 **알아보는 밈 + 한국어 POV 라벨**이었다.
그래서 릴스 씬은 이 서재에서 밈을 고른다. 규칙:

- `assets/memes/` 에 `.jpg/.jpeg/.png/.webp/.gif/.mp4/.mov/.m4v/.webm` 을 그냥 넣으면
  index.json 이 없어도 파일명에서 태그를 추론해 자동으로 후보에 들어간다.
- index.json 이 있으면 `tags` / `fit`(cover|contain) / `name` / `source` 를 그대로 쓴다.
- 고를 때는 (1) 씬이 지정한 id → (2) 태그 교집합 → (3) 전체 순으로 후보를 좁히고,
  최근에 쓴 자산(`exclude`)은 뒤로 미룬다. 같은 날 다시 돌려도 같은 밈이 나오지 않는다.
- 폴더가 비어 있으면 고해상도 '밈 카드'를 직접 그려 대신 쓴다(네트워크·Gemini 없이도 렌더).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm"}
ALL_EXT = IMAGE_EXT | VIDEO_EXT

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DIR = BASE_DIR / "assets" / "memes"
FALLBACK_DIR = BASE_DIR / "data" / "sns_assets" / "meme_fallback"


@dataclass(frozen=True)
class MemeAsset:
    """밈 한 개 — 이미지 또는 짧은 영상 클립."""

    id: str
    path: Path
    kind: str                 # "image" | "video"
    tags: tuple[str, ...] = ()
    fit: str = "cover"        # "cover" (꽉 채우기) | "contain" (글자 안 잘리게)
    name: str = ""
    source: str = ""

    def as_dict(self) -> dict:
        return {"id": self.id, "path": str(self.path), "kind": self.kind,
                "tags": list(self.tags), "fit": self.fit, "name": self.name or self.id,
                "source": self.source}


def memes_dir(directory: str | Path | None = None) -> Path:
    if directory:
        return Path(directory)
    env = str(os.environ.get("SNS_MEMES_DIR", "")).strip()
    return Path(env) if env else DEFAULT_DIR


def _slug(text: str) -> str:
    text = re.sub(r"[^0-9A-Za-z가-힣]+", "_", text).strip("_").lower()
    return text or "meme"


def _tags_from_name(stem: str) -> tuple[str, ...]:
    parts = [p for p in re.split(r"[^0-9A-Za-z가-힣]+", stem.lower()) if len(p) > 1]
    return tuple(dict.fromkeys(parts))


_cache: dict[tuple[str, int], list[MemeAsset]] = {}


def load_assets(directory: str | Path | None = None, *, use_cache: bool = True) -> list[MemeAsset]:
    """서재의 밈 목록. index.json 이 있으면 메타를 읽고, 없으면 파일명으로 추론한다."""
    root = memes_dir(directory)
    try:
        stamp = int(root.stat().st_mtime) if root.is_dir() else 0
    except OSError:
        stamp = 0
    key = (str(root), stamp)
    if use_cache and key in _cache:
        return _cache[key]

    meta: dict = {}
    index_path = root / "index.json"
    if index_path.is_file():
        try:
            raw = json.loads(index_path.read_text(encoding="utf-8"))
            meta = dict(raw.get("memes") or {}) if isinstance(raw, dict) else {}
        except (OSError, ValueError):
            meta = {}

    assets: list[MemeAsset] = []
    if root.is_dir():
        for path in sorted(root.iterdir()):
            if not path.is_file() or path.suffix.lower() not in ALL_EXT:
                continue
            entry = meta.get(path.stem) or {}
            kind = "video" if path.suffix.lower() in VIDEO_EXT else "image"
            tags = entry.get("tags")
            if isinstance(tags, str):
                tags = tags.split()
            tags = tuple(str(t) for t in (tags or _tags_from_name(path.stem)))
            fit = str(entry.get("fit") or "").strip().lower()
            if fit not in ("cover", "contain"):
                # 글자가 크게 박힌 밈 템플릿은 잘리면 안 된다 → 기본은 정사각에 맞춰 넣는다.
                fit = "contain" if kind == "image" and not _looks_like_photo(path) else "cover"
            assets.append(MemeAsset(
                id=str(entry.get("id") or path.stem),
                path=path,
                kind=kind,
                tags=tags,
                fit=fit,
                name=str(entry.get("name") or path.stem),
                source=str(entry.get("source") or ""),
            ))
    if use_cache:
        _cache[key] = assets
    return assets


def _looks_like_photo(path: Path) -> bool:
    """사진(밈 템플릿 아님)인지 대략 판단 — 색이 많고 세로로 긴/짧은 비율이면 사진 취급."""
    try:
        from PIL import Image

        with Image.open(path) as img:
            width, height = img.size
            small = img.convert("RGB").resize((32, 32))
    except Exception:  # noqa: BLE001 - 읽을 수 없으면 템플릿처럼 안전하게
        return False
    ratio = height / max(1, width)
    palette = {px for px in small.getdata()}
    colorful = len(palette) > 220
    return colorful and 0.55 <= ratio <= 1.5


def library_summary(directory: str | Path | None = None) -> dict:
    assets = load_assets(directory)
    return {
        "dir": str(memes_dir(directory)),
        "count": len(assets),
        "images": sum(1 for a in assets if a.kind == "image"),
        "videos": sum(1 for a in assets if a.kind == "video"),
        "ids": [a.id for a in assets],
    }


def _score(asset: MemeAsset, prefer_ids: Sequence[str], tags: Iterable[str]) -> float:
    score = 0.0
    if asset.id in prefer_ids:
        score += 6.0 - 0.1 * list(prefer_ids).index(asset.id)   # 지정 순서가 곧 우선순위
    wanted = {str(t).lower() for t in tags}
    if wanted:
        overlap = len(wanted & {t.lower() for t in asset.tags})
        score += 1.6 * overlap
    return score


def pick(assets: Sequence[MemeAsset], *, prefer_ids: Sequence[str] = (), tags: Iterable[str] = (),
         exclude: Iterable[str] = (), seed: str = "") -> MemeAsset | None:
    """씬 하나에 쓸 밈을 고른다. 최근 사용분은 가능하면 피하고, 같은 seed 면 같은 선택."""
    if not assets:
        return None
    prefer = [str(x) for x in prefer_ids]
    excluded = {str(x) for x in exclude}
    scored = [(a, _score(a, prefer, tags)) for a in assets]
    best = max((s for _, s in scored), default=0.0)
    candidates = [a for a, s in scored if s >= max(1.0, best - 0.6)]
    if not candidates:
        candidates = [a for a, _ in scored]
    fresh = [a for a in candidates if a.id not in excluded]
    pool = fresh or [a for a in assets if a.id not in excluded] or list(assets)
    digest = hashlib.sha1(f"{seed}|{','.join(sorted(prefer))}".encode("utf-8")).digest()
    return pool[int(digest[0]) % len(pool)]


def pick_many(assets: Sequence[MemeAsset], count: int, *, prefer_ids: Sequence[str] = (),
              tags: Iterable[str] = (), exclude: Iterable[str] = (), seed: str = "") -> list[MemeAsset]:
    """씬 3개처럼 여러 장이 필요할 때 서로 다른 밈을 고른다."""
    chosen: list[MemeAsset] = []
    used = list(exclude)
    for i in range(count):
        asset = pick(assets, prefer_ids=prefer_ids, tags=tags, exclude=used, seed=f"{seed}|{i}")
        if asset is None:
            break
        chosen.append(asset)
        used.append(asset.id)
    return chosen


# --------------------------------------------------------------- 자체 생성 폴백
_PALETTES = (
    ("#101820", "#1F6FEB", "#FF3B30"),
    ("#120B18", "#B14EFF", "#14F195"),
    ("#0B1410", "#22D3A6", "#FFD400"),
    ("#150E0B", "#FF8A3D", "#4361EE"),
    ("#0E1014", "#E6E8EF", "#FF2D55"),
    ("#101010", "#FFD400", "#00C2FF"),
)


def _draw_card(path: Path, index: int, label: str) -> Path:
    """AI·밈이 전혀 없을 때 쓰는 고대비 밈 카드(도형만, 글자는 렌더러가 얹는다)."""
    import math

    from PIL import Image, ImageDraw, ImageFilter

    size = 1080
    bg, accent, warn = _PALETTES[index % len(_PALETTES)]
    img = Image.new("RGB", (size, size), bg)
    draw = ImageDraw.Draw(img)
    for y in range(size):
        k = y / size
        shade = tuple(int(int(bg[1:][i:i + 2], 16) * (1 - 0.55 * k)) for i in (0, 2, 4))
        draw.line([(0, y), (size, y)], fill=shade)
    # 큰 원형 실루엣 + 대비되는 사선
    glow = Image.new("RGB", (size, size), "#000000")
    g = ImageDraw.Draw(glow)
    cx, cy, r = int(size * 0.5), int(size * 0.58), int(size * 0.30)
    g.ellipse([cx - r, cy - r, cx + r, cy + r], fill=accent)
    glow = glow.filter(ImageFilter.GaussianBlur(r * 0.18))
    img = Image.blend(img, glow, 0.28)
    draw = ImageDraw.Draw(img)
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=accent, width=max(6, size // 90))
    for i in range(9):
        angle = math.radians(index * 37 + i * 40)
        x0 = cx + math.cos(angle) * r * 0.18
        y0 = cy + math.sin(angle) * r * 0.18
        x1 = cx + math.cos(angle) * r * 0.92
        y1 = cy + math.sin(angle) * r * 0.92
        draw.line([(x0, y0), (x1, y1)], fill=warn, width=max(3, size // 260))
    draw.rectangle([int(size * 0.06), int(size * 0.06), int(size * 0.94), int(size * 0.16)],
                   outline=accent, width=max(3, size // 300))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, quality=92)
    return path


def ensure_fallback(directory: str | Path | None = None, count: int = 6) -> list[MemeAsset]:
    """서재가 비었을 때 자체 생성 밈 카드를 만들어 목록으로 돌려준다."""
    root = Path(directory) if directory else FALLBACK_DIR
    labels = ("panic", "deadpan", "relief", "greed", "night", "office")
    assets: list[MemeAsset] = []
    for i in range(count):
        path = root / f"generated_{labels[i % len(labels)]}_{i}.jpg"
        if not path.exists():
            _draw_card(path, i, labels[i % len(labels)])
        assets.append(MemeAsset(id=path.stem, path=path, kind="image",
                                tags=(labels[i % len(labels)], "generated"), fit="contain",
                                name="자체 생성 밈 카드", source="generated"))
    return assets
