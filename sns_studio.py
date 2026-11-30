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

# 릴스 기본 규격
REELS_SIZE = (1080, 1920)
REELS_FPS = 30
REELS_DURATION = 15.0         # 3컷 × 5초 — '영상이 너무 짧다' 피드백 반영 (이전 9초)
REELS_PUNCH_AT = 9.5          # 하단 데이터 반전 펀치라인이 올라오는 시각(초) — 3번째 컷 직전 한 박자
REELS_PUNCH_TAIL = 1.5        # 펀치라인이 최소한 이만큼은 머무르도록 클립 길이에 맞춰 당긴다
REELS_CAPTION_AT = 0.5        # 씬 설명 자막이 붙는 시각(초)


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
    tail += ["", "오늘 숫자, claredex.com에서 3초.", _tag_line("fact_reversal")]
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
    lines += ["", "3줄 읽는 데 30초, 원문은 claredex.com.", _tag_line("breaking_three")]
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
REELS_THEMES: dict[int, dict[str, Any]] = {
    0: {
        "hook": "월요일 아침부터\n차트 여는 1년차 코인러:",
        "scenes": [
            ("cinematic still, young Korean man in a dark bedroom at 3am, face lit only by phone screen "
             "showing a red chart, film grain, shallow depth of field, no text, no logos",
             "새벽 3시, 폰만 켜져 있음"),
            ("close-up of a hand holding a phone tightly in a dark room, screen glow on knuckles, "
             "cinematic, moody teal and orange, no text",
             "손에 힘 들어간 거 티남"),
            ("cinematic wide shot, empty office at dawn, man hunched over a desk watching a monitor "
             "with red candles, cold blue light, film grain, no text",
             "출근해서 또 봄"),
        ],
    },
    1: {
        "hook": "회사 화장실에서\n3초만 차트 보는 사람:",
        "scenes": [
            ("cinematic shot of a man standing in a bright office restroom looking at his phone, "
             "harsh fluorescent light, tense face, film grain, no text",
             "3초만 보기로 했는데"),
            ("macro shot of a smartphone screen in a dark hallway, red descending candlestick chart "
             "reflected in tired eyes, cinematic, no text",
             "빨간불"),
            ("cinematic still of a man back at his desk, phone face down, staring blankly at a monitor, "
             "office background blurred, no text",
             "다시 자리로"),
        ],
    },
    2: {
        "hook": "손절 버튼 위에서\n30분째 고민 중:",
        "scenes": [
            ("extreme close-up of a thumb hovering over a phone screen in a dark room, "
             "cyan screen light, cinematic macro, film grain, no text",
             "누르면 끝인데"),
            ("cinematic still, young woman sitting on a bed at night staring at a phone showing a red "
             "chart, soft window light, film grain, no text",
             "결국 안 누름"),
            ("cinematic shot of an iced americano with condensation next to a phone on a desk, "
             "dim night light, bokeh, no text",
             "커피만 세 잔째"),
        ],
    },
    3: {
        "hook": "숏 쳤는데\n또 오르는 걸 본 사람:",
        "scenes": [
            ("cinematic still of a man walking on a city street at night staring at his phone, "
             "neon reflections, motion blur, film grain, no text",
             "길에서 확인"),
            ("close-up of eyes widening slightly, phone glow, dark room, cinematic, no text",
             "표정 관리 실패"),
            ("cinematic rooftop shot at night, man sitting alone with phone, city lights behind, "
             "cold blue tone, no text",
             "여기서 또 고민"),
        ],
    },
    4: {
        "hook": "금요일 밤, 롱인 내가\n제일 무서운 순간:",
        "scenes": [
            ("cinematic still, man in a dim living room on a Friday night, phone in hand, "
             "TV glow, film grain, no text",
             "주말은 시장이 쉬는데"),
            ("close-up of a phone displaying a red candle chart, thumb scrolling, dark, cinematic, no text",
             "나는 안 쉼"),
            ("cinematic shot of a man lying on a sofa at night holding a phone above his face, "
             "warm lamp light, film grain, no text",
             "결국 또 열어봄"),
        ],
    },
    5: {
        "hook": "주말에도 시세 보는 나\nvs 그냥 자는 친구:",
        "scenes": [
            ("cinematic split-feeling shot of a man on a sunny Saturday morning looking at a phone, "
             "bright cafe window, natural light, film grain, no text",
             "친구는 자는 중"),
            ("macro of a phone screen in a bright cafe, red and green chart, coffee cup blurred, no text",
             "나는 시세"),
            ("cinematic shot of friends laughing at a table while one person glances at his phone, "
             "warm afternoon light, film grain, no text",
             "모르는 척"),
        ],
    },
    6: {
        "hook": "다음 주 FOMC 앞두고\n지갑 여는 나:",
        "scenes": [
            ("cinematic still of a man sitting at a desk on a Sunday night, laptop showing a calendar, "
             "warm lamp, film grain, no text",
             "일요일 밤"),
            ("close-up of hands holding a phone with a trading app, dark room, cyan glow, no text",
             "손가락이 먼저 움직임"),
            ("cinematic wide shot of a dark apartment at night, single screen glowing, silhouette, "
             "no text",
             "결론: 일단 존버"),
        ],
    },
}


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
        sentence = "숫자는 claredex.com에 3초마다 갱신됩니다"
    else:
        sentence = "오늘 숫자, claredex.com에서"
    return data_line, sentence


def build_reels_script(day: date | None = None, market_data: dict | None = None,
                       duration: float = REELS_DURATION) -> dict:
    """릴스 한 편의 대본 — 후킹 / 3컷 / 데이터 펀치라인 / 캡션."""
    day = day or config.now_kst().date()
    m = normalize_market(market_data)
    theme = REELS_THEMES[day.weekday()]
    hook = theme["hook"]
    if m.get("btc_krw"):
        hook = f"{hook}\n지금 {_man(m['btc_krw'])}"
    punch_at = min(REELS_PUNCH_AT, max(0.0, duration - REELS_PUNCH_TAIL))
    data_line, sentence = _punch_lines(m)
    scenes = [{"prompt": prompt, "caption": caption} for prompt, caption in theme["scenes"]]
    caption_lines = [
        hook.replace("\n", " "),
        "",
        f"공포탐욕 {_int_str(m.get('fng')) if m.get('fng') is not None else '-'} · "
        f"롱 {m['long_pct']:.0f}% · 김프 {_pct(m.get('kimp_pct'))}"
        if m.get("long_pct") is not None else data_line,
        sentence,
        "",
        "실시간 지표는 claredex.com",
        "#클레어덱스 #비트코인 #코인 #공포탐욕지수 #김치프리미엄 #릴스 #reels",
    ]
    return {
        "date": day.isoformat(),
        "weekday": WEEKDAY_KR[day.weekday()],
        "hook": hook,
        "scenes": scenes,
        "punch_data": data_line,
        "punch_line": sentence,
        "brand": "claredex.com · @claredex_kr",
        "caption": "\n".join(caption_lines),
        "duration": duration,
        "punch_at": punch_at,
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
def _synthesize_beat(path: Path, duration: float, punch_at: float = REELS_PUNCH_AT,
                     bpm: float = 100.0, sample_rate: int = 44100) -> Path:
    """미니멀 비트 — 킥·하이햇·서브베이스 + 펀치라인 임팩트. 외부 음원 없이 합성한다."""
    n = int(duration * sample_rate)
    buf = [0.0] * n
    rng = _Lcg(20261130)

    def add(start: float, samples: Iterable[float], gain: float = 1.0) -> None:
        base = int(start * sample_rate)
        for i, value in enumerate(samples):
            idx = base + i
            if 0 <= idx < n:
                buf[idx] += value * gain

    def kick(length: float = 0.20) -> list[float]:
        count = int(length * sample_rate)
        out = []
        for i in range(count):
            t = i / sample_rate
            env = math.exp(-t * 26.0)
            freq = 110.0 * math.exp(-t * 18.0) + 46.0
            out.append(math.sin(2 * math.pi * freq * t) * env)
        return out

    def hat(length: float = 0.045) -> list[float]:
        count = int(length * sample_rate)
        out = []
        prev = 0.0
        for i in range(count):
            t = i / sample_rate
            noise = rng.next() * 2 - 1
            hp = noise - prev * 0.6      # 살짝 하이패스 느낌
            prev = noise
            out.append(hp * math.exp(-t * 90.0) * 0.5)
        return out

    def bass(freq: float, length: float) -> list[float]:
        count = int(length * sample_rate)
        out = []
        for i in range(count):
            t = i / sample_rate
            env = min(1.0, t * 40) * math.exp(-t * 2.2)
            out.append((math.sin(2 * math.pi * freq * t) + 0.3 * math.sin(4 * math.pi * freq * t)) * env * 0.5)
        return out

    beat = 60.0 / bpm
    t = 0.0
    step = 0
    while t < duration - 0.05:
        if step % 2 == 0:
            add(t, kick(), 0.62)
        add(t + beat / 2, hat(), 0.10)
        add(t + beat / 4, hat(), 0.05)
        if step % 4 == 0:
            add(t, bass(55.0 if step % 8 == 0 else 65.4, beat * 1.6), 0.30)
        t += beat
        step += 1

    # 빈 구간을 메우는 낮은 드론 (지속음)
    drone = []
    for i in range(n):
        x = i / sample_rate
        env = min(1.0, x * 1.5) * min(1.0, max(0.0, (duration - x) * 1.5))
        drone.append(math.sin(2 * math.pi * 55.0 * x) * 0.16 * env)
    for i, value in enumerate(drone):
        buf[i] += value

    # 펀치라인 직전 라이저 + 임팩트
    riser_len = 0.7
    riser = []
    count = int(riser_len * sample_rate)
    for i in range(count):
        x = i / count
        riser.append((rng.next() * 2 - 1) * (x ** 2.5) * 0.16)
    add(max(0.0, punch_at - riser_len), riser)
    add(punch_at, kick(0.45), 0.55)
    add(punch_at, hat(0.12), 0.25)

    # 페이드 인/아웃
    fade = int(0.12 * sample_rate)
    tail = int(0.5 * sample_rate)
    for i in range(fade):
        buf[i] *= i / fade
    for i in range(tail):
        idx = n - 1 - i
        if idx >= 0:
            buf[idx] *= i / tail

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


class _Lcg:
    """numpy 없이 쓰는 결정론적 난수 (노이즈 합성용)."""

    def __init__(self, seed: int) -> None:
        self.state = seed & 0xFFFFFFFF

    def next(self) -> float:
        self.state = (1103515245 * self.state + 12345) & 0x7FFFFFFF
        return self.state / 0x7FFFFFFF


# --------------------------------------------------------------------------- 이미지
def _font(size: int):
    from PIL import ImageFont

    for candidate in FONT_CANDIDATES:
        if candidate and Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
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

    어떤 경로로 만들었는지 `report`(dict)에 남긴다:
        image_source  : 'cli' | 'gemini_api' | 'fallback' | 'disabled'
        image_sources : 씬별 {'index', 'source', 'model', 'path'}
        image_models  : 실제로 성공한 모델 이름
        image_errors  : 실패 사유(최근 것부터 최대 6개)
        images_cli / gemini_key : 이 실행에서 CLI·키를 쓸 수 있었는지
    """
    out_dir = _shots_dir(assets_dir) / "shots"
    out_dir.mkdir(parents=True, exist_ok=True)
    cli = shutil.which("images")
    api_key = gemini_api_key()
    better_source = bool(cli or api_key)
    paths: list[Path] = []
    sources: list[dict] = []
    models: list[str] = []
    errors: list[str] = []
    for i, scene in enumerate(script["scenes"]):
        prompt = scene["prompt"]
        digest = hashlib.sha1(prompt.encode("utf-8")).hexdigest()[:10]
        path = out_dir / f"{script['date']}_{i}_{digest}.png"
        meta = _read_shot_meta(path) if path.exists() else {}
        cached_source = str(meta.get("source") or "")
        # 진짜 이미지로 만든 캐시는 재사용. 예전 추상 배경은 더 나은 경로가 생겼으면 다시 만든다.
        reusable = cached_source in REAL_IMAGE_SOURCES or not better_source
        if skip_existing and path.exists() and path.stat().st_size > 20_000 and reusable:
            paths.append(path)
            sources.append({"index": i, "source": cached_source or "fallback",
                            "model": str(meta.get("model") or ""), "path": str(path),
                            "cached": True})
            continue
        source, model = "fallback", ""
        if cli:
            for attempt in range(3):
                proc = subprocess.run([cli, prompt, "--out", str(path)],
                                      capture_output=True, text=True, cwd=str(config.BASE_DIR.parent))
                if proc.returncode == 0 and path.exists() and path.stat().st_size > 200_000:
                    source = "cli"
                    break
                errors.append(f"images CLI: exit {proc.returncode} {(proc.stderr or '').strip()[:160]}")
                time.sleep(1.5 * (attempt + 1))
        if source != "cli" and api_key:
            try:
                raw, model = _gemini_image_bytes(prompt, api_key)
                if _save_shot_bytes(raw, path):
                    source = "gemini_api"
                else:
                    errors.append("gemini: 응답 이미지를 읽지 못함")
                    model = ""
            except Exception as exc:  # noqa: BLE001 - 추상 배경으로 내려간다
                errors.append(_safe_error(exc))
        if source == "fallback":
            _abstract_backdrop(path, index=i)
        _write_shot_meta(path, source=source, prompt=prompt, model=model)
        if model and model not in models:
            models.append(model)
        paths.append(path)
        sources.append({"index": i, "source": source, "model": model, "path": str(path)})

    found = {item["source"] for item in sources}
    if "cli" in found:
        overall = "cli"
    elif "gemini_api" in found:
        overall = "gemini_api"
    elif "fallback" in found:
        overall = "fallback"
    else:  # 전부 캐시 재사용이고 캐시 출처를 모름
        overall = "fallback"
    if report is not None:
        report.update({
            "image_source": overall,
            "image_sources": sources,
            "image_models": models,
            "image_errors": errors[-6:],
            "images_cli": bool(cli),
            "gemini_key": bool(api_key),
        })
    if overall != "cli":
        print(f"[sns_studio] 씬 이미지 소스: {overall} (images CLI={'있음' if cli else '없음'}, "
              f"GEMINI_API_KEY={'있음' if api_key else '없음'})", file=sys.stderr)
        for err in errors[-3:]:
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


def _scene_crop(base, t_local: float, seg: float, out_size: int, pan_x: float, pan_y: float,
                zoom_from: float = 1.0, zoom_to: float = 1.12):
    """켄번즈 줌/팬. base 는 1210 정사각 이미지."""
    from PIL import Image

    progress = max(0.0, min(1.0, t_local / seg))
    eased = 1 - (1 - progress) ** 3
    zoom = zoom_from + (zoom_to - zoom_from) * eased
    bw, bh = base.size
    cw = bw / zoom
    ch = bh / zoom
    cx = bw / 2 + pan_x * (bw - cw) * 0.35
    cy = bh / 2 + pan_y * (bh - ch) * 0.35
    left = min(max(0.0, cx - cw / 2), bw - cw)
    top = min(max(0.0, cy - ch / 2), bh - ch)
    box = (left, top, left + cw, top + ch)
    return base.crop(box).resize((out_size, out_size), Image.BILINEAR)


def _render_frame(t: float, script: dict, bases: list, duration: float, size: tuple[int, int],
                  fonts: dict, punch_at: float = REELS_PUNCH_AT, thumbnail_mode: bool = False):
    from PIL import Image, ImageDraw

    w, h = size
    top_h = int(h * 0.22)
    scene_h = w
    frame = _compose_background(size)
    draw = ImageDraw.Draw(frame)

    n = len(bases)
    seg = duration / n
    idx = min(n - 1, int(t / seg))
    t_local = t - idx * seg
    # 비트에 맞춘 하드 컷 (크로스페이드는 얼굴이 겹쳐 보여서 쓰지 않는다)
    scene = _scene_crop(bases[idx], t_local, seg, scene_h, pan_x=(-1) ** idx * 0.6 * idx,
                        pan_y=0.4 * ((-1) ** idx), zoom_from=1.02 if idx % 2 == 0 else 1.12,
                        zoom_to=1.14 if idx % 2 == 0 else 1.0)
    frame.paste(scene, (0, top_h))

    # 상단 후킹 (흰색 + 노랑 강조), 첫 0.45초 팝인
    hook_alpha = min(1.0, t / 0.45)
    hook_lines = script["hook"].split("\n")
    hook_size = int(w * 0.079)
    hook_max = int(w * 0.90)
    hook_font = _font(hook_size)
    while hook_size > int(w * 0.05) and any(
            draw.textlength(line, font=hook_font) > hook_max for line in hook_lines):
        hook_size -= 2
        hook_font = _font(hook_size)
    wrapped: list[str] = []
    for line in hook_lines:
        wrapped.extend(_wrap(line, hook_font, hook_max, draw))
    total_h = len(wrapped) * int(hook_font.size * 1.22)
    y = top_h // 2 - total_h // 2 + int((1 - hook_alpha) * 18)
    for i, line in enumerate(wrapped):
        fill = (255, 255, 255)
        if i == len(wrapped) - 1:
            fill = (255, 214, 64)
        color = _text_color(fill, hook_alpha)
        stroke = max(2, w // 300)
        y_line = y + i * int(hook_font.size * 1.22)
        draw.text((w // 2, y_line), line, font=hook_font, fill=color, anchor="mt",
                  stroke_width=stroke, stroke_fill=color)
        if thumbnail_mode and i == 0:
            draw.rectangle([w // 2 - 70, y_line - 16, w // 2 + 70, y_line - 10], fill=(255, 214, 64))

    # 씬 캡션 (씬 시작 0.35초 뒤 페이드 인, 씬 영역 하단)
    if t >= REELS_CAPTION_AT * 0.4:
        caption = script["scenes"][idx]["caption"]
        cap_font = _font(int(w * 0.042))
        cap_alpha = min(1.0, max(0.0, (t_local - 0.12) / 0.35))
        cap_y = top_h + scene_h - int(w * 0.075)
        cw = draw.textlength(caption, font=cap_font)
        pad = int(w * 0.025)
        draw.rectangle([w // 2 - cw / 2 - pad, cap_y - int(cap_font.size * 0.35),
                        w // 2 + cw / 2 + pad, cap_y + int(cap_font.size * 1.2)],
                       fill=(0, 0, 0))
        draw.text((w // 2, cap_y), caption, font=cap_font,
                  fill=_text_color((245, 245, 245), cap_alpha), anchor="mt")

    # 하단 데이터 펀치라인
    bottom_top = top_h + scene_h
    bottom_h = h - bottom_top
    if t >= punch_at:
        punch_alpha = min(1.0, (t - punch_at) / 0.35)
        slide = int((1 - punch_alpha) * 26)
        data_font = _font(int(w * 0.055))
        line_font = _font(int(w * 0.046))
        while data_font.size > int(w * 0.036) and draw.textlength(script["punch_data"], font=data_font) > w * 0.86:
            data_font = _font(data_font.size - 2)
        brand_font = _font(int(w * 0.026))
        data_y = bottom_top + int(bottom_h * 0.16) + slide
        draw.text((w // 2, data_y), script["punch_data"], font=data_font,
                  fill=_text_color((255, 214, 64), punch_alpha), anchor="mt",
                  stroke_width=max(2, w // 360), stroke_fill=_text_color((255, 214, 64), punch_alpha))
        draw.text((w // 2, data_y + int(w * 0.088)), script["punch_line"], font=line_font,
                  fill=_text_color((240, 240, 240), punch_alpha), anchor="mt")
        # 밑줄 스윕
        sweep = int(min(1.0, (t - punch_at) / 0.5) * w * 0.30)
        draw.rectangle([w // 2 - sweep // 2, data_y + int(w * 0.165),
                        w // 2 + sweep // 2, data_y + int(w * 0.165) + max(3, w // 270)],
                       fill=(255, 214, 64))
        draw.text((w // 2, h - int(bottom_h * 0.14)), script["brand"], font=brand_font,
                  fill=(150, 150, 150), anchor="mt")
    else:
        brand_font = _font(int(w * 0.026))
        draw.text((w // 2, h - int(bottom_h * 0.22)), script["brand"], font=brand_font,
                  fill=(110, 110, 110), anchor="mt")
    return frame


def generate_reels_video(out_path: str | Path, script: dict | None = None,
                         market_data: dict | None = None, *,
                         date: date | None = None,
                         assets_dir: str | Path | None = None,
                         size: tuple[int, int] = REELS_SIZE,
                         fps: int = REELS_FPS,
                         duration: float = REELS_DURATION,
                         audio: bool = True,
                         generate_images: bool = True,
                         thumbnail_path: str | Path | None = None,
                         crf: int = 20) -> dict:
    """1080x1920 H.264+AAC MP4 를 실제로 만든다. 반환값에 경로·규격·썸네일이 들어 있다."""
    from PIL import Image

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    script = script or build_reels_script(date, market_data, duration)
    punch_at = float(script.get("punch_at") or min(REELS_PUNCH_AT, max(0.0, duration - REELS_PUNCH_TAIL)))
    bases: list = []
    image_report: dict = {}
    if generate_images:
        for path in generate_scene_images(script, Path(assets_dir) if assets_dir else None,
                                          report=image_report):
            with Image.open(path) as shot:
                bases.append(_square(shot.convert("RGB")))
    else:
        image_report["image_source"] = "disabled"
    if not bases:
        for i in range(len(script["scenes"])):
            fallback = Path(tempfile.mkdtemp(prefix="sns-shot-")) / f"{i}.png"
            _abstract_backdrop(fallback, index=i)
            bases.append(_square(Image.open(fallback).convert("RGB")))

    fonts = {"bold": _font(64), "base": _font(48)}
    total_frames = max(1, int(round(duration * fps)))
    thumb_frame = int(round(min(duration - 0.2, punch_at + 0.9) * fps))
    thumbnail_path = Path(thumbnail_path) if thumbnail_path else out_path.with_name(out_path.stem + "_thumb.png")
    wav_path: Path | None = None
    with tempfile.TemporaryDirectory(prefix="sns-reels-") as tmp:
        if audio:
            wav_path = _synthesize_beat(Path(tmp) / "beat.wav", duration, punch_at=punch_at)
        cmd = [ffmpeg_path(), "-y", "-hide_banner", "-loglevel", "error",
               "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}",
               "-r", str(fps), "-i", "pipe:0"]
        if wav_path:
            cmd += ["-i", str(wav_path)]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
                "-pix_fmt", "yuv420p", "-profile:v", "high", "-level", "4.2",
                "-movflags", "+faststart"]
        if wav_path:
            cmd += ["-c:a", "aac", "-b:a", "128k", "-ar", "44100"]
        cmd += ["-shortest", str(out_path)]
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=subprocess.PIPE)
        assert proc.stdin is not None
        try:
            for i in range(total_frames):
                t = i / fps
                frame = _render_frame(t, script, bases, duration, size, fonts, punch_at=punch_at)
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
        extract_frame(out_path, min(punch_at + 0.9, duration - 0.2), thumbnail_path)
    info = probe_media(out_path)
    info.update({
        "thumbnail": str(thumbnail_path),
        "duration_target": duration,
        "fps_target": fps,
        "audio": bool(wav_path),
        "image_source": image_report.get("image_source", "fallback"),
        "image_sources": image_report.get("image_sources") or [],
        "image_models": image_report.get("image_models") or [],
        "image_errors": image_report.get("image_errors") or [],
        "images_cli": image_report.get("images_cli"),
        "gemini_key": image_report.get("gemini_key"),
        "script": {k: script[k] for k in ("date", "hook", "punch_data", "punch_line", "caption")},
    })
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
    info = generate_reels_video(out_path, market_data=payload, date=day,
                                generate_images=not args.no_images, audio=not args.no_audio,
                                duration=args.duration,
                                thumbnail_path=args.thumb)
    if args.json:
        print(json.dumps(info, ensure_ascii=False, indent=2, default=str))
    else:
        print(f"MP4  : {info['path']}")
        print(f"썸네일: {info['thumbnail']}")
        print(f"규격  : {info.get('width')}x{info.get('height')} · {info.get('video_codec')} · "
              f"{info.get('audio_codec') or '무음'} · {info.get('duration', 0):.2f}s · "
              f"{info['size_bytes'] / 1024 / 1024:.1f}MB")
        print(f"이미지: {info.get('image_source')} "
              f"{'/'.join(info.get('image_models') or []) or ''}".strip())
        print("\n" + info["script"]["caption"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
