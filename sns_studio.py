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
import utm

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

# 인스타 릴스 세이프존 (1080x1920 기준 비율)
REELS_TOP_BAND = 0.275        # 상단 검은 여백 = 화면의 27.5% (528px) — 후킹 3줄 + 펀치 여유
REELS_TOP_SAFE = 0.135        # 인스타 상단 프로필/오디오 바가 덮는 높이 (259px)
REELS_TOP_GAP = 0.015         # 후킹과 사각 씬 사이 최소 여백
REELS_BOTTOM_SAFE = 0.10      # 인스타 하단 UI 바가 덮는 높이 (192px)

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
    # 유입 채널을 어드민에서 구분할 수 있게 우리 주소에 utm_source 를 붙여 남긴다.
    if not any(utm.is_site_url(str(x)) for x in lines):
        lines = lines + ["", utm.site_link("threads")]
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
# --------------------------------------------------------------------------- 릴스 기획
# 한 편 = 밈 3컷 + 한국어 POV 라벨 + 실시간 지표 펀치라인.
# 요일 하나로 고정하던 예전 방식(같은 날 3편이 전부 동일)을 버리고, 15개 템플릿을
# 맥락(시장 상태·이슈) + 로테이션으로 고른다. 후킹은 전부 2줄 이하.
REELS_TEMPLATES: tuple[dict[str, Any], ...] = (
    {
        "id": "bathroom_3sec",
        "name": "회사 화장실 3초",
        "tags": ("office", "phone", "awkward"),
        "hook": ("회사 화장실에서", "3초만 차트 보는 사람:"),
        "scenes": (
            {"meme_ids": ("monkey_puppet", "two_guys_bus"), "tags": ("office", "awkward"),
             "caption": "3초만 보기로 했는데",
             "labels": (("나", "bl"),),
             "prompt": "cinematic still, Korean office worker alone in a bright restroom staring at "
                       "a phone, harsh fluorescent light, tense face, film grain, no text"},
            {"meme_ids": ("cmon_do_something", "this_is_fine"), "tags": ("chart", "flat"),
             "caption": "빨간불",
             "labels": (("내 계좌", "br"),),
             "prompt": "macro shot of a phone screen with a red descending candlestick chart "
                       "reflected in tired eyes, dark hallway, cinematic, no text"},
            {"meme_ids": ("harold", "boardroom"), "tags": ("office", "smile"),
             "caption": "다시 자리로",
             "labels": (("표정 관리", "tr"),),
             "prompt": "cinematic still of a man back at his desk, phone face down, staring blankly "
                       "at a monitor, blurred office background, no text"},
        ),
    },
    {
        "id": "loss_cut_30min",
        "name": "손절 버튼 30분",
        "tags": ("panic", "choice", "loss"),
        "hook": ("손절 버튼 위에서", "30분째 고민 중:"),
        "scenes": (
            {"meme_ids": ("two_buttons", "change_my_mind"), "tags": ("choice", "panic"),
             "caption": "누르면 끝인데",
             "labels": (("손절", "tl"), ("존버", "tr")),
             "prompt": "extreme close-up of a thumb hovering over a phone screen in a dark room, "
                       "cyan screen light, cinematic macro, film grain, no text"},
            {"meme_ids": ("panik_kalm", "monkey_puppet"), "tags": ("panic", "relief"),
             "caption": "결국 안 누름",
             "labels": (("나", "br"),),
             "prompt": "cinematic still, young Korean woman on a bed at night staring at a phone "
                       "showing a red chart, soft window light, film grain, no text"},
            {"meme_ids": ("sad_pablo", "cmon_do_something"), "tags": ("sad", "night"),
             "caption": "커피만 세 잔째",
             "labels": (("새벽 3시", "tl"),),
             "prompt": "cinematic shot of an iced americano with condensation next to a phone on a "
                       "desk, dim night light, bokeh, no text"},
        ),
    },
    {
        "id": "short_squeeze",
        "name": "숏 쳤는데 또 오름",
        "tags": ("shock", "short", "pump"),
        "hook": ("숏 쳤는데", "또 오르는 걸 본 사람:"),
        "scenes": (
            {"meme_ids": ("cmon_do_something", "waiting_skeleton"), "tags": ("wait", "chart"),
             "caption": "안 오를 줄 알았는데",
             "labels": (("숏", "tr"),),
             "prompt": "cinematic still of a man walking on a city street at night staring at his "
                       "phone, neon reflections, motion blur, film grain, no text"},
            {"meme_ids": ("surprised_pikachu", "scooby_mask"), "tags": ("shock", "surprise"),
             "caption": "표정 관리 실패",
             "labels": (("나", "bl"),),
             "prompt": "close-up of eyes widening slightly, phone glow, dark room, cinematic, no text"},
            {"meme_ids": ("woman_yelling_cat", "absolute_cinema"), "tags": ("fight", "panic"),
             "caption": "여기서 또 고민",
             "labels": (("롱", "tl"), ("숏", "tr")),
             "prompt": "cinematic rooftop shot at night, man sitting alone with phone, city lights "
                       "behind, cold blue tone, no text"},
        ),
    },
    {
        "id": "fear_buy",
        "name": "공포탐욕 12 매수",
        "tags": ("fear", "buy", "fng"),
        "hook": ("공포탐욕 12에서", "매수 버튼 앞에 선 나:"),
        "scenes": (
            {"meme_ids": ("sad_pablo", "waiting_skeleton"), "tags": ("sad", "wait"),
             "caption": "무서운데 사야 한다면",
             "labels": (("공포탐욕 12", "tl"),),
             "prompt": "cinematic still, exhausted young Korean person alone in a dark room at 3am, "
                       "face lit only by phone screen, red chart reflection, film grain, no text"},
            {"meme_ids": ("roll_safe", "expanding_brain"), "tags": ("smart", "logic"),
             "caption": "남들 팔 때가 기회라는데",
             "labels": (("나", "br"),),
             "prompt": "close-up of a hand tapping a phone screen with a fear and greed gauge, dark "
                       "room, dim gold light, cinematic, no text"},
            {"meme_ids": ("this_is_fine", "marked_safe"), "tags": ("deadpan", "fire"),
             "caption": "일단 절반만",
             "labels": (("내 계좌", "bl"),),
             "prompt": "cinematic wide shot of a dark apartment at night, single screen glowing, "
                       "silhouette on a sofa, no text"},
        ),
    },
    {
        "id": "kimp_spike",
        "name": "김프 벌어졌을 때",
        "tags": ("kimp", "greed", "arbitrage"),
        "hook": ("김프 벌어졌다는 말 듣고", "계좌 여는 사람:"),
        "scenes": (
            {"meme_ids": ("distracted_boyfriend", "left_exit"), "tags": ("temptation", "alt"),
             "caption": "비트는 안 보임",
             "labels": (("나", "tl"), ("김프", "tc"), ("비트", "tr")),
             "prompt": "cinematic still of a man on a city street turning his head, phone with a "
                       "green chart in hand, golden hour, film grain, no text"},
            {"meme_ids": ("left_exit", "epic_handshake"), "tags": ("exit", "switch"),
             "caption": "환전부터 찾음",
             "labels": (("원화", "tl"), ("김프", "tr")),
             "prompt": "close-up of hands holding a phone with a trading app showing a premium "
                       "percentage, dark room, cyan glow, no text"},
            {"meme_ids": ("drake", "absolute_cinema"), "tags": ("choice", "greed"),
             "caption": "결론: 이미 늦음",
             "labels": (("김프", "br"),),
             "prompt": "cinematic shot of a bank ATM at night, blue glow, a hand holding a card, "
                       "film grain, no text"},
        ),
    },
    {
        "id": "fed_night",
        "name": "FOMC 밤",
        "tags": ("macro", "fed", "night"),
        "hook": ("FOMC 밤,", "알람 맞춰놓고 잔 사람:"),
        "scenes": (
            {"meme_ids": ("boardroom", "harold"), "tags": ("office", "meeting"),
             "caption": "회의는 왜 밤에 하냐면",
             "labels": (("나", "bl"),),
             "prompt": "cinematic still of a man sitting at a desk on a Sunday night, laptop "
                       "showing a calendar, warm lamp, film grain, no text"},
            {"meme_ids": ("sad_pablo", "waiting_skeleton"), "tags": ("sad", "wait"),
             "caption": "3시에 깼는데",
             "labels": (("새벽 3시", "tl"),),
             "prompt": "close-up of a phone alarm set to 3:00 AM on a bedside table, dark room, "
                       "soft screen glow, cinematic, no text"},
            {"meme_ids": ("this_is_fine", "panik_kalm"), "tags": ("deadpan", "panic"),
             "caption": "결론: 그냥 잠",
             "labels": (("금리", "tr"),),
             "prompt": "cinematic wide shot of a dark apartment at night, single phone glowing on "
                       "a bed, silhouette under a blanket, no text"},
        ),
    },
    {
        "id": "monday_open",
        "name": "월요일 9시",
        "tags": ("office", "open", "monday"),
        "hook": ("월요일 9시,", "회의 중에 폰 보는 나:"),
        "scenes": (
            {"meme_ids": ("boardroom", "two_guys_bus"), "tags": ("office", "meeting"),
             "caption": "발표는 남이 하는 중",
             "labels": (("회의", "tl"), ("나", "br")),
             "prompt": "cinematic still of a Korean office meeting room, projector light, one man "
                       "glancing at his phone under the table, film grain, no text"},
            {"meme_ids": ("monkey_puppet", "harold"), "tags": ("awkward", "office"),
             "caption": "고개만 끄덕임",
             "labels": (("내 폰", "bl"),),
             "prompt": "macro shot of a phone hidden under a meeting table, green candles on "
                       "screen, dark suit sleeve, cinematic, no text"},
            {"meme_ids": ("cmon_do_something", "harold"), "tags": ("flat", "chart"),
             "caption": "9시에 뭐가 되겠어",
             "labels": (("9시", "tr"),),
             "prompt": "cinematic wide shot of an open-plan office at 9am, cold blue light, one "
                       "screen glowing with a chart, no text"},
        ),
    },
    {
        "id": "weekend_rest",
        "name": "주말에도 차트",
        "tags": ("weekend", "night", "phone"),
        "hook": ("주말인데", "차트는 안 쉬는 사람:"),
        "scenes": (
            {"meme_ids": ("this_is_fine", "marked_safe"), "tags": ("deadpan", "weekend"),
             "caption": "시장은 쉬는데",
             "labels": (("나", "bl"),),
             "prompt": "cinematic still, man in a dim living room on a Saturday afternoon, phone "
                       "in hand, TV glow, film grain, no text"},
            {"meme_ids": ("cmon_do_something", "waiting_skeleton"), "tags": ("wait", "flat"),
             "caption": "나는 안 쉼",
             "labels": (("차트", "tr"),),
             "prompt": "close-up of a phone displaying a flat chart on a weekend, thumb scrolling, "
                       "dark, cinematic, no text"},
            {"meme_ids": ("sad_pablo", "two_guys_bus"), "tags": ("sad", "friends"),
             "caption": "친구는 자는 중",
             "labels": (("친구", "tl"), ("나", "br")),
             "prompt": "cinematic shot of friends laughing at a table while one person glances at "
                       "his phone, warm afternoon light, film grain, no text"},
        ),
    },
    {
        "id": "alt_rotation",
        "name": "알트만 오를 때",
        "tags": ("alt", "rotation", "greed"),
        "hook": ("비트는 안 오르는데", "알트만 오를 때:"),
        "scenes": (
            {"meme_ids": ("left_exit", "distracted_boyfriend"), "tags": ("switch", "alt"),
             "caption": "마음이 흔들림",
             "labels": (("비트", "tl"), ("알트", "tr")),
             "prompt": "cinematic still of a highway exit sign at dusk, car headlights, one car "
                       "swerving, film grain, no text"},
            {"meme_ids": ("epic_handshake", "spiderman_pointing"), "tags": ("same", "agree"),
             "caption": "어제 산 놈이 제일 셈",
             "labels": (("내 알트", "tl"), ("남의 알트", "tr")),
             "prompt": "close-up of two phones side by side on a desk, one green chart one red, "
                       "warm desk lamp, cinematic, no text"},
            {"meme_ids": ("drake", "change_my_mind"), "tags": ("choice", "no"),
             "caption": "결론: 이미 늦음",
             "labels": (("갈아타기", "br"),),
             "prompt": "cinematic shot of a dark trading desk at night, multiple monitors with "
                       "altcoin charts, teal glow, no text"},
        ),
    },
    {
        "id": "zen_hold",
        "name": "존버 3년차",
        "tags": ("hold", "deadpan", "long"),
        "hook": ("3년 존버 선언한 사람의", "하루:"),
        "scenes": (
            {"meme_ids": ("roll_safe", "expanding_brain"), "tags": ("smart", "logic"),
             "caption": "차트를 안 보면 안 빠짐",
             "labels": (("존버", "br"),),
             "prompt": "cinematic still of a man calmly making coffee in a sunlit kitchen, phone "
                       "face down on the counter, film grain, no text"},
            {"meme_ids": ("this_is_fine", "waiting_skeleton"), "tags": ("deadpan", "fire"),
             "caption": "오늘도 안 봄",
             "labels": (("내 계좌", "bl"),),
             "prompt": "cinematic wide shot of a person reading a book on a sofa while a phone "
                       "glows face down on the table, warm evening light, no text"},
            {"meme_ids": ("waiting_skeleton", "sad_pablo"), "tags": ("wait", "long"),
             "caption": "3년째 같은 자리",
             "labels": (("3년", "tl"),),
             "prompt": "cinematic shot of a dusty laptop on a windowsill, morning light, plant "
                       "leaves, film grain, no text"},
        ),
    },
    {
        "id": "breaking_8k",
        "name": "8-K 뜬 날",
        "tags": ("shock", "news", "breaking"),
        "hook": ("장 마감 후 8-K 뜬 날", "알림 본 나:"),
        "scenes": (
            {"meme_ids": ("surprised_pikachu", "scooby_mask"), "tags": ("shock", "surprise"),
             "caption": "이 시간에?",
             "labels": (("8-K", "tr"),),
             "prompt": "cinematic still of a phone lighting up with a breaking news alert on a "
                       "night desk, blue glow, film grain, no text"},
            {"meme_ids": ("scooby_mask", "change_my_mind"), "tags": ("reveal", "truth"),
             "caption": "열어보니 별거 아님",
             "labels": (("속보", "tl"),),
             "prompt": "macro shot of a news article on a phone screen, red headline bar, thumb "
                       "scrolling, dark room, cinematic, no text"},
            {"meme_ids": ("absolute_cinema", "sad_pablo"), "tags": ("praise", "sad"),
             "caption": "그래도 또 산다",
             "labels": (("나", "br"),),
             "prompt": "cinematic shot of a man leaning back in a chair staring at a ceiling, "
                       "single monitor glow, film grain, no text"},
        ),
    },
    {
        "id": "subway_chart",
        "name": "지하철 한 정거장",
        "tags": ("subway", "phone", "commute"),
        "hook": ("지하철에서", "한 정거장만 보려던 사람:"),
        "scenes": (
            {"meme_ids": ("two_guys_bus", "monkey_puppet"), "tags": ("subway", "people"),
             "caption": "내릴 역을 지나침",
             "labels": (("나", "bl"),),
             "prompt": "cinematic still inside a Korean subway car, commuters, one man staring at "
                       "his phone, fluorescent light, film grain, no text"},
            {"meme_ids": ("monkey_puppet", "harold"), "tags": ("awkward", "phone"),
             "caption": "옆 사람도 같은 화면",
             "labels": (("옆 사람", "tl"), ("나", "br")),
             "prompt": "close-up of a hand gripping a subway pole while holding a phone with a "
                       "red chart, motion blur, cinematic, no text"},
            {"meme_ids": ("cmon_do_something", "waiting_skeleton"), "tags": ("flat", "wait"),
             "caption": "결국 다음 역에서 내림",
             "labels": (("한 정거장", "tr"),),
             "prompt": "cinematic shot of a subway platform at night, train lights, a man standing "
                       "still looking at his phone, no text"},
        ),
    },
    {
        "id": "convenience_money",
        "name": "편의점 ATM",
        "tags": ("money", "buy", "night"),
        "hook": ("편의점 ATM 앞에서", "생각나는 그 숫자:"),
        "scenes": (
            {"meme_ids": ("drake", "two_buttons"), "tags": ("choice", "money"),
             "caption": "지금 사면 더 오를까",
             "labels": (("추가 매수", "tl"),),
             "prompt": "cinematic still of a convenience store ATM at night, blue light, a hand "
                       "holding a card, film grain, no text"},
            {"meme_ids": ("change_my_mind", "boardroom"), "tags": ("opinion", "debate"),
             "caption": "이미 세 번 왔다",
             "labels": (("세 번째", "br"),),
             "prompt": "close-up of a receipt printing out of an ATM, dim store light, cinematic "
                       "macro, no text"},
            {"meme_ids": ("sad_pablo", "marked_safe"), "tags": ("sad", "regret"),
             "caption": "결국 라면만 삼",
             "labels": (("라면", "bl"),),
             "prompt": "cinematic shot of a convenience store shelf at night, instant noodles, "
                       "fluorescent light, film grain, no text"},
        ),
    },
    {
        "id": "account_night",
        "name": "새벽 3시 계좌",
        "tags": ("night", "sad", "account"),
        "hook": ("새벽 3시,", "계좌 다시 여는 사람:"),
        "scenes": (
            {"meme_ids": ("sad_pablo", "waiting_skeleton"), "tags": ("sad", "night"),
             "caption": "안 열어도 아는데",
             "labels": (("3시", "tl"),),
             "prompt": "cinematic still, exhausted man lying in bed holding a phone above his "
                       "face, screen light, film grain, no text"},
            {"meme_ids": ("surprised_pikachu", "monkey_puppet"), "tags": ("shock", "phone"),
             "caption": "숫자가 낯설다",
             "labels": (("내 계좌", "br"),),
             "prompt": "extreme close-up of a phone screen with a portfolio balance, thumb "
                       "hovering, dark room, cinematic, no text"},
            {"meme_ids": ("this_is_fine", "roll_safe"), "tags": ("deadpan", "calm"),
             "caption": "닫고 다시 잠",
             "labels": (("나", "bl"),),
             "prompt": "cinematic wide shot of a dark bedroom at 3am, phone screen going dark, "
                       "silhouette rolling over, no text"},
        ),
    },
    {
        "id": "profit_friends",
        "name": "수익 난 사람 말",
        "tags": ("profit", "debate", "friends"),
        "hook": ("수익 난 사람 말은", "다 맞아 보인다:"),
        "scenes": (
            {"meme_ids": ("change_my_mind", "woman_yelling_cat"), "tags": ("debate", "fight"),
             "caption": "그때 그거 샀으면",
             "labels": (("친구", "tl"), ("나", "tr")),
             "prompt": "cinematic still of two friends at a cafe table, one showing a phone "
                       "chart, warm afternoon light, film grain, no text"},
            {"meme_ids": ("two_guys_bus", "epic_handshake"), "tags": ("friends", "two"),
             "caption": "나는 왜 안 샀지",
             "labels": (("수익", "bl"), ("나", "br")),
             "prompt": "close-up of two hands holding phones side by side, one green chart, warm "
                       "cafe light, cinematic, no text"},
            {"meme_ids": ("woman_yelling_cat", "sad_pablo"), "tags": ("fight", "sad"),
             "caption": "결론: 다음엔 나도",
             "labels": (("다음", "bc"),),
             "prompt": "cinematic shot of a man alone in a cafe after friends left, phone glowing, "
                       "evening window light, no text"},
        ),
    },
)


def template_ids() -> list[str]:
    return [str(t["id"]) for t in REELS_TEMPLATES]


def template_by_id(template_id: str | None) -> dict | None:
    for tpl in REELS_TEMPLATES:
        if tpl["id"] == template_id:
            return tpl
    return None


def _market_context(m: dict, context: Iterable[str] | None = None) -> set[str]:
    """시장 상태 + 이슈 문구 → 템플릿 태그 매칭용 맥락 태그."""
    tags = {str(t).lower() for t in (context or ())}
    fng = m.get("fng")
    if fng is not None:
        if fng <= 25:
            tags.update({"fear", "fng"})
        elif fng >= 75:
            tags.update({"greed"})
    kimp = m.get("kimp_pct")
    if kimp is not None and abs(float(kimp)) >= 2.0:
        tags.add("kimp")
    delta = m.get("btc_delta_pct")
    if delta is not None:
        if float(delta) <= -2.0:
            tags.update({"loss", "shock", "dump"})
        elif float(delta) >= 2.0:
            tags.update({"pump", "shock"})
    if m.get("long_pct") is not None and float(m["long_pct"]) >= 65:
        tags.update({"panic", "long"})
    return tags


def select_template(day: date, market_data: dict | None = None, *,
                    template_id: str | None = None,
                    recent: Sequence[str] | None = None,
                    context: Iterable[str] | None = None,
                    seed: str | None = None) -> dict:
    """맥락 점수 + 최근 사용 회피 + 날짜 로테이션으로 템플릿 하나를 고른다."""
    if template_id:
        found = template_by_id(template_id)
        if found:
            return found
    m = normalize_market(market_data)
    ctx = _market_context(m, context)
    recent_ids = [str(x) for x in (recent or [])]
    recent_set = set(recent_ids)

    def score(tpl: dict) -> tuple[float, int]:
        overlap = len({t.lower() for t in tpl.get("tags") or ()} & ctx)
        base = 1.4 * overlap
        # 최근에 쓴 템플릿은 강하게 밀어낸다 (최근일수록 더)
        penalty = 0.0
        for depth, used in enumerate(reversed(recent_ids)):
            if used == tpl["id"]:
                penalty += 6.0 + depth * 0.5
        return (base - penalty, 0)

    scored = [(tpl, score(tpl)[0]) for tpl in REELS_TEMPLATES]
    fresh = [item for item in scored if item[0]["id"] not in recent_set]
    pool = fresh or scored
    best = max(s for _, s in pool)
    top = [tpl for tpl, s in pool if s >= best - 0.2]
    digest = hashlib.sha1(
        f"{day.isoformat()}|{len(recent_ids)}|{seed or ''}|{','.join(sorted(ctx))}".encode("utf-8")
    ).digest()
    return top[int(digest[0]) % len(top)]


def _punch_lines(m: dict) -> tuple[str, str]:
    """하단 실시간 데이터 반전 펀치라인 (굵은 지표 줄 + 한 문장)."""
    parts = []
    if m.get("fng") is not None:
        parts.append(f"공포탐욕 {_int_str(m['fng'])}")
    if m.get("long_pct") is not None:
        parts.append(f"롱 {m['long_pct']:.0f}%")
    if m.get("kimp_pct") is not None:
        parts.append(f"김프 {_pct(m['kimp_pct'])}")
    data_line = " · ".join(parts) or "claredex.com"
    if m.get("fng") is not None and m["fng"] <= 25 and (m.get("long_pct") or 0) >= 60:
        sentence = "무서운데 아직 아무도 안 팔았습니다"
    elif m.get("fng") is not None and m["fng"] >= 75:
        sentence = "다들 좋다고 할 때가 제일 위험합니다"
    elif m.get("kimp_pct") is not None:
        sentence = "숫자는 3초마다 바뀝니다"
    else:
        sentence = "오늘 숫자, 3초마다 갱신됩니다"
    return data_line, sentence


def _scene_media_plan(scenes: Sequence[dict], *, day: date, template_id: str,
                      recent_memes: Sequence[str] | None = None,
                      assets: Sequence[Any] | None = None) -> list[dict]:
    """씬마다 밈 자산을 고정 배정한다(최근 사용분 회피). 밈이 없으면 빈 값."""
    import meme_library

    library = list(assets) if assets is not None else meme_library.load_assets()
    used = [str(x) for x in (recent_memes or [])]
    plan: list[dict] = []
    for i, scene in enumerate(scenes):
        asset = meme_library.pick(
            library,
            prefer_ids=scene.get("meme_ids") or (),
            tags=scene.get("tags") or (),
            exclude=used + [p["meme_id"] for p in plan if p.get("meme_id")],
            seed=f"{day.isoformat()}|{template_id}|{i}",
        )
        entry = {"meme_id": "", "meme_path": "", "meme_kind": "", "meme_fit": ""}
        if asset is not None:
            entry = {"meme_id": asset.id, "meme_path": str(asset.path),
                     "meme_kind": asset.kind, "meme_fit": asset.fit}
        plan.append(entry)
    return plan


def build_reels_script(day: date | None = None, market_data: dict | None = None,
                       duration: float = REELS_DURATION, *,
                       template_id: str | None = None,
                       recent_templates: Sequence[str] | None = None,
                       recent_memes: Sequence[str] | None = None,
                       recent_giphy: Sequence[str] | None = None,
                       context: Iterable[str] | None = None,
                       seed: str | None = None,
                       assets: Sequence[Any] | None = None) -> dict:
    """릴스 한 편의 대본 — 후킹 / 밈 3컷 + POV 라벨 / 데이터 펀치라인 / 캡션.

    같은 날 두 번 돌려도 같은 영상이 나오지 않도록 `recent_templates`·`recent_memes`
    (sns_autopilot 상태 파일)를 받아 겹치지 않는 템플릿·밈을 고른다.
    """
    day = day or config.now_kst().date()
    m = normalize_market(market_data)
    template = select_template(day, m, template_id=template_id, recent=recent_templates,
                               context=context, seed=seed)
    hook_lines = [str(line) for line in template["hook"]]
    if m.get("btc_krw"):
        hook_lines.append(f"지금 {_man(m['btc_krw'])}")
    hook = "\n".join(hook_lines)
    punch_at = min(REELS_PUNCH_AT, max(0.0, duration - REELS_PUNCH_TAIL))
    data_line, sentence = _punch_lines(m)
    raw_scenes = [dict(scene) for scene in template["scenes"]]
    plan = _scene_media_plan(raw_scenes, day=day, template_id=template["id"],
                             recent_memes=recent_memes, assets=assets)
    import giphy_clips

    scenes: list[dict] = []
    for scene, media in zip(raw_scenes, plan):
        tags = [str(t) for t in (scene.get("tags") or ())]
        labels = []
        for label in scene.get("labels") or ():
            if isinstance(label, dict):
                labels.append({"text": str(label.get("text") or ""),
                               "pos": str(label.get("pos") or "bl")})
            elif isinstance(label, (list, tuple)) and label:
                labels.append({"text": str(label[0]),
                               "pos": str(label[1]) if len(label) > 1 else "bl"})
        scenes.append({
            "prompt": str(scene.get("prompt") or ""),
            "caption": str(scene.get("caption") or "")[:24],
            "labels": [lb for lb in labels if lb["text"]],
            "meme_id": media["meme_id"],
            "meme_path": media["meme_path"],
            "meme_kind": media["meme_kind"],
            "meme_fit": media["meme_fit"],
            "tags": tags,
            "giphy_query": giphy_clips.query_for_tags(tags),
        })
    # 가운데 컷은 밈 대신 **실제 지표 패널**(가격·변동률·공포탐욕·김프 + 줌인·빨간 밑줄).
    # 정적 요약 카드·AI 그림이 아니라 지금 숫자 그대로다.
    if len(scenes) >= 2:
        middle = scenes[1]
        scenes[1] = {**middle,
                     "prompt": "", "labels": [], "tags": [], "giphy_query": "",
                     "meme_id": "", "meme_path": "", "meme_kind": "", "meme_fit": "",
                     "caption": str(middle.get("caption") or data_line)[:24],
                     "panel": {"headline": "", "caption": data_line}}
    caption_lines = [
        hook.replace("\n", " "),
        "",
        f"공포탐욕 {_int_str(m.get('fng')) if m.get('fng') is not None else '-'} · "
        f"롱 {m['long_pct']:.0f}% · 김프 {_pct(m.get('kimp_pct'))}"
        if m.get("long_pct") is not None else data_line,
        sentence,
        "",
        f"실시간 지표는 {utm.site_link('instagram')}",
        "#클레어덱스 #비트코인 #코인 #공포탐욕지수 #김치프리미엄 #릴스 #reels",
    ]
    return {
        "date": day.isoformat(),
        "weekday": WEEKDAY_KR[day.weekday()],
        "template_id": template["id"],
        "template_name": template["name"],
        "hook": hook,
        "hook_lines": hook_lines,
        "scenes": scenes,
        "memes": [s["meme_id"] for s in scenes if s["meme_id"]],
        "giphy_queries": [s["giphy_query"] for s in scenes],
        "recent_giphy_ids": [str(x) for x in (recent_giphy or [])],
        "punch_data": data_line,
        "punch_line": sentence,
        "brand": "claredex.com · @claredex_kr",
        "caption": "\n".join(caption_lines),
        "duration": duration,
        "punch_at": punch_at,
        "fps": REELS_FPS,
        "market": m,
    }


def build_insight_reels_script(insight: dict, day: date | None = None,
                               market_data: dict | None = None,
                               duration: float = REELS_DURATION, *,
                               summary: dict | None = None,
                               seed: str | None = None,
                               recent_giphy: Sequence[str] | None = None) -> dict:
    """온체인 인사이트 릴스 대본 — GIPHY 밈 2컷 + **실제 지표 패널** 1컷.

    1컷(0~3초) 움직이는 밈 + 한국어 POV 후킹 + '내 계좌' 라벨
    2컷(3~6초) 실제 지표 패널(업비트 30분봉·공포탐욕·김프 실수치) → 핵심 숫자로 줌인 + 빨간 밑줄
    3컷(6~9초) 두 번째 반응 밈 + 실시간 지표 펀치라인

    정적 요약 카드(`insights_collector` 가 그리는 1080×1080 PNG)는 **릴스에 넣지 않는다** —
    사용자 지적(2026-12-04): "정적 요약 카드를 그대로 인용하지 말고 실제 지표를 줌인해라".
    패널 그림은 렌더 단계(`generate_reels_video`)에서 그린다(대본 단계는 가벼우게 유지).
    """
    import giphy_clips

    day = day or config.now_kst().date()
    m = normalize_market(market_data)
    summary = dict(summary or insight.get("summary") or {})
    if not summary.get("lines"):
        summary = {"title": str(insight.get("title") or "온체인 지표"),
                   "hook_lines": [str(insight.get("title") or "온체인 지표")],
                   "lines": [str(insight.get("title") or "")],
                   "takeaway": "숫자보다 방향이 먼저입니다"}
    hook_lines = [str(x) for x in (summary.get("hook_lines") or []) if str(x).strip()][:3]
    if not hook_lines:
        hook_lines = [str(summary.get("title") or "온체인 지표")]
    hook = "\n".join(hook_lines)
    data_line, sentence = _punch_lines(m)
    core = str((summary.get("lines") or [""])[0] or summary.get("title") or "")[:24]
    sentiment = _insight_mood(insight)
    first_tags = ["shock", "surprise"] if sentiment != "loss" else ["crying", "loss"]
    third_tags = ["deadpan", "this is fine"] if sentiment == "loss" else ["money", "greed"]
    panel_spec = {
        "headline": str(summary.get("title") or insight.get("title") or ""),
        "caption": core,
        "insight": {"id": str(insight.get("id") or ""),
                    "title": str(insight.get("title") or ""),
                    "summary": summary},
    }
    scenes = [
        {"prompt": "", "caption": "", "labels": [{"text": "내 계좌", "pos": "br"}],
         "tags": first_tags, "giphy_query": giphy_clips.query_for_tags(first_tags),
         "meme_id": "", "meme_path": "", "meme_kind": "", "meme_fit": ""},
        {"prompt": "", "caption": core, "labels": [], "tags": [], "giphy_query": "",
         "panel": panel_spec, "still": False,
         "meme_id": "", "meme_path": "", "meme_kind": "", "meme_fit": ""},
        {"prompt": "", "caption": "", "labels": [{"text": "나", "pos": "bl"}],
         "tags": third_tags, "giphy_query": giphy_clips.query_for_tags(third_tags),
         "meme_id": "", "meme_path": "", "meme_kind": "", "meme_fit": ""},
    ]
    punch_at = min(REELS_PUNCH_AT, max(0.0, duration - REELS_PUNCH_TAIL))
    caption_lines = [str(summary.get("title") or ""), ""]
    caption_lines += [f"· {line}" for line in (summary.get("lines") or [])[:3]]
    caption_lines += ["", str(summary.get("takeaway") or ""),
                      "", "실시간 지표는 " + utm.site_link("instagram"),
                      "#클레어덱스 #비트코인 #온체인 #코인 #릴스 #reels"]
    return {
        "date": day.isoformat(),
        "weekday": WEEKDAY_KR[day.weekday()],
        "template_id": INSIGHT_TEMPLATE_ID,
        "template_name": "온체인 인사이트 하이브리드",
        "hook": hook,
        "hook_lines": hook_lines,
        "scenes": scenes,
        "memes": [],
        "giphy_queries": [scene["giphy_query"] for scene in scenes],
        "recent_giphy_ids": [str(x) for x in (recent_giphy or [])],
        "punch_data": data_line,
        "punch_line": sentence,
        "brand": "claredex.com · @claredex_kr",
        "caption": "\n".join(caption_lines).strip(),
        "duration": duration,
        "punch_at": punch_at,
        "fps": REELS_FPS,
        "market": m,
        "insight_id": str(insight.get("id") or ""),
        "insight_summary": summary,
    }


def _insight_mood(insight: dict) -> str:
    text = " ".join([str(insight.get("title") or ""), str(insight.get("body") or "")]).lower()
    if any(word in text for word in ("loss", "underwater", "drawdown", "liquidat", "fear", "sell")):
        return "loss"
    if any(word in text for word in ("inflow", "deposit", "reserve")):
        return "inflow"
    if any(word in text for word in ("growth", "rise", "rally", "improve")):
        return "up"
    return "neutral"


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
def _synthesize_beat(path: Path, duration: float, punch_at: float = REELS_PUNCH_AT,
                     bpm: float = 120.0, sample_rate: int = 44100) -> Path:
    """다크 신스 비트 — 킥·햇·서브베이스·패드 + 펀치 임팩트. 외부 음원 없이 합성한다.

    9초 릴스 기준: 0초에 바로 첫 킥(무음 도입 없음), 120BPM 으로 3컷 비트를 타고,
    펀치라인 순간에 라이저 → 임팩트. 피크 -1dB, 평균 음량은 또렷하게(약 -18dBFS).
    """
    n = int(duration * sample_rate)
    buf = [0.0] * n
    rng = _Lcg(20261201)

    def add(start: float, samples: Iterable[float], gain: float = 1.0) -> None:
        base = int(start * sample_rate)
        for i, value in enumerate(samples):
            idx = base + i
            if 0 <= idx < n:
                buf[idx] += value * gain

    def kick(length: float = 0.22) -> list[float]:
        count = int(length * sample_rate)
        out = []
        for i in range(count):
            t = i / sample_rate
            env = math.exp(-t * 22.0)
            freq = 118.0 * math.exp(-t * 16.0) + 44.0
            out.append((math.sin(2 * math.pi * freq * t) + 0.25 * math.sin(4 * math.pi * freq * t)) * env)
        return out

    def hat(length: float = 0.05) -> list[float]:
        count = int(length * sample_rate)
        out = []
        prev = 0.0
        for i in range(count):
            t = i / sample_rate
            noise = rng.next() * 2 - 1
            hp = noise - prev * 0.72
            prev = noise
            out.append(hp * math.exp(-t * 75.0) * 0.55)
        return out

    def bass(freq: float, length: float) -> list[float]:
        count = int(length * sample_rate)
        out = []
        for i in range(count):
            t = i / sample_rate
            env = min(1.0, t * 60) * math.exp(-t * 2.6)
            out.append((math.sin(2 * math.pi * freq * t)
                        + 0.32 * math.sin(2 * math.pi * freq * 2 * t)) * env * 0.55)
        return out

    beat = 60.0 / bpm
    t = 0.0
    step = 0
    while t < duration - 0.02:
        add(t, kick(), 0.72)                       # 4분음표마다 킥
        add(t + beat / 2, hat(), 0.12)             # 8분음표 햇
        if step % 2 == 1:
            add(t + beat / 4, hat(), 0.05)
        if step % 4 == 0:
            add(t, bass(55.0 if step % 8 == 0 else 65.4, beat * 1.4), 0.34)
        t += beat
        step += 1

    # 낮게 깔리는 다크 패드 (단조 화음, 아주 작게) — 빈 구간을 채운다
    chord = (110.0, 130.81, 164.81)
    for i in range(n):
        x = i / sample_rate
        env = min(1.0, x * 2.0) * min(1.0, max(0.0, (duration - x) * 2.0))
        pad = sum(math.sin(2 * math.pi * f * x) for f in chord) / len(chord)
        buf[i] += pad * 0.10 * env

    # 펀치라인 직전 라이저 + 임팩트
    riser_len = 0.6
    count = int(riser_len * sample_rate)
    riser = [(rng.next() * 2 - 1) * ((i / count) ** 2.2) * 0.22 for i in range(count)]
    add(max(0.0, punch_at - riser_len), riser)
    add(punch_at, kick(0.5), 0.72)
    add(punch_at, hat(0.14), 0.3)
    add(punch_at, bass(43.65, 0.9), 0.4)

    # 시작은 6ms 만에 풀레벨(딜레이 없음), 끝만 짧게 페이드아웃
    fade_in = max(8, int(0.006 * sample_rate))
    tail = int(0.35 * sample_rate)
    for i in range(min(fade_in, n)):
        buf[i] *= i / fade_in
    for i in range(min(tail, n)):
        idx = n - 1 - i
        if idx >= 0:
            buf[idx] *= i / tail

    # 살짝 눌러 주는 새추레이션(피크만 키우면 작게 들린다) → 평균 음량을 끌어올린다
    drive = 1.35
    for i, value in enumerate(buf):
        buf[i] = math.tanh(value * drive * 1.6) / math.tanh(drive)
    peak = max(1e-9, max(abs(v) for v in buf))
    scale = 0.95 / peak
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        frames = bytearray()
        for value in buf:
            s = int(max(-1.0, min(1.0, value * scale)) * 32767)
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
    """릴스 세이프존 계산값 — 테스트와 렌더가 같은 숫자를 쓴다."""
    w, h = size
    top_h = int(h * REELS_TOP_BAND)
    return {
        "width": w,
        "height": h,
        "top_h": top_h,                                     # 사각 씬이 시작하는 y
        "hook_top": int(h * REELS_TOP_SAFE),                # 인스타 상단 바 아래
        "hook_bottom": top_h - int(h * REELS_TOP_GAP),      # 씬 위 최소 여백
        "scene_h": w,                                       # 1:1 씬
        "punch_top": top_h + w,
        "punch_bottom_limit": h - int(h * REELS_BOTTOM_SAFE),
        "safe_bottom": h - int(h * REELS_BOTTOM_SAFE),
        "brand_y": None,
    }


def _measure(text: str, font, draw) -> tuple[int, int]:
    if not text:
        return (0, 0)
    box = draw.textbbox((0, 0), text, font=font)
    return (box[2] - box[0], box[3] - box[1])


_HOOK_CACHE: dict = {}
_PUNCH_CACHE: dict = {}


def _hook_block(script: dict, w: int, band_h: int, draw) -> tuple[list[str], Any, int]:
    """후킹을 세이프존 안에 맞춘다 — 3줄 이상으로 넘쳐도 폰트를 줄여 절대 넘치지 않게."""
    key = (str(script.get("hook") or ""), w, band_h)
    if key in _HOOK_CACHE:
        return _HOOK_CACHE[key]
    result = _hook_block_uncached(script, w, band_h, draw)
    _HOOK_CACHE[key] = result
    return result


def _hook_block_uncached(script: dict, w: int, band_h: int, draw) -> tuple[list[str], Any, int]:
    raw = [line for line in str(script.get("hook") or "").split("\n") if line.strip()]
    max_width = int(w * 0.90)
    size = int(w * 0.079)
    min_size = int(w * 0.040)
    best: tuple[list[str], Any, int] | None = None
    while size >= min_size:
        font = _font(size)
        wrapped: list[str] = []
        for line in raw:
            wrapped.extend(_wrap(line, font, max_width, draw))
        line_h = int(size * 1.22)
        total = line_h * max(1, len(wrapped))
        best = (wrapped, font, total)
        if len(wrapped) <= 4 and total <= band_h:
            return wrapped, font, total
        size -= 2
    return best or ([], _font(min_size), 0)


def _punch_block(script: dict, w: int, available: int, draw) -> dict:
    """하단 펀치라인 블록 — 세이프존 안에 들어가도록 폰트를 줄이고 브랜드는 마지막에 뺀다."""
    key = (str(script.get("punch_data") or ""), str(script.get("punch_line") or ""), w, available)
    if key in _PUNCH_CACHE:
        return _PUNCH_CACHE[key]
    result = _punch_block_uncached(script, w, available, draw)
    _PUNCH_CACHE[key] = result
    return result


def _punch_block_uncached(script: dict, w: int, available: int, draw) -> dict:
    data = str(script.get("punch_data") or "")
    line = str(script.get("punch_line") or "")
    brand = str(script.get("brand") or "")
    data_size, line_size, brand_size = int(w * 0.052), int(w * 0.040), int(w * 0.024)
    for shrink in range(0, 14):
        d_size = max(int(w * 0.032), data_size - shrink * 2)
        l_size = max(int(w * 0.026), line_size - shrink * 2)
        b_size = max(int(w * 0.018), brand_size - shrink)
        d_font, l_font, b_font = _font(d_size), _font(l_size), _font(b_size)
        while d_size > int(w * 0.030) and draw.textlength(data, font=d_font) > w * 0.90:
            d_size -= 2
            d_font = _font(d_size)
        while l_size > int(w * 0.026) and draw.textlength(line, font=l_font) > w * 0.90:
            l_size -= 2
            l_font = _font(l_size)
        # 줄 높이는 잉크 bbox 가 아니라 em 박스 기준 — 그래야 밑줄이 글자를 관통하지 않는다
        d_line = int(d_size * 1.20)
        l_line = int(l_size * 1.22)
        b_line = int(b_size * 1.22)
        gap = max(10, int(w * 0.012))
        with_brand = d_line + gap + l_line + gap + b_line
        without_brand = d_line + gap + l_line
        if with_brand <= available:
            return {"data": data, "line": line, "brand": brand, "data_font": d_font,
                    "line_font": l_font, "brand_font": b_font, "data_line": d_line,
                    "line_line": l_line, "brand_line": b_line, "gap": gap,
                    "total": with_brand, "include_brand": True}
        if without_brand <= available:
            return {"data": data, "line": line, "brand": "", "data_font": d_font,
                    "line_font": l_font, "brand_font": b_font, "data_line": d_line,
                    "line_line": l_line, "brand_line": 0, "gap": gap,
                    "total": without_brand, "include_brand": False}
    return {"data": data, "line": line, "brand": "", "data_font": _font(int(w * 0.030)),
            "line_font": _font(int(w * 0.026)), "brand_font": _font(int(w * 0.018)),
            "data_line": int(w * 0.036), "line_line": int(w * 0.032), "brand_line": 0,
            "gap": 10, "total": 0, "include_brand": False}


_LABEL_MARGIN = 0.06


def _label_xy(pos: str, rect: tuple[int, int, int, int], box: tuple[int, int],
              margin: float = _LABEL_MARGIN) -> tuple[int, int]:
    """라벨 상자 좌상단 좌표 — 씬 사각형 안의 9개 지점.

"""
    left, top, right, bottom = rect
    bw, bh = box
    mw = int((right - left) * margin)
    mh = int((bottom - top) * margin)
    top_inset = 0
    x = {
        "tl": left + mw, "tc": (left + right) // 2 - bw // 2, "tr": right - mw - bw,
        "ml": left + mw, "mc": (left + right) // 2 - bw // 2, "mr": right - mw - bw,
        "bl": left + mw, "bc": (left + right) // 2 - bw // 2, "br": right - mw - bw,
    }.get(pos, left + mw)
    y = {
        "tl": top + mh + top_inset, "tc": top + mh + top_inset, "tr": top + mh + top_inset,
        "ml": (top + bottom) // 2 - bh // 2, "mc": (top + bottom) // 2 - bh // 2,
        "mr": (top + bottom) // 2 - bh // 2,
        "bl": bottom - mh - bh, "bc": bottom - mh - bh, "br": bottom - mh - bh,
    }.get(pos, bottom - mh - bh)
    return int(x), int(y)


def _draw_scene_labels(draw, labels: Sequence[dict], rect: tuple[int, int, int, int],
                       t_local: float, w: int) -> None:
    """밈 위에 붙는 한국어 POV 라벨 (흰 라운드 박스 + 검정 굵은 글씨)."""
    if not labels:
        return
    size = max(24, int(w * 0.030))
    for i, label in enumerate(labels):
        text = str((label or {}).get("text") or "").strip()
        if not text:
            continue
        appear = 0.10 + i * 0.16
        alpha = min(1.0, max(0.0, (t_local - appear) / 0.18))
        if alpha <= 0:
            continue
        font = _font(size)
        tw = draw.textlength(text, font=font)
        box = (int(tw) + int(size * 0.95), int(size * 1.62))
        x, y = _label_xy(str(label.get("pos") or "bl"), rect, box)
        pad_x, pad_y = int(size * 0.48), int(size * 0.31)
        radius = max(8, int(size * 0.34))
        # 살짝 떨어진 그림자 → 밈 배경 위에서도 읽힌다
        draw.rounded_rectangle([x + 3, y + 4, x + box[0] + 3, y + box[1] + 4],
                               radius=radius, fill=(0, 0, 0, int(140 * alpha)))
        draw.rounded_rectangle([x, y, x + box[0], y + box[1]], radius=radius,
                               fill=(255, 255, 255, int(248 * alpha)),
                               outline=(12, 12, 14, int(255 * alpha)), width=max(2, w // 420))
        draw.text((x + pad_x, y + pad_y - int(size * 0.06)), text, font=font,
                  fill=(12, 12, 14, int(255 * alpha)))


def _draw_emphasis(draw, source: _MediaSource, scene: dict, rect: tuple[int, int, int, int],
                   t_local: float) -> None:
    """지표 패널의 핵심 숫자에 빨간 밑줄·빨간 강조선을 그린다(줌 변환을 그대로 따른다).

    패널 원본 좌표 → 화면 좌표는 이번 프레임의 크롭 상자(`source.last_box`)로 계산한다.
    0.25초에 시작해 0.45초 동안 왼쪽에서 오른쪽으로 그어지고, 다 그은 뒤에는 남는다.
    """
    highlight = (scene or {}).get("panel_highlight")
    box = getattr(source, "last_box", None)
    base = getattr(source, "_base", None)
    if not highlight or box is None or base is None:
        return
    left, top, crop_w, crop_h = box
    if crop_w <= 0 or crop_h <= 0:
        return
    x0_left, y0_top, x1_right, y1_bottom = rect
    scale_x = (x1_right - x0_left) / crop_w
    scale_y = (y1_bottom - y0_top) / crop_h
    hx = x0_left + (float(highlight.get("x") or 0) - left) * scale_x
    hy = y0_top + (float(highlight.get("y") or 0) - top) * scale_y
    hw = float(highlight.get("w") or 0) * scale_x
    hh = float(highlight.get("h") or 0) * scale_y
    if hw <= 1 or hh <= 1:
        return
    if hx + hw < x0_left - 4 or hx > x1_right + 4:
        return
    width = max(2, int((x1_right - x0_left) * 0.006))
    progress = max(0.0, min(1.0, (t_local - 0.25) / 0.45))
    if progress <= 0:
        return
    end_x = hx + hw * progress
    under_y = min(y1_bottom - width - 2, hy + hh + max(4, int(hh * 0.16)))
    # 불투명 색으로 그린다 — 프레임이 RGBA 라 반투명 채우기는 알파만 남고 RGB 변환 때 진하게 나온다.
    draw.line([(hx, under_y), (end_x, under_y)], fill=(126, 24, 24), width=width * 3)
    draw.line([(hx, under_y), (end_x, under_y)], fill=(255, 45, 45), width=width)
    # 같은 높이의 빨간 강조선은 숫자가 화면 왼쪽에서 멀 때만 그린다(숫자가 왼쪽 끝이면 밑줄만).
    guide_y = int(hy + hh * 0.55)
    if end_x - 6 > x0_left and hx - x0_left > (x1_right - x0_left) * 0.22:
        draw.line([(x0_left, guide_y), (max(x0_left, end_x - 6), guide_y)],
                  fill=(150, 30, 30), width=max(1, width // 2))
    if progress >= 1.0:
        dot = max(3, width)
        draw.ellipse([end_x - dot, under_y - dot, end_x + dot, under_y + dot],
                     fill=(255, 45, 45, 255))


def _render_frame(t: float, script: dict, sources: Sequence[_MediaSource], duration: float,
                  size: tuple[int, int], fonts: dict, punch_at: float = REELS_PUNCH_AT,
                  thumbnail_mode: bool = False):
    from PIL import Image, ImageDraw

    w, h = size
    layout = reels_layout(size)
    top_h = layout["top_h"]
    scene_h = layout["scene_h"]
    frame = _compose_background(size).convert("RGBA")
    draw = ImageDraw.Draw(frame, "RGBA")

    n = max(1, len(sources))
    seg = duration / n
    idx = min(n - 1, int(t / seg))
    t_local = t - idx * seg
    source = sources[idx]

    # ---- 1컷: 움직이는 밈 (정사각 크롭 없이 원본 비율 유지 + 블러 배경은 미리 구워져 있음)
    scene = source.frame(t_local, seg, scene_h)
    frame.paste(scene.convert("RGB"), (0, top_h))

    # 씬 위/아래 경계를 살짝 어둡게 — 검은 여백과 붙는 부분을 부드럽게
    fade = Image.new("RGBA", (w, scene_h), (0, 0, 0, 0))
    fade_draw = ImageDraw.Draw(fade)
    for i in range(48):
        alpha = int(120 * (1 - i / 48))
        fade_draw.line([(0, i), (w, i)], fill=(6, 7, 9, alpha))
        fade_draw.line([(0, scene_h - 1 - i), (w, scene_h - 1 - i)], fill=(6, 7, 9, alpha))
    frame.alpha_composite(fade, (0, top_h))

    # ---- 상단 후킹: 0초부터 100% (첫 프레임이 곧 후킹)
    band_h = layout["hook_bottom"] - layout["hook_top"]
    hook_lines, hook_font, total_h = _hook_block(script, w, band_h, draw)
    hook_size = int(getattr(hook_font, "size", int(w * 0.06)))
    line_h = int(hook_size * 1.22)
    y0 = layout["hook_top"] + max(0, (band_h - total_h) // 2)
    stroke = max(2, w // 300)
    for i, line in enumerate(hook_lines):
        fill = (255, 255, 255)
        if i == len(hook_lines) - 1:
            fill = (255, 214, 64)
        y_line = y0 + i * line_h
        draw.text((w // 2, y_line), line, font=hook_font, fill=fill, anchor="mt",
                  stroke_width=stroke, stroke_fill=fill)
        if thumbnail_mode and i == 0:
            draw.rectangle([w // 2 - 70, y_line - 16, w // 2 + 70, y_line - 10],
                           fill=(255, 214, 64))

    # ---- 씬 캡션 (컷 직후 바로) + 밈 POV 라벨
    # 지표 패널 컷은 캡션 바를 덧그리지 않는다 — 패널 자체에 헤드라인·숫자·타일이 있어
    # 아래쪽 지표 타일을 가린다.
    if t_local >= REELS_CAPTION_AT * 0.4 and not (script["scenes"][idx] or {}).get("panel_highlight"):
        caption = str((script["scenes"][idx] or {}).get("caption") or "")
        if caption:
            cap_font = _font(int(w * 0.040))
            cap_alpha = min(1.0, max(0.0, (t_local - REELS_CAPTION_AT * 0.4) / 0.22))
            cap_y = top_h + scene_h - int(w * 0.082)
            cw = draw.textlength(caption, font=cap_font)
            pad = int(w * 0.024)
            draw.rounded_rectangle(
                [w // 2 - cw / 2 - pad, cap_y - int(cap_font.size * 0.30),
                 w // 2 + cw / 2 + pad, cap_y + int(cap_font.size * 1.16)],
                radius=int(w * 0.012), fill=(0, 0, 0, int(205 * cap_alpha)))
            draw.text((w // 2, cap_y), caption, font=cap_font,
                      fill=(245, 245, 245, int(255 * cap_alpha)), anchor="mt")
    labels = list((script["scenes"][idx] or {}).get("labels") or [])
    # 캡션 바와 겹치지 않게 라벨 영역의 아래쪽을 띄운다
    _draw_scene_labels(draw, labels, (0, top_h, w, top_h + scene_h - int(w * 0.125)), t_local, w)
    # ---- 실제 지표 패널: 핵심 숫자 빨간 밑줄·강조선 (줌인과 함께)
    if (script["scenes"][idx] or {}).get("panel_highlight"):
        _draw_emphasis(draw, source, script["scenes"][idx] or {}, (0, top_h, w, top_h + scene_h),
                       t_local)

    # ---- 하단 데이터 펀치라인 (세이프존 안)
    punch_top = layout["punch_top"]
    available = layout["punch_bottom_limit"] - punch_top - max(2, int(h * 0.0015))
    block = _punch_block(script, w, available, draw)
    if t >= punch_at:
        punch_alpha = min(1.0, (t - punch_at) / 0.25)
        slide = int((1 - punch_alpha) * 22)
        y = punch_top + max(0, (available - block["total"]) // 2) + slide
        draw.text((w // 2, y), block["data"], font=block["data_font"],
                  fill=(255, 214, 64, int(255 * punch_alpha)), anchor="mt",
                  stroke_width=max(2, w // 360),
                  stroke_fill=(255, 214, 64, int(255 * punch_alpha)))
        sweep = int(min(1.0, (t - punch_at) / 0.45) * w * 0.26)
        bar_y = y + block["data_line"] + max(2, int(w * 0.004))
        draw.rectangle([w // 2 - sweep // 2, bar_y, w // 2 + sweep // 2, bar_y + max(4, w // 240)],
                       fill=(255, 214, 64, int(235 * punch_alpha)))
        y2 = y + block["data_line"] + block["gap"]
        draw.text((w // 2, y2), block["line"], font=block["line_font"],
                  fill=(240, 240, 240, int(255 * punch_alpha)), anchor="mt")
        if block["include_brand"]:
            y3 = y2 + block["line_line"] + block["gap"] // 2
            draw.text((w // 2, y3), block["brand"], font=block["brand_font"],
                      fill=(150, 150, 150, int(235 * punch_alpha)), anchor="mt")

    # 브랜드는 화면에 덧그리지 않는다 — 인스타 헤더에 계정명이 이미 뜨고,
    # 씬 위 워터마크는 밈 라벨과 겹쳐 지저분해진다. 브랜드는 하단 펀치라인 블록이
    # 자리가 남을 때만 함께 그린다(_punch_block 의 include_brand).
    return frame.convert("RGB")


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
                [query for query in wanted if query], limit=4,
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
    """릴스 나레이션 문장 — 후킹 + 펀치라인에서 해시태그·링크를 걱어 모은다."""
    hook = " ".join(line.strip() for line in str(script.get("hook") or "").split("\n")
                     if line.strip())
    punch = " ".join(str(script.get(key) or "").strip()
                      for key in ("punch_data", "punch_line")).strip()
    text = " ".join(part for part in (hook, punch) if part).strip()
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
    punch_at = float(script.get("punch_at") or min(REELS_PUNCH_AT, max(0.0, duration - REELS_PUNCH_TAIL)))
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
        if generate_images:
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
    thumb_frame = int(round(min(duration - 0.2, punch_at + 0.7) * fps))
    thumbnail_path = Path(thumbnail_path) if thumbnail_path else out_path.with_name(out_path.stem + "_thumb.png")
    wav_path: Path | None = None
    voice_info: dict = {"ok": False, "status": "off", "reason": "disabled" if not voice else "no_api_key"}
    code, stderr = 0, ""
    with tempfile.TemporaryDirectory(prefix="sns-reels-") as tmp:
        if audio:
            wav_path = _synthesize_beat(Path(tmp) / "beat.wav", duration, punch_at=punch_at)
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
        extract_frame(out_path, min(punch_at + 0.7, duration - 0.2), thumbnail_path)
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
        "script": {k: script.get(k) for k in ("date", "template_id", "hook", "punch_data",
                                               "punch_line", "caption")},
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
