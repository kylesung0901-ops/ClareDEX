#!/usr/bin/env python3
"""v82 — 공식 원형 로고 자산 생성기.

첨부 원본(검정 배경 + 흰 원형 테두리 + CLARE DEX 로고)에서
  · public/assets/logo-circle.png   (512×512, 원 바깥 투명)
  · public/icons/*.png, public/favicon.ico  (탭·홈 화면 아이콘)
  · public/assets/og-claredex.png   (1200×630 메신저 공유 카드)
를 만든다. 원 바깥을 정확히 잘라내기 위해 4× 슈퍼샘플링 + 프리멀티플라이드
리샘플을 쓴다(가장자리에 검은 테두리·계단 현상이 남지 않는다).

실행:
    python3 tools/build_logo_v82.py
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT.parent / "attachments" / "2026-12-09" / "clip_20261209_133633-54556455780a4923a3212a233bc4cdb3.jpg"
PUBLIC = ROOT / "public"
ASSETS = PUBLIC / "assets"
ICONS = PUBLIC / "icons"
SHOTS = ROOT.parent / "downloads" / "claredex-v82"

SANS = "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf"
SANS_MONO = "/usr/share/fonts/pickle-hwp/NotoSansMonoCJKkr-Regular.otf"

SUPERSAMPLE = 4
OUT_SIZE = 512


# ---------------------------------------------------------------- circle fit
def detect_circle(gray: np.ndarray) -> tuple[float, float, float]:
    """흰 원형 테두리의 바깥 경계로 중심·반지름을 잰다."""
    h, w = gray.shape
    white = gray > 128
    ys, xs = np.nonzero(white)
    cx0 = (xs.min() + xs.max()) / 2.0
    cy0 = (ys.min() + ys.max()) / 2.0

    # 중심에서 720방향으로 나가며 마지막 흰 픽셀 = 테두리 바깥 반지름
    radii: list[float] = []
    for i in range(720):
        t = 2 * math.pi * i / 720
        dx, dy = math.cos(t), math.sin(t)
        last = None
        r = 300.0
        while r < min(h, w):
            x = int(round(cx0 + dx * r))
            y = int(round(cy0 + dy * r))
            if not (0 <= x < w and 0 <= y < h):
                break
            if white[y, x]:
                last = r
            elif last is not None and r - last > 6:
                break
            r += 0.5
        if last is not None:
            radii.append(last)
    radii.sort()
    median = radii[len(radii) // 2]
    return cx0, cy0, median


def premul_resize(img: Image.Image, size: int) -> Image.Image:
    """알파 프리멀티플라이드 리샘플 — 가장자리 검은 테두리 방지."""
    if img.mode != "RGBA":
        img = img.convert("RGBA")
    arr = np.asarray(img).astype(np.float32)
    a = arr[..., 3:4] / 255.0
    pm = np.concatenate([arr[..., :3] * a, arr[..., 3:4]], axis=2)
    pm_img = Image.fromarray(np.clip(pm + 0.5, 0, 255).astype(np.uint8), "RGBA")
    out = pm_img.resize((size, size), Image.Resampling.LANCZOS)
    o = np.asarray(out).astype(np.float32)
    oa = o[..., 3:4] / 255.0
    rgb = np.where(oa > 1e-4, o[..., :3] / np.maximum(oa, 1e-4), o[..., :3])
    res = np.concatenate([np.clip(rgb, 0, 255), o[..., 3:4]], axis=2)
    return Image.fromarray(res.astype(np.uint8), "RGBA")


# ------------------------------------------------------------- logo-circle
def build_logo_circle() -> Image.Image:
    src = Image.open(SRC).convert("RGB")
    gray = np.asarray(src.convert("L")).astype(np.float32)
    cx, cy, radius = detect_circle(gray)
    print(f"circle: center=({cx:.2f}, {cy:.2f}) radius={radius:.2f}px (source {src.size})")

    s4 = OUT_SIZE * SUPERSAMPLE  # 2048
    diameter = 0.96 * s4          # 캔버스 가장자리에 테두리가 닿지 않게 2% 여백
    scale = (2 * radius) / diameter  # source px per 4x px
    pad4 = (s4 - diameter) / 2.0     # 4x 여백 → 원이 캔버스 정중앙
    # 원의 바깥 경계가 정확히 diameter 에 오도록 서브픽셀 크롭
    big = src.transform(
        (s4, s4), Image.Transform.AFFINE,
        (scale, 0.0, cx - radius - pad4 * scale, 0.0, scale, cy - radius - pad4 * scale),
        resample=Image.Resampling.BICUBIC,
    ).convert("RGBA")

    # 알파: 반지름 밖 0, 안 255. 픽셀 중심이 경계에서 0.5px 안쪽이면 완전 불투명
    # (4x 격자에서 계산 후 면적 평균 다운샘플 → 512에서 매끄러운 계단 없는 외곽)
    yy, xx = np.mgrid[0:s4, 0:s4].astype(np.float32)
    d = np.hypot(xx + 0.5 - s4 / 2.0, yy + 0.5 - s4 / 2.0)
    alpha = np.clip((diameter / 2.0 - d) + 0.5, 0.0, 1.0) * 255.0

    arr = np.asarray(big).astype(np.float32)
    arr[..., 3] = alpha
    # 프리멀티플라이드로 다운샘플 → 흰 테두리 색이 유지된 매끄러운 경계
    a = arr[..., 3:4] / 255.0
    pm = np.concatenate([arr[..., :3] * a, arr[..., 3:4]], axis=2)
    pm_img = Image.fromarray(np.clip(pm + 0.5, 0, 255).astype(np.uint8), "RGBA")
    small = np.asarray(pm_img.resize((OUT_SIZE, OUT_SIZE), Image.Resampling.LANCZOS)).astype(np.float32)
    sa = small[..., 3:4] / 255.0
    rgb = np.where(sa > 1e-4, small[..., :3] / np.maximum(sa, 1e-4), 0.0)
    out = np.concatenate([np.clip(rgb, 0, 255), small[..., 3:4]], axis=2).astype(np.uint8)
    return Image.fromarray(out, "RGBA")


# ---------------------------------------------------------------- app icons
def rounded_square_bg(size: int, radius_ratio: float = 0.225) -> Image.Image:
    ss = 4
    big = Image.new("L", (size * ss, size * ss), 0)
    d = ImageDraw.Draw(big)
    d.rounded_rectangle(
        (0, 0, size * ss - 1, size * ss - 1),
        radius=int(size * ss * radius_ratio), fill=255,
    )
    return big.resize((size, size), Image.Resampling.LANCZOS)


def app_icon(logo: Image.Image, size: int, logo_ratio: float, bg: str = "#0b1120") -> Image.Image:
    """둥근 사각 배경 + 가운데 원형 로고."""
    ss = 4
    canvas = Image.new("RGBA", (size * ss, size * ss), (0, 0, 0, 0))
    grad = Image.new("RGB", (size * ss, size * ss), bg)
    # 아주 옅은 위→아래 그라데이션
    top = np.array([0x0b, 0x11, 0x20], dtype=np.float32)
    bottom = np.array([0x06, 0x0a, 0x14], dtype=np.float32)
    rows = np.linspace(0, 1, size * ss, dtype=np.float32)[:, None, None]
    g = (top[None, None, :] * (1 - rows) + bottom[None, None, :] * rows)
    grad = Image.fromarray(np.repeat(g, size * ss, axis=1).astype(np.uint8), "RGB").convert("RGBA")
    mask = rounded_square_bg(size * ss).point(lambda v: 255 if v else 0)
    canvas.paste(grad, (0, 0), mask)

    inner = int(size * ss * logo_ratio)
    lg = premul_resize(logo, inner)
    off = (size * ss - inner) // 2
    canvas.alpha_composite(lg, (off, off))
    return canvas.resize((size, size), Image.Resampling.LANCZOS)


# --------------------------------------------------------------------- OG
def make_og(logo: Image.Image) -> Image.Image:
    W, H = 1200, 630
    x = np.linspace(0, 1, W, dtype=np.float32)
    y = np.linspace(0, 1, H, dtype=np.float32)
    # 배경: 위는 살짝 더 밝은 딥 네이비, 아래는 거의 검정
    base = np.zeros((H, W, 3), dtype=np.float32)
    top = np.array([0x0d, 0x14, 0x22], dtype=np.float32)
    bot = np.array([0x04, 0x06, 0x0b], dtype=np.float32)
    t = y[:, None, None]
    base = top[None, None, :] * (1 - t) + bot[None, None, :] * t
    base = np.repeat(base, W, axis=1)

    # 로고 뒤 옅은 방사형 빛
    cx, cy = W / 2, 300
    d = np.hypot((np.arange(W)[None, :] - cx) / (W * 0.52),
                 (np.arange(H)[:, None] - cy) / (H * 0.62))
    glow = np.clip(1 - d, 0, 1) ** 2.2
    base += glow[..., None] * np.array([26, 34, 52], dtype=np.float32)

    img = Image.fromarray(np.clip(base, 0, 255).astype(np.uint8), "RGB").convert("RGBA")

    size = 404
    lg = premul_resize(logo, size)
    img.alpha_composite(lg, ((W - size) // 2, cy - size // 2))

    d = ImageDraw.Draw(img, "RGBA")
    # 아래 얇은 금색 헤어라인 + 도메인
    f = ImageFont.truetype(SANS_MONO, 25)
    text = "CLAREDEX.COM"
    track = 9
    widths = [d.textlength(ch, font=f) for ch in text]
    total = sum(widths) + track * (len(text) - 1)
    tx = (W - total) / 2
    ty = 540
    for ch, cw in zip(text, widths):
        d.text((tx, ty), ch, font=f, fill=(176, 148, 88, 255))
        tx += cw + track
    d.rectangle([(W - total) / 2 - 54, ty + 14, (W - total) / 2 - 22, ty + 15], fill=(120, 100, 60, 120))
    d.rectangle([(W + total) / 2 + 22, ty + 14, (W + total) / 2 + 54, ty + 15], fill=(120, 100, 60, 120))
    return img


def main() -> int:
    if not SRC.exists():
        print(f"원본 로고가 없습니다: {SRC}", file=sys.stderr)
        return 1
    ASSETS.mkdir(parents=True, exist_ok=True)
    ICONS.mkdir(parents=True, exist_ok=True)
    SHOTS.mkdir(parents=True, exist_ok=True)

    logo = build_logo_circle()
    logo.save(ASSETS / "logo-circle.png", optimize=True)
    print("wrote", ASSETS / "logo-circle.png", logo.size)
    logo.save(SHOTS / "logo-circle.png", optimize=True)

    for size, ratio, name in (
        (192, 0.82, "icon-192.png"),
        (512, 0.82, "icon-512.png"),
        (192, 0.66, "icon-maskable-192.png"),
        (512, 0.66, "icon-maskable-512.png"),
        (180, 0.84, "apple-touch-icon.png"),
    ):
        ic = app_icon(logo, size, ratio)
        ic.save(ICONS / name, optimize=True)
        print("wrote", ICONS / name)

    fav = app_icon(logo, 32, 0.86)
    fav.save(ICONS / "favicon-32.png", optimize=True)
    print("wrote", ICONS / "favicon-32.png")

    ico_sizes = [16, 32, 48, 64]
    ico_imgs = [app_icon(logo, s, 0.88).convert("RGBA") for s in ico_sizes]
    ico_imgs[-1].save(PUBLIC / "favicon.ico", format="ICO",
                      sizes=[(s, s) for s in ico_sizes], append_images=ico_imgs[:-1])
    print("wrote", PUBLIC / "favicon.ico")

    og = make_og(logo)
    og.convert("RGB").save(ASSETS / "og-claredex.png", optimize=True)
    # 옛 경로(/images/og-claredex.png)로 캐시된 공유 링크도 같은 그림을 보도록 동일 파일 유지
    og.convert("RGB").save(PUBLIC / "images" / "og-claredex.png", optimize=True)
    og.convert("RGB").save(SHOTS / "og-claredex.png", optimize=True)
    print("wrote", ASSETS / "og-claredex.png", og.size)

    # 확인용: 투명 모서리/아이콘 미리보기 시트 (각 칸 150px, 라벨 없이 나란히)
    items = [
        ("logo128", logo.resize((128, 128), Image.Resampling.LANCZOS), (250, 248, 244)),
        ("logo28", logo.resize((28, 28), Image.Resampling.LANCZOS), (250, 248, 244)),
        ("logo28dark", logo.resize((28, 28), Image.Resampling.LANCZOS), (8, 13, 24)),
        ("icon192", Image.open(ICONS / "icon-192.png"), (250, 248, 244)),
        ("apple180", Image.open(ICONS / "apple-touch-icon.png"), (250, 248, 244)),
        ("fav32", Image.open(ICONS / "favicon-32.png"), (250, 248, 244)),
    ]
    slot, pad, cell = 180, 12, 150
    sheet = Image.new("RGBA", (slot * len(items) + 8, cell + 2 * pad), (255, 255, 255, 255))
    frame = ImageDraw.Draw(sheet)
    for i, (_name, im, bg) in enumerate(items):
        im = im.copy()
        if max(im.size) > 130:
            im = im.resize((130, int(130 * im.height / im.width)), Image.Resampling.LANCZOS)
        x0 = 8 + i * slot
        band = Image.new("RGBA", (slot - 12, cell), bg + (255,))
        sheet.alpha_composite(band, (x0, pad))
        frame.rectangle([x0, pad, x0 + slot - 12, pad + cell - 1], outline=(226, 226, 226, 255))
        sheet.alpha_composite(im, (x0 + (slot - 12 - im.width) // 2, pad + (cell - im.height) // 2))
    sheet.convert("RGB").save(SHOTS / "assets-preview.png", optimize=True)
    print("wrote", SHOTS / "assets-preview.png")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
