"""클레어덱스 자동 파동 차트 분석 엔진 (v99 · v100 히트맵).

`/chart` 페이지의 캔들차트에 얹는 '규칙 기반 참고치'를 순수 파이썬 표준 라이브러리만으로 계산한다.

  · detect_pivots(bars, pct_threshold=None)            — 스윙 고점·저점(ZigZag)
  · analyze_elliott_waves(bars)                        — 1~5파 충격파 · A-B-C 조정파 후보 + 규칙 체크
  · detect_support_resistance(bars, current_price)     — 피벗 클러스터 지지·저항(최대 각 3개)
  · compute_volume_profile(bars, start_idx, share)     — 거래량 상위 30% 가격대(매물대)
  · compute_rvol(bars, period=20)                      — 상대 거래량(주목도 · 20봉 평균 대비 배수)
  · auto_fibonacci(bars, atr_mult=4.0)                 — 큰 스윙 피보나치(ATR×4 기준 자동 고점·저점)
  · detect_chart_patterns(bars)                        — 삼각수렴·쐐기·채널·쌍바닥/쌍봉·헤드앤숄더
  · reference_zones(wave, sr, vp)                      — 점선 참고 구간(예측 아님)
  · compute_kst_heatmap(bars)                          — KST 요일×시각 변동폭·거래량 배수 히트맵(v100)
  · analyze_chart(bars, symbol, interval)              — 위 결과를 한 번에 묶은 응답

원칙
  · 미래 가격을 예측하지 않는다. 캔들에서 계산한 참고 수치만 낸다.
  · 엘리엇 충격파 하드 규칙 3가지
      ① 2파가 1파 시작점을 침범하지 않는다 (되돌림 100% 미만)
      ② 3파가 1·3·5파 중 최단파가 아니다
      ③ 4파가 1파 가격 구간과 겹치지 않는다
    를 모두 통과한 후보가 없으면 파동을 억지로 그리지 않고 status='no_valid_wave' 로 돌려준다.
  · 매매 지시, 수익 약속 문구를 만들지 않는다.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

KST = timezone(timedelta(hours=9))

# 화면·모달에 그대로 노출하는 고지 문장 (금지어 0건 유지)
DISCLAIMER = (
    "이 차트의 캔들로 규칙 기반 코드가 계산한 참고 값입니다. "
    "미래 가격을 예측하거나 매수·매도를 권유하지 않습니다."
)
METHOD_NOTE = (
    "스윙 고점·저점(ZigZag)으로 파동 후보를 찾고, 엘리엇 충격파 규칙 3가지(2파 되돌림 100% 미만 · "
    "3파 최단파 아님 · 4파 1파 구간 미겹침)를 통과한 셈만 그립니다. 거래량·교대 깊이는 측정값입니다."
)

EMPTY_STATUS_LABEL = {
    "ok": "파동 셈 있음",
    "insufficient": "스윙 부족",
    "no_valid_wave": "규칙 통과 셈 없음",
}
EMPTY_STATUS_MESSAGE = {
    "insufficient": "파동을 셀 만큼의 스윙 고점·저점 전환이 부족합니다. 지지·저항과 매물대만 표시합니다.",
    "no_valid_wave": (
        "엘리엇 충격파 규칙 3가지를 모두 통과하는 셈이 없어 파동 선은 그리지 않습니다. "
        "지지·저항과 매물대만 표시합니다."
    ),
}


# ------------------------------------------------------------------ 작은 도우미
def _f(value, default=None):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(out):
        return default
    return out


def _kst_iso(ms) -> str | None:
    if ms is None:
        return None
    try:
        stamp = int(ms)
    except (TypeError, ValueError):
        return None
    return datetime.fromtimestamp(stamp / 1000.0, KST).replace(microsecond=0).isoformat()


def _price_digits(price: float) -> int:
    price = abs(float(price or 0.0))
    if price >= 100:
        return 2
    if price >= 1:
        return 4
    return 6


def _round_price(price: float) -> float:
    return round(float(price), _price_digits(price))


def _fmt_price(price: float) -> str:
    digits = _price_digits(price)
    return f"{float(price):,.{digits}f}"


def normalize_bars(bars) -> list[dict]:
    """입력 캔들을 {t, o, h, l, c, v} 로 정리한다. 값이 빠진 봉은 건너뛴다."""
    out: list[dict] = []
    for bar in bars or []:
        if not isinstance(bar, dict):
            continue
        o = _f(bar.get("o", bar.get("open")))
        h = _f(bar.get("h", bar.get("high")))
        l = _f(bar.get("l", bar.get("low")))
        c = _f(bar.get("c", bar.get("close")))
        if None in (o, h, l, c) or o <= 0 or h <= 0 or l <= 0 or c <= 0:
            continue
        if h < l:
            h, l = l, h
        v = _f(bar.get("v", bar.get("volume")), 0.0) or 0.0
        raw_t = bar.get("t", bar.get("time", bar.get("open_time")))
        try:
            t_ms = int(raw_t)
        except (TypeError, ValueError):
            t_ms = None
        out.append({"t": t_ms, "o": o, "h": h, "l": l, "c": c, "v": max(0.0, v)})
    return out


# ------------------------------------------------------------------ 1) 피벗(ZigZag)
def auto_threshold(bars) -> float:
    """타임프레임·변동성에 맞춘 ZigZag 임계치(%).

    200봉 기준으로 스윙 피벗이 10~15개 나오도록, 봉 하나의 중앙 범위(고가-저가 %)의
    3.3배를 쓰고 0.18%~14% 로 제한한다.
    (5분봉 BTC ≈ 0.5%, 1시간봉 BTC ≈ 2.4%, 일봉 BTC ≈ 9%)
    """
    clean = normalize_bars(bars)
    if len(clean) < 3:
        return 1.0
    ranges = sorted((b["h"] - b["l"]) / ((b["h"] + b["l"]) / 2.0) * 100.0 for b in clean if b["h"] > 0)
    if not ranges:
        return 1.0
    mid = ranges[len(ranges) // 2]
    return round(max(0.18, min(14.0, mid * 3.3)), 3)


def threshold_ladder(base: float) -> list[float]:
    """같은 200봉을 조금 다른 파동 등급(ZigZag 임계치)으로도 세어 본다 — 대안 셈 후보용."""
    ladder: list[float] = []
    for mult in (0.8, 1.0, 1.3):
        value = round(max(0.18, min(14.0, float(base) * mult)), 3)
        if value not in ladder:
            ladder.append(value)
    return ladder


def detect_pivots(bars, pct_threshold: float | None = None) -> list[dict]:
    """ZigZag 스윙 고점·저점. 반환: [{idx, t, time, price, type, confirmed}, ...]"""
    clean = normalize_bars(bars)
    n = len(clean)
    if n < 3:
        return []
    thr = float(pct_threshold) if pct_threshold else auto_threshold(clean)
    if thr <= 0:
        thr = 1.0

    pivots: list[dict] = []

    def _push(idx: int, price: float, kind: str, confirmed: bool) -> None:
        if pivots:
            last = pivots[-1]
            if last["idx"] == idx:
                # 같은 봉에서 반대 극값이 바로 확인된 경우 — 직전 피벗을 유지한다
                return
            if last["type"] == kind:
                # 같은 종류가 연달아 나오면 더 극단적인 값으로 교체해 고점·저점 교대를 지킨다
                more_extreme = price >= last["price"] if kind == "high" else price <= last["price"]
                if more_extreme:
                    pivots[-1] = {"idx": int(idx), "t": clean[idx]["t"], "time": _kst_iso(clean[idx]["t"]),
                                  "price": _round_price(price), "type": kind, "confirmed": bool(confirmed)}
                return
        pivots.append({
            "idx": int(idx),
            "t": clean[idx]["t"],
            "time": _kst_iso(clean[idx]["t"]),
            "price": _round_price(price),
            "type": kind,
            "confirmed": bool(confirmed),
        })

    direction = 0  # 1 = 상승 추세(다음 피벗은 고점), -1 = 하락 추세(다음 피벗은 저점)
    hi_idx, hi_price = 0, clean[0]["h"]
    lo_idx, lo_price = 0, clean[0]["l"]

    for i in range(1, n):
        b = clean[i]
        if direction == 0:
            if b["h"] > hi_price:
                hi_idx, hi_price = i, b["h"]
            if b["l"] < lo_price:
                lo_idx, lo_price = i, b["l"]
            rise = (b["h"] - lo_price) / lo_price * 100.0
            fall = (hi_price - b["l"]) / hi_price * 100.0
            if rise >= thr and rise >= fall:
                _push(lo_idx, lo_price, "low", True)
                direction = 1
                hi_idx, hi_price = i, b["h"]
            elif fall >= thr:
                _push(hi_idx, hi_price, "high", True)
                direction = -1
                lo_idx, lo_price = i, b["l"]
        elif direction == 1:
            if b["h"] >= hi_price:
                hi_idx, hi_price = i, b["h"]
            elif (hi_price - b["l"]) / hi_price * 100.0 >= thr:
                _push(hi_idx, hi_price, "high", True)
                direction = -1
                lo_idx, lo_price = i, b["l"]
        else:  # direction == -1
            if b["l"] <= lo_price:
                lo_idx, lo_price = i, b["l"]
            elif (b["h"] - lo_price) / lo_price * 100.0 >= thr:
                _push(lo_idx, lo_price, "low", True)
                direction = 1
                hi_idx, hi_price = i, b["h"]

    # 끝까지 다리 전환이 확인되지 않고 남은 극값(진행 중인 다리)도 잠정 피벗으로 남긴다.
    if direction == 1:
        _push(hi_idx, hi_price, "high", False)
    elif direction == -1:
        _push(lo_idx, lo_price, "low", False)
    elif not pivots:
        if hi_price >= lo_price:
            _push(hi_idx, hi_price, "high", False)
        else:
            _push(lo_idx, lo_price, "low", False)
    return pivots


# ------------------------------------------------------------------ 2) 엘리엇 파동
def _leg_volume(clean: list[dict], start_idx: int, end_idx: int) -> float:
    lo = max(0, min(start_idx, len(clean) - 1))
    hi = max(lo + 1, min(end_idx, len(clean)))
    window = clean[lo:hi + 1]
    if not window:
        return 0.0
    return sum(b["v"] for b in window) / len(window)


def _wave_point(p: dict, label: str, role: str) -> dict:
    return {
        "label": label,
        "role": role,
        "idx": int(p["idx"]),
        "t": p.get("t"),
        "time": p.get("time"),
        "price": p["price"],
        "type": p["type"],
        "confirmed": bool(p.get("confirmed", True)),
    }


def _build_checks(clean, pts, d, p0, p1, p2, p3, p4, p5, retr2, retr4, w1, w3, w5,
                  vol2, vol3, vol5, direction_word) -> list[dict]:
    """충격파 5파 체크리스트. status: pass(규칙 통과 ✓) / fail(규칙 위반) / info(측정값 ·)."""
    checks: list[dict] = []

    # ① 2파 되돌림 < 100%
    ok2 = p2 > p0
    checks.append({
        "rule": "2파 되돌림 100% 미만 (1파 시작점 미침범)",
        "status": "pass" if ok2 else "fail",
        "value": round(retr2 * 100.0, 1),
        "detail": (
            f"1파의 {retr2 * 100:.1f}% 되돌림 — 2파 {'저점' if d > 0 else '고점'} "
            f"{_fmt_price(pts[2]['price'])} {'>' if ok2 else '<='} 1파 시작점 {_fmt_price(pts[0]['price'])}"
        ),
    })

    # ② 3파가 1·3·5파 중 최단파 아님
    w3_vs_w1 = w3 / w1 if w1 > 0 else 0.0
    w3_vs_w5 = w3 / w5 if w5 > 0 else 0.0
    ok3 = w3 >= min(w1, w5) - (min(w1, w5) * 1e-9)
    checks.append({
        "rule": "3파가 1·5파 중 최단파 아님",
        "status": "pass" if ok3 else "fail",
        "value": round(w3_vs_w1, 2),
        "detail": (
            f"3파 = 1파의 {w3_vs_w1:.2f}배 · 5파의 {w3_vs_w5:.2f}배 — "
            f"{'3파가 최단파가 아닙니다' if ok3 else '3파가 1·5파보다 짧습니다'}"
        ),
    })

    # ③ 4파가 1파 구간 미겹침
    ok4 = p4 > p1
    checks.append({
        "rule": "4파가 1파 구간과 겹치지 않음",
        "status": "pass" if ok4 else "fail",
        "value": round(retr4 * 100.0, 1),
        "detail": (
            f"4파 {'저점' if d > 0 else '고점'} {_fmt_price(pts[4]['price'])} "
            f"{'>' if ok4 else '<='} 1파 {'고점' if d > 0 else '저점'} {_fmt_price(pts[1]['price'])} · "
            f"3파 대비 {retr4 * 100:.1f}% 되돌림"
        ),
    })

    # ④ 2·4파 교대 (측정)
    if abs(retr2 - retr4) >= 0.10:
        alt_detail = (
            f"2파 {retr2 * 100:.1f}% {'깊은' if retr2 > retr4 else '얕은'} 조정 · "
            f"4파 {retr4 * 100:.1f}% {'얕은' if retr2 > retr4 else '깊은'} 조정 — 교대 성립"
        )
    else:
        alt_detail = f"2파 {retr2 * 100:.1f}% · 4파 {retr4 * 100:.1f}% — 되돌림 깊이가 비슷합니다"
    checks.append({
        "rule": "2·4파 교대 깊이",
        "status": "info",
        "value": round(retr2 * 100.0, 1),
        "detail": alt_detail,
    })

    # ⑤ 3파 vs 5파 평균 거래량 (측정)
    if vol5 > 0:
        ratio = vol3 / vol5
        word = "많음" if ratio >= 1 else "적음"
        vol_detail = (
            f"3파 평균 {vol3:,.1f} · 5파 평균 {vol5:,.1f} — 3파가 {abs(ratio - 1) * 100:.0f}% {word}"
            + (f" (2파 평균 {vol2:,.1f})" if vol2 > 0 else "")
        )
    else:
        ratio = 0.0
        vol_detail = f"3파 평균 {vol3:,.1f} · 거래량이 0인 봉이 있어 비교하지 못했습니다"
    checks.append({
        "rule": "3파 vs 5파 평균 거래량",
        "status": "info",
        "value": round(ratio, 2) if vol5 > 0 else None,
        "detail": vol_detail,
    })
    return checks


def _evaluate_abc(clean, pivots, end_pos, d, p0, p5, impulse_bars) -> dict | None:
    """5파 끝(피벗 end_pos) 뒤에 이어진 A-B-C 조정 후보.

    반환: {points, legs, stage, completed, checks, valid} 또는 None.
    """
    tail = pivots[end_pos + 1: end_pos + 4]
    if not tail:
        return None
    p_a = tail[0]["price"] * d
    a_len = p5 - p_a
    if a_len <= 0:
        return None
    points = [_wave_point(tail[0], "(A)", "wave")]
    legs = [{
        "wave": "A",
        "from_idx": int(pivots[end_pos]["idx"]), "to_idx": int(tail[0]["idx"]),
        "from_price": pivots[end_pos]["price"], "to_price": tail[0]["price"],
        "change_pct": round((tail[0]["price"] - pivots[end_pos]["price"]) / pivots[end_pos]["price"] * 100.0, 2),
        "bars": int(tail[0]["idx"] - pivots[end_pos]["idx"]),
    }]
    checks: list[dict] = []
    stage = "A파 진행 중"
    completed = False

    if len(tail) >= 2:
        b_pt = tail[1]
        p_b = b_pt["price"] * d
        b_len = p_b - p_a
        retr_b = b_len / a_len if a_len > 0 else 0.0
        if p_b >= p5:  # B파가 A파 출발점(5파 끝)을 넘어서면 A-B-C 셈이 성립하지 않는다
            return None
        points.append(_wave_point(b_pt, "(B)", "wave"))
        legs.append({
            "wave": "B",
            "from_idx": int(tail[0]["idx"]), "to_idx": int(b_pt["idx"]),
            "from_price": tail[0]["price"], "to_price": b_pt["price"],
            "change_pct": round((b_pt["price"] - tail[0]["price"]) / tail[0]["price"] * 100.0, 2),
            "bars": int(b_pt["idx"] - tail[0]["idx"]),
        })
        checks.append({
            "rule": "B파 되돌림 100% 미만 (A파 출발점 미초과)",
            "status": "pass",
            "value": round(retr_b * 100.0, 1),
            "detail": (
                f"A파의 {retr_b * 100:.1f}% 되돌림 — B파 {_fmt_price(b_pt['price'])}, "
                f"5파 끝 {_fmt_price(pivots[end_pos]['price'])} 미초과"
            ),
        })
        stage = "B파 진행 중"

        if len(tail) >= 3:
            c_pt = tail[2]
            p_c = c_pt["price"] * d
            c_len = p_b - p_c
            if c_len <= 0:
                return None
            points.append(_wave_point(c_pt, "(C)", "wave"))
            legs.append({
                "wave": "C",
                "from_idx": int(b_pt["idx"]), "to_idx": int(c_pt["idx"]),
                "from_price": b_pt["price"], "to_price": c_pt["price"],
                "change_pct": round((c_pt["price"] - b_pt["price"]) / b_pt["price"] * 100.0, 2),
                "bars": int(c_pt["idx"] - b_pt["idx"]),
            })
            c_vs_a = c_len / a_len
            retrace_of_impulse = (p5 - p_c) / (p5 - p0) if p5 > p0 else 0.0
            checks.append({
                "rule": "C파 크기 (A파 대비 배수)",
                "status": "pass" if c_vs_a >= 0.618 else "info",
                "value": round(c_vs_a, 2),
                "detail": (
                    f"C파 = A파의 {c_vs_a:.2f}배 · 충격파 구간의 {retrace_of_impulse * 100:.1f}% 되돌림"
                ),
            })
            stage = "C파 진행 중" if not c_pt.get("confirmed", True) or end_pos + 3 >= len(pivots) - 1 else "ABC 조정 완료"
            completed = bool(c_pt.get("confirmed", True))

    return {
        "points": points,
        "legs": legs,
        "stage": stage,
        "completed": completed,
        "checks": checks,
        "bars": int(points[-1]["idx"] - pivots[end_pos]["idx"]),
    }


def _evaluate_candidate(clean: list[dict], pivots: list[dict], start: int) -> dict | None:
    """pivots[start:start+6] 를 1~5파 충격파 후보로 검증한다. 규칙 위반이면 None."""
    pts = pivots[start:start + 6]
    if len(pts) < 6:
        return None
    d = 1.0 if pts[0]["type"] == "low" else -1.0
    p0, p1, p2, p3, p4, p5 = (p["price"] * d for p in pts)
    w1, w2, w3, w4, w5 = p1 - p0, p1 - p2, p3 - p2, p3 - p4, p5 - p4
    if min(w1, w2, w3, w4, w5) <= 0:
        return None

    retr2 = w2 / w1
    retr4 = w4 / w3
    rule2 = p2 > p0
    rule3 = w3 >= min(w1, w5) - (min(w1, w5) * 1e-9)
    rule4 = p4 > p1
    if not (rule2 and rule3 and rule4):
        return None

    direction = "up" if d > 0 else "down"
    direction_word = "상승" if d > 0 else "하락"

    # 다리별 평균 거래량
    vol2 = _leg_volume(clean, pts[1]["idx"], pts[2]["idx"])
    vol3 = _leg_volume(clean, pts[2]["idx"], pts[3]["idx"])
    vol5 = _leg_volume(clean, pts[4]["idx"], pts[5]["idx"])

    abc = _evaluate_abc(clean, pivots, start + 5, d, p0, p5, pts[5]["idx"] - pts[0]["idx"])

    points = [
        _wave_point(pts[0], "", "start"),
        _wave_point(pts[1], "(1)", "wave"),
        _wave_point(pts[2], "(2)", "wave"),
        _wave_point(pts[3], "(3)", "wave"),
        _wave_point(pts[4], "(4)", "wave"),
        _wave_point(pts[5], "(5)", "wave"),
    ]
    legs = []
    for i, label in enumerate(("1", "2", "3", "4", "5")):
        a, b = pts[i], pts[i + 1]
        legs.append({
            "wave": label,
            "from_idx": int(a["idx"]), "to_idx": int(b["idx"]),
            "from_price": a["price"], "to_price": b["price"],
            "change_pct": round((b["price"] - a["price"]) / a["price"] * 100.0, 2),
            "bars": int(b["idx"] - a["idx"]),
            "avg_volume": round(_leg_volume(clean, a["idx"], b["idx"]), 4),
        })

    checks = _build_checks(clean, pts, d, p0, p1, p2, p3, p4, p5, retr2, retr4, w1, w3, w5,
                           vol2, vol3, vol5, direction_word)
    if abc:
        checks.extend(abc["checks"])
        all_points = points + abc["points"]
        all_legs = legs + abc["legs"]
    else:
        all_points = points
        all_legs = legs

    # 진행 단계
    last_idx = len(pivots) - 1
    said_abc = bool(abc)
    if said_abc:
        stage = abc["stage"]
    elif start + 5 == last_idx and not pts[5].get("confirmed", True):
        stage = "5파 진행 중 (잠정)"
    else:
        stage = "5파 완료"

    span_bars = int(all_points[-1]["idx"] - all_points[0]["idx"])
    impulse_pct = (pts[5]["price"] - pts[0]["price"]) / pts[0]["price"] * 100.0
    summary = (
        f"{direction_word} 5파 충격파 — "
        f"{_fmt_price(pts[0]['price'])} → {_fmt_price(pts[5]['price'])} ({impulse_pct:+.2f}%), "
        f"1파 대비 3파 {w3 / w1:.2f}배 · 4파 되돌림 {retr4 * 100:.1f}%."
    )
    if abc:
        summary += f" 뒤에 {abc['stage']}."
    elif stage.startswith("5파 진행"):
        summary += " 5파 진행 중(지그재그 마지막 극값은 잠정)."

    candidate = {
        "direction": direction,
        "direction_label": direction_word,
        "stage": stage,
        "completed": bool(pts[5].get("confirmed", True)) and (abc["completed"] if abc else False),
        "points": all_points,
        "legs": all_legs,
        "abc": abc,
        "checks": checks,
        "summary": summary,
        "span_bars": span_bars,
        "impulse_pct": round(impulse_pct, 2),
        "rule_passed": True,
        "metrics": {
            "wave2_retrace_pct": round(retr2 * 100.0, 1),
            "wave4_retrace_pct": round(retr4 * 100.0, 1),
            "wave3_vs_wave1": round(w3 / w1, 2),
            "wave5_vs_wave1": round(w5 / w1, 2),
            "wave3_vs_wave5": round(w3 / w5, 2),
            "avg_volume_wave2": round(vol2, 4),
            "avg_volume_wave3": round(vol3, 4),
            "avg_volume_wave5": round(vol5, 4),
        },
        # 내부 정렬용(출력 전 제거)
        "_start": start,
        "_end": start + 5,
        "_signature": (direction, int(pts[0]["idx"]), int(pts[5]["idx"])),
    }
    return candidate


def _score_candidate(cand: dict, last_pivot_pos: int) -> float:
    recency = last_pivot_pos - cand["_end"]
    score = max(0.0, 30.0 - recency * 7.0)
    m = cand["metrics"]
    w3r = m["wave3_vs_wave1"]
    if 1.382 <= w3r <= 2.618:
        score += 12.0
    elif w3r >= 1.0:
        score += 8.0
    else:
        score += 3.0
    if 0.382 <= m["wave2_retrace_pct"] <= 78.6:
        score += 6.0
    if 0.236 <= m["wave4_retrace_pct"] <= 50.0:
        score += 6.0
    if abs(m["wave2_retrace_pct"] - m["wave4_retrace_pct"]) >= 12.0:
        score += 4.0
    if m["avg_volume_wave5"] > 0:
        if m["avg_volume_wave3"] > m["avg_volume_wave5"]:
            score += 8.0
        elif m["avg_volume_wave3"] > m["avg_volume_wave2"]:
            score += 4.0
    if cand.get("abc") and cand["abc"].get("completed"):
        score += 6.0
    if cand["span_bars"] < 6:
        score -= 10.0
    return round(score, 3)


def _candidate_signature(cand: dict) -> tuple:
    return tuple((int(p["idx"]), str(p.get("label") or "")) for p in cand["points"])


def analyze_elliott_waves(bars, pct_threshold: float | None = None, max_recency: int = 8) -> dict:
    """1~5파 충격파 · A-B-C 조정파 후보를 찾아 규칙으로 검증한다.

    임계치(ZigZag)를 0.8×·1.0×·1.3× 세 단계로 훑어 서로 다른 '셈'을 모으고,
    점수가 가장 높은 하나를 기본(primary), 다음으로 다른 하나를 대안(alternative)으로 돌려준다.

    반환: {status, threshold_pct, pivots, primary, alternative, message}
      status: 'ok' | 'insufficient' | 'no_valid_wave'
    """
    clean = normalize_bars(bars)
    n = len(clean)
    if n < 30:
        return {
            "status": "insufficient",
            "threshold_pct": None,
            "pivots": [],
            "primary": None,
            "alternative": None,
            "message": "캔들이 30개 미만이라 파동을 세지 않습니다.",
            "candidate_count": 0,
        }
    base_thr = float(pct_threshold) if pct_threshold else auto_threshold(clean)
    ladder = [round(base_thr, 3)] if pct_threshold else threshold_ladder(base_thr)
    all_pivots: dict[float, list[dict]] = {}
    candidates: list[dict] = []
    for thr in ladder:
        pivots = detect_pivots(clean, thr)
        all_pivots[thr] = pivots
        if len(pivots) < 6:
            continue
        last_pos = len(pivots) - 1
        for start in range(0, len(pivots) - 5):
            cand = _evaluate_candidate(clean, pivots, start)
            if not cand:
                continue
            if last_pos - cand["_end"] > max_recency:
                continue
            # 임계치가 기준값에서 멀어질수록 살짝 감점 — 기본 등급의 셈을 우선한다.
            closeness = 1.0 - min(1.0, abs(math.log(max(thr, 1e-9) / base_thr)) / 0.45)
            cand["score"] = round(_score_candidate(cand, last_pos) + 3.0 * closeness, 3)
            cand["threshold_pct"] = thr
            cand["_recency"] = last_pos - cand["_end"]
            candidates.append(cand)

    # 기준 임계치의 피벗을 화면(지지·저항 등) 기준으로 삼는다.
    base_i = min(range(len(ladder)), key=lambda i: abs(ladder[i] - base_thr))
    pivots0 = all_pivots.get(ladder[base_i], [])
    base = {
        "threshold_pct": round(base_thr, 3),
        "pivots": pivots0,
        "primary": None,
        "alternative": None,
        "candidate_count": 0,
    }
    if len(pivots0) < 6:
        return {**base, "status": "insufficient",
                "message": "스윙 고점·저점이 6개 미만이라 파동을 세지 않습니다."}
    if not candidates:
        return {**base, "status": "no_valid_wave",
                "message": EMPTY_STATUS_MESSAGE["no_valid_wave"]}

    # 같은 점(같은 셈)이 여러 임계치에서 중복으로 나오면 점수가 가장 높은 하나만 남긴다.
    deduped: dict[tuple, dict] = {}
    for cand in candidates:
        key = _candidate_signature(cand)
        prev = deduped.get(key)
        if prev is None or cand["score"] > prev["score"]:
            deduped[key] = cand
    ordered = sorted(deduped.values(), key=lambda c: (-c["score"], c["_recency"],
                                                       -(c["points"][-1]["idx"] - c["points"][0]["idx"])))
    primary = ordered[0]
    alternative = ordered[1] if len(ordered) > 1 else None

    def _public(cand: dict | None) -> dict | None:
        if not cand:
            return None
        out = {k: v for k, v in cand.items() if not k.startswith("_")}
        out["degree_note"] = f"ZigZag 임계치 {cand.get('threshold_pct')}% 셈"
        return out

    prim_public = _public(primary)
    alt_public = _public(alternative)
    if alt_public is not None and alt_public.get("summary") == prim_public.get("summary"):
        alt_public["summary"] = (f"같은 시작·끝, 다른 등급 셈(임계치 {alternative.get('threshold_pct')}%) — "
                                 + alt_public["summary"])
        alt_public["is_same_path_note"] = True
    return {
        **base,
        "status": "ok",
        "candidate_count": len(ordered),
        "primary": prim_public,
        "alternative": alt_public,
        "message": primary["summary"],
    }


# ------------------------------------------------------------------ 3) 지지·저항
def detect_support_resistance(bars, current_price: float | None = None, pivots: list[dict] | None = None,
                              max_levels: int = 3, tolerance_pct: float | None = None) -> dict:
    """피벗 클러스터링으로 주요 저항선·지지선을 최대 각 3개 계산한다."""
    clean = normalize_bars(bars)
    if not clean:
        return {"resistances": [], "supports": [], "current_price": None, "tolerance_pct": None}
    if current_price is None:
        current_price = clean[-1]["c"]
    current_price = float(current_price)
    thr = auto_threshold(clean)
    if pivots is None:
        pivots = detect_pivots(clean, thr)
    tol = float(tolerance_pct) if tolerance_pct else round(max(0.25, min(2.5, thr * 0.6)), 3)

    clusters: list[dict] = []
    for p in sorted(pivots, key=lambda x: x["price"]):
        price = float(p["price"])
        if clusters and abs(price - clusters[-1]["mean"]) / clusters[-1]["mean"] * 100.0 <= tol:
            cl = clusters[-1]
            cl["members"].append(p)
            cl["mean"] = sum(m["price"] for m in cl["members"]) / len(cl["members"])
        else:
            clusters.append({"mean": price, "members": [p]})

    eps = 1e-4  # 현재가와 사실상 같은 가격대는 제외
    resistances: list[dict] = []
    supports: list[dict] = []
    for cl in clusters:
        level = float(cl["mean"])
        pct = (level - current_price) / current_price * 100.0
        if abs(pct) <= eps:
            continue
        members = cl["members"]
        highs = sum(1 for m in members if m["type"] == "high")
        lows = sum(1 for m in members if m["type"] == "low")
        kind = "resistance" if pct > 0 else "support"
        last = max(members, key=lambda m: m["idx"])
        item = {
            "kind": kind,
            "price": _round_price(level),
            "touches": len(members),
            "pct_from_price": round(pct, 2),
            "last_touched_idx": int(last["idx"]),
            "last_touched_time": last.get("time"),
            "touched_as": "high" if highs > lows else ("low" if lows > highs else "mixed"),
        }
        (resistances if kind == "resistance" else supports).append(item)

    resistances.sort(key=lambda x: (-x["touches"], x["pct_from_price"]))
    supports.sort(key=lambda x: (-x["touches"], -x["pct_from_price"]))
    resistances = sorted(resistances[:max_levels], key=lambda x: x["pct_from_price"])
    supports = sorted(supports[:max_levels], key=lambda x: -x["pct_from_price"])
    return {
        "resistances": resistances,
        "supports": supports,
        "current_price": _round_price(current_price),
        "tolerance_pct": tol,
        "pivot_count": len(pivots),
    }


# ------------------------------------------------------------------ 4) 매물대
def compute_volume_profile(bars, start_idx: int = 0, share: float = 0.30, bins: int = 24) -> dict:
    """거래량이 가장 많이 모인 상위 `share` 비율 가격대를 구간(band)으로 묶는다."""
    clean = normalize_bars(bars)
    n = len(clean)
    share = max(0.05, min(0.95, float(share)))
    bins = max(4, min(60, int(bins)))
    if n == 0:
        return {"bands": [], "share": share, "bins": bins, "total_volume": 0.0,
                "share_covered": 0.0, "bar_count": 0, "window": None, "poc": None}
    start_idx = max(0, min(int(start_idx or 0), n - 1))
    window = clean[start_idx:]
    levels = [b for b in window if b["v"] > 0] or window
    price_low = min(b["l"] for b in levels)
    price_high = max(b["h"] for b in levels)
    if price_high <= price_low:
        price_high = price_low * 1.000001
    step = (price_high - price_low) / bins
    vols = [0.0] * bins

    for b in window:
        vol = b["v"]
        if vol <= 0:
            continue
        lo, hi = b["l"], b["h"]
        if hi <= lo:
            k = int((lo - price_low) / step)
            vols[max(0, min(bins - 1, k))] += vol
            continue
        first = max(0, min(bins - 1, int((lo - price_low) / step)))
        last = max(0, min(bins - 1, int((hi - price_low) / step)))
        weights = []
        total_w = 0.0
        for k in range(first, last + 1):
            bl = price_low + k * step
            bh = bl + step
            ov = max(0.0, min(hi, bh) - max(lo, bl))
            weights.append(ov)
            total_w += ov
        if total_w <= 0:
            vols[(first + last) // 2] += vol
        else:
            for k, w in zip(range(first, last + 1), weights):
                vols[k] += vol * w / total_w

    total_volume = sum(vols)
    if total_volume <= 0:
        return {"bands": [], "share": share, "bins": bins, "total_volume": 0.0,
                "share_covered": 0.0, "bar_count": len(window),
                "window": {"start_idx": start_idx, "end_idx": n - 1,
                           "price_low": _round_price(price_low), "price_high": _round_price(price_high)},
                "poc": None}

    order = sorted(range(bins), key=lambda k: vols[k], reverse=True)
    target = total_volume * share
    chosen: list[int] = []
    acc = 0.0
    for k in order:
        if vols[k] <= 0:
            continue
        chosen.append(k)
        acc += vols[k]
        if acc >= target:
            break

    chosen_sorted = sorted(chosen)
    runs: list[list[int]] = []
    run = [chosen_sorted[0]]
    for k in chosen_sorted[1:]:
        if k == run[-1] + 1:
            run.append(k)
        else:
            runs.append(run)
            run = [k]
    runs.append(run)

    bands = []
    for run in runs:
        vol = sum(vols[k] for k in run)
        lo = price_low + run[0] * step
        hi = price_low + (run[-1] + 1) * step
        bands.append({
            "low": _round_price(lo),
            "high": _round_price(hi),
            "volume_share": round(vol / total_volume, 4),
            "bin_count": len(run),
        })
    bands.sort(key=lambda x: x["low"])

    poc_k = order[0]
    poc_lo = price_low + poc_k * step
    poc = {
        "low": _round_price(poc_lo),
        "high": _round_price(poc_lo + step),
        "price": _round_price(poc_lo + step / 2.0),
        "volume_share": round(vols[poc_k] / total_volume, 4),
    }
    return {
        "bands": bands,
        "share": share,
        "share_covered": round(acc / total_volume, 4),
        "bins": bins,
        "total_volume": round(total_volume, 4),
        "bar_count": len(window),
        "window": {"start_idx": start_idx, "end_idx": n - 1,
                   "price_low": _round_price(price_low), "price_high": _round_price(price_high)},
        "poc": poc,
    }


# ------------------------------------------------------------------ 5) 상대 거래량(주목도 · RVOL)
def _rvol_word(ratio: float) -> tuple[str, str]:
    if ratio < 0.8:
        return "quiet", "한산"
    if ratio < 1.5:
        return "normal", "보통"
    if ratio < 2.2:
        return "active", "거래량 증가"
    return "surge", "거래량 집중"


def compute_rvol(bars, period: int = 20) -> dict:
    """상대 거래량(주목도) — 직전 20봉 평균 거래량 대비 최근 봉·최근 3봉 평균 거래량 배수.

    화면 거래량 막대에 겹쳐 그리는 20봉 평균선(ma)도 함께 돌려준다.
    """
    clean = normalize_bars(bars)
    n = len(clean)
    if n < 2:
        return {"ok": False, "period": period, "basis": "", "avg_volume": None, "last_volume": None,
                "last3_avg_volume": None, "rvol_last": None, "rvol_last3": None,
                "level": "none", "word": "—", "label": "—", "detail": "", "ma": []}
    period = max(2, min(int(period), n - 1))
    base_window = clean[-(period + 1):-1] or clean[:-1]
    avg = sum(b["v"] for b in base_window) / max(1, len(base_window))
    last = clean[-1]["v"]
    last3 = clean[-3:] if n >= 3 else clean
    avg3 = sum(b["v"] for b in last3) / len(last3)
    ma = []
    for i in range(n):
        lo = max(0, i - period + 1)
        seg = clean[lo:i + 1]
        ma.append(round(sum(b["v"] for b in seg) / len(seg), 4))

    rvol_last = (last / avg) if avg > 0 else None
    rvol_3 = (avg3 / avg) if avg > 0 else None
    head = rvol_3 if rvol_3 is not None else (rvol_last or 0.0)
    level, word = _rvol_word(head)
    label = f"{head:.1f}× {word}" if avg > 0 else "—"
    if avg > 0 and rvol_last is not None:
        detail = (f"최근 3봉 평균 {avg3:,.1f} ÷ 직전 {len(base_window)}봉 평균 {avg:,.1f} = {head:.2f}배 · "
                  f"최근 봉 {last:,.1f} ({rvol_last:.2f}배)")
    else:
        detail = "거래량이 0이라 배수를 계산하지 못했습니다"
    return {
        "ok": avg > 0,
        "period": period,
        "basis": f"직전 {len(base_window)}봉 평균 거래량",
        "avg_volume": round(avg, 4),
        "last_volume": round(last, 4),
        "last3_avg_volume": round(avg3, 4),
        "rvol_last": round(rvol_last, 2) if rvol_last is not None else None,
        "rvol_last3": round(rvol_3, 2) if rvol_3 is not None else None,
        "level": level,
        "word": word,
        "label": label,
        "detail": detail,
        "ma": ma,
    }


# ------------------------------------------------------------------ 6) 큰 스윙 피보나치
FIB_RETRACEMENTS = (0.0, 0.236, 0.382, 0.5, 0.618, 0.786, 1.0)
FIB_EXTENSIONS = (1.618,)
FIB_DISCLAIMER = "되돌림·확장 비율은 캔들에서 계산한 참고 가격대이며 미래 가격을 예측하지 않습니다."


def _pct_label(ratio: float) -> str:
    text = f"{ratio * 100:.1f}".rstrip("0").rstrip(".")
    return text + "%"


def compute_atr(clean: list[dict], period: int = 14) -> float:
    """Wilder ATR(기간). 캔들이 부족하면 있는 만큼으로 계산한다."""
    n = len(clean)
    if n < 2:
        return 0.0
    trs = []
    for i in range(1, n):
        h, l, pc = clean[i]["h"], clean[i]["l"], clean[i - 1]["c"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    period = max(2, min(int(period), len(trs)))
    atr = sum(trs[:period]) / period
    for tr in trs[period:]:
        atr = (atr * (period - 1) + tr) / period
    return atr


def auto_fibonacci(bars, atr_mult: float = 4.0, period: int = 14, lookback: int = 300) -> dict:
    """큰 스윙 피보나치 — ATR×배수 스윙 기준으로 최근 최대 300봉의 최고점·최저점을 자동 선택한다.

    되돌림 0 / 0.236 / 0.382 / 0.5 / 0.618 / 0.786 / 1.0 과 확장 1.618 가격대를 돌려준다.
    """
    clean = normalize_bars(bars)
    n = len(clean)
    empty = {"ok": True, "status": "insufficient", "swing": None, "levels": [], "key_levels": {},
             "atr": None, "current_price": None, "current_retrace_pct": None,
             "summary": "", "criteria": "", "disclaimer": FIB_DISCLAIMER}
    if n < 20:
        return {**empty, "message": "캔들이 20개 미만이라 피보나치를 계산하지 않습니다."}

    offset = max(0, n - int(lookback))
    window = clean[offset:]
    m = len(window)
    atr = compute_atr(window, period)
    current_price = window[-1]["c"]
    atr_pct = (atr / current_price * 100.0) if current_price > 0 else 0.0
    swing_thr = round(max(0.5, min(30.0, atr_mult * atr_pct)), 3)
    pivots = detect_pivots(window, swing_thr)

    hi_i = max(range(m), key=lambda k: window[k]["h"])
    lo_i = min(range(m), key=lambda k: window[k]["l"])
    hi_price = window[hi_i]["h"]
    lo_price = window[lo_i]["l"]
    amplitude = max(0.0, hi_price - lo_price)
    amplitude_pct = amplitude / lo_price * 100.0 if lo_price > 0 else 0.0

    def _pt(i: int, kind: str) -> dict:
        b = window[i]
        price = b["h"] if kind == "high" else b["l"]
        return {"idx": offset + i, "t": b["t"], "time": _kst_iso(b["t"]),
                "price": _round_price(price), "type": kind}

    high_pt = _pt(hi_i, "high")
    low_pt = _pt(lo_i, "low")
    up = lo_i < hi_i  # 저점이 먼저 → 상승 스윙
    start_pt, end_pt = (low_pt, high_pt) if up else (high_pt, low_pt)
    direction = "up" if up else "down"
    direction_word = "상승" if up else "하락"
    span_bars = abs(hi_i - lo_i)

    levels: list[dict] = []
    if amplitude > 0:
        for ratio in FIB_RETRACEMENTS:
            price = (hi_price - amplitude * ratio) if up else (lo_price + amplitude * ratio)
            label = _pct_label(ratio)
            if ratio == 0.0:
                note = "스윙 끝"
            elif ratio == 1.0:
                note = "스윙 시작"
            else:
                note = ""
            levels.append({
                "ratio": ratio,
                "kind": "retracement",
                "label": label,
                "note": note,
                "price": _round_price(price),
                "pct_from_price": round((price - current_price) / current_price * 100.0, 2),
                "is_key": ratio in (0.5, 0.618),
            })
        for ratio in FIB_EXTENSIONS:
            price = (lo_price + amplitude * ratio) if up else (hi_price - amplitude * ratio)
            levels.append({
                "ratio": ratio,
                "kind": "extension",
                "label": _pct_label(ratio),
                "note": "확장",
                "price": _round_price(price),
                "pct_from_price": round((price - current_price) / current_price * 100.0, 2),
                "is_key": False,
            })

    key_levels = {str(lv["ratio"]): lv["price"] for lv in levels if lv["ratio"] in (0.5, 0.618)}
    if amplitude > 0:
        retr = ((hi_price - current_price) / amplitude * 100.0) if up else (
            (current_price - lo_price) / amplitude * 100.0)
    else:
        retr = 0.0

    def _clock(pt: dict) -> str:
        iso = pt.get("time") or ""
        return iso[5:16].replace("T", " ") if len(iso) >= 16 else "—"

    summary = (
        f"최근 {m}봉 {'저점' if up else '고점'} {_fmt_price(low_pt['price'])} ({_clock(low_pt)}) → "
        f"{'고점' if up else '저점'} {_fmt_price(high_pt['price'])} ({_clock(high_pt)}) "
        f"{direction_word} 스윙 {amplitude_pct:.2f}% · 구간 {span_bars}봉. "
        f"현재가는 스윙 끝에서 {retr:.1f}% 되돌림 부근."
    )
    return {
        "ok": True,
        "status": "ok",
        "message": summary,
        "swing": {
            "direction": direction,
            "direction_label": direction_word,
            "start": dict(start_pt),
            "end": dict(end_pt),
            "high": dict(high_pt),
            "low": dict(low_pt),
            "start_idx": int(start_pt["idx"]),
            "end_idx": int(end_pt["idx"]),
            "high_idx": int(high_pt["idx"]),
            "low_idx": int(low_pt["idx"]),
            "bars": int(span_bars),
            "amplitude": _round_price(amplitude),
            "amplitude_pct": round(amplitude_pct, 2),
            "lookback_bars": m,
            "window_start_idx": offset,
        },
        "atr": {
            "period": int(period),
            "value": _round_price(atr),
            "pct": round(atr_pct, 3),
            "mult": atr_mult,
            "swing_threshold_pct": swing_thr,
            "above_threshold": bool(amplitude_pct >= swing_thr),
            "pivot_count": len(pivots),
        },
        "levels": levels,
        "key_levels": key_levels,
        "current_price": _round_price(current_price),
        "current_retrace_pct": round(retr, 1),
        "criteria": (
            f"최근 최대 {int(lookback)}봉에서 ATR({int(period)}) × {atr_mult:g} = {swing_thr}% 를 스윙 기준으로 "
            f"삼았습니다 (ATR {_fmt_price(atr)}, 현재가의 {atr_pct:.3f}%). 이 기준을 넘는 구간 최고점·최저점을 "
            f"자동 선택해 되돌림·확장 가격대를 계산했습니다."
        ),
        "summary": summary,
        "disclaimer": FIB_DISCLAIMER,
    }


# ------------------------------------------------------------------ 7) 차트 패턴
PATTERN_LABELS = {
    "symmetric_triangle": "삼각수렴 (대칭)",
    "ascending_triangle": "상승 삼각수렴",
    "descending_triangle": "하락 삼각수렴",
    "rising_wedge": "상승 쐐기",
    "falling_wedge": "하락 쐐기",
    "channel_up": "상승 평행 채널",
    "channel_down": "하락 평행 채널",
    "double_bottom": "쌍바닥",
    "double_top": "쌍봉",
    "head_and_shoulders": "헤드앤숄더",
    "inverse_head_and_shoulders": "역헤드앤숄더",
}
NO_PATTERN_MESSAGE = "현재 구간 뚜렷한 패턴 없음"
PATTERN_DISCLAIMER = (
    "패턴은 지난 캔들의 피벗·추세선으로 규칙 기반 코드가 판정한 참고 형태이며, "
    "이후 가격 방향을 예측하지 않습니다."
)


def _fit_line(points: list[tuple[float, float]]):
    n = len(points)
    if n < 2:
        return None
    mx = sum(x for x, _ in points) / n
    my = sum(y for _, y in points) / n
    den = sum((x - mx) ** 2 for x, _ in points)
    if den <= 0:
        return None
    slope = sum((x - mx) * (y - my) for x, y in points) / den
    return slope, my - slope * mx


def _line_at(line, x: float) -> float:
    return line[0] * x + line[1]


def _pivot_ref(p: dict, text: str | None = None) -> dict:
    out = {"idx": int(p["idx"]), "price": p["price"], "type": p["type"], "t": p.get("t"), "time": p.get("time")}
    if text is not None:
        out["text"] = text
    return out


def _detect_trend_structures(clean, pivots, last_idx, thr) -> list[dict]:
    """수렴 삼각형(대칭·상승·하락) · 쐐기 · 평행 채널 — 피벗 고점·저점에 추세선을 맞춘다."""
    out: list[dict] = []
    confirmed = [p for p in pivots if p.get("confirmed", True)]
    pivs = (confirmed if len(confirmed) >= 6 else pivots)[-10:]
    if len(pivs) < 6:
        return out
    highs = [p for p in pivs if p["type"] == "high"]
    lows = [p for p in pivs if p["type"] == "low"]
    if len(highs) < 2 or len(lows) < 2:
        return out
    hs = highs[-3:] if len(highs) >= 3 else highs
    ls = lows[-3:] if len(lows) >= 3 else lows
    hi_line = _fit_line([(p["idx"], p["price"]) for p in hs])
    lo_line = _fit_line([(p["idx"], p["price"]) for p in ls])
    if not hi_line or not lo_line:
        return out
    anchors = sorted(hs + ls, key=lambda p: p["idx"])
    start_x = anchors[0]["idx"]
    anchor_end = anchors[-1]["idx"]
    span = anchor_end - start_x
    if span < 6:
        return out
    w_start = _line_at(hi_line, start_x) - _line_at(lo_line, start_x)
    w_end = _line_at(hi_line, anchor_end) - _line_at(lo_line, anchor_end)
    avg_price = sum(b["c"] for b in clean[start_x:anchor_end + 1]) / max(1, anchor_end - start_x + 1)
    if w_start <= 0 or avg_price <= 0:
        return out
    hi_norm = (hi_line[0] * span) / avg_price * 100.0
    lo_norm = (lo_line[0] * span) / avg_price * 100.0
    converge = 1.0 - (w_end / w_start)
    eps = 0.5
    kind = None
    if w_end > 0 and converge >= 0.22:
        if hi_norm < -eps and lo_norm > eps:
            kind = "symmetric_triangle"
        elif abs(hi_norm) <= eps and lo_norm > eps:
            kind = "ascending_triangle"
        elif hi_norm < -eps and abs(lo_norm) <= eps:
            kind = "descending_triangle"
        elif hi_norm > eps and lo_norm > eps:
            kind = "rising_wedge"
        elif hi_norm < -eps and lo_norm < -eps:
            kind = "falling_wedge"
    if kind is None and w_end > 0 and hi_norm * lo_norm > 0 and abs(hi_norm) > eps and abs(lo_norm) > eps:
        ratio_par = abs(hi_norm - lo_norm) / max(abs(hi_norm), abs(lo_norm))
        if ratio_par <= 0.45 and -0.30 <= converge <= 0.30:
            kind = "channel_up" if hi_norm > 0 else "channel_down"
    if not kind:
        return out

    end_x = last_idx
    last_close = clean[-1]["c"]
    hi_end = _line_at(hi_line, end_x)
    lo_end = _line_at(lo_line, end_x)
    inside = bool(hi_end > lo_end and lo_end <= last_close <= hi_end)
    touches = len(hs) + len(ls)
    is_triangle = kind.endswith("triangle")
    is_wedge = kind in ("rising_wedge", "falling_wedge")
    conf = 30.0
    if is_triangle or is_wedge:
        conf += min(28.0, max(0.0, converge) * 70.0)
    else:  # 평행 채널 — 두 선이 얼마나 나란한지
        ratio_par = abs(hi_norm - lo_norm) / max(abs(hi_norm), abs(lo_norm), 1e-9)
        conf += max(0.0, 18.0 * (1.0 - ratio_par / 0.45))
    conf += min(24.0, 8.0 + (touches - 4) * 8.0)
    if inside:
        conf += 12.0
    recency = last_idx - anchors[-1]["idx"]
    conf += max(0.0, 14.0 - recency * 0.4)
    conf = round(min(96.0, conf), 1)

    labels = []
    for i, p in enumerate(anchors):
        labels.append(_pivot_ref(p, "ABCDEF"[i] if i < 6 else str(i + 1)))
    lines = [
        {"name": "상단 추세선",
         "from": {"idx": int(start_x), "price": _round_price(_line_at(hi_line, start_x))},
         "to": {"idx": int(end_x), "price": _round_price(hi_end)}},
        {"name": "하단 추세선",
         "from": {"idx": int(start_x), "price": _round_price(_line_at(lo_line, start_x))},
         "to": {"idx": int(end_x), "price": _round_price(lo_end)}},
    ]
    polygon = [
        {"idx": int(start_x), "price": _round_price(_line_at(hi_line, start_x))},
        {"idx": int(end_x), "price": _round_price(hi_end)},
        {"idx": int(end_x), "price": _round_price(lo_end)},
        {"idx": int(start_x), "price": _round_price(_line_at(lo_line, start_x))},
    ]
    label = PATTERN_LABELS[kind]
    checks = [
        {"rule": "상단 추세선 (고점)", "status": "pass",
         "detail": f"고점 {len(hs)}개 ({', '.join(_fmt_price(p['price']) for p in hs)}) — 구간 기울기 {hi_norm:+.1f}%"},
        {"rule": "하단 추세선 (저점)", "status": "pass",
         "detail": f"저점 {len(ls)}개 ({', '.join(_fmt_price(p['price']) for p in ls)}) — 구간 기울기 {lo_norm:+.1f}%"},
        {"rule": "수렴·평행 정도", "status": "pass", "value": round(converge * 100.0, 1),
         "detail": f"패턴 폭 {_fmt_price(w_start)} → {_fmt_price(w_end)} (시작의 {w_end / w_start * 100:.0f}%, "
                   f"피벗 {span}봉 구간 기준)"},
        {"rule": "현재가 위치", "status": "pass" if inside else "info",
         "detail": ("현재가가 패턴 폭 안에 있습니다" if inside else "현재가가 패턴 폭 밖에 있습니다")
                   + f" (하단 {_fmt_price(lo_end)} ~ 상단 {_fmt_price(hi_end)})"},
        {"rule": "피벗 라벨", "status": "info",
         "detail": f"피벗 {touches}개를 시간 순서대로 {' · '.join(lbl['text'] for lbl in labels)} 로 표시"},
    ]
    if kind.startswith("channel"):
        shape_word = ("거의 나란한 평행 채널입니다." if abs(converge) <= 0.08
                      else ("조금씩 좁아지는 평행 채널입니다." if converge > 0 else "조금씩 벌어지는 평행 채널입니다."))
    else:
        shape_word = ("폭이 좁아지는 수렴형입니다." if converge > 0.05 else "두 추세선이 만나지 않습니다.")
    summary = (
        f"{label} — 고점 {len(hs)}개·저점 {len(ls)}개 피벗에 추세선을 맞췄고, 패턴 폭이 "
        f"{_fmt_price(w_start)} → {_fmt_price(w_end)} (시작의 {w_end / w_start * 100:.0f}%), {shape_word}"
    )
    out.append({
        "kind": kind,
        "kind_label": label,
        "family": "trend",
        "confidence": conf,
        "checks": checks,
        "lines": lines,
        "polygon": polygon,
        "labels": labels,
        "points": None,
        "neckline": None,
        "error_pct": None,
        "span_bars": int(span),
        "start_idx": int(start_x),
        "end_idx": int(end_x),
        "summary": summary,
    })
    return out


def _detect_double(clean, pivots, last_idx, thr) -> list[dict]:
    """쌍바닥 · 쌍봉 — 비슷한 높이의 저점(고점) 두 개 + 사이 넥라인."""
    out: list[dict] = []
    if len(pivots) < 4:
        return out
    tol = max(0.7, min(2.0, thr * 0.8))
    for kind, side, other in (("double_bottom", "low", "high"), ("double_top", "high", "low")):
        pts = [p for p in pivots if p["type"] == side]
        best = None
        for i in range(len(pts) - 1):
            for j in range(i + 1, len(pts)):
                a, b = pts[i], pts[j]
                gap = b["idx"] - a["idx"]
                if gap < 4 or gap > 60 or b["idx"] < last_idx - 60:
                    continue
                mean = (a["price"] + b["price"]) / 2.0
                if mean <= 0:
                    continue
                err = abs(a["price"] - b["price"]) / mean * 100.0
                if err > tol:
                    continue
                between = [p for p in pivots if a["idx"] < p["idx"] < b["idx"] and p["type"] == other]
                if not between:
                    continue
                neck = (max(between, key=lambda p: p["price"]) if side == "low"
                        else min(between, key=lambda p: p["price"]))
                depth = abs(neck["price"] - mean) / mean * 100.0
                if depth < tol * 0.6:
                    continue
                conf = (45.0 + (1.0 - err / tol) * 22.0 + min(12.0, depth * 2.0)
                        + max(0.0, 16.0 - (last_idx - b["idx"]) * 0.28) + min(6.0, gap * 0.2))
                cand = (round(min(95.0, conf), 1), a, b, neck, err, depth, gap)
                if best is None or cand[0] > best[0]:
                    best = cand
        if not best:
            continue
        conf, a, b, neck, err, depth, gap = best
        side_word = "저점" if side == "low" else "고점"
        other_word = "고점" if other == "high" else "저점"
        checks = [
            {"rule": f"두 {side_word} 오차", "status": "pass", "value": round(err, 2),
             "detail": f"{_fmt_price(a['price'])} · {_fmt_price(b['price'])} — 오차 {err:.2f}% (기준 {tol:.2f}% 이내)"},
            {"rule": f"두 {side_word} 간격", "status": "info", "value": int(gap), "detail": f"{gap}봉 간격"},
            {"rule": "넥라인", "status": "pass", "value": _round_price(neck["price"]),
             "detail": f"사이 {other_word} {_fmt_price(neck['price'])} · {side_word} 대비 {depth:.2f}%"},
            {"rule": "최근성", "status": "pass", "value": int(last_idx - b["idx"]),
             "detail": f"두 번째 {side_word}이 마지막 봉보다 {last_idx - b['idx']}봉 전"},
        ]
        poly_points = [_pivot_ref(a, "①"), _pivot_ref(neck), _pivot_ref(b, "②")]
        labels = [_pivot_ref(a, "①"), _pivot_ref(b, "②")]
        neckline = {
            "name": "넥라인",
            "level": _round_price(neck["price"]),
            "from": {"idx": int(neck["idx"]), "price": _round_price(neck["price"])},
            "to": {"idx": int(last_idx), "price": _round_price(neck["price"])},
        }
        summary = (
            f"{PATTERN_LABELS[kind]} — {side_word} {_fmt_price(a['price'])} · {_fmt_price(b['price'])} "
            f"오차 {err:.2f}% ({gap}봉 간격), 넥라인 {_fmt_price(neck['price'])}."
        )
        out.append({
            "kind": kind,
            "kind_label": PATTERN_LABELS[kind],
            "family": "reversal",
            "confidence": conf,
            "checks": checks,
            "lines": [],
            "polygon": None,
            "points": poly_points,
            "labels": labels,
            "neckline": neckline,
            "error_pct": round(err, 2),
            "span_bars": int(last_idx - a["idx"]),
            "start_idx": int(a["idx"]),
            "end_idx": int(last_idx),
            "summary": summary,
        })
    return out


def _detect_head_shoulders(clean, pivots, last_idx, thr) -> list[dict]:
    """헤드앤숄더 · 역헤드앤숄더 — 좌어깨·머리·우어깨 + 넥라인."""
    out: list[dict] = []
    if len(pivots) < 5:
        return out
    tol = max(1.0, min(3.0, thr * 1.2))
    for kind, side, other in (("head_and_shoulders", "high", "low"),
                              ("inverse_head_and_shoulders", "low", "high")):
        pts = [p for p in pivots if p["type"] == side]
        best = None
        for i in range(len(pts) - 2):
            h1, h2, h3 = pts[i], pts[i + 1], pts[i + 2]
            if side == "high":
                if not (h2["price"] > h1["price"] and h2["price"] > h3["price"]):
                    continue
                prom = (h2["price"] - max(h1["price"], h3["price"])) / h2["price"] * 100.0
            else:
                if not (h2["price"] < h1["price"] and h2["price"] < h3["price"]):
                    continue
                prom = (min(h1["price"], h3["price"]) - h2["price"]) / h2["price"] * 100.0
            if h3["idx"] < last_idx - 70:
                continue
            sh_mean = (h1["price"] + h3["price"]) / 2.0
            if sh_mean <= 0:
                continue
            err = abs(h1["price"] - h3["price"]) / sh_mean * 100.0
            if err > tol or prom < 0.35 * tol:
                continue
            n1s = [p for p in pivots if h1["idx"] < p["idx"] < h2["idx"] and p["type"] == other]
            n2s = [p for p in pivots if h2["idx"] < p["idx"] < h3["idx"] and p["type"] == other]
            if not n1s or not n2s:
                continue
            pick = min if other == "low" else max
            n1 = pick(n1s, key=lambda p: p["price"])
            n2 = pick(n2s, key=lambda p: p["price"])
            conf = (42.0 + (1.0 - err / tol) * 24.0 + min(10.0, prom * 3.0)
                    + max(0.0, 16.0 - (last_idx - h3["idx"]) * 0.3))
            cand = (round(min(95.0, conf), 1), h1, h2, h3, n1, n2, err, prom)
            if best is None or cand[0] > best[0]:
                best = cand
        if not best:
            continue
        conf, h1, h2, h3, n1, n2, err, prom = best
        dx = n2["idx"] - n1["idx"]
        slope = (n2["price"] - n1["price"]) / dx if dx else 0.0
        neck_end = n2["price"] + slope * (last_idx - n2["idx"])
        neck_slope_pct = (slope * (last_idx - n1["idx"])) / ((n1["price"] + n2["price"]) / 2.0) * 100.0
        if kind == "head_and_shoulders":
            names = ("좌어깨", "머리", "우어깨")
        else:
            names = ("왼어깨", "머리", "오른어깨")
        checks = [
            {"rule": "머리 우위", "status": "pass", "value": round(prom, 2),
             "detail": f"머리 {_fmt_price(h2['price'])} vs 양 어깨 {_fmt_price(h1['price'])} · "
                       f"{_fmt_price(h3['price'])} — {prom:.2f}% 차이"},
            {"rule": "어깨 대칭", "status": "pass", "value": round(err, 2),
             "detail": f"좌우 어깨 오차 {err:.2f}% (기준 {tol:.2f}% 이내)"},
            {"rule": "넥라인", "status": "pass",
             "detail": f"두 골짜기 {_fmt_price(n1['price'])} → {_fmt_price(n2['price'])} · "
                       f"마지막 봉까지 기울기 {neck_slope_pct:+.1f}%"},
            {"rule": "최근성", "status": "pass", "value": int(last_idx - h3["idx"]),
             "detail": f"오른쪽 어깨가 마지막 봉보다 {last_idx - h3['idx']}봉 전"},
        ]
        points = [_pivot_ref(h1, names[0]), _pivot_ref(n1), _pivot_ref(h2, names[1]),
                  _pivot_ref(n2), _pivot_ref(h3, names[2])]
        labels = [_pivot_ref(h1, names[0]), _pivot_ref(h2, names[1]), _pivot_ref(h3, names[2])]
        neckline = {
            "name": "넥라인",
            "level": _round_price(neck_end),
            "from": {"idx": int(n1["idx"]), "price": n1["price"]},
            "to": {"idx": int(last_idx), "price": _round_price(neck_end)},
        }
        summary = (
            f"{PATTERN_LABELS[kind]} — {names[1]} {_fmt_price(h2['price'])} (양 어깨 대비 {prom:.2f}%), "
            f"좌우 어깨 오차 {err:.2f}%, 넥라인 {_fmt_price(n1['price'])} → {_fmt_price(n2['price'])}."
        )
        out.append({
            "kind": kind,
            "kind_label": PATTERN_LABELS[kind],
            "family": "reversal",
            "confidence": conf,
            "checks": checks,
            "lines": [],
            "polygon": None,
            "points": points,
            "labels": labels,
            "neckline": neckline,
            "error_pct": round(err, 2),
            "span_bars": int(last_idx - h1["idx"]),
            "start_idx": int(h1["idx"]),
            "end_idx": int(last_idx),
            "summary": summary,
        })
    return out


def detect_chart_patterns(bars, max_patterns: int = 6, lookback: int = 160) -> dict:
    """대표 차트 패턴 자동 탐지 — 삼각수렴·쐐기·채널·쌍바닥/쌍봉·헤드앤숄더.

    실제 캔들 피벗으로 검증되는 것만 담는다. 없으면 status='none' + NO_PATTERN_MESSAGE.
    """
    clean = normalize_bars(bars)
    n = len(clean)
    base = {"ok": True, "status": "none", "patterns": [], "count": 0,
            "message": NO_PATTERN_MESSAGE, "threshold_pct": None, "pivot_count": 0,
            "disclaimer": PATTERN_DISCLAIMER}
    if n < 40:
        return {**base, "message": "캔들이 40개 미만이라 패턴을 찾지 않습니다."}
    thr = auto_threshold(clean)
    pivots = detect_pivots(clean, thr)
    last_idx = n - 1
    window_start = max(0, n - int(lookback))
    recent = [p for p in pivots if p["idx"] >= window_start]
    if len(recent) < 4:
        return {**base, "threshold_pct": round(thr, 3), "pivot_count": len(recent)}
    candidates: list[dict] = []
    candidates += _detect_trend_structures(clean, recent, last_idx, thr)
    candidates += _detect_double(clean, recent, last_idx, thr)
    candidates += _detect_head_shoulders(clean, recent, last_idx, thr)
    best_by_kind: dict[str, dict] = {}
    for cand in candidates:
        prev = best_by_kind.get(cand["kind"])
        if prev is None or cand["confidence"] > prev["confidence"]:
            best_by_kind[cand["kind"]] = cand
    ordered = sorted(best_by_kind.values(), key=lambda c: (-c["confidence"], -c["span_bars"]))[:max_patterns]
    if not ordered:
        return {**base, "threshold_pct": round(thr, 3), "pivot_count": len(recent)}
    return {
        "ok": True,
        "status": "ok",
        "patterns": ordered,
        "count": len(ordered),
        "message": ordered[0]["summary"],
        "threshold_pct": round(thr, 3),
        "pivot_count": len(recent),
        "disclaimer": PATTERN_DISCLAIMER,
    }


# ------------------------------------------------------------------ 8) 점선 참고 구간(예측 아님)
REFERENCE_ZONE_NOTE = "규칙 기반 참고 구간(예측 아님)"


def _zone_anchor(mid: float, sr: dict | None, vp: dict | None) -> str | None:
    notes: list[str] = []
    if sr and mid > 0:
        for key, word in (("resistances", "저항"), ("supports", "지지")):
            for lv in sr.get(key) or []:
                price = float(lv.get("price") or 0)
                if price > 0 and abs(mid - price) / mid * 100.0 <= 0.35:
                    notes.append(f"{word} {_fmt_price(price)} 부근")
    if vp and mid > 0:
        poc = vp.get("poc") or {}
        if poc.get("price") and abs(mid - poc["price"]) / mid * 100.0 <= 0.35:
            notes.append(f"매물대 최대 지점 {_fmt_price(poc['price'])} 부근")
        for band in vp.get("bands") or []:
            lo, hi = float(band.get("low") or 0), float(band.get("high") or 0)
            if lo > 0 and lo <= mid <= hi:
                notes.append(f"매물대 {_fmt_price(lo)}–{_fmt_price(hi)} 안")
                break
    if not notes:
        return None
    return " · ".join(dict.fromkeys(notes))


def reference_zones(wave: dict | None, sr: dict | None = None, vp: dict | None = None) -> list[dict]:
    """파동 오버레이와 함께 그리는 A·B파 참고 구간 — 매물대·지지/저항에 맞닿으면 그 이름을 남긴다.

    화면에서는 점선 테두리와 '규칙 기반 참고 구간(예측 아님)' 라벨로만 표시한다.
    """
    if not wave or not wave.get("points"):
        return []
    pts = wave["points"]
    impulse = [p for p in pts if (p.get("label") or "") in ("", "(1)", "(2)", "(3)", "(4)", "(5)")]
    if len(impulse) < 6:
        return []
    p0, p4, p5 = impulse[0], impulse[4], impulse[5]
    up = p5["price"] > p0["price"]
    w5 = abs(p5["price"] - p4["price"])
    if w5 <= 0:
        return []
    zones: list[dict] = []

    def _zone(name: str, a: float, b: float, from_idx: int) -> dict:
        lo, hi = min(a, b), max(a, b)
        mid = (lo + hi) / 2.0
        return {
            "name": name,
            "low": _round_price(lo),
            "high": _round_price(hi),
            "from_idx": int(from_idx),
            "note": REFERENCE_ZONE_NOTE,
            "anchor": _zone_anchor(mid, sr, vp),
        }

    if up:
        z_a, z_b = p5["price"] - w5 * 0.382, p5["price"] - w5 * 0.618
    else:
        z_a, z_b = p5["price"] + w5 * 0.382, p5["price"] + w5 * 0.618
    zones.append(_zone("A파 참고 구간 · 5파의 38.2~61.8% 되돌림", z_a, z_b, p5["idx"]))

    a_pt = next((p for p in pts if p.get("label") == "(A)"), None)
    if a_pt:
        w_a = abs(a_pt["price"] - p5["price"])
        if w_a > 0:
            if up:
                b_a, b_b = a_pt["price"] + w_a * 0.382, a_pt["price"] + w_a * 0.618
            else:
                b_a, b_b = a_pt["price"] - w_a * 0.382, a_pt["price"] - w_a * 0.618
            zones.append(_zone("B파 참고 구간 · A파의 38.2~61.8% 되돌림", b_a, b_b, a_pt["idx"]))
    return zones


# ------------------------------------------------------------------ 8.5) KST 시간대 히트맵 (v100)
WEEKDAY_KR = ("월", "화", "수", "목", "금", "토", "일")
HEATMAP_DISCLAIMER = "최근 실데이터 기반 참고 통계이며 미래 변동성을 예측하지 않습니다."
HEATMAP_METHOD_NOTE = (
    "KST(UTC+9) 기준 1시간봉을 요일×시간대로 집계했습니다. "
    "변동폭은 봉마다 (고가−저가)÷시가×100 의 평균, 거래량 배수(RVOL)는 전체 시간 평균 거래량 대비 배수입니다. "
    "표본이 적은 칸은 흐리게 표시합니다."
)
HEATMAP_LOW_SAMPLE = 3
HEATMAP_BLOCK_HOURS = 4


def _heatmap_stat(sum_range: float, n: int, sum_vol: float, overall_avg_vol: float) -> dict:
    """누적값(변동폭 합·표본 수·거래량 합) → 셀 통계."""
    if n <= 0:
        return {"n": 0, "vol_pct": None, "rvol": None, "low_sample": True}
    rvol = (sum_vol / n) / overall_avg_vol if overall_avg_vol and overall_avg_vol > 0 else None
    return {
        "n": n,
        "vol_pct": round(sum_range / n, 4),
        "rvol": round(rvol, 3) if rvol is not None else None,
        "low_sample": n < HEATMAP_LOW_SAMPLE,
    }


def compute_kst_heatmap(bars) -> dict:
    """1시간봉 캔들 → KST(UTC+9) 요일(월~일)×시각(00~23) 변동폭·거래량 배수 히트맵.

      · vol_pct = 셀 안 봉들의 ((high-low)/open*100) 평균
      · rvol    = 셀 평균 거래량 ÷ 전체 시간 평균 거래량
      · hours   = 요일을 합쳐 시각별로 다시 묶은 값(요약 줄·모바일용)
      · blocks  = 4시간 묶음(00–03 … 20–23) × 요일
    """
    clean = normalize_bars(bars)
    # acc[d][h] = [변동폭 합, 표본 수, 거래량 합]
    acc = [[[0.0, 0, 0.0] for _ in range(24)] for _ in range(7)]
    used_t: list[int] = []
    for bar in clean:
        t_ms = bar.get("t")
        if t_ms is None:
            continue
        dt = datetime.fromtimestamp(t_ms / 1000.0, KST)
        d, h = dt.weekday(), dt.hour
        rng = (bar["h"] - bar["l"]) / bar["o"] * 100.0 if bar["o"] > 0 else 0.0
        cell = acc[d][h]
        cell[0] += rng
        cell[1] += 1
        cell[2] += bar["v"]
        used_t.append(t_ms)

    total_n = sum(acc[d][h][1] for d in range(7) for h in range(24))
    total_vol = sum(acc[d][h][2] for d in range(7) for h in range(24))
    total_range = sum(acc[d][h][0] for d in range(7) for h in range(24))
    overall_avg_vol = (total_vol / total_n) if total_n else 0.0
    overall_avg_vol_pct = (total_range / total_n) if total_n else None

    cells: list[dict] = []
    for d in range(7):
        for h in range(24):
            sr, n, sv = acc[d][h]
            stat = _heatmap_stat(sr, n, sv, overall_avg_vol)
            cells.append({"d": d, "h": h, "weekday": WEEKDAY_KR[d], **stat})

    hours: list[dict] = []
    for h in range(24):
        sr = sum(acc[d][h][0] for d in range(7))
        n = sum(acc[d][h][1] for d in range(7))
        sv = sum(acc[d][h][2] for d in range(7))
        hours.append({"h": h, **_heatmap_stat(sr, n, sv, overall_avg_vol)})

    weekdays: list[dict] = []
    for d in range(7):
        sr = sum(acc[d][h][0] for h in range(24))
        n = sum(acc[d][h][1] for h in range(24))
        sv = sum(acc[d][h][2] for h in range(24))
        weekdays.append({"d": d, "weekday": WEEKDAY_KR[d], **_heatmap_stat(sr, n, sv, overall_avg_vol)})

    blocks: list[dict] = []
    span = HEATMAP_BLOCK_HOURS
    for b in range(0, 24, span):
        days: list[dict] = []
        for d in range(7):
            sr = sum(acc[d][h][0] for h in range(b, min(24, b + span)))
            n = sum(acc[d][h][1] for h in range(b, min(24, b + span)))
            sv = sum(acc[d][h][2] for h in range(b, min(24, b + span)))
            days.append({"d": d, "weekday": WEEKDAY_KR[d], **_heatmap_stat(sr, n, sv, overall_avg_vol)})
        blocks.append({
            "block": b // span,
            "start_hour": b,
            "end_hour": min(23, b + span - 1),
            "label": f"{b:02d}–{min(23, b + span - 1):02d}",
            "days": days,
        })

    filled = [c for c in cells if c["n"] > 0]
    rvols = [c["rvol"] for c in filled if c["rvol"] is not None]
    return {
        "cells": cells,
        "hours": hours,
        "weekdays": weekdays,
        "blocks": blocks,
        "overall": {
            "count": total_n,
            "days": round(total_n / 24.0, 1) if total_n else 0.0,
            "avg_vol_pct": round(overall_avg_vol_pct, 4) if overall_avg_vol_pct is not None else None,
            "avg_volume": round(overall_avg_vol, 4),
            "filled_cells": len(filled),
            "vol_pct_min": min((c["vol_pct"] for c in filled), default=None),
            "vol_pct_max": max((c["vol_pct"] for c in filled), default=None),
            "rvol_min": min(rvols, default=None),
            "rvol_max": max(rvols, default=None),
        },
        "window": {
            "start": _kst_iso(min(used_t)) if used_t else None,
            "end": _kst_iso(max(used_t)) if used_t else None,
        },
        "low_sample_threshold": HEATMAP_LOW_SAMPLE,
        "block_hours": HEATMAP_BLOCK_HOURS,
        "disclaimer": HEATMAP_DISCLAIMER,
        "method_note": HEATMAP_METHOD_NOTE,
    }


# ------------------------------------------------------------------ 9) 묶음 응답
def analyze_chart(bars, symbol: str = "BTCUSDT", interval: str = "5m") -> dict:
    """klines 캔들 → 파동(기본·대안) + 체크리스트 + 지지/저항 + 매물대 묶음."""
    clean = normalize_bars(bars)
    generated_at = datetime.now(KST).replace(microsecond=0).isoformat()
    if not clean:
        return {
            "ok": True,
            "status": "insufficient",
            "status_label": EMPTY_STATUS_LABEL["insufficient"],
            "status_message": "캔들이 없어 분석하지 못했습니다.",
            "symbol": symbol,
            "interval": interval,
            "generated_at": generated_at,
            "bar_count": 0,
            "current_price": None,
            "change_pct": None,
            "change_1bar_pct": None,
            "wave": {"status": "insufficient", "threshold_pct": None, "primary": None,
                     "alternative": None, "pivots": []},
            "checks": [],
            "summary": "",
            "support_resistance": {"resistances": [], "supports": [], "current_price": None},
            "volume_profile": compute_volume_profile([], 0, 0.30),
            "volume_attention": compute_rvol([]),
            "fibonacci": auto_fibonacci([]),
            "patterns": detect_chart_patterns([]),
            "reference_zones": [],
            "disclaimer": DISCLAIMER,
            "method_note": METHOD_NOTE,
        }

    current_price = clean[-1]["c"]
    prev_close = clean[-2]["c"] if len(clean) >= 2 else clean[-1]["o"]
    first_open = clean[0]["o"]
    change_pct = (current_price - first_open) / first_open * 100.0 if first_open > 0 else 0.0
    change_1bar = (current_price - prev_close) / prev_close * 100.0 if prev_close > 0 else 0.0

    waves = analyze_elliott_waves(clean)
    sr = detect_support_resistance(clean, current_price, pivots=waves.get("pivots"))
    vp = compute_volume_profile(clean, 0, 0.30)
    rvol = compute_rvol(clean, 20)
    fib = auto_fibonacci(clean)
    patterns = detect_chart_patterns(clean)

    status = waves["status"]
    primary = waves.get("primary")
    alternative = waves.get("alternative")
    zones = reference_zones(primary, sr, vp)
    return {
        "ok": True,
        "status": status,
        "status_label": EMPTY_STATUS_LABEL.get(status, status),
        "status_message": (primary["summary"] if primary else
                           waves.get("message") or EMPTY_STATUS_MESSAGE.get(status, "")),
        "symbol": symbol,
        "interval": interval,
        "generated_at": generated_at,
        "bar_count": len(clean),
        "first_time": _kst_iso(clean[0]["t"]),
        "last_time": _kst_iso(clean[-1]["t"]),
        "current_price": _round_price(current_price),
        "change_pct": round(change_pct, 2),
        "change_1bar_pct": round(change_1bar, 2),
        "window_high": _round_price(max(b["h"] for b in clean)),
        "window_low": _round_price(min(b["l"] for b in clean)),
        "wave": {
            "status": status,
            "threshold_pct": waves.get("threshold_pct"),
            "candidate_count": waves.get("candidate_count", 0),
            "pivot_count": len(waves.get("pivots") or []),
            "primary": primary,
            "alternative": alternative,
        },
        "checks": primary["checks"] if primary else [],
        "summary": primary["summary"] if primary else (waves.get("message") or ""),
        "support_resistance": sr,
        "volume_profile": vp,
        "volume_attention": rvol,
        "fibonacci": fib,
        "patterns": patterns,
        "reference_zones": zones,
        "disclaimer": DISCLAIMER,
        "method_note": METHOD_NOTE,
    }


if __name__ == "__main__":  # pragma: no cover — 로컬 확인용
    import json
    import sys

    data = json.loads(open(sys.argv[1], encoding="utf-8").read())
    rows = [{"t": r[0], "o": float(r[1]), "h": float(r[2]), "l": float(r[3]), "c": float(r[4]), "v": float(r[5])}
            for r in data]
    out = analyze_chart(rows, "BTCUSDT", "5m")
    print(json.dumps(out, ensure_ascii=False, indent=1)[:4000])
