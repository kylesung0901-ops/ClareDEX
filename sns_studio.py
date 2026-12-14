"""클레어덱스 SNS 스튜디오 — 쓰레드 7일 포맷 로테이터 + 인스타 릴스 MP4 생성기.

1) 쓰레드(@claredex_kr) 일일 포맷
   요일마다 다른 폼(팩트체크 반전 / 3초 숫자 카드 / POV 공감 / 속보 3줄+D-day /
   찬반 논쟁 / 과거 데이터 비교 / 다음 주 체크리스트)으로 돌려 쓴다.
   '재료로는', '정보 제공 목적이며 투자 권유가 아닙니다' 같은 AI 상투어는 쓰지 않는다.

2) 인스타그램 릴스 1080x1920 MP4
   images CLI 로 만든 시네마틱 컷 + PIL 한글 자막 + ffmpeg(H.264/AAC) 로 엮는다.
   상하 검은 여백 + 1인칭 코인러 POV 후킹 + 실시간 클레어덱스 지표 반전 펀치라인.

CLI 예)
    python3 sns_studio.py threads --date 2026-11-30 --market live
    python3 sns_studio.py reels --date 2026-11-30 --market live \\
        --out ../downloads/claredex_reels_20261130.mp4
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import math
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import wave
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Sequence

import config

# --------------------------------------------------------------------------- 상수
# 쓰레드 글에 절대 다시 넣지 않는 말투 (사용자가 지적한 단조로운 AI 상투어)
BANNED_PHRASES = (
    "재료로는",
    "재료에 확인되는",
    "재료에서 확인되는",
    "확인 항목입니다",
    "관전 포인트입니다",
    "도움 됐다면",
    "정보 제공 목적",
    "투자 권유",
    "참고하시기 바랍니다",
    "투자 판단의 책임",
)

WEEKDAY_KR = ("월", "화", "수", "목", "금", "토", "일")

THREAD_FORMATS: tuple[dict[str, str], ...] = (
    {"id": "fact_reversal", "name": "팩트체크 1줄 반전", "desc": "흔한 말 하나를 오늘 숫자로 뒤집는다"},
    {"id": "number_card", "name": "3초 숫자 카드", "desc": "김프·공포탐욕·롱숏, 숫자 3개로 끝낸다"},
    {"id": "coin_pov", "name": "코인러 POV 공감", "desc": "1인칭 상황극 + 짤방 감성"},
    {"id": "breaking_three", "name": "속보 3줄 + D-day", "desc": "오늘 속보 3줄과 다가오는 공식 일정"},
    {"id": "debate", "name": "찬반 논쟁 1문장", "desc": "갈리는 한 문장을 던지고 포지션으로 반박"},
    {"id": "data_compare", "name": "과거 데이터 비교", "desc": "최근 며칠 숫자를 나란히 놓고 해석"},
    {"id": "next_week", "name": "다음 주 체크리스트", "desc": "다음 주 공식 일정 3개를 체크박스로"},
)

FONT_CANDIDATES = (
    # 2026-12-14 — Linux 컨테이너에는 .otf 가 없고 .ttf 만 있다(폰트 없음 오류 방지).
    "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.ttf",
    "/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
    "C:/Windows/Fonts/malgun.ttf",
)

FFMPEG_CANDIDATES = (
    os.environ.get("SNS_FFMPEG", ""),
    "/usr/local/lib/python3.12/site-packages/imageio_ffmpeg/binaries/ffmpeg-linux-x86_64-v9.0.2",
)

ASSETS_DIR = config.DATA_DIR / "sns_assets"

# 릴스 기본 규격 — 알고리즘 우선: 9초 · 3컷 × 3초 · 0초대 후킹(페이드 없음)
REELS_SIZE = (1080, 1920)
REELS_FPS = 30
REELS_DURATION = 9.0          # 완주율·반복재생을 노린 짧은 길이 (이전 15초)
REELS_SCENE_SECONDS = 3.0     # 3컷 × 3.0초 — 첫 프레임부터 다음 컷까지 끊김 없이
REELS_PUNCH_AT = 6.0          # 3번째 컷과 함께 데이터 펀치라인 (남은 3초 동안 읽힌다)
REELS_PUNCH_TAIL = 1.5        # 펀치라인이 최소한 이만큼은 머무르도록 클립 길이에 맞춰 당긴다
REELS_CAPTION_AT = 0.15       # 씬 설명 자막이 붙는 시각(초) — 컷 직후 바로
REELS_HOOK_AT = 0.0           # 상단 후킹은 0초부터 100% 불투명 (첫 프레임이 곧 후킹)

# 인스타 릴스 레이아웃 — 2026-12-04 벤치마크 3편과 같은 구성
#   상단: 크고 굵은 흰색 제목 1~2줄 (인스타 프로필/오디오 바 아래에서 시작)
#   가운데: GIPHY 밈 영상(원본 비율 유지, 검은 여백 위에 놓는다)
#   밈 아래 경계 안쪽: 검은 외곽선 굵은 흰 글씨 한 줄
REELS_TITLE_TOP = 0.105       # 제목 블록 시작
REELS_TITLE_BOTTOM = 0.315    # 제목 블록 끝(밈 시작 여유)
REELS_CLIP_TOP = 0.325        # 밈 영상이 시작할 수 있는 가장 위
REELS_CLIP_BOTTOM = 0.735     # 밈 영상이 끝나는 가장 아래
REELS_TOP_SAFE = 0.135        # 인스타 상단 프로필/오디오 바가 덮는 높이 (259px)
REELS_BOTTOM_SAFE = 0.10      # 인스타 하단 UI 바가 덮는 높이 (192px)

# 옛 이름(다른 모듈·테스트 호환) — 같은 값을 가리킨다.
REELS_TOP_BAND = REELS_CLIP_TOP
REELS_TOP_GAP = 0.012

# 온체인 인사이트 하이브리드 릴스 — 밈 2컷 + 차트 1컷
INSIGHT_TEMPLATE_ID = "insight_hybrid"
INSIGHT_CHART_ZOOM = 1.06     # 차트는 읽혀야 하므로 줌은 아주 살짝


# --------------------------------------------------------------------------- 지표
def _to_float(value: Any) -> float | None:
    """'1.33%', '79,924,000원', 19.0 같은 값을 숫자로. 못 읽으면 None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    m = re.search(r"[-+]?\d+(?:\.\d+)?", text)
    return float(m.group()) if m else None


def fng_band(value: float | None) -> str:
    if value is None:
        return ""
    if value <= 24:
        return "극단적 공포"
    if value <= 44:
        return "공포"
    if value <= 55:
        return "중립"
    if value <= 74:
        return "탐욕"
    return "극단적 탐욕"


def normalize_market(market_data: dict | None) -> dict:
    """`/api/market`·`/api/ticker`·market_cache.json·수기 dict 를 하나의 평평한 지표로 만든다.

    받아들이는 키: btc_krw, btc_usd, usdkrw, eth_krw, kimchi_premium|kimp|kimp_pct,
    fear_greed|fng, long_pct|long_ratio|long_short. 값은 values/items/metrics 안에 있어도 된다.
    함께 넘길 수 있는 부가 정보: fng_history(오래된→최신), btc_history, btc_delta_pct, posts, events.
    """
    src: dict = market_data if isinstance(market_data, dict) else {}
    values = src.get("values") if isinstance(src.get("values"), dict) else {}
    metrics = src.get("metrics") if isinstance(src.get("metrics"), dict) else {}
    items = {i.get("key"): i for i in (src.get("items") or []) if isinstance(i, dict)}

    def pick(*keys: str) -> float | None:
        for key in keys:
            for bucket in (src, values):
                if key in bucket:
                    got = _to_float(bucket.get(key))
                    if got is not None:
                        return got
            if key in metrics and isinstance(metrics[key], dict):
                got = _to_float(metrics[key].get("value"))
                if got is not None:
                    return got
            if key in items:
                got = _to_float(items[key].get("value"))
                if got is not None:
                    return got
        return None

    out: dict[str, Any] = {
        "as_of": src.get("generated_at") or config.iso_kst(),
        "stale": bool(src.get("stale")),
        "btc_krw": pick("btc_krw"),
        "btc_usd": pick("btc_usd"),
        "usdkrw": pick("usdkrw"),
        "eth_krw": pick("eth_krw"),
        "kimp_pct": pick("kimp_pct", "kimchi_premium", "kimp"),
        "fng": pick("fng", "fear_greed"),
        "long_pct": pick("long_pct"),
        "btc_delta_pct": pick("btc_delta_pct"),
    }
    if out["long_pct"] is None:
        ratio = pick("long_short", "long_short_ratio", "long_ratio")
        if ratio and ratio > 0:
            out["long_pct"] = round(ratio / (1 + ratio) * 100, 1)
    if out["btc_delta_pct"] is None:
        delta = _to_float((items.get("btc_krw") or {}).get("delta"))
        if delta is not None:
            out["btc_delta_pct"] = delta
    if out["long_pct"] is not None:
        out["short_pct"] = round(100 - out["long_pct"], 1)
    else:
        out["short_pct"] = None
    out["fng_band"] = fng_band(out["fng"])
    out["fng_history"] = [v for v in (_to_float(x) for x in src.get("fng_history") or []) if v is not None]
    out["btc_history"] = [v for v in (_to_float(x) for x in src.get("btc_history") or []) if v is not None]
    out["posts"] = list(src.get("posts") or [])
    out["events"] = list(src.get("events") or [])
    return out


# --------------------------------------------------------------------------- 표기
def _man(value: float | None, unit: str = "만원") -> str:
    """79,924,000 → '7,992만원'."""
    if value is None:
        return "-"
    return f"{value / 10_000:,.0f}{unit}"


def _pct(value: float | None, digits: int = 2) -> str:
    if value is None:
        return "-"
    return f"{value:+.{digits}f}%"


def _int_str(value: float | None) -> str:
    return "-" if value is None else f"{value:.0f}"


def _long_short(m: dict) -> str:
    if m.get("long_pct") is None:
        return "-"
    return f"{m['long_pct']:.0f} : {m['short_pct']:.0f}"


def _fng_streak(m: dict) -> int | None:
    """오늘 포함 며칠 연속 25 이하(극단적 공포)였는지. fng_history 는 어제까지의 값."""
    if m.get("fng") is None or m["fng"] > 25:
        return None
    streak = 1
    for prev in reversed(list(m.get("fng_history") or [])):
        if prev <= 25:
            streak += 1
        else:
            break
    return streak if streak >= 2 else None


def _near_level(value: float | None, step: int = 10_000_000) -> float | None:
    """가격에서 12% 안쪽에 있는 '1,000만원' 단위 라운드 레벨 (POV 대사용)."""
    if not value:
        return None
    level = math.ceil(value / step) * step
    if level == value:
        level += step
    return level if level <= value * 1.12 else None


def _level_text(level: float) -> str:
    return f"{level / 10_000:,.0f}만원"


def _headline(title: str) -> str:
    """DB 제목을 쓰레드 한 줄로 압축한다."""
    text = str(title or "").strip()
    text = re.sub(r"\(\d{4}-\d{2}-\d{2}\)\s*$", "", text).strip()
    text = text.replace("[보도자료]", "").replace("보도자료", "").strip(" ,·-")
    text = re.sub(r"^(한국은행|기획재정부|금융위원회)\s*,\s*", r"\1, ", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text


def _event_line(event: dict, base: date) -> tuple[str, bool]:
    """공식 일정 → '12/4(금) 22:30 미 11월 고용보고서' + D-day 여부."""
    raw = event.get("datetime_kst") or ""
    try:
        when = datetime.fromisoformat(raw)
    except ValueError:
        return "", False
    day = when.date()
    d_day = (day - base).days
    title = re.sub(r"\([^)]*\)", "", str(event.get("title") or "")).strip()
    title = re.sub(r"\s{2,}", " ", title)
    line = f"{day.month}/{day.day}({WEEKDAY_KR[day.weekday()]}) {when:%H:%M} {title}"
    return line, 0 <= d_day <= 9


def _position_sentence(m: dict) -> str:
    """롱/숏 비율을 한 문장으로. 숫자를 그대로 읽지 않고 의미만 붙인다."""
    long_pct = m.get("long_pct")
    if long_pct is None:
        return ""
    if long_pct >= 65:
        return f"롱 {long_pct:.0f}% — 다들 무서운데 아직 안 팔았어요."
    if long_pct <= 35:
        return f"롱이 {long_pct:.0f}%까지 내려왔어요. 다들 숏으로 넘어간 자리."
    return f"롱 {long_pct:.0f} : 숏 {100 - long_pct:.0f}. 아직 줄다리기 중이에요."


# --------------------------------------------------------------------------- 쓰레드
def thread_format_for(day: date) -> dict[str, str]:
    """요일 → 포맷. 월(0)=팩트체크 … 일(6)=체크리스트."""
    fmt = dict(THREAD_FORMATS[day.weekday()])
    fmt["weekday"] = WEEKDAY_KR[day.weekday()]
    return fmt


def _tag_line(fmt_id: str) -> str:
    return {
        "fact_reversal": "#클레어덱스 #비트코인 #김치프리미엄",
        "number_card": "#클레어덱스 #코인 #공포탐욕지수",
        "coin_pov": "#클레어덱스 #코인러 #비트코인",
        "breaking_three": "#클레어덱스 #속보 #코인",
        "debate": "#클레어덱스 #비트코인 #코인생각",
        "data_compare": "#클레어덱스 #비트코인 #데이터",
        "next_week": "#클레어덱스 #경제캘린더 #FOMC",
    }.get(fmt_id, "#클레어덱스")


def _post_fact_reversal(m: dict) -> list[str]:
    lines: list[str] = []
    kimp, fng, long_pct = m.get("kimp_pct"), m.get("fng"), m.get("long_pct")
    if kimp is not None:
        lines.append(f'"김프 다 끝났다"는데, 오늘 {_pct(kimp)}.')
    if fng is not None:
        streak = _fng_streak(m)
        tail = f" {streak}일째" if streak else ""
        lines.append(f'"공포면 바닥"이라는데, 공포탐욕 {_int_str(fng)} · {m["fng_band"]}{tail}.')
    if long_pct is not None:
        lines.append(f'"개미들 다 접었대" — 롱 {_long_short(m)}.')
    if not lines:
        lines.append("오늘 시장, 말과 숫자가 따로 놉니다.")
    tail: list[str] = ["", "말은 바닥인데 숫자는 아직 위에 있어요."]
    if m.get("btc_krw"):
        delta = f" · {_pct(m['btc_delta_pct'])}" if m.get("btc_delta_pct") is not None else ""
        tail.append(f"비트 {_man(m['btc_krw'])}{delta}")
    tail += ["", "오늘 숫자, 3초면 됩니다.", _tag_line("fact_reversal")]
    return lines + tail


def _post_number_card(m: dict) -> list[str]:
    lines = ["오늘 코인, 숫자 3개만 보세요.", ""]
    if m.get("kimp_pct") is not None:
        side = "국내가가 더 비쌉니다" if m["kimp_pct"] >= 0 else "국내가가 더 쌉니다"
        lines.append(f"김프 {_pct(m['kimp_pct'])} — {side}.")
    if m.get("fng") is not None:
        lines.append(f"공포탐욕 {_int_str(m['fng'])} — {m['fng_band']}.")
    if m.get("long_pct") is not None:
        mood = "숏이 자리를 비웠어요" if m["long_pct"] >= 60 else "숏이 아직 버티고 있어요"
        lines.append(f"롱 {_long_short(m)} — {mood}.")
    if m.get("btc_krw"):
        delta = f" · {_pct(m['btc_delta_pct'])}" if m.get("btc_delta_pct") is not None else ""
        lines.append(f"\n비트 {_man(m['btc_krw'])}{delta}.")
    lines += ["이 카드 3장이면 오늘 시장 설명 끝.", _tag_line("number_card")]
    return lines


def _post_coin_pov(m: dict) -> list[str]:
    price = m.get("btc_krw")
    level = _near_level(price)
    if price and level:
        open_line = f'{_level_text(level)} 위에서 "내일 담을까" 했는데'
        now_line = f"지금 {_man(price)}."
    elif price:
        open_line = '"조금만 빠지면 담을게" 했는데'
        now_line = f"지금 {_man(price)}."
    else:
        open_line = '"조금만 빠지면 담을게" 했는데'
        now_line = "지금도 그 자리."
    streak = _fng_streak(m)
    refresh = f"({streak}일째 같은 자세로 앱 새로고침)" if streak else "(같은 자세로 앱 새로고침)"
    lines = [open_line, now_line, "", "지금 내 표정:", refresh]
    if m.get("fng") is not None:
        lines += ["", f"공포탐욕 {_int_str(m['fng'])}. 나만 무서운 게 아니었어."]
    if m.get("long_pct") is not None and m["long_pct"] >= 60:
        lines.append(f"롱 {_long_short(m)}. 다들 안 팔고 버티는 중.")
    lines += ["", _tag_line("coin_pov")]
    return lines


def _post_breaking_three(m: dict, day: date) -> list[str]:
    items: list[str] = []
    for post in m.get("posts") or []:
        title = _headline(post.get("title") or "")
        if title and title not in items:
            items.append(title)
        if len(items) == 2:
            break
    if m.get("fng") is not None:
        items.append(f"공포탐욕 {_int_str(m['fng'])} · {m['fng_band']}")
    if len(items) < 3 and m.get("btc_krw"):
        items.append(f"비트 {_man(m['btc_krw'])} · {_pct(m.get('btc_delta_pct')) if m.get('btc_delta_pct') is not None else '오늘'}".strip(" ·"))
    if len(items) < 3 and m.get("kimp_pct") is not None:
        items.append(f"김프 {_pct(m['kimp_pct'])}")
    lines = ["오늘 클레어덱스 속보 3줄.", ""]
    for i, item in enumerate(items[:3], start=1):
        lines.append(f"{i}) {item}")
    upcoming: list[tuple[int, str]] = []
    for event in m.get("events") or []:
        line, soon = _event_line(event, day)
        if not line or not soon:
            continue
        try:
            d_day = (datetime.fromisoformat(event["datetime_kst"]).date() - day).days
        except (KeyError, ValueError):
            continue
        upcoming.append((d_day, line))
    if upcoming:
        upcoming.sort(key=lambda x: x[0])
        lines.append("")
        for d_day, line in upcoming[:2]:
            tag = "D-day" if d_day == 0 else f"D-{d_day}"
            lines.append(f"{tag} {line}")
    lines += ["", "3줄 읽는 데 30초.", _tag_line("breaking_three")]
    return lines


def _post_debate(m: dict) -> list[str]:
    level = _near_level(m.get("btc_krw"))
    if level:
        head = f'"{_level_text(level)} 깨지면 시즌 종료" vs "지금이 마지막 줍줍"'
    else:
        head = '"여기서 더 빠지면 시즌 종료" vs "지금이 마지막 줍줍"'
    lines = [head, "", "저는 둘 다 아니라고 봐요."]
    position = _position_sentence(m)
    if m.get("fng") is not None:
        lines.append(f"공포탐욕 {_int_str(m['fng'])} · {m['fng_band']}.")
    if position:
        lines.append(position)
    lines += ["", "포지션은 말보다 정직합니다.", "", "여러분은 어느 쪽?", _tag_line("debate")]
    return lines


def _post_data_compare(m: dict) -> list[str]:
    lines = ["최근 숫자만 나란히 놓으면.", ""]
    history = list(m.get("fng_history") or [])
    if m.get("fng") is not None:
        series = history + [m["fng"]]
        if len(history) >= 1 and abs(history[-1] - m["fng"]) < 0.5:
            series = history
        series = series[-4:]
        if len(series) >= 2:
            arrow = " → ".join(_int_str(v) for v in series)
            lines.append(f"공포탐욕 {arrow}")
        else:
            lines.append(f"공포탐욕 {_int_str(m['fng'])} · {m['fng_band']}")
    btc_history = list(m.get("btc_history") or [])
    if m.get("btc_krw") and btc_history:
        series = btc_history[-3:]
        if abs(series[-1] - m["btc_krw"]) > 1:
            series = series + [m["btc_krw"]]
        series = series[-4:]
        first, last = series[0], series[-1]
        change = (last / first - 1) * 100 if first else None
        tail = f" ({_pct(change)})" if change is not None else ""
        lines.append(f"비트 {_man(first)} → {_man(last)}{tail}")
    elif m.get("btc_krw"):
        delta = f" {_pct(m['btc_delta_pct'])}" if m.get("btc_delta_pct") is not None else ""
        lines.append(f"비트 {_man(m['btc_krw'])}{delta}")
    if m.get("kimp_pct") is not None:
        lines.append(f"김프 {_pct(m['kimp_pct'])}")
    lines.append("")
    if m.get("fng") is not None and history and m["fng"] > history[-1]:
        lines.append("공포가 먼저 올라왔어요. 가격이 따라오는지가 이번 주 포인트.")
    else:
        lines.append("지수가 먼저 움직이고 가격이 늦게 반응해요. 순서만 봐도 절반은 읽힙니다.")
    lines += ["", _tag_line("data_compare")]
    return lines


def _post_next_week(m: dict, day: date) -> list[str]:
    picks: list[tuple[str, str]] = []
    for event in m.get("events") or []:
        line, soon = _event_line(event, day)
        if not line:
            continue
        try:
            when = datetime.fromisoformat(event["datetime_kst"])
        except (KeyError, ValueError):
            continue
        if 0 <= (when.date() - day).days <= 8:
            d_day = (when.date() - day).days
            picks.append((f"D-{d_day}" if d_day else "D-day", line))
    picks.sort(key=lambda p: int(p[0].split("-")[1]) if p[0] != "D-day" else 0)
    lines = ["다음 주 체크리스트 3개.", ""]
    if picks:
        for _, line in picks[:3]:
            lines.append(f"□ {line}")
    else:
        lines += ["□ 공포탐욕 25 아래 유지되는지", "□ 김프 플러스 전환인지", "□ 비트 주간 종가"]
    if len(picks) < 3 and m.get("fng") is not None:
        lines.append(f"□ 공포탐욕 {_int_str(m['fng'])}에서 방향 트는지")
    lines += ["", "일요일 밤에 캘린더에 넣어두면", "월요일 아침에 안 헤맵니다.", _tag_line("next_week")]
    return lines


def generate_threads_post(day: date | None = None, market_data: dict | None = None) -> dict:
    """그날의 쓰레드 글 1개. 요일마다 다른 포맷이 나온다."""
    day = day or config.now_kst().date()
    m = normalize_market(market_data)
    fmt = thread_format_for(day)
    builder = {
        "fact_reversal": lambda: _post_fact_reversal(m),
        "number_card": lambda: _post_number_card(m),
        "coin_pov": lambda: _post_coin_pov(m),
        "breaking_three": lambda: _post_breaking_three(m, day),
        "debate": lambda: _post_debate(m),
        "data_compare": lambda: _post_data_compare(m),
        "next_week": lambda: _post_next_week(m, day),
    }[fmt["id"]]
    lines = builder()
    # 2026-12-04 사용자 지시: 쓰레드 글에 우리 주소를 붙이지 않는다(사람들이 궁금한 내용만).
    text = "\n".join(lines).strip()
    post = {
        "date": day.isoformat(),
        "weekday": fmt["weekday"],
        "format_id": fmt["id"],
        "format_name": fmt["name"],
        "format_desc": fmt["desc"],
        "lines": lines,
        "text": text,
        "char_count": len(text),
        "hashtags": [t for t in _tag_line(fmt["id"]).split() if t.startswith("#")],
        "market": {k: m.get(k) for k in ("btc_krw", "kimp_pct", "fng", "long_pct", "btc_delta_pct", "as_of")},
    }
    if fmt["id"] in ("coin_pov", "fact_reversal"):
        post["media_prompt"] = (
            "cinematic still, exhausted young Korean person alone in a dark room at 3am, "
            "face lit only by phone screen, red candlestick chart reflection, film grain, no text"
        )
    return post


def generate_threads_week(start: date | None = None, market_data: dict | None = None,
                          days: int = 7) -> list[dict]:
    """오늘부터 7일치 포맷 로테이션 미리보기."""
    start = start or config.now_kst().date()
    return [generate_threads_post(start + timedelta(days=i), market_data) for i in range(days)]


def check_threads_text(text: str) -> list[str]:
    """금지 상투어가 남아 있으면 그 목록을 돌려준다 (테스트·엔드포인트 공용)."""
    return [phrase for phrase in BANNED_PHRASES if phrase in text]


# --------------------------------------------------------------------------- 릴스 기획
# 2026-12-04 사용자 벤치마크 — 클레어덱스가 실제로 수만~수십만 조회를 낸 릴스 3편
#   ("우리는 억단위 투자자" / "코인러 하나도 안 부러워" / "코인 단타를 시작한 나 :").
# 그 3편의 형식만 따른다:
#   · 9:16 검은 화면. 위쪽에 크고 굵은 흰색 제목 1~2줄 (노란 요약 도배 없음).
#   · 가운데는 GIPHY 밈 영상 클립 — 지표 패널·정적 카드 없이 밈으로 기승전결.
#   · 인물/대상 위에 둥근 알약 배지([나] [내 친구] [주식러] [+7%]).
#   · 밈 아래 경계에 검은 외곽선이 있는 굵은 흰 글씨 한 줄 자막.
#   · BGM 은 Slowd Phonk / Trap / Lo-fi 3종 프리셋.
REEL_SCENARIOS: tuple[dict[str, Any], ...] = (
    {
        "id": "we_are_whales",
        "name": "우리는 억단위 투자자",
        "mood": "slowed_phonk",
        "tags": ("friends", "loss", "long"),
        "titles": (("우리는 억단위 투자자",), ("우리는", "억단위 투자자")),
        "scenes": (
            {"query": "friends laughing", "tags": ("friends", "laugh"),
             "labels": ({"text": "나", "pos": "ml", "style": "dark"},
                        {"text": "내 친구", "pos": "mr", "style": "dark"}),
             "caption": "장투해야지 ㅇㅈ?"},
            {"query": "arguing", "tags": ("fight", "loss"),
             "labels": ({"text": "내 계좌", "pos": "mc", "style": "light"},),
             "caption": "아까 -8%였는데?"},
            {"query": "this is fine", "tags": ("deadpan", "loss"),
             "labels": ({"text": "나", "pos": "tl", "style": "dark"},),
             "caption": "괜찮아 장기투자니까"},
        ),
    },
    {
        "id": "not_envy_stock",
        "name": "코인러 하나도 안 부러워",
        "mood": "trap",
        "tags": ("stock", "greed", "pump"),
        "titles": (("코인러 하나도", "안 부러워"),),
        "scenes": (
            {"query": "this is fine", "tags": ("chill", "stock"),
             "labels": ({"text": "주식러", "pos": "mc", "style": "light"},),
             "caption": "주식 +7% 축하해"},
            {"query": "panic", "tags": ("panic", "night"),
             "labels": ({"text": "나", "pos": "mc", "style": "dark"},),
             "caption": "새벽 3시에 깨어있는 이유"},
            {"query": "crying", "tags": ("sad", "loss"),
             "labels": ({"text": "내 계좌", "pos": "bc", "style": "light"},),
             "caption": "이게 맞나..."},
        ),
    },
    {
        "id": "started_scalping",
        "name": "코인 단타를 시작한 나",
        "mood": "trap",
        "tags": ("scalp", "greed", "pump"),
        "titles": (("코인 단타를", "시작한 나 :"),),
        "scenes": (
            {"query": "thinking", "tags": ("dream", "money"),
             "labels": ({"text": "내가 생각하는 미래", "pos": "mc", "style": "light"},),
             "caption": "하루 10%씩 벌기"},
            {"query": "arguing", "tags": ("chart", "fight"),
             "labels": ({"text": "나", "pos": "ml", "style": "dark"},
                        {"text": "차트", "pos": "mr", "style": "dark"}),
             "caption": "방금 추매했는데..."},
            {"query": "panic", "tags": ("panic", "loss"),
             "labels": ({"text": "내 계좌", "pos": "bc", "style": "dark"},),
             "caption": "손절은 내일부터"},
        ),
    },
    {
        "id": "red_day",
        "name": "빨간날",
        "mood": "slowed_phonk",
        "tags": ("loss", "shock", "dump"),
        "titles": (("-8% 보고", "손절 못 한 나"),),
        "scenes": (
            {"query": "panic", "tags": ("panic", "dump"),
             "labels": ({"text": "차트", "pos": "mc", "style": "dark"},),
             "caption": "3분 만에 -4%"},
            {"query": "this is fine", "tags": ("deadpan", "loss"),
             "labels": ({"text": "나", "pos": "tl", "style": "light"},),
             "caption": "물타기 가즈아"},
            {"query": "crying", "tags": ("sad", "loss"),
             "labels": ({"text": "내 계좌", "pos": "bc", "style": "light"},),
             "caption": "평단은 저 아래"},
        ),
    },
    {
        "id": "green_day",
        "name": "초록날",
        "mood": "trap",
        "tags": ("pump", "greed", "shock"),
        "titles": (("+9%", "팔까 말까"),),
        "scenes": (
            {"query": "thinking", "tags": ("thinking", "greed"),
             "labels": ({"text": "나", "pos": "ml", "style": "dark"},),
             "caption": "지금 팔면 더 오를 텐데"},
            {"query": "friends laughing", "tags": ("friends", "laugh"),
             "labels": ({"text": "친구", "pos": "mr", "style": "dark"},),
             "caption": "너 팔았냐?"},
            {"query": "this is fine", "tags": ("deadpan", "greed"),
             "labels": ({"text": "내 계좌", "pos": "bc", "style": "light"},),
             "caption": "안 팔았어..."},
        ),
    },
    {
        "id": "kimp_question",
        "name": "김프 딜레마",
        "mood": "lofi",
        "tags": ("kimp", "fear", "fng"),
        "titles": (("김프 5%", "이게 기회야 위험해?"),),
        "scenes": (
            {"query": "thinking", "tags": ("thinking", "kimp"),
             "labels": ({"text": "나", "pos": "mc", "style": "light"},),
             "caption": "국내가가 더 비싸다고?"},
            {"query": "arguing", "tags": ("fight", "debate"),
             "labels": ({"text": "친구", "pos": "ml", "style": "dark"},
                        {"text": "나", "pos": "mr", "style": "dark"}),
             "caption": "지금이라도 사야 하나"},
            {"query": "this is fine", "tags": ("deadpan", "kimp"),
             "labels": ({"text": "내 계좌", "pos": "br", "style": "light"},),
             "caption": "일단 존버"},
            ),
    },
)

# 2026-12-14 — 속보·최대이슈를 '투자자 1인칭 공감 상황극' 3컷으로 바꾸는 훅 스타일.
#   릴스 학습(ig_reels_learn)이 스타일별 성과를 재고, 잘 되는 스타일이 먼저 선택된다.
HOOK_STYLES: dict[str, str] = {
    "friend_vs_me": "나 vs 친구 — 친구는 벌고 나는 물린 상황",
    "stock_vs_coin": "주식러 vs 코인러 — 서로 안 부러운 척",
    "scalper_me": "단타 시작한 나 — 손절은 내일부터",
    "fomo_me": "못 산 사람 심정 — 지금이라도 사야 하나",
    "news_vs_account": "뉴스는 좋다는데 내 계좌는 — 기사와 계좌의 괴리",
    "number_only": "단순 ±% 숫자 나열 — 제목·배지만 있고 서사 없음",
    # 2026-12-14 2차 — 기존 릴스 백필이 캡션만 보고 붙이는 이름(사연 없이 시세만 나열한 릴스).
    #   조회수 100~200대였던 패턴이라 ig_reels_learn 가중치가 0.25까지 내려간다.
    "price_repeat": "비트코인 ±%·고정 멘트 반복 — 시세만 보여주고 사람 이야기가 없음",
}

# BGM 프리셋 — 레퍼런스 1·3번(LONOWN · AVANGARD (Slowed), WUYS · GOAT) 같은 묵직한 비트.
AUDIO_PRESETS: dict[str, dict[str, Any]] = {
    "slowed_phonk": {"bpm": 66.0, "kick": 0.95, "hat": 0.05, "bass": 0.46,
                     "pad": 0.16, "cowbell": 0.16, "drive": 1.9, "tape": 0.02},
    "trap": {"bpm": 140.0, "kick": 0.85, "hat": 0.10, "bass": 0.42,
             "pad": 0.08, "cowbell": 0.0, "drive": 1.5, "tape": 0.0},
    "lofi": {"bpm": 82.0, "kick": 0.55, "hat": 0.045, "bass": 0.26,
             "pad": 0.24, "cowbell": 0.0, "drive": 1.1, "tape": 0.05},
}

# --------------------------------------------------------------------- BGM 라이브러리
# 2026-12-09 사용자 지시: "밈 영상도 계속 다른 것으로 써주고, 음악이 항상 똑같아.
# 다른 음악도 진행해서 만들어 줘" — assets/bgm/ 에 실제 생성해 둔 인스트루멘탈 5종을
# 분위기/프리셋에 맞춰 **매번 다른 트랙**으로 돌려 쓰고, 트랙의 임의 시작 지점부터
# duration 만큼 잘라 페이드인/아웃·음량 정규화(ffmpeg loudnorm)해 쓴다.
# 폴더가 없거나 ffmpeg 변환이 실패할 때만 _synthesize_beat() 로 폴백한다(기존 테스트 보존).
BGM_DIR = Path(__file__).resolve().parent / "assets" / "bgm"

BGM_LIBRARY: tuple[dict[str, Any], ...] = (
    {"name": "bgm_trap_hype", "file": "bgm_trap_hype.mp3",
     "presets": ("trap", "slowed_phonk"),
     "moods": ("hype", "pump", "surge", "rally", "greed", "shock", "급등", "숏", "squeeze")},
    {"name": "bgm_phonk_dark", "file": "bgm_phonk_dark.mp3",
     "presets": ("slowed_phonk", "trap"),
     "moods": ("dump", "panic", "loss", "fear", "crash", "급락", "청산", "liquidat", "공포")},
    {"name": "bgm_lofi_chill", "file": "bgm_lofi_chill.mp3",
     "presets": ("lofi",),
     "moods": ("chill", "flat", "hold", "wait", "횡보", "해설", "kimp", "김프")},
    {"name": "bgm_synthwave_pulse", "file": "bgm_synthwave_pulse.mp3",
     "presets": ("lofi", "trap"),
     "moods": ("breaking", "news", "momentum", "속보", "fomc", "금리")},
    {"name": "bgm_tech_house", "file": "bgm_tech_house.mp3",
     "presets": ("trap", "lofi"),
     "moods": ("data", "flow", "volume", "수급", "etf", "데이터")},
)


def bgm_available(directory: str | Path | None = None) -> bool:
    """assets/bgm/*.mp3 가 실제로 있는지 — 없으면 합성 비트로 폴백한다."""
    return bool(available_bgm_tracks(directory))


def available_bgm_tracks(directory: str | Path | None = None) -> list[dict[str, Any]]:
    """BGM_LIBRARY 중 파일이 실제로 존재하는 트랙만 (프리셋·분위기 태그 포함)."""
    base = Path(directory) if directory else BGM_DIR
    tracks: list[dict[str, Any]] = []
    for item in BGM_LIBRARY:
        path = base / str(item["file"])
        if path.is_file() and path.stat().st_size > 20_000:
            tracks.append({**item, "path": str(path)})
    return tracks


def _bgm_recent_rank(name: str, recent: Sequence[str]) -> int:
    """마지막 사용 위치(작을수록 오래됨). 안 쓴 트랙은 -1.

    최근 목록에 같은 이름이 여러 번 있어도 **마지막** 사용을 기준으로 본다 —
    모든 트랙을 한 바퀴 쓴 뒤 가장 오래전 트랙부터 다시 돌리기 위해서다.
    """
    values = [str(x) for x in (recent or ())]
    for index in range(len(values) - 1, -1, -1):
        if values[index] == str(name):
            return index
    return -1


def choose_bgm_track(preset: str | None = None, *, recent: Sequence[str] = (),
                     seed: str = "", tags: Iterable[str] | None = None,
                     directory: str | Path | None = None,
                     weights: dict[str, float] | None = None) -> dict[str, Any] | None:
    """프리셋·분위기 태그에 맞는 트랙을 고르되 **최근 쓴 트랙은 피한다**.

    · 프리셋(시나리오 mood)에 맞는 트랙이 있으면 그 안에서만 고른다.
    · `recent`(최근 사용 순, 뒤가 가장 최근)에 없는 트랙을 먼저 쓴다.
      모든 트랙을 이미 썼다면 가장 오래전에 쓴 트랙부터 다시 쓴다 — 같은 트랙 연속 금지.
    · 분위기 태그가 2개 이상의 후보에 걸리면 그 안에서 고른다(1개뿐이면 무시).
    · `weights`(ig_reels_learn 의 BGM 별 학습 가중치)가 있으면 성과 좋은 트랙을 먼저 쓴다.
    · `seed` 가 있으면 같은 상태에서 같은 선택(테스트·재현용), 없으면 매번 다르게.
    """
    tracks = available_bgm_tracks(directory)
    if not tracks:
        return None
    key = str(preset or "").strip().lower()
    pool = [t for t in tracks if key and key in {str(p).lower() for p in t.get("presets") or ()}]
    pool = pool or tracks
    wanted = {str(t).lower() for t in (tags or ()) if str(t).strip()}
    if wanted:
        hits = [t for t in pool
                if wanted & {str(m).lower() for m in t.get("moods") or ()}
                or any(m.lower() in tag or tag in m.lower()
                       for m in t.get("moods") or () for tag in wanted)]
        if len(hits) >= 2:
            pool = hits
    if weights:
        def _weight(track: dict[str, Any]) -> float:
            try:
                return float(weights.get(str(track.get("name"))) or 1.0)
            except (TypeError, ValueError):
                return 1.0

        best = max(_weight(track) for track in pool)
        liked = [track for track in pool if _weight(track) >= best - 0.05]
        if liked:
            pool = liked
    fresh = [t for t in pool if str(t["name"]) not in {str(x) for x in (recent or ())}]
    if not fresh:
        oldest = sorted(pool, key=lambda t: (_bgm_recent_rank(t["name"], recent), t["name"]))
        return oldest[0]
    fresh.sort(key=lambda t: (_bgm_recent_rank(t["name"], recent), t["name"]))
    if seed:
        digest = hashlib.sha1(f"{seed}|{key}".encode("utf-8")).digest()
        return fresh[int.from_bytes(digest[:4], "big") % len(fresh)]
    return random.choice(fresh)


def extract_bgm_track(track: dict[str, Any], out: str | Path, duration: float, *,
                      seed: str = "", fade_in: float = 0.6,
                      fade_out: float = 0.9) -> dict[str, Any] | None:
    """BGM 트랙의 임의 시작 지점부터 duration 만큼 잘라 페이드·음량 정규화한 wav.

    실패(파일 없음·ffmpeg 오류)하면 None — 호출부가 _synthesize_beat() 로 폴백한다.
    """
    src = Path(str(track.get("path") or ""))
    if not src.is_file():
        return None
    out = Path(out)
    duration = max(0.3, float(duration))
    info = probe_media(src)
    total = float(info.get("duration") or 0.0)
    start = 0.0
    if total > duration + 0.8:
        rng = random.Random(seed) if seed else random.Random()
        start = round(rng.uniform(0.0, max(0.0, total - duration - 0.8)), 3)
    d_in = max(0.15, min(fade_in, duration * 0.2))
    d_out = max(0.3, min(fade_out, duration * 0.35))
    st_out = max(0.0, duration - d_out - 0.02)
    filt = (f"afade=t=in:st=0:d={d_in:.2f},"
            f"afade=t=out:st={st_out:.2f}:d={d_out:.2f},"
            "loudnorm=I=-15:TP=-1.5:LRA=11")
    cmd = [ffmpeg_path(), "-y", "-hide_banner", "-loglevel", "error",
           "-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", str(src),
           "-af", filt, "-ar", "44100", "-ac", "2", "-c:a", "pcm_s16le", str(out)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True)
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0 or not out.is_file() or out.stat().st_size < 8_000:
        return None
    got = probe_media(out)
    if not got.get("audio_codec"):
        return None
    return {"source": "bgm", "track": str(track.get("name") or ""),
            "path": str(out), "start": start,
            "duration": round(float(got.get("duration") or 0.0), 3)}


def build_reel_audio(tmp: str | Path, duration: float, *, preset: str | None = None,
                     punch_at: float = 0.0, recent: Sequence[str] = (), seed: str = "",
                     tags: Iterable[str] | None = None,
                     bgm: bool = True,
                     weights: dict[str, float] | None = None) -> tuple[Path | None, dict[str, Any]]:
    """릴스 오디오 트랙 하나 — 실제 BGM 라이브러리 우선, 실패하면 합성 비트."""
    target = Path(tmp) / "beat.wav"
    info: dict[str, Any] = {"source": "synth", "track": "", "start": 0.0, "reason": ""}
    if bgm:
        track = choose_bgm_track(preset, recent=recent, seed=seed, tags=tags, weights=weights)
        if track is None:
            info["reason"] = "no_bgm_files"
        else:
            got = extract_bgm_track(track, target, duration, seed=seed or str(track["name"]))
            if got is not None:
                return target, got
            info["reason"] = "ffmpeg_failed"
    try:
        return _synthesize_beat(target, duration, punch_at=punch_at, preset=preset), info
    except Exception as exc:  # noqa: BLE001 - 오디오가 없다고 렌더를 멈추지 않는다
        info["reason"] = f"synth_failed: {exc}"
        return None, info


def scenario_ids() -> list[str]:
    return [str(item["id"]) for item in REEL_SCENARIOS]


def scenario_by_id(scenario_id: str | None) -> dict | None:
    for item in REEL_SCENARIOS:
        if item["id"] == scenario_id:
            return item
    return None


def _scene_tags(m: dict, context: Iterable[str] | None = None) -> set[str]:
    """시장 상태 + 이슈 문구 → 시나리오 태그."""
    tags = {str(t).lower() for t in (context or ())}
    fng = m.get("fng")
    if fng is not None:
        if fng <= 25:
            tags.update({"fear", "fng", "loss"})
        elif fng >= 75:
            tags.update({"greed", "fng"})
    kimp = m.get("kimp_pct")
    if kimp is not None and abs(float(kimp)) >= 2.0:
        tags.add("kimp")
    delta = m.get("btc_delta_pct")
    if delta is not None:
        if float(delta) <= -2.0:
            tags.update({"loss", "shock", "dump", "panic"})
        elif float(delta) >= 2.0:
            tags.update({"pump", "shock", "greed"})
    if m.get("long_pct") is not None and float(m["long_pct"]) >= 65:
        tags.update({"long", "greed"})
    return tags


def select_scenario(day: date, market_data: dict | None = None, *,
                    scenario_id: str | None = None,
                    recent: Sequence[str] | None = None,
                    context: Iterable[str] | None = None,
                    seed: str | None = None,
                    learning_weights: dict[str, float] | None = None) -> dict:
    """맥락 점수 + 최근 사용 회피 + 날짜 로테이션 + 학습 가중치로 시나리오 하나를 고른다.

    `learning_weights` 는 ig_reels_learn 이 계산한 시나리오별 배수(template_id → 0.25~1.55).
    낮은 패턴(예: 단순 ±% 숫자 나열형)은 배수가 작아 선택되기 어렵고, 0 이면 후보에서 뺀다.
    """
    if scenario_id:
        found = scenario_by_id(scenario_id)
        if found:
            return found
    m = normalize_market(market_data)
    ctx = _scene_tags(m, context)
    recent_ids = [str(x) for x in (recent or [])]
    recent_set = set(recent_ids)
    weights = {str(k): float(v) for k, v in (learning_weights or {}).items()
               if isinstance(v, (int, float))}

    def score(item: dict) -> float:
        overlap = len({t.lower() for t in item.get("tags") or ()} & ctx)
        penalty = 0.0
        for depth, used in enumerate(reversed(recent_ids)):
            if used == item["id"]:
                penalty += 6.0 + depth * 0.5
        return (1.6 * overlap - penalty) + 3.0 * (weights.get(str(item["id"]), 1.0) - 1.0)

    scored = [(item, score(item)) for item in REEL_SCENARIOS]
    allowed = [pair for pair in scored if weights.get(str(pair[0]["id"]), 1.0) > 0]
    fresh = [pair for pair in allowed if pair[0]["id"] not in recent_set]
    pool = fresh or allowed or scored
    best = max(value for _, value in pool)
    top = [item for item, value in pool if value >= best - 0.2]
    digest = hashlib.sha1(
        f"{day.isoformat()}|{len(recent_ids)}|{seed or ''}|{','.join(sorted(ctx))}".encode("utf-8")
    ).digest()
    return top[int(digest[0]) % len(top)]


def _title_lines(scenario: dict, seed: str) -> list[str]:
    options = [list(lines) for lines in scenario.get("titles") or ()]
    if not options:
        return [str(scenario.get("name") or "")]
    digest = hashlib.sha1(seed.encode("utf-8")).digest()
    return options[int(digest[0]) % len(options)]


def build_reels_script(day: date | None = None, market_data: dict | None = None,
                       duration: float = REELS_DURATION, *,
                       template_id: str | None = None,
                       recent_templates: Sequence[str] | None = None,
                       recent_memes: Sequence[str] | None = None,
                       recent_giphy: Sequence[str] | None = None,
                       context: Iterable[str] | None = None,
                       seed: str | None = None,
                       assets: Sequence[Any] | None = None,
                       title_lines: Sequence[str] | None = None,
                       accent: str | None = None,
                       accent_color: str = "blue",
                       story: dict | None = None,
                       hook_style: str | None = None,
                       learning_weights: dict[str, float] | None = None) -> dict:
    """릴스 한 편의 대본 — 검은 화면 제목 1~2줄 + GIPHY 밈 3컷 + 알약 배지 + 한 줄 자막.

    `title_lines`·`accent` 를 주면 그 속보의 실제 숫자를 제목과 배지에 얹는다
    (예: 제목 "비트코인 -8.53%" / 배지 "-8.53%").

    `story` 를 주면 그날 이슈에 맞는 3컷(자막·알약·밈 검색어)을 시나리오 대신 쓴다.
      story = {template_id, mood, hook_style, title_lines: [...],
               scenes: [{caption, labels: [{text, pos, style}], query, tags}, x3]}
    형식(3컷·9:16 검은 화면·알약 배지·BGM 로테이션)은 그대로 유지하고 문구만 동적으로 바뀌다.
    """
    import giphy_clips

    day = day or config.now_kst().date()
    m = normalize_market(market_data)
    story = story if isinstance(story, dict) else {}
    story_scenes = [item for item in (story.get("scenes") or []) if isinstance(item, dict)]
    scenario = select_scenario(day, m, scenario_id=story.get("template_id") or template_id,
                               recent=recent_templates, context=context, seed=seed,
                               learning_weights=learning_weights)
    story_titles = [str(x).strip() for x in (story.get("title_lines") or []) if str(x).strip()]
    titles = [str(x).strip() for x in (story_titles or title_lines
                                       or _title_lines(scenario, f"{day}|{scenario['id']}|{seed or ''}")) if str(x).strip()]
    if not titles:
        titles = [str(scenario.get("name") or "")]
    titles = titles[:2]

    scenes: list[dict] = []
    signal_query = giphy_clips.query_for_text(" ".join(str(c) for c in (context or ())))
    for index, scene in enumerate(scenario.get("scenes") or ()):
        overlay = story_scenes[index] if index < len(story_scenes) else {}
        overlay_labels = [dict(label) for label in (overlay.get("labels") or [])
                          if isinstance(label, dict) and label.get("text")]
        if not overlay_labels and overlay.get("pill"):
            overlay_labels = [{"text": str(overlay["pill"])[:16], "pos": "mc", "style": "light"}]
        labels = overlay_labels or [dict(label) for label in scene.get("labels") or ()
                                    if label.get("text")]
        if index == 0 and accent and accent.strip():
            labels.append({"text": accent.strip(), "pos": "tr", "style": "accent",
                           "color": accent_color})
        tags = [str(t) for t in (overlay.get("tags") or scene.get("tags") or ())]
        # 같은 대본·태그라도 회차(날짜·템플릿·시드)마다 다른 검색어를 쓴다 — 밈 반복 방지.
        base_query = str(overlay.get("query") or scene.get("query") or giphy_clips.query_for_tags(tags))
        query = giphy_clips.vary_query(
            base_query, f"{day.isoformat()}|{scenario['id']}|{seed or ''}|{index}")
        if signal_query and index == 1 and not overlay.get("query"):
            query = signal_query   # 급등·급락·공포·etf·금리·btc 같은 오늘 시그널을 밈으로
        caption = str(overlay.get("caption") or scene.get("caption") or "")[:28]
        scenes.append({
            "prompt": "",
            "caption": caption,
            "labels": labels,
            "tags": tags,
            "giphy_query": query,
            "meme_id": "", "meme_path": "", "meme_kind": "", "meme_fit": "",
        })
    caption_lines = [" ".join(titles[:1]), ""]
    caption_lines += [str(scene.get("caption") or "") for scene in scenes[:2] if scene.get("caption")]
    if accent:
        caption_lines.insert(1, str(accent))
    text = "\n".join(line for line in caption_lines if line is not None).strip()
    mood = str(story.get("mood") or scenario.get("mood") or "trap")
    return {
        "date": day.isoformat(),
        "weekday": WEEKDAY_KR[day.weekday()],
        "template_id": scenario["id"],
        "template_name": scenario["name"],
        "hook_style": str(story.get("hook_style") or hook_style or ""),
        "story_source": str(story.get("source") or ("story" if story else "scenario")),
        "mood": mood,
        "audio_preset": mood if mood in AUDIO_PRESETS else "trap",
        "bgm_tags": sorted({str(t).lower() for t in (scenario.get("tags") or ())}
                           | {str(c).lower() for c in (context or ())}),
        "title_lines": titles,
        "hook": "\n".join(titles),
        "hook_lines": titles,
        "scenes": scenes,
        "memes": [],
        "giphy_queries": [scene["giphy_query"] for scene in scenes],
        "recent_giphy_ids": [str(x) for x in (recent_giphy or [])],
        "accent": accent or "",
        "caption": text,
        "duration": duration,
        "fps": REELS_FPS,
        "market": m,
    }


# --------------------------------------------------------------------------- ffmpeg
def ffmpeg_path() -> str:
    for candidate in FFMPEG_CANDIDATES:
        if candidate and Path(candidate).exists():
            return candidate
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:  # imageio_ffmpeg 가 설치돼 있으면 그 바이너리를 쓴다
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001
        raise RuntimeError("ffmpeg 를 찾지 못했습니다. SNS_FFMPEG 환경변수나 PATH 를 확인하세요.") from None


def probe_media(path: str | Path) -> dict:
    """ffmpeg -i 로 규격 확인 (ffprobe 가 없는 환경용)."""
    ff = ffmpeg_path()
    proc = subprocess.run([ff, "-hide_banner", "-i", str(path)], capture_output=True, text=True)
    text = proc.stderr or ""
    out: dict[str, Any] = {
        "path": str(path),
        "size_bytes": Path(path).stat().st_size if Path(path).exists() else 0,
        "ok": False,
    }
    m = re.search(r"Duration: (\d+):(\d+):(\d+\.\d+)", text)
    if m:
        out["duration"] = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    m = re.search(r"Video:\s*(\w+).*?(\d{2,5})x(\d{2,5})", text)
    if m:
        out["video_codec"] = m.group(1)
        out["width"] = int(m.group(2))
        out["height"] = int(m.group(3))
    if re.search(r"Video:.*?(\d+(?:\.\d+)?) fps", text):
        out["fps"] = float(re.search(r"Video:.*?(\d+(?:\.\d+)?) fps", text).group(1))
    m = re.search(r"Audio:\s*(\w+)", text)
    if m:
        out["audio_codec"] = m.group(1)
    out["ok"] = bool(out.get("video_codec") and out.get("width"))
    return out


def extract_frame(video: str | Path, at: float, out_path: str | Path) -> Path:
    """영상의 특정 시각 프레임을 PNG 로 뽑는다 (썸네일용)."""
    ff = ffmpeg_path()
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([ff, "-y", "-hide_banner", "-loglevel", "error", "-ss", f"{at:.2f}",
                    "-i", str(video), "-frames:v", "1", "-update", "1", str(out_path)],
                   check=True)
    return out_path


# --------------------------------------------------------------------------- 오디오
def _synthesize_beat(path: Path, duration: float, punch_at: float = 0.0,
                     bpm: float | None = None, sample_rate: int = 44100,
                     preset: str | None = None) -> Path:
    """릴스 BGM — Slowd Phonk / Trap / Lo-fi 3종 프리셋을 외부 음원 없이 합성한다.

    레퍼런스(클레어덱스 바이럴 릴스)의 BGM 은 묵직한 킥 + 낮은 808 + 반복되는 벨 멜로디다.
    · slowed_phonk: 66BPM, 긴 808 킥, 카우벨 멜로디, 테이프 히스 — 폭락·긴장
    · trap: 140BPM 하프타임, 롤링 햇, 808 슬라이드, 밝은 벨 — 기대·반전
    · lofi: 82BPM, 부드러운 킥·바이닐 노이즈·7th 코드 — 허탈·공감
    0초에 바로 첫 킥(무음 도입 없음), 피크 -1dB, 평균 음량은 또렷하게.
    """
    profile = AUDIO_PRESETS.get(preset or "trap", AUDIO_PRESETS["trap"])
    tempo = float(bpm or profile["bpm"])
    n = int(duration * sample_rate)
    buf = [0.0] * n
    rng = _Lcg(20261204)

    def add(start: float, samples: Iterable[float], gain: float = 1.0) -> None:
        base = int(start * sample_rate)
        for i, value in enumerate(samples):
            idx = base + i
            if 0 <= idx < n:
                buf[idx] += value * gain

    def kick(length: float = 0.30, low: float = 46.0, punch: float = 150.0) -> list[float]:
        count = int(length * sample_rate)
        out = []
        for i in range(count):
            t = i / sample_rate
            env = math.exp(-t * (9.0 if length > 0.25 else 16.0))
            freq = punch * math.exp(-t * 28.0) + low
            out.append((math.sin(2 * math.pi * freq * t) + 0.18 * math.sin(4 * math.pi * freq * t)) * env)
        return out

    def snare(length: float = 0.16) -> list[float]:
        count = int(length * sample_rate)
        out = []
        prev = 0.0
        for i in range(count):
            t = i / sample_rate
            noise = rng.next() * 2 - 1
            hp = noise - prev * 0.55
            prev = noise
            out.append((hp * 0.7 + math.sin(2 * math.pi * 190 * t) * 0.3) * math.exp(-t * 26.0))
        return out

    def hat(length: float = 0.045, bright: float = 0.6) -> list[float]:
        count = int(length * sample_rate)
        out = []
        prev = 0.0
        for i in range(count):
            t = i / sample_rate
            noise = rng.next() * 2 - 1
            hp = noise - prev * 0.72
            prev = noise
            out.append(hp * math.exp(-t * 90.0) * bright)
        return out

    def bass(freq: float, length: float, slide: float = 0.0) -> list[float]:
        count = int(length * sample_rate)
        out = []
        phase = 0.0
        for i in range(count):
            t = i / sample_rate
            env = min(1.0, t * 80) * math.exp(-t * 2.2)
            f = freq * (1 + slide * min(1.0, t / max(0.05, length)))
            phase += 2 * math.pi * f / sample_rate
            out.append((math.sin(phase) + 0.22 * math.sin(phase * 2)) * env * 0.6)
        return out

    def bell(freq: float, length: float = 0.55) -> list[float]:
        count = int(length * sample_rate)
        out = []
        for i in range(count):
            t = i / sample_rate
            env = math.exp(-t * 6.5)
            out.append((math.sin(2 * math.pi * freq * t)
                        + 0.55 * math.sin(2 * math.pi * freq * 3.01 * t) * math.exp(-t * 14)
                        + 0.28 * math.sin(2 * math.pi * freq * 5.4 * t) * math.exp(-t * 22)) * env * 0.38)
        return out

    def cowbell(freq: float = 540.0, length: float = 0.18) -> list[float]:
        count = int(length * sample_rate)
        out = []
        for i in range(count):
            t = i / sample_rate
            env = math.exp(-t * 20.0)
            out.append((math.sin(2 * math.pi * freq * t) + 0.6 * math.sin(2 * math.pi * freq * 1.48 * t))
                       * env * 0.35)
        return out

    beat = 60.0 / tempo
    scale = (220.0, 261.63, 293.66, 329.63, 392.0, 440.0)
    motif = (0, 2, 4, 2, 3, 1, 2, 0)

    t = 0.0
    step = 0
    while t < duration - 0.02:
        if profile is AUDIO_PRESETS["lofi"]:
            if step % 2 == 0:
                add(t, kick(0.24, low=52.0, punch=120.0), profile["kick"])
            add(t + beat * 0.5, hat(0.05, 0.28), profile["hat"])
            if step % 4 == 2:
                add(t, snare(0.12), 0.18)
            if step % 2 == 0:
                add(t, bass(scale[(step // 2) % 4] / 2, beat * 1.6), profile["bass"])
            if step % 2 == 0:
                add(t, bell(scale[motif[(step // 2) % len(motif)]] * 2, 0.9), 0.22)
        elif profile is AUDIO_PRESETS["slowed_phonk"]:
            add(t, kick(0.42, low=40.0, punch=190.0), profile["kick"])
            if step % 2 == 1:
                add(t, hat(0.05, 0.35), profile["hat"])
            if step % 4 == 2:
                add(t, snare(0.18), 0.30)
            if step % 4 == 0:
                add(t, bass(41.2 if step % 8 == 0 else 55.0, beat * 2.2, slide=0.02), profile["bass"])
            if step % 2 == 0:
                add(t + beat * 0.25, cowbell(520.0, 0.22), profile["cowbell"])
            if step % 8 in (0, 3):
                add(t, bell(scale[motif[step % len(motif)]] , 1.1), 0.30)
        else:  # trap
            add(t, kick(0.26, low=44.0, punch=170.0), profile["kick"])
            add(t + beat * 0.5, hat(0.04, 0.55), profile["hat"])
            add(t + beat * 0.75, hat(0.035, 0.35), profile["hat"])
            if step % 2 == 1:
                add(t + beat * 0.25, hat(0.03, 0.22), profile["hat"] * 0.7)
            if step % 4 == 2:
                add(t, snare(0.14), 0.34)
            if step % 2 == 0:
                add(t, bass(55.0 if step % 4 == 0 else 49.0, beat * 1.1, slide=0.04), profile["bass"])
            if step % 4 == 0:
                add(t, bell(scale[motif[(step // 4) % len(motif)]] * 2, 0.7), 0.26)
        t += beat / 2 if profile is not AUDIO_PRESETS["trap"] else beat / 2
        step += 1

    # 낮게 깔리는 다크 패드 — 빈 구간을 채운다
    chord = (110.0, 130.81, 164.81) if profile is not AUDIO_PRESETS["trap"] else (98.0, 146.83, 196.0)
    for i in range(n):
        x = i / sample_rate
        env = min(1.0, x * 2.0) * min(1.0, max(0.0, (duration - x) * 2.0))
        pad = sum(math.sin(2 * math.pi * f * x) for f in chord) / len(chord)
        buf[i] += pad * profile["pad"] * env

    # 테이프 히스(로파이·포크) — 아주 작게 깔아 분위기를 만든다
    if profile["tape"]:
        for i in range(n):
            buf[i] += (rng.next() * 2 - 1) * profile["tape"]

    # 펀치 순간 임팩트(옵션)
    if punch_at and punch_at < duration - 0.1:
        count = int(0.45 * sample_rate)
        riser = [(rng.next() * 2 - 1) * ((i / count) ** 2.2) * 0.18 for i in range(count)]
        add(max(0.0, punch_at - 0.45), riser)
        add(punch_at, kick(0.5, low=38.0, punch=200.0), 0.8)
        add(punch_at, snare(0.2), 0.25)

    fade_in = max(8, int(0.006 * sample_rate))
    tail = int(0.30 * sample_rate)
    for i in range(min(fade_in, n)):
        buf[i] *= i / fade_in
    for i in range(min(tail, n)):
        idx = n - 1 - i
        if idx >= 0:
            buf[idx] *= i / tail

    drive = float(profile["drive"])
    for i, value in enumerate(buf):
        buf[i] = math.tanh(value * drive * 1.5) / math.tanh(drive)
    peak = max(1e-9, max(abs(v) for v in buf))
    scale_gain = 0.88 / peak
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for value in buf:
            s = int(max(-1.0, min(1.0, value * scale_gain)) * 32767)
            frames += struct.pack("<hh", s, int(s * 0.97))
        wf.writeframes(bytes(frames))
    return path


def audio_levels(path: str | Path) -> dict:
    """ffmpeg volumedetect 로 실제 음량을 잰다 — '무음 릴스(🔇)'를 눈으로 확인하는 대신 숫자로."""
    ff = ffmpeg_path()
    try:
        proc = subprocess.run([ff, "-hide_banner", "-i", str(path), "-map", "0:a:0",
                               "-af", "volumedetect", "-f", "null", "-"],
                              capture_output=True, text=True, timeout=90)
    except (subprocess.SubprocessError, OSError):
        return {}
    text = (proc.stderr or "") + (proc.stdout or "")
    out: dict = {"ok": proc.returncode == 0}
    m = re.search(r"max_volume:\s*(-?[\d.]+) dB", text)
    if m:
        out["max_db"] = float(m.group(1))
    m = re.search(r"mean_volume:\s*(-?[\d.]+) dB", text)
    if m:
        out["mean_db"] = float(m.group(1))
    return out


class _Lcg:
    """numpy 없이 쓰는 결정론적 난수 (노이즈 합성용)."""

    def __init__(self, seed: int) -> None:
        self.state = seed & 0xFFFFFFFF

    def next(self) -> float:
        self.state = (1103515245 * self.state + 12345) & 0x7FFFFFFF
        return self.state / 0x7FFFFFFF


# --------------------------------------------------------------------------- 이미지
_FONT_CACHE: dict[int, Any] = {}


def _font(size: int):
    from PIL import ImageFont

    size = max(8, int(size))
    cached = _FONT_CACHE.get(size)
    if cached is not None:
        return cached
    for candidate in FONT_CANDIDATES:
        if candidate and Path(candidate).exists():
            font = ImageFont.truetype(candidate, size)
            _FONT_CACHE[size] = font
            return font
    raise RuntimeError("한글 폰트를 찾지 못했습니다. FONT_CANDIDATES 에 .ttf/.otf 경로를 추가하세요.")


def _shots_dir(assets_dir: Path | None = None) -> Path:
    return Path(assets_dir) if assets_dir else ASSETS_DIR


# Gemini 이미지 생성 REST API — 컨테이너 안에 images CLI 가 없어도 진짜 컷을 만든다.
GEMINI_IMAGE_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models"
GEMINI_IMAGE_MODEL = "gemini-2.5-flash-image"
GEMINI_FALLBACK_IMAGE_MODEL = "imagen-3.0-generate-002"
GEMINI_TIMEOUT = 120.0
SHOT_META_SUFFIX = ".meta.json"      # 어떤 경로(CLI·API·배경)로 만든 컷인지 옆에 남긴다
REAL_IMAGE_SOURCES = ("cli", "gemini_api")


def gemini_api_key() -> str:
    """이미지 생성용 Gemini 키. GEMINI_API_KEY → GOOGLE_API_KEY 순."""
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        value = (os.environ.get(name) or "").strip()
        if value:
            return value
    return ""


def _shot_meta_path(path: Path) -> Path:
    return path.with_name(path.name + SHOT_META_SUFFIX)


def _read_shot_meta(path: Path) -> dict:
    try:
        return json.loads(_shot_meta_path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_shot_meta(path: Path, *, source: str, prompt: str, model: str = "") -> None:
    payload = {
        "source": source,
        "model": model,
        "prompt_sha1": hashlib.sha1(prompt.encode("utf-8")).hexdigest(),
        "saved_at": config.iso_kst(),
    }
    try:
        _shot_meta_path(path).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _safe_error(exc: Exception) -> str:
    """로그에 남길 실패 사유 — 키 값은 지우고 300자로 끊는다."""
    detail = ""
    if isinstance(exc, urllib.error.HTTPError):
        try:
            detail = exc.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - 본문을 못 읽어도 예외 이름만 남긴다
            detail = ""
    status = getattr(exc, "code", "")
    text = f"{type(exc).__name__} {status} {detail or exc}".strip()
    key = gemini_api_key()
    if key:
        text = text.replace(key, "<key>")
    return re.sub(r"\s+", " ", text)[:300]


def _http_post_json(url: str, payload: dict, *, api_key: str,
                    timeout: float = GEMINI_TIMEOUT) -> dict:
    """Gemini REST 호출 — 추가 pip 의존성 없이 urllib 만 쓴다. 키는 헤더로만 보낸다."""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read().decode("utf-8", "replace")
    return json.loads(body or "{}")


def _inline_image_b64(payload: dict) -> str:
    """gemini-*-image:generateContent 응답의 inlineData(base64)를 꺼낸다."""
    for candidate in payload.get("candidates") or []:
        parts = ((candidate or {}).get("content") or {}).get("parts") or []
        for part in parts:
            inline = (part or {}).get("inlineData") or (part or {}).get("inline_data") or {}
            data = inline.get("data")
            if data:
                return str(data)
    return ""


def _prediction_image_b64(payload: dict) -> str:
    """imagen predict 응답의 bytesBase64Encoded 를 꺼낸다."""
    for prediction in payload.get("predictions") or []:
        holders = (prediction or {}, (prediction or {}).get("image") or {})
        for holder in holders:
            data = holder.get("bytesBase64Encoded") or holder.get("bytes_base64_encoded")
            if data:
                return str(data)
    return ""


def _decode_image_b64(data: str) -> bytes:
    if not data:
        return b""
    try:
        raw = base64.b64decode(data, validate=False)
    except (ValueError, TypeError):
        return b""
    return raw if len(raw) > 1_000 else b""


def _gemini_image_bytes(prompt: str, api_key: str) -> tuple[bytes, str]:
    """Gemini 로 1:1 시네마틱 컷 1장.

    gemini-2.5-flash-image(generateContent) → imagen-3.0-generate-002(predict) 순으로 시도하고
    둘 다 실패하면 RuntimeError(사유 포함)를 올린다.
    """
    text = prompt.strip()
    if "no text" not in text.lower():
        text = f"{text}, no text"
    text = f"{text}, square 1:1 composition, cinematic color grading"
    errors: list[str] = []
    try:
        payload = _http_post_json(
            f"{GEMINI_IMAGE_ENDPOINT}/{GEMINI_IMAGE_MODEL}:generateContent",
            {"contents": [{"parts": [{"text": text}]}],
             "generationConfig": {"responseModalities": ["IMAGE"]}},
            api_key=api_key,
        )
        raw = _decode_image_b64(_inline_image_b64(payload))
        if raw:
            return raw, GEMINI_IMAGE_MODEL
        errors.append(f"{GEMINI_IMAGE_MODEL}: 응답에 이미지 파트 없음")
    except Exception as exc:  # noqa: BLE001 - 다음 모델로 넘어간다
        errors.append(f"{GEMINI_IMAGE_MODEL}: {_safe_error(exc)}")
    try:
        payload = _http_post_json(
            f"{GEMINI_IMAGE_ENDPOINT}/{GEMINI_FALLBACK_IMAGE_MODEL}:predict",
            {"instances": [{"prompt": text}],
             "parameters": {"sampleCount": 1, "aspectRatio": "1:1"}},
            api_key=api_key,
        )
        raw = _decode_image_b64(_prediction_image_b64(payload))
        if raw:
            return raw, GEMINI_FALLBACK_IMAGE_MODEL
        errors.append(f"{GEMINI_FALLBACK_IMAGE_MODEL}: 응답에 이미지 없음")
    except Exception as exc:  # noqa: BLE001 - 여기까지 실패하면 추상 배경
        errors.append(f"{GEMINI_FALLBACK_IMAGE_MODEL}: {_safe_error(exc)}")
    raise RuntimeError(" · ".join(errors))


def _save_shot_bytes(raw: bytes, path: Path) -> bool:
    """API 가 준 PNG/JPEG 바이트를 PNG 로 저장한다(크기 미달이면 실패 처리)."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(raw)) as img:
            img.convert("RGB").save(path, "PNG")
    except Exception:  # noqa: BLE001 - 깨진 응답은 실패로 본다
        path.unlink(missing_ok=True)
        return False
    return path.exists() and path.stat().st_size > 20_000


def generate_scene_images(script: dict, assets_dir: Path | None = None,
                          skip_existing: bool = True,
                          report: dict | None = None) -> list[Path]:
    """씬 이미지 3장 — images CLI → Gemini API → 추상 배경 순으로 시도한다.

    어떤 경로로 만들었는지 `report`(dict)에 남긴다 (image_source / image_sources /
    image_models / image_errors / images_cli / gemini_key). GIPHY·밈을 쓰지 않을 때의
    백업 경로이며, 캐시 파일명에는 템플릿 id 가 들어가 다른 릴스의 PNG 를 재사용하지 않는다.
    """
    cli = shutil.which("images")
    api_key = gemini_api_key()
    paths: list[Path] = []
    sources: list[dict] = []
    models: list[str] = []
    buffer: dict = {"errors": []}
    for i, scene in enumerate(script.get("scenes") or []):
        path, source, model = _generate_scene_image(script, i, scene, assets_dir, buffer,
                                                    skip_existing=skip_existing)
        if model and model not in models:
            models.append(model)
        paths.append(path)
        sources.append({"index": i, "source": source, "model": model, "path": str(path)})
    found = {item["source"] for item in sources}
    overall = ("cli" if "cli" in found else
               "gemini_api" if "gemini_api" in found else "fallback")
    if report is not None:
        report.update({
            "image_source": overall,
            "image_sources": sources,
            "image_models": models,
            "image_errors": (buffer.get("errors") or [])[-6:],
            "images_cli": bool(cli),
            "gemini_key": bool(api_key),
        })
    if overall != "cli":
        print(f"[sns_studio] 씬 이미지 소스: {overall} (images CLI={'있음' if cli else '없음'}, "
              f"GEMINI_API_KEY={'있음' if api_key else '없음'})", file=sys.stderr)
        for err in (buffer.get("errors") or [])[-3:]:
            print(f"[sns_studio] 이미지 생성 실패: {err}", file=sys.stderr)
    return paths


def _abstract_backdrop(path: Path, index: int = 0) -> Path:
    """이미지 생성이 안 될 때 쓰는 어두운 그라데이션 배경 (글자 없음)."""
    from PIL import Image, ImageDraw, ImageFilter

    size = 1210
    img = Image.new("RGB", (size, size), "#07090C")
    draw = ImageDraw.Draw(img)
    palettes = (("#0B1A22", "#02060A", "#2A1B10"), ("#101820", "#04080C", "#241A22"),
                ("#0A1418", "#03070A", "#1F2A20"))
    top, bottom, glow = palettes[index % len(palettes)]
    for y in range(size):
        x = y / size
        r = int(int(top[1:3], 16) * (1 - x) + int(bottom[1:3], 16) * x)
        g = int(int(top[3:5], 16) * (1 - x) + int(bottom[3:5], 16) * x)
        b = int(int(top[5:7], 16) * (1 - x) + int(bottom[5:7], 16) * x)
        draw.line([(0, y), (size, y)], fill=(r, g, b))
    cx, cy, rad = int(size * 0.62), int(size * 0.42), int(size * 0.34)
    halo = Image.new("RGB", (size, size), "#000000")
    ImageDraw.Draw(halo).ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=glow)
    halo = halo.filter(ImageFilter.GaussianBlur(rad * 0.55))
    img = Image.blend(img, halo, 0.45)
    from PIL import ImageEnhance

    img = ImageEnhance.Brightness(img).enhance(1.7)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    return path


def _square(img, size: int = 1210):
    from PIL import Image

    w, h = img.size
    side = min(w, h)
    left = (w - side) // 2
    top = int((h - side) * 0.45)
    return img.crop((left, top, left + side, top + side)).resize((size, size), Image.LANCZOS)


# --------------------------------------------------------------------------- 렌더링
def _wrap(text: str, font, max_width: int, draw) -> list[str]:
    """공백 우선, 긴 토큰은 글자 단위로 접는다 (한글 자막용)."""
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if not paragraph:
            lines.append("")
            continue
        current = ""
        for token in paragraph.split(" "):
            trial = f"{current} {token}".strip() if current else token
            if draw.textlength(trial, font=font) <= max_width:
                current = trial
                continue
            if current:
                lines.append(current)
                current = ""
            while draw.textlength(token, font=font) > max_width:
                cut = len(token)
                while cut > 1 and draw.textlength(token[:cut], font=font) > max_width:
                    cut -= 1
                lines.append(token[:cut])
                token = token[cut:]
            current = token
        if current:
            lines.append(current)
    return lines


def _text_color(fill, alpha: float):
    base = (8, 8, 10)
    return tuple(int(base[i] * (1 - alpha) + fill[i] * alpha) for i in range(3))


def _compose_background(size: tuple[int, int]):
    """상하 검은 레터박스 캔버스."""
    from PIL import Image

    return Image.new("RGB", size, (6, 7, 9))


def _contain(img, size: int = 1210, bg=(6, 7, 9)):
    """원본 비율 유지 + 남는 자리는 어둡게 (밈 자막이 잘리지 않게)."""
    from PIL import Image

    w, h = img.size
    scale = min(size / w, size / h)
    new = (max(1, int(w * scale)), max(1, int(h * scale)))
    canvas = Image.new("RGB", (size, size), bg)
    canvas.paste(img.resize(new, Image.LANCZOS), ((size - new[0]) // 2, (size - new[1]) // 2))
    return canvas


def _chart_stage(img, size: int = 1210, aspect: float = 1.35):
    """차트 컷 — 흐려진 같은 차트를 배경으로 깔고, 또렷한 차트를 가운데 카드로 올린다.

    온체인 차트는 가로로 긴 띠(3~4:1)라 정사각에 그대로 넣으면 실오라기처럼 보인다.
    최근 구간(오른쪽)을 남기고 1.35:1 로 잘라 카드로 올리면 축·추세가 읽히면서도
    프레임이 비지 않는다. 차트 자체는 좌우만 남기고 잘리지 않는다(축 라벨은 아래 띠만 제거됨).
    """
    from PIL import Image, ImageFilter

    width, height = img.size
    if height and width / height > aspect:
        keep = max(1, int(height * aspect))
        img = img.crop((max(0, width - keep), 0, width, height))
    backdrop = _square(img, size).filter(ImageFilter.GaussianBlur(radius=18))
    veil = Image.new("RGB", (size, size), (4, 5, 7))
    frame = Image.blend(backdrop, veil, 0.6)
    sharp = _contain(img, int(size * 0.96))
    frame.paste(sharp, ((size - sharp.width) // 2, (size - sharp.height) // 2))
    return frame


def _scene_crop(base, t_local: float, seg: float, out_size: int, pan_x: float = 0.0,
                pan_y: float = 0.0, zoom_from: float = 1.0, zoom_to: float = 1.12,
                still: bool = False, focus: Sequence[float] | None = None,
                record: Any = None):
    """켄번즈 줌/팬. base 는 1210 정사각 이미지. 밈 사진은 still=True 로 흔들지 않는다.

    `focus=(x,y)`(0~1 비율)를 주면 화면 중심을 그 지점으로 부드럽게 옮긴다 —
    지표 패널에서 핵심 숫자로 다가가는 줌인이 된다. `record` 를 주면 이번 프레임의
    크롭 상자(원본 좌표)를 `record.last_box` 에 남겨, 빨간 밑줄을 같은 변환으로 그린다.
    """
    from PIL import Image

    progress = 0.0 if still else max(0.0, min(1.0, t_local / max(0.01, seg)))
    eased = 1 - (1 - progress) ** 3
    zoom = zoom_from + (zoom_to - zoom_from) * eased
    bw, bh = base.size
    cw = bw / zoom
    ch = bh / zoom
    fx, fy = (focus[0], focus[1]) if focus else (0.5, 0.5)
    fx = max(0.0, min(1.0, float(fx)))
    fy = max(0.0, min(1.0, float(fy)))
    # 줌 시작은 화면 중심, 끝은 초점 — 천천히 다가간다
    cx_norm = 0.5 + (fx - 0.5) * eased
    cy_norm = 0.5 + (fy - 0.5) * eased
    cx = bw * cx_norm + pan_x * (bw - cw) * 0.35
    cy = bh * cy_norm + pan_y * (bh - ch) * 0.35
    left = min(max(0.0, cx - cw / 2), bw - cw)
    top = min(max(0.0, cy - ch / 2), bh - ch)
    box = (left, top, left + cw, top + ch)
    if record is not None:
        record.last_box = (left, top, cw, ch)
    return base.crop(box).resize((out_size, out_size), Image.BILINEAR)


# ------------------------------------------------------ 실제 지표 패널 (릴스 가운데 컷)
# 사용자 요구(2026-12-04): 정적 요약 카드를 릴스에 그대로 넣지 말고, 실제 가격·변동률·
# 공포탐욕·김프 같은 **실수치 기반 차트/지표 패널**을 부드럽게 줌인하며 핵심 숫자에
# 빨간 밑줄·강조선을 그어라. 숫자는 업비트 30분봉·공포탐욕 API 에서 실제로 받아온다.
PANEL_SIZE = (1080, 1080)
PANEL_BG_TOP = (11, 13, 19)
PANEL_BG_BOTTOM = (4, 5, 8)
PANEL_RED = (255, 58, 58)
PANEL_GREEN = (54, 214, 140)
PANEL_GOLD = (255, 214, 64)
PANEL_TEXT = (238, 240, 244)
PANEL_MUTED = (146, 152, 164)
PANEL_GRID = (255, 255, 255, 14)
PRICE_SERIES_TTL_MIN = 25


def _panel_font(size: int):
    return _font(size)


def _fit_font(draw, text: str, size: int, max_width: int, min_size: int = 40):
    """폭에 맞을 때까지 폰트를 줄인다(패널 숫자가 잘리지 않게)."""
    while size > min_size:
        font = _panel_font(size)
        if draw.textlength(text, font=font) <= max_width:
            return font
        size -= 4
    return _panel_font(min_size)


def _panel_canvas(size: tuple[int, int] = PANEL_SIZE):
    from PIL import Image, ImageDraw

    width, height = size
    img = Image.new("RGB", (width, height), PANEL_BG_BOTTOM)
    draw = ImageDraw.Draw(img)
    for y in range(height):
        ratio = y / max(1, height - 1)
        color = tuple(int(PANEL_BG_TOP[i] + (PANEL_BG_BOTTOM[i] - PANEL_BG_TOP[i]) * ratio)
                      for i in range(3))
        draw.line([(0, y), (width, y)], fill=color)
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    step = max(48, width // 12)
    for x in range(step, width, step):
        odraw.line([(x, 0), (x, height)], fill=PANEL_GRID, width=1)
    for y in range(step, height, step):
        odraw.line([(0, y), (width, y)], fill=PANEL_GRID, width=1)
    img = Image.alpha_composite(img.convert("RGBA"), overlay)
    return img, ImageDraw.Draw(img, "RGBA")


def price_series(*, count: int = 24, minutes: int = 30, fetch: bool = True,
                 cache_path: str | Path | None = None) -> list[float]:
    """실제 BTC/KRW 30분봉 종가 시계열(오래된 → 최신). 업비트 공개 API, 25분 캐시."""
    path = Path(cache_path) if cache_path else ASSETS_DIR / "price_series.json"
    cached: dict = {}
    try:
        if path.exists():
            cached = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        cached = {}
    points = [float(x) for x in (cached.get("points") or []) if isinstance(x, (int, float))]
    stamps = [str(x) for x in (cached.get("labels") or [])]
    try:
        fetched_at = config.parse_kst(str(cached.get("at"))) if cached.get("at") else None
    except Exception:  # noqa: BLE001
        fetched_at = None
    fresh = (fetched_at is not None and
             (config.now_kst() - fetched_at) < timedelta(minutes=PRICE_SERIES_TTL_MIN))
    if fetch and (not fresh or len(points) < 3):
        url = ("https://api.upbit.com/v1/candles/minutes/"
               f"{max(1, int(minutes))}?market=KRW-BTC&count={max(2, int(count))}")
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(request, timeout=8) as response:
                rows = json.loads(response.read().decode("utf-8", "replace"))
            rows = list(reversed(rows or []))          # 최신 → 오래된 순서를 뒤집는다
            points = [float(row["trade_price"]) for row in rows
                      if isinstance(row.get("trade_price"), (int, float))]
            stamps = [str(row.get("candle_date_time_kst") or "") for row in rows]
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps({"at": config.iso_kst(), "points": points,
                                            "labels": stamps, "source": "upbit"},
                                           ensure_ascii=False), encoding="utf-8")
            except OSError:
                pass
        except Exception as exc:  # noqa: BLE001 — 실패하면 캐시·글 이력으로 내려간다
            print(f"[sns_studio] 시세 차트 실패: {exc}", file=sys.stderr)
    if len(points) < 3 and not fetch:
        return []
    return points


def _panel_tiles(m: dict, insight: dict | None = None) -> list[dict]:
    """패널 하단 지표 타일 — 값이 실제로 있는 항목만."""
    tiles: list[dict] = []
    if m.get("fng") is not None:
        tiles.append({"label": "공포탐욕", "value": _int_str(m["fng"]),
                      "sub": str(m.get("fng_band") or ""),
                      "accent": PANEL_RED if float(m["fng"]) <= 25 else
                      (PANEL_GREEN if float(m["fng"]) >= 75 else PANEL_TEXT)})
    if m.get("kimp_pct") is not None:
        tiles.append({"label": "김치프리미엄", "value": _pct(m["kimp_pct"]),
                      "sub": "국내가" + (" 프리미엄" if float(m["kimp_pct"]) >= 0 else " 할인"),
                      "accent": PANEL_RED if float(m["kimp_pct"]) < 0 else PANEL_TEXT})
    if m.get("long_pct") is not None:
        tiles.append({"label": "롱 / 숏", "value": _long_short(m),
                      "sub": "계정 비율", "accent": PANEL_TEXT})
    elif m.get("funding_pct") is not None:
        tiles.append({"label": "펀딩비", "value": f"{float(m['funding_pct']):+.4f}%",
                      "sub": "8시간 정산", "accent": PANEL_TEXT})
    if insight:
        summary = insight.get("summary") or {}
        line = str((summary.get("lines") or [""])[0] or "").strip()
        if line and len(tiles) < 3:
            tiles.append({"label": "온체인 지표", "value": line[:12], "sub": "",
                          "accent": PANEL_GOLD})
    return tiles[:3]


def render_indicator_panel(market_data: dict | None, *, insight: dict | None = None,
                           headline: str = "", out_path: str | Path | None = None,
                           size: tuple[int, int] = PANEL_SIZE,
                           series: Sequence[float] | None = None,
                           fetch: bool = True) -> dict:
    """실수치 기반 지표 패널(1080×1080) — 큰 현재값 + 변동률 + 실제 시세 차트 + 지표 타일.

    반환값의 `highlight`(패널 픽셀 좌표)는 빨간 밑줄이 그어질 핵심 숫자의 자리다.
    반투명 도형은 별도 레이어에 그려 합성한다(PIL 은 RGBA 캔버스에 그리면 알파가 남아
    RGB 변환 시 흰색으로 날아간다).
    """
    from PIL import Image, ImageDraw

    m = normalize_market(market_data)
    width, height = size
    scale = width / PANEL_SIZE[0]
    img, _ = _panel_canvas((width, height))
    img = img.convert("RGB")
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)

    as_of = str(m.get("as_of") or config.iso_kst())
    try:
        as_of_text = config.fmt_kst(config.parse_kst(as_of), "%m.%d %H:%M") + " KST"
    except Exception:  # noqa: BLE001
        as_of_text = config.iso_kst()[:16].replace("T", " ")

    # ---- 헤드라인(이슈·인사이트 한 줄)
    head = _headline(headline or str((insight or {}).get("title") or ""))
    head_font = _panel_font(int(32 * scale))
    head_lines = _wrap(head, head_font, width - int(176 * scale), probe)[:2] if head else []
    y = int(120 * scale) + int(42 * scale) * len(head_lines)

    # ---- 히어로: BTC 현재가·변동률 (없으면 공포탐욕)
    hero_top = max(y + int(18 * scale), int(210 * scale))
    if m.get("btc_krw"):
        label, value_text = "BTC / KRW", f"{float(m['btc_krw']) / 10_000:,.0f}만원"
        delta = m.get("btc_delta_pct")
    elif m.get("fng") is not None:
        label, value_text = "공포탐욕지수", _int_str(m["fng"])
        delta = None
    else:
        label, value_text = "오늘 지표", "—"
        delta = None
    value_font = _fit_font(probe, value_text, int(118 * scale), width - int(176 * scale),
                           min_size=int(58 * scale))
    value_top = hero_top + int(34 * scale)
    delta_top = value_top + int(getattr(value_font, "size", 100) * 1.24)
    highlight = None
    delta_text = ""
    delta_color = PANEL_TEXT
    delta_font = _panel_font(int(62 * scale))
    if delta is not None:
        positive = float(delta) >= 0
        delta_color = PANEL_GREEN if positive else PANEL_RED
        delta_text = f"{'▲' if positive else '▼'} {float(delta):+.2f}%"
        delta_y = min(delta_top + int(12 * scale), height - int(400 * scale))
        delta_w = probe.textlength(delta_text, font=delta_font)
        pad = int(12 * scale)
        highlight = {"x": int(88 * scale) - pad, "y": delta_y - pad,
                     "w": int(delta_w) + pad * 2, "h": int(62 * scale * 1.32)}
        chart_top = delta_y + int(120 * scale)
    else:
        chart_top = delta_top + int(40 * scale)

    # ---- 실제 시세 차트 (업비트 30분봉)
    points = [float(x) for x in (series if series is not None else
                                 price_series(count=24, fetch=fetch)) if isinstance(x, (int, float))]
    chart_left, chart_right = int(88 * scale), width - int(88 * scale)
    chart_bottom = min(height - int(300 * scale), chart_top + int(280 * scale))
    coords: list[tuple[float, float]] = []
    low = high = 0.0
    if len(points) >= 3 and chart_bottom - chart_top > int(90 * scale):
        low, high = min(points), max(points)
        span = max(1.0, high - low)
        step = (chart_right - chart_left) / max(1, len(points) - 1)
        for i, point in enumerate(points):
            coords.append((chart_left + step * i,
                           chart_bottom - (point - low) / span * (chart_bottom - chart_top)))

    # ---- 지표 타일
    tiles = _panel_tiles(m, insight)
    tile_boxes: list[tuple[int, int, int, int]] = []
    if tiles:
        gap = int(20 * scale)
        tile_top = height - int(256 * scale)
        tile_h = int(156 * scale)
        tile_w = int((chart_right - chart_left - gap * (len(tiles) - 1)) / len(tiles))
        for i in range(len(tiles)):
            x0 = chart_left + i * (tile_w + gap)
            tile_boxes.append((x0, tile_top, x0 + tile_w, tile_top + tile_h))

    # ---- 반투명 도형 레이어
    ld.line([(int(88 * scale), int(96 * scale)), (width - int(88 * scale), int(96 * scale))],
            fill=(255, 255, 255, 30), width=max(1, int(1.5 * scale)))
    if coords:
        area = coords + [(chart_right, chart_bottom), (chart_left, chart_bottom)]
        ld.polygon(area, fill=(255, 255, 255, 10))
        base_y = coords[0][1]
        x = chart_left
        while x < chart_right:
            ld.line([(x, base_y), (min(x + int(14 * scale), chart_right), base_y)],
                    fill=(255, 255, 255, 46), width=1)
            x += int(26 * scale)
    for box in tile_boxes:
        ld.rounded_rectangle(box, radius=int(18 * scale), fill=(255, 255, 255, 12),
                             outline=(255, 255, 255, 30), width=max(1, int(1.5 * scale)))
    img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
    draw = ImageDraw.Draw(img)

    # ---- 헤더: 브랜드(도메인 아님) + 기준 시각
    brand_font = _panel_font(int(30 * scale))
    draw.text((int(88 * scale), int(44 * scale)), "CLAREDEX", font=brand_font, fill=PANEL_GOLD)
    draw.text((int(88 * scale) + draw.textlength("CLAREDEX", font=brand_font) + int(14 * scale),
               int(48 * scale)), "LIVE", font=_panel_font(int(22 * scale)), fill=(150, 154, 164))
    draw.text((width - int(88 * scale), int(48 * scale)), as_of_text,
              font=_panel_font(int(22 * scale)), fill=PANEL_MUTED, anchor="ra")

    # ---- 헤드라인
    y = int(120 * scale)
    for line in head_lines:
        draw.text((int(88 * scale), y), line, font=head_font, fill=(214, 218, 226))
        y += int(42 * scale)

    # ---- 히어로 숫자·변동률
    draw.text((int(88 * scale), hero_top), label, font=_panel_font(int(26 * scale)), fill=PANEL_MUTED)
    draw.text((int(88 * scale), value_top), value_text, font=value_font, fill=PANEL_TEXT)
    if highlight and delta_text:
        draw.text((highlight["x"] + int(12 * scale), highlight["y"] + int(12 * scale)),
                  delta_text, font=delta_font, fill=delta_color)
        draw.text((highlight["x"] + highlight["w"] + int(12 * scale),
                   highlight["y"] + int(16 * scale)),
                  "전일 종가 대비", font=_panel_font(int(26 * scale)), fill=PANEL_MUTED)

    # ---- 차트 선·마지막 점
    if coords:
        draw.line(coords, fill=(214, 220, 230), width=max(2, int(3 * scale)), joint="curve")
        last_x, last_y = coords[-1]
        last_color = PANEL_GREEN if points[-1] >= points[0] else PANEL_RED
        draw.ellipse([last_x - int(9 * scale), last_y - int(9 * scale),
                      last_x + int(9 * scale), last_y + int(9 * scale)], fill=last_color)
        draw.ellipse([last_x - int(18 * scale), last_y - int(18 * scale),
                      last_x + int(18 * scale), last_y + int(18 * scale)],
                     outline=last_color, width=max(1, int(2 * scale)))
        draw.text((chart_left, chart_bottom + int(10 * scale)),
                  f"업비트 30분봉 · 12시간 · 최저 {low / 10_000:,.0f} / 최고 {high / 10_000:,.0f}만원",
                  font=_panel_font(int(20 * scale)), fill=PANEL_MUTED)
    else:
        draw.text((chart_left, chart_top + int(20 * scale)), "시세 차트 준비 중",
                  font=_panel_font(int(24 * scale)), fill=PANEL_MUTED)

    # ---- 타일 글씨
    for (x0, tile_top, x1, tile_bottom), tile in zip(tile_boxes, tiles):
        draw.text((x0 + int(22 * scale), tile_top + int(20 * scale)), tile["label"],
                  font=_panel_font(int(22 * scale)), fill=PANEL_MUTED)
        tile_font = _fit_font(probe, tile["value"], int(50 * scale), (x1 - x0) - int(44 * scale),
                              min_size=int(28 * scale))
        draw.text((x0 + int(22 * scale), tile_top + int(50 * scale)), tile["value"],
                  font=tile_font, fill=tile.get("accent") or PANEL_TEXT)
        if tile.get("sub"):
            draw.text((x0 + int(22 * scale), tile_top + int(118 * scale)), tile["sub"],
                      font=_panel_font(int(20 * scale)), fill=PANEL_MUTED)


    target = Path(out_path) if out_path else (
        ASSETS_DIR / "panels" / f"panel_{config.now_kst().strftime('%Y%m%d_%H%M%S')}.png")
    target.parent.mkdir(parents=True, exist_ok=True)
    img.save(target, "PNG")
    focus = None
    if highlight:
        # 가로는 중앙을 유지한다 — 숫자에 다가가도 오른쪽 시각·타일이 잘리지 않게.
        focus = [0.5, round((highlight["y"] + highlight["h"] / 2) / height, 4)]
    caption_parts = []
    if m.get("btc_krw"):
        caption_parts.append(f"BTC {float(m['btc_krw']) / 10_000:,.0f}만원")
    if m.get("btc_delta_pct") is not None:
        caption_parts.append(f"{float(m['btc_delta_pct']):+.2f}%")
    if m.get("fng") is not None:
        caption_parts.append(f"공포탐욕 {_int_str(m['fng'])}")
    return {"path": str(target), "highlight": highlight, "focus": focus,
            "size": list(size), "tiles": tiles, "series": points[-24:],
            "caption": " · ".join(part for part in caption_parts if part)[:60],
            "values": {k: m.get(k) for k in ("btc_krw", "btc_delta_pct", "fng",
                                             "kimp_pct", "long_pct", "eth_krw", "as_of")}}


def indicator_scene(market_data: dict | None, *, insight: dict | None = None,
                    headline: str = "", caption: str = "", out_dir: str | Path | None = None,
                    stem: str = "panel", fetch: bool = True,
                    zoom_from: float = 1.0, zoom_to: float = 1.12) -> dict:
    """릴스 가운데 컷 — 실제 지표 패널 + 핵심 숫자로 다가가는 줌 + 빨간 밑줄 좌표."""
    target = Path(out_dir or (ASSETS_DIR / "panels")) / f"{stem}.png"
    try:
        panel = render_indicator_panel(market_data, insight=insight, headline=headline,
                                       out_path=target, fetch=fetch)
    except Exception as exc:  # noqa: BLE001 — 패널이 없어도 릴스는 만든다
        print(f"[sns_studio] 지표 패널 렌더 실패: {exc}", file=sys.stderr)
        return {}
    return {
        "panel_path": panel["path"],
        "panel_highlight": panel.get("highlight"),
        "panel_caption": panel.get("caption") or caption,
        "zoom": {"from": float(zoom_from), "to": float(zoom_to),
                 "focus": panel.get("focus") or [0.5, 0.5]},
    }


_FRAME_CACHE: dict = {}


class _MediaSource:
    """씬 하나의 그림/영상 소스 — 프레임을 필요할 때만 읽는다."""

    _frame_cache: dict[str, Any] = {}

    def __init__(self, item: dict, scene: dict | None = None):
        self.item = item or {}
        self.scene = scene or {}
        self.kind = str(self.item.get("kind") or "image")
        self.frames: list[Path] = []
        self.fps = int(self.item.get("fps") or 15)
        self.clip_duration = float(self.item.get("clip_duration") or 0.0)
        self.fit = str(self.item.get("fit") or "cover")
        self.last_box: tuple[float, float, float, float] | None = None
        self._base = None
        self._raw = None          # 원본 비율 유지용(릴스는 밈을 잘라 쓰지 않는다)
        self._last_index = -1
        self._last_image = None
        if self.kind == "video":
            frame_dir = Path(str(self.item.get("frames_dir") or ""))
            if frame_dir.is_dir():
                self.frames = sorted(frame_dir.glob("[0-9][0-9][0-9][0-9].jpg"))
            if not self.frames:
                self.kind = "image"   # 프레임이 없으면 정지 이미지로 내려간다
        if self.kind == "image":
            path = Path(str(self.item.get("path") or ""))
            if path.is_file():
                from PIL import Image

                with Image.open(path) as img:
                    img = img.convert("RGB")
                    self._raw = img.copy()
                    fit = str(self.item.get("fit") or "cover")
                    # 차트는 잘리면 안 된다(축·범례가 사라짐). 어두운 배경 위 카드로 올린다.
                    if fit == "chart":
                        self._base = _chart_stage(img)
                    elif fit == "panel":
                        self._base = img            # 실제 지표 패널 — 원본 그대로(정사각)
                    else:
                        self._base = _contain(img) if fit == "contain" else _square(img)

    @property
    def ready(self) -> bool:
        return bool(self.frames) or self._base is not None

    def wide_frame(self, t_local: float, width: int, max_height: int):
        """밈을 **자르지 않고** 폭에 맞춘 프레임 — 가운데 밈 영상용.

        원본 비율을 유지해 폭을 꽉 채우고, 높이가 밴드를 넘으면 높이 기준으로 줄인다.
        """
        from PIL import Image

        img = None
        if self.kind == "video" and self.frames:
            count = len(self.frames)
            offset = int(max(0.0, t_local) * self.fps) % max(1, count)
            key = (str(self.frames[0].parent), offset, width)
            cached = _FRAME_CACHE.get(key)
            if cached is None:
                with Image.open(self.frames[offset]) as raw:
                    source = raw.convert("RGB")
                    ratio = source.width / max(1, source.height)
                    target_w = int(width)
                    target_h = max(1, int(round(target_w / max(0.2, ratio))))
                    if target_h > max_height > 0:
                        target_h = int(max_height)
                        target_w = max(1, int(round(target_h * ratio)))
                    cached = source.resize((target_w, target_h), Image.BILINEAR)
                if len(_FRAME_CACHE) > 24:
                    for old_key in list(_FRAME_CACHE)[:10]:
                        _FRAME_CACHE.pop(old_key, None)
                _FRAME_CACHE[key] = cached
            img = cached
        else:
            base = self._raw if self._raw is not None else self._base
            if base is None:
                base = _compose_background((width, width // 2)).convert("RGB")
            ratio = base.width / max(1, base.height)
            target_w = int(width)
            target_h = max(1, int(round(target_w / max(0.2, ratio))))
            if target_h > max_height > 0:
                target_h = int(max_height)
                target_w = max(1, int(round(target_h * ratio)))
            img = base.resize((target_w, target_h), Image.BILINEAR)
        return img

    def frame(self, t_local: float, seg: float, out_size: int, still: bool = False):
        from PIL import Image

        if self.kind == "video" and self.frames:
            count = len(self.frames)
            offset = int(max(0.0, t_local) * self.fps) % max(1, count)
            key = (str(self.frames[0].parent), offset, out_size)
            cached = _FRAME_CACHE.get(key)
            if cached is None:
                with Image.open(self.frames[offset]) as img:
                    cached = img.convert("RGB").resize((out_size, out_size), Image.BILINEAR)
                if len(_FRAME_CACHE) > 24:
                    for old_key in list(_FRAME_CACHE)[:10]:
                        _FRAME_CACHE.pop(old_key, None)
                _FRAME_CACHE[key] = cached
            return cached
        if self._base is None:
            self._base = _compose_background((out_size, out_size))
        if self.fit == "panel":
            # 실제 지표 패널 — 핵심 숫자 쪽으로 천천히 줌인(빨간 밑줄 좌표 계산용으로 상자를 남긴다)
            cfg = self.scene.get("zoom") or {}
            return _scene_crop(self._base, t_local, seg, out_size,
                               zoom_from=float(cfg.get("from") or 1.0),
                               zoom_to=float(cfg.get("to") or 1.18),
                               focus=cfg.get("focus") or None, record=self)
        if self.fit == "chart":
            # 차트는 고정된 그림이라 켄번즈 대신 아주 천천히 다가가는 줌만 준다
            return _scene_crop(self._base, t_local, seg, out_size, zoom_from=1.0,
                              zoom_to=INSIGHT_CHART_ZOOM, record=self)
        keep_still = still or self.kind == "image" and str(self.item.get("fit")) == "contain" \
            or bool(self.scene.get("still"))
        return _scene_crop(self._base, t_local, seg, out_size, still=keep_still)


def reels_layout(size: tuple[int, int] = REELS_SIZE) -> dict:
    """릴스 레이아웃 계산값 — 제목 블록·밈 밴드·자막 자리. 렌더와 테스트가 같은 숫자를 쓴다."""
    w, h = size
    title_top = int(h * REELS_TITLE_TOP)
    title_bottom = int(h * REELS_TITLE_BOTTOM)
    clip_top = int(h * REELS_CLIP_TOP)
    clip_bottom = int(h * REELS_CLIP_BOTTOM)
    return {
        "width": w, "height": h,
        "title_top": title_top, "title_bottom": title_bottom,
        "title_h": title_bottom - title_top,
        "clip_top": clip_top, "clip_bottom": clip_bottom,
        "clip_band_h": clip_bottom - clip_top,
        "label_margin": 0.06,
        "caption_size": int(w * 0.052),
        "safe_bottom": h - int(h * REELS_BOTTOM_SAFE),
    }


def _bold(draw, xy, text: str, font, fill, anchor: str = "mm", weight: float = 0.05,
          stroke_fill=None) -> None:
    """굵은 고딕 느낌 — 같은 색 외곽선을 덧그려 획을 두껍게 만든다(폰트가 Regular 뿐)."""
    size = int(getattr(font, "size", 40))
    stroke = max(2, int(size * weight))
    draw.text(xy, text, font=font, fill=fill, anchor=anchor,
              stroke_width=stroke, stroke_fill=stroke_fill or fill)


def _wrap_width(text: str, font, max_width: int, draw) -> list[str]:
    """한 줄을 폭에 맞춰 단어 단위로 접는다(한글은 글자 단위 허용)."""
    text = str(text or "").strip()
    if not text:
        return []
    if draw.textlength(text, font=font) <= max_width:
        return [text]
    out: list[str] = []
    line = ""
    for char in text:
        candidate = line + char
        if line and draw.textlength(candidate, font=font) > max_width:
            out.append(line.rstrip())
            line = char
        else:
            line = candidate
    if line.strip():
        out.append(line.rstrip())
    return out


def _title_block(script: dict, w: int, band_h: int, draw) -> tuple[list[str], Any, int]:
    """제목 1~2줄 — 벤치마크처럼 크고 굵게. 넘치면 폰트를 줄여 절대 2줄을 넘기지 않는다."""
    raw = [str(line).strip() for line in script.get("title_lines") or []
           if str(line).strip()] or [line.strip() for line in
                                      str(script.get("hook") or "").split("\n") if line.strip()]
    raw = raw[:2]
    max_width = int(w * 0.86)
    size = int(w * 0.098)
    min_size = int(w * 0.055)
    while size >= min_size:
        font = _font(size)
        wrapped: list[str] = []
        for line in raw:
            wrapped.extend(_wrap_width(line, font, max_width, draw))
        if len(wrapped) <= 2:
            height = int(size * 1.16) * max(1, len(wrapped))
            if height <= band_h:
                return wrapped, font, height
        size -= 3
    font = _font(min_size)
    wrapped = []
    for line in raw:
        wrapped.extend(_wrap_width(line, font, max_width, draw))
    return wrapped[:2], font, int(min_size * 1.16) * max(1, len(wrapped[:2]))


def _label_box(draw, text: str, font, style: str) -> tuple[int, int, int]:
    size = int(getattr(font, "size", 40))
    tw = int(draw.textlength(text, font=font))
    pad_x = int(size * 0.62)
    pad_y = int(size * 0.34)
    return tw + pad_x * 2, int(size * 1.12) + pad_y * 2, size // 2, pad_x, pad_y


def _label_xy(pos: str, rect: tuple[int, int, int, int], box: tuple[int, int],
              margin: float = 0.06, bottom_inset: int = 0) -> tuple[int, int]:
    """알약 배지 좌상단 — 밈 사각형 안의 9개 지점."""
    left, top, right, bottom = rect
    bw, bh = box
    mw = int((right - left) * margin)
    mh = int((bottom - top) * margin)
    x = {"tl": left + mw, "tc": (left + right) // 2 - bw // 2, "tr": right - mw - bw,
         "ml": left + mw, "mc": (left + right) // 2 - bw // 2, "mr": right - mw - bw,
         "bl": left + mw, "bc": (left + right) // 2 - bw // 2, "br": right - mw - bw,
         }.get(pos, (left + right) // 2 - bw // 2)
    y = {"tl": top + mh, "tc": top + mh, "tr": top + mh,
         "ml": (top + bottom) // 2 - bh // 2, "mc": (top + bottom) // 2 - bh // 2,
         "mr": (top + bottom) // 2 - bh // 2,
         "bl": bottom - mh - bh - bottom_inset, "bc": bottom - mh - bh - bottom_inset,
         "br": bottom - mh - bh - bottom_inset,
         }.get(pos, (top + bottom) // 2 - bh // 2)
    return int(x), int(y)


def _draw_label_pills(draw, labels: Sequence[dict], rect: tuple[int, int, int, int], w: int,
                      bottom_inset: int = 0) -> None:
    """밈 위 알약 배지 — 검은 배지+흰 글씨 / 흰 배지+검은 글씨 / 숫자는 색 글씨."""
    if not labels:
        return
    size = int(w * 0.040)
    for label in labels:
        text = str((label or {}).get("text") or "").strip()
        if not text:
            continue
        style = str((label or {}).get("style") or "dark")
        font = _font(size)
        box_w, box_h, radius, pad_x, pad_y = _label_box(draw, text, font, style)
        x, y = _label_xy(str((label or {}).get("pos") or "mc"), rect, (box_w, box_h),
                         bottom_inset=bottom_inset)
        if style == "accent":
            color = {"blue": (58, 160, 255), "red": (255, 72, 72), "green": (54, 214, 140)
                     }.get(str((label or {}).get("color") or "blue"), (58, 160, 255))
            _bold(draw, (x + box_w // 2, y + box_h // 2), text, _font(int(size * 1.16)), color,
                  anchor="mm", weight=0.06, stroke_fill=(0, 0, 0))
            continue
        if style == "light":
            bg, fg = (250, 250, 250), (12, 12, 14)
        else:
            bg, fg = (10, 10, 12), (250, 250, 252)
        draw.rounded_rectangle([x, y, x + box_w, y + box_h], radius=min(radius * 2, box_h // 2),
                               fill=bg)
        draw.text((x + pad_x, y + pad_y), text, font=font, fill=fg)


def _draw_caption(draw, text: str, clip: tuple[int, int, int, int], w: int) -> None:
    """밈 아래 경계 안쪽 한 줄 — 굵은 흰 글씨 + 검은 외곽선(벤치마크와 같은 자리)."""
    text = str(text or "").strip()
    if not text:
        return
    size = int(w * 0.052)
    font = _font(size)
    max_width = int(w * 0.92)
    while size > int(w * 0.038) and draw.textlength(text, font=font) > max_width:
        size -= 2
        font = _font(size)
    left, top, right, bottom = clip
    y = bottom - int(size * 1.15)
    _bold(draw, ((left + right) // 2, y), text, font, (255, 255, 255), anchor="mm",
          weight=0.055, stroke_fill=(0, 0, 0))


def _render_frame(t: float, script: dict, sources: Sequence[_MediaSource], duration: float,
                  size: tuple[int, int], fonts: dict, punch_at: float = 0.0,
                  thumbnail_mode: bool = False):
    """한 프레임 — 검은 화면 + 제목 + 밈 영상 + 알약 배지 + 한 줄 자막."""
    from PIL import Image, ImageDraw

    w, h = size
    layout = reels_layout(size)
    frame = Image.new("RGB", (w, h), (0, 0, 0))
    draw = ImageDraw.Draw(frame)

    n = max(1, len(sources))
    seg = duration / n
    idx = min(n - 1, int(max(0.0, t) / seg))
    t_local = max(0.0, t) - idx * seg
    source = sources[idx]
    scene = script["scenes"][idx] if idx < len(script.get("scenes") or []) else {}

    # ---- 가운데: GIPHY 밈 영상(원본 비율 그대로, 폭을 꽉 채운다)
    band_top, band_bottom = layout["clip_top"], layout["clip_bottom"]
    clip_img = source.wide_frame(t_local, w, band_bottom - band_top)
    clip_w, clip_h = clip_img.size
    clip_top = band_top + max(0, (band_bottom - band_top - clip_h) // 2)
    clip_left = (w - clip_w) // 2
    frame.paste(clip_img, (clip_left, clip_top))
    clip_rect = (clip_left, clip_top, clip_left + clip_w, clip_top + clip_h)

    # ---- 위: 크고 굵은 흰색 제목 1~2줄
    title_lines, title_font, title_h = _title_block(script, w, layout["title_h"], draw)
    line_h = int(getattr(title_font, "size", 80) * 1.16)
    y0 = layout["title_top"] + max(0, (layout["title_h"] - title_h) // 2)
    for i, line in enumerate(title_lines):
        _bold(draw, (w // 2, y0 + line_h * i + line_h // 2), line, title_font,
              (255, 255, 255), anchor="mm", weight=0.05)

    # ---- 알약 배지 + 한 줄 자막 (아래쪽 배지는 자막과 겹치지 않게 띄운다)
    caption = str(scene.get("caption") or "")
    _draw_label_pills(draw, list(scene.get("labels") or []), clip_rect, w,
                      bottom_inset=int(w * 0.095) if caption else 0)
    _draw_caption(draw, caption, clip_rect, w)
    return frame


def _shot_path(script: dict, index: int, prompt: str, assets_dir: Path | None) -> Path:
    out_dir = _shots_dir(assets_dir) / "shots"
    out_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(prompt.encode("utf-8")).hexdigest()[:8]
    template = re.sub(r"[^0-9A-Za-z_-]+", "", str(script.get("template_id") or "no-template"))
    return out_dir / f"{script['date']}_{template}_{index}_{digest}.png"


def _generate_scene_image(script: dict, index: int, scene: dict, assets_dir: Path | None,
                          report: dict, skip_existing: bool = True) -> tuple[Path, str, str]:
    """AI 이미지 한 장 — images CLI → Gemini API → 추상 배경."""
    prompt = str(scene.get("prompt") or "")
    path = _shot_path(script, index, prompt, assets_dir)
    cli = shutil.which("images")
    api_key = gemini_api_key()
    better_source = bool(cli or api_key)
    meta = _read_shot_meta(path) if path.exists() else {}
    cached_source = str(meta.get("source") or "")
    reusable = cached_source in REAL_IMAGE_SOURCES or not better_source
    if skip_existing and path.exists() and path.stat().st_size > 20_000 and reusable:
        return path, (cached_source or "fallback"), str(meta.get("model") or "")
    source, model = "fallback", ""
    if cli:
        for attempt in range(2):
            proc = subprocess.run([cli, prompt, "--out", str(path)],
                                  capture_output=True, text=True,
                                  cwd=str(config.BASE_DIR.parent))
            if proc.returncode == 0 and path.exists() and path.stat().st_size > 200_000:
                source = "cli"
                break
            report.setdefault("errors", []).append(
                f"images CLI: exit {proc.returncode} {(proc.stderr or '').strip()[:160]}")
            time.sleep(1.0 * (attempt + 1))
    if source != "cli" and api_key:
        try:
            raw, model = _gemini_image_bytes(prompt, api_key)
            if _save_shot_bytes(raw, path):
                source = "gemini_api"
            else:
                report.setdefault("errors", []).append("gemini: 응답 이미지를 읽지 못함")
                model = ""
        except Exception as exc:  # noqa: BLE001 - 추상 배경으로 내려간다
            report.setdefault("errors", []).append(_safe_error(exc))
    if source == "fallback":
        _abstract_backdrop(path, index=index)
    _write_shot_meta(path, source=source, prompt=prompt, model=model)
    return path, source, model


def _giphy_sources(script: dict, *, allow_fetch: bool, report: dict | None = None,
                   max_queries: int = 3) -> list[dict]:
    """씬별 GIPHY 클립을 확보하고 프레임을 뽑는다(실패해도 조용히 빈 값)."""
    import giphy_clips

    scenes = script.get("scenes") or []
    wanted: list[str] = []
    for scene in scenes:
        if scene.get("panel") or str(scene.get("panel_path") or ""):   # 지표 패널 컷은 밈 대신 그림
            wanted.append("")
            continue
        wanted.append(str(scene.get("giphy_query") or giphy_clips.query_for_tags(scene.get("tags"))))
    cached = giphy_clips.cached_clips()
    fetched: list = []
    if allow_fetch:
        try:
            fetched = giphy_clips.ensure_for_queries(
                [query for query in wanted if query], limit=6,
                exclude=script.get("recent_giphy_ids") or (), max_queries=max_queries)
        except Exception as exc:  # noqa: BLE001 - 오프라인이어도 렌더는 계속
            if report is not None:
                report.setdefault("errors", []).append(f"giphy: {exc}")
    pool = {c.id: c for c in (cached + fetched)}
    clips = list(pool.values())
    used: list[str] = []
    media: list[dict] = []
    for i, scene in enumerate(scenes):
        query = wanted[i] if i < len(wanted) else ""
        if not query:
            media.append({"kind": "", "source": "none"})
            continue
        clip = giphy_clips.pick_clip(clips, prefer_query=query,
                                     exclude=list(script.get("recent_giphy_ids") or []) + used,
                                     seed=f"{script.get('date')}|{script.get('template_id')}|{i}")
        frames = giphy_clips.extract_frames(clip) if clip is not None else None
        if clip is None or frames is None:
            media.append({"kind": "", "source": "none"})
            continue
        used.append(clip.id)
        media.append({"kind": "video", "source": "giphy", "path": str(clip.path),
                      "frames_dir": frames["dir"], "fps": frames["fps"],
                      "clip_duration": frames["clip_duration"],
                      "giphy_id": clip.id, "giphy_query": clip.query,
                      "duration": clip.duration, "width": clip.width, "height": clip.height})
    if report is not None:
        report["giphy_ids"] = used
        report["giphy_available"] = len(clips)
    return media


def elevenlabs_key() -> str:
    return str(os.environ.get("ELEVENLABS_API_KEY", "")).strip()


def elevenlabs_voice_text_enabled() -> bool:
    """키가 있어도 나레이션을 끄고 싶을 때 — `SNS_REELS_VOICE=0`."""
    return str(os.environ.get("SNS_REELS_VOICE", "1")).strip().lower() not in (
        "0", "false", "no", "off")


def narration_text(script: dict, limit: int = 200) -> str:
    """릴스 나레이션 문장 — 제목·배지·자막에서 해시태그·링크를 걷어 모은다."""
    hook = " ".join(line.strip() for line in str(script.get("hook") or "").split("\n")
                     if line.strip())
    captions = " ".join(str((scene or {}).get("caption") or "").strip()
                        for scene in script.get("scenes") or []).strip()
    accent = str(script.get("accent") or "").strip()
    text = " ".join(part for part in (hook, accent, captions) if part).strip()
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"#\S+", "", text)
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text[:limit]


def elevenlabs_voice(text: str, out_path: str | Path, *,
                     key: str | None = None, voice_id: str | None = None,
                     model_id: str | None = None, timeout: float = 45.0) -> dict:
    """일레븐랩스 TTS — 실패해도 예외를 올리지 않고 이유만 돌려준다(비트로 계속)."""
    key = (key if key is not None else elevenlabs_key()).strip()
    if not key:
        return {"ok": False, "status": "off", "reason": "no_api_key"}
    text = str(text or "").strip()
    if not text:
        return {"ok": False, "status": "off", "reason": "empty_text"}
    voice = (voice_id or os.environ.get("ELEVENLABS_VOICE_ID", "21m00Tcm4TlvDq8ikWAM")).strip()
    model = (model_id or os.environ.get("ELEVENLABS_MODEL_ID", "eleven_multilingual_v2")).strip()
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice}?output_format=mp3_44100_128"
    payload = json.dumps({"text": text, "model_id": model,
                          "voice_settings": {"stability": 0.42, "similarity_boost": 0.8,
                                             "style": 0.0, "use_speaker_boost": True}},
                         ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=payload, method="POST",
                                     headers={"xi-api-key": key, "Accept": "audio/mpeg",
                                              "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            audio = response.read()
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:200]
        except Exception:  # noqa: BLE001
            pass
        return {"ok": False, "status": "error", "reason": f"http_{exc.code}", "error": detail}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": "error", "reason": "request_failed", "error": str(exc)[:200]}
    if len(audio) < 2000:
        return {"ok": False, "status": "error", "reason": "empty_audio",
                "bytes": len(audio)}
    target = Path(out_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(audio)
    return {"ok": True, "status": "ok", "path": str(target), "bytes": len(audio),
            "voice_id": voice, "model_id": model, "chars": len(text)}


def _mix_narration(beat: Path, voice: Path, out: Path, duration: float,
                   voice_gain: float = 1.0, beat_gain: float = 0.30) -> Path | None:
    """나레이션 + 비트를 한 트랙으로 믹스한다. 나레이션이 길면 최대 1.4배까지 당긴다."""
    ff = ffmpeg_path()
    probe = probe_media(voice)
    voice_dur = float(probe.get("duration") or 0.0)
    tempo = 1.0
    if voice_dur > duration - 0.25:
        tempo = min(1.4, voice_dur / max(0.5, duration - 0.35))
    voice_filter = f"[1:a]atempo={tempo:.3f},volume={voice_gain:.2f}[v]" if tempo > 1.01 else \
        f"[1:a]volume={voice_gain:.2f}[v]"
    filt = (f"[0:a]volume={beat_gain:.2f}[b];{voice_filter};"
            "[b][v]amix=inputs=2:duration=first:dropout_transition=0,alimiter=limit=0.95[out]")
    cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(beat),
           "-i", str(voice), "-filter_complex", filt, "-map", "[out]",
           "-t", f"{duration:.2f}", "-ar", "44100", "-ac", "2", str(out)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not out.exists():
        return None
    return out


def generate_reels_video(out_path: str | Path, script: dict | None = None,
                         market_data: dict | None = None, *,
                         date: date | None = None,
                         assets_dir: str | Path | None = None,
                         size: tuple[int, int] = REELS_SIZE,
                         fps: int = REELS_FPS,
                         duration: float = REELS_DURATION,
                         audio: bool = True,
                         generate_images: bool = True,
                         giphy: bool = True,
                         use_memes: bool = True,
                         panel_fetch: bool = True,
                         voice: bool = True,
                         bgm: bool = True,
                         recent_bgm: Sequence[str] | None = None,
                         thumbnail_path: str | Path | None = None,
                         crf: int = 20) -> dict:
    """1080x1920 H.264+AAC MP4 를 실제로 만든다. 반환값에 경로·규격·썸네일이 들어 있다.

    씬 소스 우선순위: 실제 지표 패널 → GIPHY 움직이는 밈 → assets/memes/ 정지 밈 → AI 이미지 → 추상 배경.
    음성은 `ELEVENLABS_API_KEY` 가 있으면 나레이션을 깔고, 없으면 합성 비트만 쓴다.
    """
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    script = script or build_reels_script(date, market_data, duration)
    duration = float(script.get("duration") or duration)
    punch_at = 0.0
    report: dict = {}
    media: list[dict] = []

    # ① GIPHY 움직이는 밈
    if giphy:
        try:
            media = _giphy_sources(script, allow_fetch=True, report=report)
        except Exception as exc:  # noqa: BLE001
            report.setdefault("errors", []).append(f"giphy: {exc}")
            media = []
    if len(media) != len(script.get("scenes") or []):
        fixed = [{"kind": "", "source": "none"} for _ in script.get("scenes") or []]
        for i, item in enumerate(media[:len(fixed)]):
            if item.get("kind"):
                fixed[i] = item
        media = fixed

    # ①-2 실제 지표 패널 — 가운데 컷은 지금 숫자(가격·변동률·공포탐욕·김프)로 그린다.
    #    (정적 요약 카드 PNG 는 쓰지 않는다 — 사용자 지적: "정적 요약 카드를 그대로 인용하지 마라")
    for i, scene in enumerate(script.get("scenes") or []):
        spec = scene.get("panel") or {}
        if not scene.get("panel_path") and spec:
            built = indicator_scene(
                market_data or script.get("market") or {}, insight=spec.get("insight"),
                headline=str(spec.get("headline") or ""),
                caption=str(spec.get("caption") or scene.get("caption") or ""),
                out_dir=Path(assets_dir) / "panels" if assets_dir else None,
                stem=f"panel_{script.get('date')}_{script.get('template_id')}_{i}",
                fetch=panel_fetch)
            if built:
                scene.update(built)
                scene["caption"] = str(scene.get("caption") or built.get("panel_caption") or "")[:24]
                report.setdefault("panels", []).append(built["panel_path"])
        panel_path = Path(str(scene.get("panel_path") or ""))
        if panel_path.is_file():
            media[i] = {"kind": "image", "source": "indicator", "path": str(panel_path),
                        "fit": "panel"}

    # ② 정지 밈 / ③ AI 이미지 / ④ 추상 배경
    for i, scene in enumerate(script.get("scenes") or []):
        if media[i].get("kind"):
            continue
        meme_path = Path(str(scene.get("meme_path") or ""))
        if use_memes and meme_path.is_file():
            media[i] = {"kind": "image", "source": "meme", "path": str(meme_path),
                        "fit": scene.get("meme_fit") or "cover", "meme_id": scene.get("meme_id")}
            continue
        if generate_images and str(scene.get("prompt") or "").strip():
            path, source, model = _generate_scene_image(script, i, scene, Path(assets_dir) if assets_dir else None, report)
            if model and model not in report.setdefault("models", []):
                report["models"].append(model)
            if path.is_file() and path.stat().st_size > 20_000:
                media[i] = {"kind": "image", "source": source, "path": str(path), "fit": "cover"}
                continue
        fallback = Path(tempfile.mkdtemp(prefix="sns-shot-")) / f"{i}.png"
        try:
            import meme_library

            cards = meme_library.ensure_fallback()
            fallback = Path(cards[i % len(cards)].path)
        except Exception:  # noqa: BLE001
            _abstract_backdrop(fallback, index=i)
        media[i] = {"kind": "image", "source": "fallback", "path": str(fallback), "fit": "cover"}

    sources = [_MediaSource(item, scene) for item, scene in zip(media, script.get("scenes") or [])]
    if not all(src.ready for src in sources):
        blank = []
        for i, src in enumerate(sources):
            if src.ready:
                blank.append(src)
                continue
            path = Path(tempfile.mkdtemp(prefix="sns-shot-")) / f"{i}.png"
            _abstract_backdrop(path, index=i)
            blank.append(_MediaSource({"kind": "image", "path": str(path), "fit": "cover"}))
        sources = blank
    script["media"] = media

    fonts = {"bold": _font(64), "base": _font(48)}
    total_frames = max(1, int(round(duration * fps)))
    thumb_frame = int(round(min(duration - 0.2, max(0.5, duration * 0.35)) * fps))
    thumbnail_path = Path(thumbnail_path) if thumbnail_path else out_path.with_name(out_path.stem + "_thumb.png")
    wav_path: Path | None = None
    voice_info: dict = {"ok": False, "status": "off", "reason": "disabled" if not voice else "no_api_key"}
    bgm_info: dict = {"source": "off", "track": "", "start": 0.0, "reason": "disabled"}
    code, stderr = 0, ""
    with tempfile.TemporaryDirectory(prefix="sns-reels-") as tmp:
        if audio:
            # 실제 BGM 라이브러리(assets/bgm/*.mp3)를 프리셋·최근 사용 회피로 돌려 쓴다.
            # 파일이 없거나 ffmpeg 변환이 실패하면 _synthesize_beat() 로 폴백한다.
            recent = [str(x) for x in (recent_bgm or ())]
            bgm_seed = "|".join((str(script.get("date") or ""),
                                 str(script.get("template_id") or ""),
                                 "/".join(recent)))
            wav_path, bgm_info = build_reel_audio(
                tmp, duration, preset=str(script.get("audio_preset") or "trap"),
                punch_at=punch_at, recent=recent, seed=bgm_seed,
                tags=script.get("bgm_tags") or (), bgm=bgm,
                weights=script.get("bgm_weights") or None)
            # 일레븐랩스 키가 있으면 실제 나레이션을 깔고 비트는 낮게 믹스한다.
            if voice and elevenlabs_key() and elevenlabs_voice_text_enabled():
                text = narration_text(script)
                spoken = elevenlabs_voice(text, Path(tmp) / "voice.mp3")
                voice_info = spoken
                if spoken.get("ok"):
                    mixed = _mix_narration(Path(tmp) / "beat.wav", Path(spoken["path"]),
                                           Path(tmp) / "mix.wav", duration)
                    if mixed is not None:
                        wav_path = mixed
                    else:
                        voice_info = {**spoken, "status": "mix_failed", "ok": False}
                        print("[sns_studio] 나레이션 믹스 실패 — 비트만 사용", file=sys.stderr)
        cmd = [ffmpeg_path(), "-y", "-hide_banner", "-loglevel", "error",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}",
               "-r", str(fps), "-i", "pipe:0"]
        if wav_path:
            cmd += ["-i", str(wav_path)]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
                "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.2",
                "-movflags", "+faststart", "-g", str(max(15, fps)), "-tune", "zerolatency"]
        if wav_path:
            cmd += ["-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2"]
        cmd += ["-shortest", str(out_path)]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE)
        assert proc.stdin is not None
        try:
            for i in range(total_frames):
                t = i / fps
                frame = _render_frame(t, script, sources, duration, size, fonts, punch_at=punch_at)
                if i == thumb_frame:
                    frame.save(thumbnail_path)
                proc.stdin.write(frame.tobytes())
        finally:
            proc.stdin.close()
            stderr = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
            code = proc.wait()
    if code != 0:
        raise RuntimeError(f"ffmpeg 렌더 실패 (exit {code}): {stderr[-800:]}")
    if not thumbnail_path.exists():
        extract_frame(out_path, min(max(0.5, duration * 0.35), duration - 0.2), thumbnail_path)
    info = probe_media(out_path)
    levels = audio_levels(out_path)
    sources_used = [m.get("source") for m in media]
    info.update({
        "thumbnail": str(thumbnail_path),
        "duration_target": duration,
        "fps_target": fps,
        "audio": bool(wav_path),
        "audio_levels": levels,
        "audio_ok": bool(levels.get("max_db", -999) > -40) if audio else False,
        "bgm": bgm_info,
        "bgm_track": str(bgm_info.get("track") or ""),
        "voice": voice_info,
        "image_source": ("indicator" if "indicator" in sources_used else
                         "insight" if "insight" in sources_used else
                         "giphy" if "giphy" in sources_used else
                         next((s for s in sources_used if s in ("meme", "cli", "gemini_api")),
                              "fallback")),
        "scene_sources": sources_used,
        "image_models": report.get("models") or [],
        "image_errors": (report.get("errors") or [])[-6:],
        "giphy_ids": [m.get("giphy_id") for m in media if m.get("giphy_id")],
        "giphy_queries": [m.get("giphy_query") for m in media if m.get("giphy_query")],
        "meme_ids": [m.get("meme_id") for m in media if m.get("meme_id")],
        "insight_id": script.get("insight_id"),
        "charts": report.get("charts") or [],
        "panels": report.get("panels") or [],
        "template_id": script.get("template_id"),
        "layout": {k: v for k, v in reels_layout(size).items() if v is not None},
        "script": {k: script.get(k) for k in ("date", "template_id", "hook", "title_lines",
                                               "audio_preset", "caption")},
    })
    if not info.get("audio_codec") and audio and levels.get("max_db", 0) > -40:
        info["audio_note"] = "aac 트랙 없음 — ffmpeg 오디오 매핑 확인 필요"
    return info


# --------------------------------------------------------------------------- 시장 데이터
def market_snapshot(source: str = "live") -> dict:
    """CLI·엔드포인트용 지표 묶음. live 실패 시 data/market_cache.json 으로 내려간다."""
    import collector

    payload: dict = {}
    if source == "live":
        try:
            payload = collector.collect_market()
        except Exception:  # noqa: BLE001
            payload = {}
    if not payload:
        for path in (config.DATA_DIR / "market_cache.json", config.BASE_DIR / "data" / "market_cache.json"):
            if path.exists():
                try:
                    payload = json.loads(path.read_text(encoding="utf-8"))
                    break
                except json.JSONDecodeError:
                    continue
    # 공식 일정·최근 속보를 함께 붙인다 (쓰레드 3줄·D-day·체크리스트용)
    calendar = config.load_calendar()
    payload = dict(payload)
    payload["events"] = calendar.get("events") or []
    try:
        import db

        with db.session() as conn:
            posts = db.list_posts(conn, limit=12)
        payload["posts"] = posts
        payload["fng_history"], payload["btc_history"] = history_from_posts(posts)
    except Exception:  # noqa: BLE001
        payload.setdefault("posts", [])
    return payload


def history_from_posts(posts: Sequence[dict]) -> tuple[list[float], list[float]]:
    """최근 글 제목/요약에서 공포탐욕지수와 비트 원화가를 시계열로 뽑는다."""
    fng: list[tuple[str, float]] = []
    btc: list[tuple[str, float]] = []
    for post in posts:
        stamp = str(post.get("published_at") or post.get("created_at") or "")
        texts = " ".join(str(x) for x in post.get("summary_lines") or []) + " " + str(post.get("title") or "")
        m = re.search(r"공포탐욕지수\s*(\d+)", texts)
        if m and stamp:
            fng.append((stamp, float(m.group(1))))
        m = re.search(r"BTC(?:/KRW)?\s*(?:가격|현재가)?\s*([\d,]{7,})\s*원", texts)
        if m and stamp:
            btc.append((stamp, float(m.group(1).replace(",", ""))))
    fng.sort(key=lambda x: x[0])
    btc.sort(key=lambda x: x[0])
    return [v for _, v in fng], [v for _, v in btc]


# --------------------------------------------------------------------------- CLI
def _build_bundle(args) -> dict:
    payload = market_snapshot(args.market)
    if args.market_file:
        payload = json.loads(Path(args.market_file).read_text(encoding="utf-8"))
        payload["events"] = config.load_calendar().get("events") or []
    if args.fng_history:
        payload["fng_history"] = [float(x) for x in args.fng_history.split(",") if x.strip()]
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="클레어덱스 SNS 스튜디오 (쓰레드·릴스)")
    parser.add_argument("command", choices=("threads", "reels", "week"))
    parser.add_argument("--date", default=None, help="YYYY-MM-DD (기본: 오늘 KST)")
    parser.add_argument("--market", default="live", choices=("live", "cache"))
    parser.add_argument("--market-file", default=None, help="지표 JSON 파일을 직접 지정")
    parser.add_argument("--fng-history", default=None, help="공포탐욕 이력 (예: 12,10,11,19)")
    parser.add_argument("--out", default=None, help="릴스 MP4 저장 경로")
    parser.add_argument("--thumb", default=None, help="썸네일 PNG 저장 경로")
    parser.add_argument("--no-images", action="store_true", help="이미지 생성 건너뛰기 (기존 컷 재사용)")
    parser.add_argument("--no-audio", action="store_true", help="오디오 트랙 없이 렌더")
    parser.add_argument("--duration", type=float, default=REELS_DURATION)
    parser.add_argument("--template", default=None, help="릴스 템플릿 id 강제 지정")
    parser.add_argument("--no-giphy", action="store_true", help="GIPHY 클립 없이 (정지 밈/AI)")
    parser.add_argument("--recent-template", action="append", default=[],
                        help="최근 쓴 템플릿 id (여러 번 지정) — 로테이션 미리보기")
    parser.add_argument("--json", action="store_true", help="결과 JSON 만 출력")
    args = parser.parse_args(argv)

    day = date.fromisoformat(args.date) if args.date else config.now_kst().date()
    payload = _build_bundle(args)

    if args.command == "threads":
        post = generate_threads_post(day, payload)
        if args.json:
            print(json.dumps(post, ensure_ascii=False, indent=2))
        else:
            print(f"[{post['date']} {post['weekday']}] {post['format_name']} ({post['char_count']}자)\n")
            print(post["text"])
        return 0

    if args.command == "week":
        week = generate_threads_week(day, payload)
        if args.json:
            print(json.dumps(week, ensure_ascii=False, indent=2))
        else:
            for post in week:
                print(f"[{post['date']} {post['weekday']}] {post['format_name']}")
                print(post["text"])
                print("-" * 60)
        return 0

    out_path = Path(args.out) if args.out else Path(config.DATA_DIR) / f"claredex_reels_{day:%Y%m%d}.mp4"
    script = build_reels_script(day, payload, template_id=args.template,
                                recent_templates=args.recent_template or None)
    info = generate_reels_video(out_path, script=script, market_data=payload, date=day,
                                generate_images=not args.no_images, audio=not args.no_audio,
                                giphy=not args.no_giphy, duration=args.duration,
                                thumbnail_path=args.thumb)
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2, default=str))
    else:
        print(f"MP4  : {info['path']}")
        print(f"썸네일: {info['thumbnail']}")
        print(f"규격  : {info.get('width')}x{info.get('height')} · {info.get('video_codec')} · "
              f"{info.get('audio_codec') or '무음'} · {info.get('duration', 0):.2f}s · "
              f"{info['size_bytes'] / 1024 / 1024:.1f}MB")
        print(f"템플릿: {info.get('template_id')} · 씬 {', '.join(info.get('scene_sources') or [])}")
        print(f"오디오: {info.get('audio_codec') or '없음'} "
              f"{(info.get('audio_levels') or {}).get('max_db', '-')}dB")
        print("\n" + info["script"]["caption"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
