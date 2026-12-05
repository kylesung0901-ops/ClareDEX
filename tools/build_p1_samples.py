"""P1 정보 카드 v1 — 실제 원문 데이터로 카드 샘플 20건을 만들고 측정한다.

사용:
    python3 tools/build_p1_samples.py --out claredex-samples/p1

· DART: 운영 사이트(claredex.com)이 실제로 발행한 국내 공시의 접수번호로 원문 표를 다시 읽어 파싱한다.
· SEC: 공시 index → primary document·Exhibit 을 직접 읽는다.
· 매크로: BLS 공개 API 실제 값, Fed·한국은행 보도자료 실제 본문.
· 코인: 업비트 현재 시세(전일 종가·24시간 고저)로 급변 단계 카드, 거래소 공지 실제 피드.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import card  # noqa: E402
import collector  # noqa: E402
import config  # noqa: E402
import content  # noqa: E402
import macro_results  # noqa: E402
import server  # noqa: E402

UA = {"User-Agent": "ClareDEX/1.0 (AdminContact@claredex.com)"}


def fetch_text(url: str, timeout: int = 25) -> str:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as response:
        raw = response.read()
    try:
        return raw.decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return raw.decode("cp949", "replace")


def fetch_json(url: str):
    return json.loads(fetch_text(url))


def live_posts() -> list[dict]:
    data = fetch_json("https://www.claredex.com/api/posts?limit=200")
    return data.get("posts") or []


def html_to_text(html: str) -> str:
    html = re.sub(r"<script.*?</script>", " ", html, flags=re.S | re.I)
    html = re.sub(r"<style.*?</style>", " ", html, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"&nbsp;", " ", text)
    text = re.sub(r"&[a-z]+;", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def fake_page(post: dict, index: int) -> str:
    page = dict(post)
    page.setdefault("id", index)
    page.setdefault("recap", [])
    page.setdefault("image_path", None)
    return server.build_post_page(page)


def write_sample(out: Path, index: int, label: str, post: dict, extra: dict | None = None) -> dict:
    short = re.split(r"\s[—:|]\s|\(", (post.get("title") or label))[0]
    slug = re.sub(r"[^0-9A-Za-z가-힣]+", "-", short)[:36].strip("-")
    name = f"{index:02d}-{label}-{slug}"
    card_dict = post.get("card") or {}
    violations = card.gate(card_dict, post) if card_dict else [{"code": "missing_card", "label": "카드 없음"}]
    body = [
        f"# [{label}] {post.get('title')}",
        "",
        f"- 등급: {post.get('importance')} · 신뢰도: {card_dict.get('confidence')} "
        f"({card_dict.get('confidence_reason')})",
        f"- 출처: {post.get('source_name')} · 발표 {card_dict.get('source', {}).get('published_at')} "
        f"· 확인 {post.get('verified_at')} · 지연 {card_dict.get('source', {}).get('latency_min')}분",
        f"- 품질 게이트: {'통과' if not violations else '차단 ' + ', '.join(v['code'] for v in violations)}",
        "",
        "## 한 줄 결론",
        card_dict.get("one_line") or post.get("conclusion") or "",
        "",
        "## 무엇이 확정됐나",
        card_dict.get("what_happened") or "",
        "",
        "## 숫자",
    ]
    for num in card_dict.get("numbers") or []:
        body.append(f"- {num.get('label')}: {num.get('display') or card.fmt_num(num.get('actual'), num.get('unit') or '')}"
                    + (f" · {num.get('derived')}" if num.get("derived") else "")
                    + (f"  (원문 칸: {num.get('source_field')})" if num.get("source_field") else ""))
    body += ["", "## 맥락"] + [f"- {c}" for c in card_dict.get("context") or []] or ["- 없음"]
    history = card_dict.get("history")
    body += ["", "## 과거 기록"]
    if history:
        body.append(f"- {history.get('basis')} · n={history.get('n')} · {history.get('period')}")
        body.append(f"- 중앙값 {history.get('median')}% · 범위 {history.get('min')}~{history.get('max')}% "
                    f"· 상승 {history.get('up')}/하락 {history.get('down')}")
        body.append(f"- 산식: {history.get('formula')}")
        body.append(f"- {history.get('disclaimer')}")
    else:
        body.append("- 표시하지 않음(표본 부족 또는 주가 데이터 라이선스 미확정)")
    body += ["", "## 다음 확인"] + [f"- {n.get('when_kst') or '시점 미정'} · {n.get('what')}"
                                for n in card_dict.get("next_checkpoints") or []]
    body += ["", "## 등급 근거", f"- {post.get('importance')}: {card_dict.get('importance_reason')}"]
    if extra:
        body += ["", "## 비고"] + [f"- {k}: {v}" for k, v in extra.items()]
    (out / f"{name}.md").write_text("\n".join(body) + "\n", encoding="utf-8")
    (out / f"{name}.html").write_text(fake_page(post, index), encoding="utf-8")
    return {
        "index": index, "label": label, "title": post.get("title"), "type": card_dict.get("type"),
        "importance": post.get("importance"), "gate": [v["code"] for v in violations],
        "one_line_differs": bool(card_dict.get("one_line")) and card_dict.get("one_line") != card_dict.get("what_happened"),
        "derived_count": sum(1 for n in card_dict.get("numbers") or [] if n.get("derived")),
        "numbers_count": len(card_dict.get("numbers") or []),
        "confidence": card_dict.get("confidence"),
        "latency_min": (card_dict.get("source") or {}).get("latency_min"),
        "stage": card_dict.get("stage"),
        "file": f"{name}.md",
    }


def dart_samples(posts: list[dict], wanted: dict[str, int]) -> list[dict]:
    rows = []
    counts: dict[str, int] = {}
    seen_corp: set[str] = set()
    for post in posts:
        if post.get("source_name") != "금감원 DART":
            continue
        m = re.search(r"rcpNo=(\d+)", post.get("source_url") or "")
        if not m:
            continue
        title = str(post.get("title") or "")
        corp = title.split(" ")[0]
        report = title[len(corp):].strip()
        kind = card.dart_type(report)
        if not kind or counts.get(kind, 0) >= wanted.get(kind, 0):
            continue
        if corp in seen_corp:
            continue
        rcept = m.group(1)
        body = collector.dart_report_text(rcept)
        if not body:
            continue
        row = {"corp_name": corp, "report_nm": report, "rcept_no": rcept, "rcept_dt": rcept[:8],
               "market": "", "link": post.get("source_url"),
               "published_kst": config.parse_kst(post["published_at"]) if post.get("published_at") else None}
        built = content.dart_post(row, config.iso_kst(), source_text=body)
        if not built.get("card"):
            continue
        seen_corp.add(corp)
        counts[kind] = counts.get(kind, 0) + 1
        rows.append(built)
    return rows


def sec_samples(posts: list[dict], limit: int = 4) -> list[dict]:
    out: list[dict] = []
    for post in posts:
        if len(out) >= limit:
            break
        if post.get("source_name") == "미 SEC EDGAR":
            url = post.get("source_url") or ""
            m = re.search(r"/data/(\d+)/(\d+)/([0-9-]+)-index\.htm", url)
            if not m:
                continue
            cik, nodash, accession = m.groups()
            title = post.get("title") or ""
            ticker_match = re.search(r"\(([A-Z]{1,6})\)", title)
            ticker = ticker_match.group(1) if ticker_match else ""
            name_ko = title.split("(")[0].strip()
            index_html = fetch_text(url)
            links = re.findall(r'href="([^"]+\.htm)"', index_html)
            primary = None
            for link in links:
                direct = link.split("/ix?doc=", 1)[1] if "/ix?doc=" in link else link
                if re.search(r"_(8k|10q|10k|8k2)\.htm", direct.lower()):
                    primary = direct
                    break
            if not primary:
                for link in links:
                    direct = link.split("/ix?doc=", 1)[1] if "/ix?doc=" in link else link
                    if "Archives" in direct and "ex" not in direct.lower() and not direct.endswith("index.htm"):
                        primary = direct
                        break
            if not primary:
                continue
            primary_url = primary if primary.startswith("http") else "https://www.sec.gov" + primary
            body = html_to_text(fetch_text(primary_url))
            exhibit = ""
            for priority in ("ex4-1", "ex99-1"):
                link = next((l for l in links if priority in l.lower()), None)
                if link:
                    exhibit = html_to_text(fetch_text(link if link.startswith("http") else "https://www.sec.gov" + link))
                    break
            form_match = re.search(r"\b(8-K|10-Q|10-K)\b", title)
            form = form_match.group(1) if form_match else (
                "8-K" if "FORM 8-K" in body.upper() else "10-Q" if "FORM 10-Q" in body.upper() else "10-K")
            items = ",".join(sorted(set(re.findall(r"ITEM (\d+\.\d+)", body))))
            filing = {"form": form, "items": items, "filingDate": (post.get("published_at") or "")[:10],
                      "acceptanceDateTime": post.get("published_at") or "",
                      "accessionNumber": accession, "index_url": url}
            company = {"ticker": ticker, "name": name_ko, "name_ko": name_ko, "cik": cik}
            built = content.sec_post(company, filing, config.iso_kst(), source_text=body, exhibit_text=exhibit)
            if built.get("card"):
                out.append(built)
        elif post.get("source_name") == "미 증권거래위원회" and "SEC Charges" in (post.get("title") or "") \
                and sum(1 for p in out if p.get("source_name") == "미 증권거래위원회") < 2:
            body = html_to_text(fetch_text(post.get("source_url") or ""))
            if not body:
                continue
            card_dict, level = card.sec_press_card(
                (post.get("title") or "")[:120], body,
                source={"name": "미 증권거래위원회", "url": post.get("source_url")},
                published_iso=post.get("published_at"), verified_at=config.iso_kst())
            built = {"title": post.get("title"), "category": "us-stock", "source_name": "미 증권거래위원회",
                     "source_grade": "1차 공식", "source_url": post.get("source_url"),
                     "verified_at": config.iso_kst(), "published_at": post.get("published_at"),
                     "card": card_dict, "importance": level, "topic": "sec-press"}
            built = content.with_card(built, card_dict, level)
            out.append(built)
    return out


def macro_samples() -> list[dict]:
    out: list[dict] = []
    calendar = config.load_calendar().get("events") or []
    jobs_event = next((e for e in calendar if "고용" in str(e.get("title"))), None)
    cpi_event = next((e for e in calendar if "CPI" in str(e.get("title"))), None)
    if jobs_event:
        try:
            data = macro_results.build_jobs_result(jobs_event.get("datetime_kst"))
            if data:
                post, _ = macro_results.build_result_post(
                    jobs_event, data, config.iso_kst(),
                    history=macro_results._history_for("employment", False))
                out.append(post)
        except Exception as exc:  # noqa: BLE001
            print("jobs 실패:", exc)
    try:
        cpi = macro_results.build_cpi_result()
        if cpi:
            event = cpi_event or {"id": "bls-cpi-latest", "title": "미 소비자물가지수(CPI)",
                                  "org": "미 노동통계국(BLS)", "datetime_kst": config.iso_kst(),
                                  "importance": "S"}
            post, _ = macro_results.build_result_post(event, cpi, config.iso_kst(),
                                                      history=macro_results._history_for("cpi", False))
            out.append(post)
    except Exception as exc:  # noqa: BLE001
        print("cpi 실패:", exc)
    try:
        jolts = macro_results.bls_indicator_result("JTS000000000000000JOL", "구인건수(JOLTS)", "천건")
        if jolts:
            event = {"id": "bls-jolts-latest", "title": "미 구인·이직 보고서(JOLTS)",
                     "org": "미 노동통계국(BLS)", "datetime_kst": config.iso_kst(), "importance": "A"}
            post, _ = macro_results.build_result_post(event, jolts, config.iso_kst(), history=None)
            out.append(post)
    except Exception as exc:  # noqa: BLE001
        print("jolts 실패:", exc)
    # Fed 보도자료 — 달러 기준액이 있는 최근 보도자료 하나. 영어 원문은 화면에 넣지 않는다.
    try:
        xml = macro_results._http_text(macro_results.FED_RSS)
        for raw in re.findall(r"<item>(.*?)</item>", xml, re.S)[:10]:
            def _tag(name: str) -> str:
                found = re.search(rf"<{name}>(.*?)</{name}>", raw, re.S)
                return re.sub(r"^\s*<!\[CDATA\[|\]\]>\s*$", "", (found.group(1) if found else "")).strip()

            title = _tag("title")
            link = _tag("link")
            if not link.startswith("http"):
                continue
            body = html_to_text(macro_results._http_text(link))
            dollars = re.findall(r"\$\s?[\d,.]+\s?(?:billion|million|trillion)?", body)
            if not dollars:
                continue
            lowered = title.lower()
            if "fednow" in lowered:
                topic = "FedNow 자금이체 중개 허용 최종규칙"
            elif "dollar thresholds" in lowered:
                topic = "진실대출법·리스 규정 적용 기준액"
            elif "appraisal" in lowered:
                topic = "고비용 주택담보대출 감정평가 면제 기준액"
            elif "first bancorp" in lowered:
                topic = "은행 지주회사 신청 승인"
            else:
                topic = "연준 보도자료"
            numbers = [{"label": "원문 기준액", "actual": None,
                        "derived": f"{dollars[0]} 기준 (원문 표기)",
                        "source_field": "보도자료 본문"}]
            card_dict, level = card.press_card(
                topic_ko=topic,
                summary_ko=f"미 연준, {topic} — {dollars[0]} 기준",
                source={"name": "미 연방준비제도(Fed)", "url": link},
                numbers=numbers, published_iso=config.iso_kst(), verified_at=config.iso_kst(),
                assets=["나스닥", "미 국채", "BTC"], importance="B",
                context=["보도자료 본문에서 확인한 기준액만 표시합니다."])
            post = {"title": f"미 연준, {topic}", "category": "macro", "source_name": "미 연방준비제도(Fed)",
                    "source_grade": "1차 공식", "source_url": link, "verified_at": config.iso_kst(),
                    "published_at": config.iso_kst(), "topic": "fed-press"}
            out.append(content.with_card(post, card_dict, level))
            break
    except Exception as exc:  # noqa: BLE001
        print("fed 실패:", exc)
    # 한국은행 보도자료 — 한국어 본문에서 확인한 수치만.
    try:
        bok_post = next((p for p in live_posts() if p.get("source_name") == "한국은행"), None)
        if bok_post:
            body = html_to_text(fetch_text(bok_post.get("source_url") or ""))
            found = re.findall(r"(\d[\d,.]*\s?(?:%|조원|억원|만원|원|명|가구))", body)
            numbers = []
            for token in found[:2]:
                idx = body.find(token)
                excerpt = re.sub(r"\s+", " ", body[max(0, idx - 40):idx + len(token)]).strip()
                numbers.append({"label": "원문 수치", "actual": None, "derived": excerpt[:80],
                                "source_field": "한국은행 보도자료"})
            title = (bok_post.get("title") or "").replace("한국은행,", "").strip()
            card_dict, level = card.press_card(
                topic_ko=title[:60],
                summary_ko=f"한국은행, {title[:44]} 발표" + (f" — {found[0]}" if found else ""),
                source={"name": "한국은행", "url": bok_post.get("source_url")},
                numbers=numbers, published_iso=bok_post.get("published_at"),
                verified_at=config.iso_kst(), assets=["원화 환율", "국고채", "코스피", "BTC"],
                importance="A", context=["한국은행 보도자료 본문에서 확인한 수치입니다."])
            post = {"title": bok_post.get("title"), "category": "macro", "source_name": "한국은행",
                    "source_grade": "1차 공식", "source_url": bok_post.get("source_url"),
                    "verified_at": config.iso_kst(), "published_at": bok_post.get("published_at"),
                    "topic": "bok-press"}
            out.append(content.with_card(post, card_dict, level))
    except Exception as exc:  # noqa: BLE001
        print("bok 실패:", exc)
    return out


def coin_samples(limit: int = 4) -> list[dict]:
    out: list[dict] = []
    now = config.iso_kst()
    tickers = fetch_json("https://api.upbit.com/v1/ticker?markets=KRW-BTC,KRW-ETH")
    values: dict = {}
    by_market = {t["market"]: t for t in tickers}
    for market, prefix in (("KRW-BTC", "btc"), ("KRW-ETH", "eth")):
        t = by_market.get(market)
        if not t:
            continue
        values[f"{prefix}_krw"] = float(t["trade_price"])
        values[f"{prefix}_prev_close"] = float(t["prev_closing_price"])
        values[f"{prefix}_high_24h"] = float(t["high_price"])
        values[f"{prefix}_low_24h"] = float(t["low_price"])
    for symbol in ("BTC", "ETH"):
        low = values.get(f"{symbol.lower()}_low_24h")
        prev = values.get(f"{symbol.lower()}_prev_close")
        if not low or not prev:
            continue
        observed = round((low / prev - 1) * 100, 2)
        if observed >= 0:
            continue
        level = {"BTC": 3.0, "ETH": 3.0}
        signal = {"rule": {"id": f"{symbol.lower()}_drop", "kind": "price", "symbol": symbol,
                           "threshold": -level[symbol], "move": "급락", "op": "<="},
                  "item": {"value": low, "display": f"{low:,.0f}원", "as_of": now,
                           "source": "업비트", "source_url": "https://api.upbit.com/v1/ticker?markets=KRW-BTC,KRW-ETH"},
                  "observed": observed, "values": values,
                  "history": collector.coin_history(symbol, card.coin_stage(observed))}
        out.append(content.market_shock_post(signal, now))
        if len(out) >= 2:
            break
    # 김치프리미엄
    try:
        usd = collector._usd_btc()
        fx = collector._usdkrw()
        btc_krw = values.get("btc_krw")
        if btc_krw and usd and fx:
            premium = (btc_krw / (usd["price"] * fx["value"]) - 1) * 100
            values.update({"btc_usd": usd["price"], "usdkrw": fx["value"], "kimchi_premium": premium,
                           "funding_pct": None})
            signal = {"rule": {"id": "kimp_high", "kind": "kimp", "threshold": 3.0, "op": ">="},
                      "item": {"value": premium, "display": f"{premium:+.2f}%", "as_of": now,
                               "source": f"업비트·{usd['source']}·USD/KRW",
                               "source_url": "https://www.claredex.com/"},
                      "observed": premium, "values": values}
            out.append(content.market_shock_post(signal, now))
    except Exception as exc:  # noqa: BLE001
        print("kimp 실패:", exc)
    # 거래소 공지
    try:
        notices = collector.fetch_bithumb_notices() or collector.fetch_upbit_notices()
        picked = [n for n in notices if content.exchange_notice_kind(n.get("title") or "", n.get("category") or "")]
        if picked:
            picked.sort(key=lambda n: n.get("published_kst") or datetime.min.replace(tzinfo=config.KST), reverse=True)
            out.append(content.exchange_notice_post(picked[0], now, source_text=picked[0].get("source_text") or ""))
    except Exception as exc:  # noqa: BLE001
        print("거래소 실패:", exc)
    # 공포탐욕 위젯
    try:
        fng = collector._fng()
        item = {"key": "fear_greed", "value": fng.get("value"), "display": f"{fng.get('value')} · {fng.get('label')}",
                "source": fng.get("source"), "source_url": fng.get("url"), "as_of": fng.get("as_of")}
        card_dict = card.fng_widget_card(item, None, None)
        post = {"title": f"공포탐욕지수 {fng.get('value')} — {fng.get('label')}", "category": "coin",
                "source_name": "Alternative.me", "source_grade": "시장 데이터",
                "source_url": fng.get("url"), "verified_at": config.iso_kst(),
                "published_at": fng.get("as_of"), "topic": "fng-widget"}
        out.append(content.with_card(post, card_dict, card_dict.get("importance")))
    except Exception as exc:  # noqa: BLE001
        print("fng 실패:", exc)
    return out[:limit]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="claredex-samples/p1")
    args = parser.parse_args()
    out = (ROOT / args.out) if not Path(args.out).is_absolute() else Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    posts = live_posts()
    samples: list[dict] = []
    dart = dart_samples(posts, {"dart-supply": 2, "dart-rights": 1, "dart-cb": 1,
                                "dart-buyback": 1, "dart-manage": 1})
    sec = sec_samples(posts, limit=4)
    macro = macro_samples()
    coin = coin_samples(limit=5)
    ordered = ([("dart", p) for p in dart] + [("sec", p) for p in sec]
               + [("macro", p) for p in macro] + [("coin", p) for p in coin])
    summary = []
    for idx, (label, post) in enumerate(ordered[:20], start=1):
        summary.append(write_sample(out, idx, label, post))
    measurements = {
        "generated_at": config.iso_kst(),
        "count": len(summary),
        "by_label": {k: sum(1 for s in summary if s["label"] == k)
                     for k in ("dart", "sec", "macro", "coin")},
        "one_line_ne_what_happened": f"{sum(1 for s in summary if s['one_line_differs'])}/{len(summary)}",
        "numbers_with_derived": f"{sum(1 for s in summary if s['derived_count'] > 0)}/{len(summary)}",
        "dart_numbers_with_derived": (
            f"{sum(1 for s in summary if s['label'] == 'dart' and s['derived_count'] > 0)}/"
            f"{sum(1 for s in summary if s['label'] == 'dart')}"),
        "gate_blocked": sum(1 for s in summary if s["gate"]),
        "gate_reasons": sorted({code for s in summary for code in s["gate"]}),
        "sa_count": sum(1 for s in summary if s["importance"] in ("S", "A")),
        "sa_ratio": round(sum(1 for s in summary if s["importance"] in ("S", "A")) / max(1, len(summary)) * 100, 1),
        "importance": {lv: sum(1 for s in summary if s["importance"] == lv) for lv in ("S", "A", "B", "C")},
        "coin_stages": sorted({s["stage"] for s in summary if s["stage"]}),
        "samples": summary,
    }
    (out / "measurements.json").write_text(json.dumps(measurements, ensure_ascii=False, indent=2) + "\n",
                                           encoding="utf-8")
    lines = ["# 클레어덱스 P1 정보 카드 v1 — 실제 데이터 샘플", "",
             f"생성 {measurements['generated_at']} · {measurements['count']}건 "
             f"(DART {measurements['by_label']['dart']} · SEC {measurements['by_label']['sec']} · "
             f"매크로 {measurements['by_label']['macro']} · 코인 {measurements['by_label']['coin']})", "",
             "| # | 유형 | 제목 | 등급 | 카드 | 품질 게이트 |", "|---|---|---|---|---|---|"]
    for s in summary:
        lines.append(f"| {s['index']} | {s['label']} | {str(s['title'])[:60]} | {s['importance']} | "
                     f"{s['type']} | {'통과' if not s['gate'] else ', '.join(s['gate'])} |")
    lines += ["", "## 수락 기준 측정치", ""]
    for key in ("one_line_ne_what_happened", "numbers_with_derived", "dart_numbers_with_derived",
                "gate_blocked", "gate_reasons", "sa_ratio", "importance", "coin_stages"):
        lines.append(f"- {key}: {measurements[key]}")
    (out / "index.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({k: measurements[k] for k in ("count", "by_label", "one_line_ne_what_happened",
                                                    "dart_numbers_with_derived", "gate_blocked",
                                                    "sa_ratio", "coin_stages")}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
