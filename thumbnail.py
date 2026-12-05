"""글마다 브랜드 썸네일 PNG(1200x630)를 만든다.

Pillow 만 사용한다. 컨테이너에 있는 Noto Sans CJK KR 폰트로 한글을 그린다.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import config

W, H = 1200, 630
CREAM = "#FCFAF6"
INK = "#16150F"
INK_SOFT = "#3E3C35"
MUTED = "#7B776B"
LINE = "#E4DFD2"
GOLD = "#A07830"

FONT_CANDIDATES = [
    "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "C:/Windows/Fonts/malgun.ttf",
]


def _font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    raise RuntimeError(
        "한글 폰트를 찾지 못했습니다. FONT_CANDIDATES 에 사용할 .ttf/.otf 경로를 추가하세요."
    )


def _tracked(draw: ImageDraw.ImageDraw, xy, text: str, font, fill, tracking: int = 2):
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=font, fill=fill)
        x += draw.textlength(ch, font=font) + tracking
    return x


def _wrap(draw, text: str, font, max_width: int, max_lines: int) -> list[str]:
    lines: list[str] = []
    cur = ""
    for word in text.split(" "):
        trial = f"{cur} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width:
            cur = trial
            continue
        if cur:
            lines.append(cur)
        cur = word
        while draw.textlength(cur, font=font) > max_width and len(cur) > 1:
            cut = len(cur)
            while cut > 1 and draw.textlength(cur[:cut], font=font) > max_width:
                cut -= 1
            lines.append(cur[:cut])
            cur = cur[cut:]
    if cur:
        lines.append(cur)

    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while draw.textlength(last + "…", font=font) > max_width and len(last) > 1:
            last = last[:-1]
        lines[-1] = last.rstrip() + "…"
    return lines


RECEIPT_MARKERS = ("공시했습니다", "접수했습니다", "제출했습니다")


def _as_list(value) -> list[str]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except Exception:  # noqa: BLE001
            value = [value]
    return [str(x).strip() for x in (value or []) if str(x).strip()]


def _is_receipt_line(text: str) -> bool:
    """'…공시했습니다' 같은 접수 안내인가 — 사실이지만 3초 결론은 아니다."""
    text = str(text or "")
    return any(marker in text for marker in RECEIPT_MARKERS) and (
        "DART" in text or "전자공시" in text or "공시" in text)


def _conclusion_line(post: dict) -> str:
    """공유 카드에 크게 넣는 '3초 결론' — 저장된 문장 중 가장 분명한 것 하나.

    카드가 있으면 카드의 one_line 이 가장 짧고 분명하다(대상·숫자가 들어 있다).
    카드가 없는 옛 글은 접수 안내('…공시했습니다') 대신, 숫자가 들어간 요약·시장 영향 문장을
    먼저 쓴다. 새 문장·새 숫자를 만들지 않고, 저장된 문장 안에서만 고른다.
    """
    card = post.get("card") if isinstance(post.get("card"), dict) else {}
    one_line = str((card or {}).get("one_line") or "").strip()
    if one_line:
        return one_line
    conclusion = str(post.get("conclusion") or "").strip()
    if conclusion and not _is_receipt_line(conclusion):
        return conclusion
    summary = _as_list(post.get("summary_lines"))
    impact = str(post.get("market_impact") or "").strip()
    for candidate in [*summary[1:], impact, conclusion, *summary[:1]]:
        text = str(candidate or "").strip()
        if not text or _is_receipt_line(text):
            continue
        if any(ch.isdigit() for ch in text):
            return text
    return conclusion or (summary[0] if summary else str(post.get("title") or "").strip())


def _number_lines(post: dict, limit: int = 2) -> list[str]:
    """공유 카드용 핵심 수치 2줄 — 카드 숫자(원문 표) → 글 핵심 수치 순서.

    카드 숫자는 `display`(예: 8,094,713주)와 `derived`(예: 희석 58.16%)를 붙여 한 줄로 만든다.
    카드가 없으면 이미 저장된 key_numbers 문장을 그대로 쓰고, 길면 카드 폭에 맞게 자른다.
    """
    card = post.get("card") if isinstance(post.get("card"), dict) else {}
    lines: list[str] = []
    for item in (card or {}).get("numbers") or []:
        if not isinstance(item, dict):
            continue
        display = str(item.get("display") or "").strip()
        actual = item.get("actual")
        if not display and actual in (None, ""):
            continue
        try:
            label = str(item.get("label") or "").strip()
            if display:
                # display 가 원문 표기 그대로다(예: 8,094,713주 · 1,752,000원). unit 을 덧붙이지 않는다.
                value = display
            elif isinstance(actual, (int, float)):
                value = f"{int(actual):,}{item.get('unit') or ''}"
            else:
                value = f"{actual}{item.get('unit') or ''}"
            derived = str(item.get("derived") or "").strip()
            lines.append(" ".join(x for x in (label, value) if x) + (f" · {derived}" if derived else ""))
        except Exception:  # noqa: BLE001 — 숫자 표기가 이상하면 그 항목만 건너뛴다
            continue
        if len(lines) >= limit:
            break
    if lines:
        return lines[:limit]
    # 카드가 없는 글의 key_numbers 에는 DART 표 머리말이 섞여 있다(예: "증자전 발행주식총수 (주) …").
    # 숫자+단위가 있고 카드 폭에 들어가는 문장만 쓴다 — 표 껍데기나 긴 문단은 카드에서 뺀다.
    out: list[str] = []
    for line in _as_list(post.get("key_numbers")):
        if len(line) > 58 or not any(ch.isdigit() for ch in line):
            continue
        if not re.search(r"\d[\d,.]*\s*(원|주|%|배|건|억|조|만|달러|pt|bp|명|개|년|월|일|시간|분)", line):
            continue
        out.append(line)
    return out[:limit]


def _clip(draw: ImageDraw.ImageDraw, text: str, font, max_width: int) -> str:
    """한 줄에 안 들어가면 뒤를 …로 자른다(카드에서는 줄임이 겹침보다 낫다)."""
    text = " ".join(str(text or "").split())
    if draw.textlength(text, font=font) <= max_width:
        return text
    cut = len(text)
    while cut > 1 and draw.textlength(text[:cut] + "…", font=font) > max_width:
        cut -= 1
    return text[:cut].rstrip() + "…"


def render(post: dict) -> Path:
    """post(dict) -> 저장된 공유 카드 PNG 경로.

    카드 한 장에 **무엇이·얼마나**가 3초 안에 보이게 그린다.
      ① 제목(무엇) ② 3초 결론(그래서 어쩐다) ③ 핵심 수치 2줄(근거) ④ 출처·확인 시각(믿을 근거)
    같은 파일(public/images/posts/{id}.png)을 OG 이미지·SNS 미리보기가 함께 쓰므로
    글이 갱신되면 collector 가 이 함수를 다시 불러 숫자가 어긋나지 않게 한다.
    """
    config.ensure_dirs()
    cat = config.CATEGORIES.get(post["category"], {"label": "속보", "color": INK})
    accent = cat["color"]

    img = Image.new("RGB", (W, H), CREAM)
    draw = ImageDraw.Draw(img)

    # 종이 질감 대신 아주 옅은 격자
    for x in range(0, W, 48):
        draw.line([(x, 0), (x, H)], fill="#F3EFE5", width=1)
    for y in range(0, H, 48):
        draw.line([(0, y), (W, y)], fill="#F3EFE5", width=1)

    # 상단 액센트 바
    draw.rectangle([0, 0, W, 10], fill=accent)

    f_logo = _font(27)
    f_small = _font(17)
    f_badge = _font(20)
    f_meta = _font(19)
    f_meta_sm = _font(16)

    # 로고
    draw.rounded_rectangle([64, 58, 78, 72], radius=2, fill=accent)
    _tracked(draw, (92, 48), "CLAREDEX", f_logo, INK, tracking=4)
    draw.text((300, 52), "공식 원문 속보 · 3초 결론", font=f_small, fill=MUTED)

    # 카테고리 배지 + 등급 배지
    badge_text = cat["label"]
    tw = draw.textlength(badge_text, font=f_badge)
    bx, by = 64, 112
    draw.rounded_rectangle([bx, by, bx + tw + 62, by + 44], radius=22, fill=accent)
    draw.ellipse([bx + 16, by + 19, bx + 23, by + 26], fill=CREAM)
    draw.text((bx + 32, by + 10), badge_text, font=f_badge, fill=CREAM)
    level = str(post.get("importance") or config.IMPORTANCE_DEFAULT).upper()
    level_label = (config.IMPORTANCE_LEVELS.get(level) or {}).get("label") or ""
    gx = bx + tw + 62 + 12
    grade_text = f"{level} {level_label}".strip()
    gw = draw.textlength(grade_text, font=f_meta_sm)
    draw.rounded_rectangle([gx, by + 4, gx + gw + 28, by + 40], radius=18, outline=GOLD, width=2)
    draw.text((gx + 14, by + 10), grade_text, font=f_meta_sm, fill=GOLD)

    # 제목 (두 줄 안에 들어오게 크기 자동 축소 — 전체 제목은 글 페이지에 있다)
    title = str(post.get("title") or "")
    max_w = W - 128
    f_title = _font(50)
    lines: list[str] = []
    for size in (50, 46, 42, 38, 36):
        f_title = _font(size)
        lines = _wrap(draw, title, f_title, max_w, max_lines=2)
        widest = max((draw.textlength(l, font=f_title) for l in lines), default=0)
        # 한 줄이면 50, 두 줄이면 42 이하로 — 결론·수치 자리를 비워 둔다.
        if widest <= max_w and len(lines) <= 2 and (len(lines) == 1 or size <= 42):
            break

    y = 182
    line_h = int(f_title.size * 1.28)
    for line in lines:
        draw.text((64, y), line, font=f_title, fill=INK, stroke_width=1, stroke_fill=INK)
        y += line_h

    conclusion = _conclusion_line(post)
    numbers = _number_lines(post, limit=2)

    # 3초 결론 밴드 — 왼쪽 금색 세로 막대 + 옅은 종이색 면.
    # 아래에서 위로 쌓아 푸터(552)와 절대 겹치지 않게 한다. 공간이 모자라면 결론을 한 줄로 줄인다.
    f_kicker = _font(15)
    numbers = numbers[:2]
    num_block = (24 + len(numbers) * 29) if numbers else 0
    bottom_limit = 536                      # 푸터 구분선(552) 위로 남길 여백
    # 제목 바로 아래에 붙이되, 핵심 수치·푸터와 겹치지 않는 마지막 높이(max_top)를 넘지 않는다.
    # 결론은 두 줄을 먼저 시도하고, 자리가 모자라면 글자를 줄인 뒤 마지막에 한 줄로 자른다.
    band_top = band_bottom = y
    f_concl = _font(27)
    concl_lines: list[str] = []
    for size, max_lines in ((27, 2), (24, 2), (22, 2), (25, 1)):
        f_concl = _font(size)
        concl_lines = _wrap(draw, conclusion, f_concl, max_w - 56, max_lines=max_lines)
        band_h = 54 + len(concl_lines) * int(size * 1.26)
        max_top = bottom_limit - num_block - (18 if numbers else 0) - band_h
        if max_top >= y + 22:
            band_top = y + 30 if max_top >= y + 30 else max_top
            band_bottom = band_top + band_h
            break
    else:  # 아주 긴 제목 + 긴 결론 — 마지막 시도값 그대로 붙인다
        band_top = max_top
        band_bottom = band_top + band_h
    draw.rounded_rectangle([64, band_top, W - 64, band_bottom], radius=8, fill="#F4EEDF")
    draw.rectangle([64, band_top + 10, 70, band_bottom - 10], fill=GOLD)
    _tracked(draw, (94, band_top + 11), "3초 결론", f_kicker, GOLD, tracking=2)
    cy = band_top + 36
    for line in concl_lines:
        draw.text((94, cy), line, font=f_concl, fill=INK)
        cy += int(f_concl.size * 1.26)

    # 핵심 수치 — 결론 아래 두 줄까지(폭을 넘으면 …로 자른다)
    if numbers:
        ny = band_bottom + 20
        _tracked(draw, (64, ny), "핵심 수치", f_kicker, MUTED, tracking=2)
        ny += 24
        f_num = _font(21)
        for item in numbers:
            draw.ellipse([66, ny + 9, 72, ny + 15], fill=GOLD)
            draw.text((84, ny), _clip(draw, item, f_num, W - 148), font=f_num, fill=INK_SOFT)
            ny += 29

    # 구분선 · 출처 · 확인 시각
    draw.line([(64, 552), (W - 64, 552)], fill=LINE, width=2)
    grade_src = str(post.get("source_grade") or "공식")
    draw.text((64, 566), str(post.get("source_name") or ""), font=f_meta, fill=INK_SOFT)
    sw = draw.textlength(str(post.get("source_name") or ""), font=f_meta)
    gw = draw.textlength(grade_src, font=f_meta_sm)
    draw.rounded_rectangle([64 + sw + 16, 565, 64 + sw + 16 + gw + 26, 597], radius=16, fill="#F0EAD9")
    draw.text((64 + sw + 29, 570), grade_src, font=f_meta_sm, fill=GOLD)

    verified = str(post.get("verified_at") or "")
    try:
        vlabel = config.fmt_kst(config.parse_kst(verified), "%Y.%m.%d %H:%M KST")
    except Exception:  # noqa: BLE001
        vlabel = verified
    draw.text((W - 64 - draw.textlength(f"확인 {vlabel}", font=f_meta), 566),
              f"확인 {vlabel}", font=f_meta, fill=INK_SOFT)
    draw.text((64, 602), "공식 원문 확인 시점 기준 · claredex.com", font=f_meta_sm, fill=MUTED)

    out = config.IMAGE_DIR / f"{post['id']}.png"
    img.save(out, "PNG", optimize=True)
    return out


def size_of(path: Path) -> tuple[int, int]:
    with Image.open(path) as im:
        return im.size


# ---------------------------------------------------------------- 브랜드 공유 카드 (OG · PR #23)
# 카카오톡·텔레그램·쓰레드·X 에 claredex.com 을 붙였을 때 뜨는 1200x630 카드.
# og:image 가 가리키는 실제 파일(public/images/og-claredex.png)을 이 함수로 만든다.
OG_W, OG_H = 1200, 630
OG_INK = "#0B1120"
OG_INK_DEEP = "#070B14"
OG_GOLD = "#F2C94C"
OG_GOLD_DEEP = "#A07830"
OG_CREAM = "#F7F3E8"
OG_MUTED = "#9FB0C4"
OG_SERIF_CANDIDATES = [
    "/usr/share/fonts/pickle-hwp/NotoSerifCJKkr-Regular.otf",
    "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
    "/usr/share/fonts/truetype/nanum/NanumMyeongjo.ttf",
]


def _serif(size: int) -> ImageFont.FreeTypeFont:
    for path in OG_SERIF_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return _font(size)


def render_brand_og(out: Path | None = None) -> Path:
    """브랜드 공유 카드(1200x630)를 그려 저장한다 — 공유 미리보기의 og:image."""
    config.ensure_dirs()
    img = Image.new("RGB", (OG_W, OG_H), OG_INK)
    draw = ImageDraw.Draw(img)

    # 위→아래 깊어지는 남색 바탕 + 왼쪽 위 은은한 금빛 광원
    for y in range(OG_H):
        t = y / (OG_H - 1)
        r = int(11 + (7 - 11) * t)
        g = int(17 + (11 - 17) * t)
        b = int(32 + (20 - 32) * t)
        draw.line([(0, y), (OG_W, y)], fill=(r, g, b))
    glow = Image.new("RGB", (OG_W, OG_H), (0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    for i in range(26, 0, -1):
        radius = int(520 * i / 26)
        gold = int(110 * (1 - i / 26))
        gdraw.ellipse([120 - radius, -40 - radius, 120 + radius, -40 + radius],
                      fill=(gold, int(gold * 0.78), int(gold * 0.3)))
    img = Image.blend(img, glow, 0.35)
    draw = ImageDraw.Draw(img)

    # 금색 헤어라인 프레임
    draw.rectangle([26, 26, OG_W - 27, OG_H - 27], outline="#2A3550", width=1)
    draw.line([(26, 26), (26, 150)], fill=OG_GOLD_DEEP, width=2)
    draw.line([(26, 26), (150, 26)], fill=OG_GOLD_DEEP, width=2)
    draw.line([(OG_W - 27, OG_H - 150), (OG_W - 27, OG_H - 27)], fill=OG_GOLD_DEEP, width=2)
    draw.line([(OG_W - 150, OG_H - 27), (OG_W - 27, OG_H - 27)], fill=OG_GOLD_DEEP, width=2)

    # 브랜드 마크: 금색 다이아몬드 + 워드마크
    cx, cy, half = 88, 96, 11
    draw.polygon([(cx, cy - half), (cx + half, cy), (cx, cy + half), (cx - half, cy)],
                 fill=OG_GOLD)
    f_word = _font(25)
    _tracked(draw, (118, 80), "CLAREDEX", f_word, OG_CREAM, tracking=5)
    f_kicker = _font(15)
    draw.text((118, 118), "공식 원문 속보 · 3초 결론", font=f_kicker, fill=OG_MUTED)

    # 헤드라인 (세리프 · 두 줄)
    f_head = _serif(62)
    draw.text((88, 214), "찌라시 없이, 공식 원문만", font=f_head, fill=OG_CREAM)
    draw.text((88, 292), "오늘의 시장 3초 결론", font=f_head, fill=OG_CREAM)

    # 금색 룰 + 설명
    draw.line([(88, 392), (148, 392)], fill=OG_GOLD, width=3)
    f_sub = _font(22)
    for i, line in enumerate(("연준·BLS·BEA·SEC·DART 확인 즉시 3줄 요약과 시장 영향 한 줄",
                              "중요도 S/A/B · 확인 시각까지 사실 그대로")):
        draw.text((88, 424 + i * 34), line, font=f_sub, fill=OG_MUTED)

    # 하단: 사이트 주소 + 관심종목 배지 문구
    f_foot = _font(19)
    draw.line([(88, 534), (OG_W - 88, 534)], fill="#232C42", width=1)
    draw.text((88, 552), "claredex.com", font=f_foot, fill=OG_GOLD)
    badge = "★ 내 관심종목만 모아 보기"
    bw = draw.textlength(badge, font=f_foot)
    draw.text((OG_W - 88 - bw, 552), badge, font=f_foot, fill=OG_MUTED)

    target = out or (config.PUBLIC_DIR / "images" / "og-claredex.png")
    target.parent.mkdir(parents=True, exist_ok=True)
    img.save(target, "PNG", optimize=True)
    return target


if __name__ == "__main__":
    import sys

    if "--og" in sys.argv:
        path = render_brand_og()
        print("브랜드 공유 카드 생성:", path, size_of(path))
    elif "--all" in sys.argv:
        import db

        with db.session() as conn:
            for row in db.list_posts(conn):
                path = render(row)
                conn.execute("UPDATE posts SET image_path = ? WHERE id = ?", (f"/images/posts/{row['id']}.png", row["id"]))
            conn.commit()
        print("썸네일 재생성 완료")
    else:
        sample = {
            "id": 0,
            "title": "연준, FOMC 의사록 공개 (10월 27~28일 회의, 2026)",
            "category": "macro",
            "source_name": "미 연방준비제도(Fed)",
            "source_grade": "1차 공식",
            "verified_at": config.iso_kst(),
            "summary_lines": ["", "Minutes of the Federal Open Market Committee, October 27-28, 2026", ""],
        }
        p = render(sample)
        print(p, size_of(p))
