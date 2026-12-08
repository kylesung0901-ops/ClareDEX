"""네이버 블로그 SEO 초안 생성기.

- 글마다 SEO 제목 / 키워드 5~8개 / 본문 HTML·텍스트 / 텔레그램·웹 CTA 를 만든다.
- 본문 이미지는 https://t.me/Clare_PerpDEX 로 연결되는 클릭 링크로 감싼다.
- CTA 문구는 최근 10개 초안과 difflib.SequenceMatcher 로 비교해 가장 겹치지 않는 조합을 고른다.
- 하단에 투자 유의 고지(디스클레이머)를 항상 포함한다. 신고 상태를 단정하는 문구는 넣지 않는다.
"""
from __future__ import annotations

import argparse
import difflib
import math
import re
import sys

import config
import utm

config.load_env()

import content  # noqa: E402
import db  # noqa: E402

INTRO = {
    "fomc-minutes": "{source}가 공개한 FOMC 의사록을 원문에서 직접 확인했습니다. 아래 내용은 확인된 사실만 정리한 것입니다.",
    "fomc-statement": "{source}가 발표한 FOMC 성명을 원문에서 확인했습니다. 확인된 내용만 정리했습니다.",
    "enforcement": "{source}가 공개한 제재·시정조치 발표를 원문에서 확인했습니다.",
    "survey": "{source}가 공개한 조사 결과를 원문에서 확인했습니다.",
    "payments": "{source}가 공개한 지급결제 관련 발표를 원문에서 확인했습니다.",
    "regulation": "{source}가 공개한 금융규제 관련 발표를 원문에서 확인했습니다.",
    "general-macro": "{source}가 공개한 공식 자료를 원문에서 확인했습니다.",
    "kr-macro": "{source}가 공개한 보도자료를 원문에서 확인했습니다. 확인된 내용과 수치만 정리했습니다.",
    "us-macro": "{source}가 발표한 공식 자료를 원문에서 확인했습니다. 수치와 발표 시각은 원문 그대로입니다.",
    "market-shock": "{source}의 실시간 수치가 클레어덱스 기준선을 넘어 정리했습니다. 관측값과 시각을 그대로 적었습니다.",
    "earnings": "{source}에 접수된 실적 관련 공시를 확인했습니다. 수치는 원문에서 직접 확인하실 수 있습니다.",
    "filing": "{source}에 접수된 공시를 확인했습니다. 아래 수치와 제출 서식은 원문에서 그대로 옮겼습니다.",
}

H2 = 'style="font-size:20px;font-weight:700;margin:28px 0 10px;color:#16150f;"'
P = 'style="font-size:16px;line-height:1.8;color:#2f2d28;margin:0 0 14px;"'
LI = 'style="font-size:16px;line-height:1.8;color:#2f2d28;margin:0 0 8px;"'
# 링크는 문단과 분리해 앞뒀 문단과 빈 줄 간격을 두고 한 줄로 보여준다
LINK_P = 'style="font-size:16px;line-height:1.8;margin:22px 0 26px;"'


def _normalize(text: str) -> str:
    return "".join(text.split())


def _similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, _normalize(a), _normalize(b)).ratio()


# P0-5: CTA 유사도는 '문자 n-gram 코사인'으로 잰다 — 0.6 이상이면 그대로 쓰지 않고 재생성한다.
#   (어절이 달라도 같은 문장 틀이면 n-gram 이 겹쳐 잡힌다. difflib 은 글자 순서에 민감해 과소평가했다.)
CTA_SIMILARITY_MAX = 0.6


def _char_ngrams(text: str, n: int = 3) -> dict[str, int]:
    normalized = _normalize(str(text or ""))
    if len(normalized) < n:
        return {normalized: 1} if normalized else {}
    out: dict[str, int] = {}
    for i in range(len(normalized) - n + 1):
        gram = normalized[i:i + n]
        out[gram] = out.get(gram, 0) + 1
    return out


def cta_similarity(a: str, b: str, n: int = 3) -> float:
    """문자 n-gram 코사인 유사도(0~1)."""
    va, vb = _char_ngrams(a, n), _char_ngrams(b, n)
    if not va or not vb:
        return 0.0
    dot = sum(count * vb.get(gram, 0) for gram, count in va.items())
    norm_a = math.sqrt(sum(count * count for count in va.values()))
    norm_b = math.sqrt(sum(count * count for count in vb.values()))
    if not norm_a or not norm_b:
        return 0.0
    return dot / (norm_a * norm_b)


def _fresh_cta(post: dict, telegram: str, web: str) -> tuple[str, str]:
    """0.6 이상 겹치는 CTA 는 이 글의 사실(원문·확인 시각·제목)을 붙여 다시 만든다."""
    source = str(post.get("source_name") or "공식 원문")
    title = str(post.get("title") or "")[:32]
    when = ""
    try:
        when = config.fmt_kst(config.parse_kst(post.get("verified_at")), "%m-%d %H:%M")
    except Exception:  # noqa: BLE001
        when = ""
    stamp = f"{source} {when} KST 확인" if when else f"{source} 확인"
    telegram = f"{telegram} 이 건은 {stamp} 기준입니다."
    web = f"{web} 「{title}」의 원문·수치는 {stamp}까지 확인한 값입니다."
    return telegram, web


def pick_cta(post: dict, recent: list[dict]) -> tuple[str, str, float]:
    topic = post.get("topic", "filing")
    telegram_variants = content.TELEGRAM_CTA.get(topic) or content.TELEGRAM_CTA["filing"]
    web_variants = content.WEB_CTA.get(topic) or content.WEB_CTA["filing"]
    recent_blob = [f"{d['telegram_cta']} {d['web_cta']}" for d in recent]

    best = (telegram_variants[0], web_variants[0], 1.0)
    for tg in telegram_variants:
        for web in web_variants:
            blob = f"{tg} {web}"
            worst = max((cta_similarity(blob, prev) for prev in recent_blob), default=0.0)
            if worst < best[2]:
                best = (tg, web, worst)
    tg, web, sim = best
    if sim >= CTA_SIMILARITY_MAX:
        tg, web = _fresh_cta(post, tg, web)
        sim = max((cta_similarity(f"{tg} {web}", prev) for prev in recent_blob), default=0.0)
    return tg, web, sim


# ---------------------------------------------------------------- 문맥 검사기 (PR #37)
# 복사·직접 발행 흐름은 그대로 두고, 붙여넣기 전에 '빠진 것·반복된 것'만 짚어 준다.

ISSUE_LABELS = {
    "image_telegram_link": "본문 이미지 안내에 텔레그램 링크 없음",
    "mid_telegram": "본문 중간 텔레그램 속보 안내 없음",
    "bottom_telegram": "하단 텔레그램 속보 안내 없음",
    "insight_link": "클레어덱스 더 깊은 인사이트 안내 없음",
    "repeated_sentence": "이전 초안과 같은 문장",
    "cta_similar": "이전 초안과 비슷한 CTA",
}


def _normalize(text: str) -> str:
    return "".join(str(text or "").split())


def draft_sentences(draft: dict) -> list[str]:
    """초안 본문(body_text)에서 반복 검사에 쓸 문장만 뽑는다(안내·고지 문구 제외)."""
    skip_words = ("텔레그램", "클레어덱스", "원문 링크", "투자 판단", "디스클레이머")
    out: list[str] = []
    for raw in re.split(r"[\n]+", str(draft.get("body_text") or "")):
        line = raw.strip().lstrip("-[] ").strip()
        if len(line) < 24:
            continue
        if line.startswith("http") or "t.me/" in line:
            continue
        if "· 1차 공식 ·" in line or line.count("·") >= 2 and "확인" in line:
            continue
        if any(word in line for word in skip_words):
            continue
        out.append(line)
    return out


def build_sentence_index(drafts: list[dict]) -> dict[str, set[int]]:
    """문장(정규화) → 그 문장이 들어 있는 초안 id 집합."""
    index: dict[str, set[int]] = {}
    for draft in drafts:
        for sentence in draft_sentences(draft):
            key = _normalize(sentence)
            if len(key) < 24:
                continue
            index.setdefault(key, set()).add(int(draft.get("id") or 0))
    return index


def context_issues(draft: dict, index: dict[str, set[int]] | None = None,
                   others: list[dict] | None = None) -> list[dict]:
    """초안 1건의 문맥 검사 — 빠진 안내와 이전 초안과 겹치는 문장."""
    issues: list[dict] = []
    html = str(draft.get("body_html") or "")
    text = str(draft.get("body_text") or "")
    draft_id = int(draft.get("id") or 0)
    telegram = config.TELEGRAM_URL

    image_block = html.split("</a></div>", 1)[0]
    if '<img' not in image_block or telegram not in image_block:
        issues.append({"code": "image_telegram_link", "severity": "warn",
                       "label": ISSUE_LABELS["image_telegram_link"]})
    # 중간 안내: 이미지 아래 ~ 하단 CTA 앞 구간에 텔레그램 링크가 한 번 더 있어야 한다.
    middle = html.split("</a></div>", 1)[-1]
    if html.count(telegram) < 2 or "텔레그램 실시간 속보" not in middle:
        issues.append({"code": "mid_telegram", "severity": "warn",
                       "label": ISSUE_LABELS["mid_telegram"]})
    if "텔레그램 속보 채널 열기" not in html or html.count(telegram) < 3:
        issues.append({"code": "bottom_telegram", "severity": "warn",
                       "label": ISSUE_LABELS["bottom_telegram"]})
    if config.WEB_URL.rstrip("/") not in html or "더 깊이" not in html:
        issues.append({"code": "insight_link", "severity": "warn",
                       "label": ISSUE_LABELS["insight_link"]})

    if index:
        repeated: list[str] = []
        for sentence in draft_sentences(draft):
            key = _normalize(sentence)
            owners = index.get(key) or set()
            if any(owner and owner != draft_id for owner in owners):
                repeated.append(sentence[:60])
        if repeated:
            issues.append({"code": "repeated_sentence", "severity": "bad",
                           "label": ISSUE_LABELS["repeated_sentence"],
                           "count": len(repeated), "samples": repeated[:3]})

    if others:
        own = f"{draft.get('telegram_cta') or ''} {draft.get('web_cta') or ''}"
        for other in others:
            if int(other.get("id") or 0) == draft_id:
                continue
            prev = f"{other.get('telegram_cta') or ''} {other.get('web_cta') or ''}"
            if own.strip() and cta_similarity(own, prev) >= CTA_SIMILARITY_MAX:
                issues.append({"code": "cta_similar", "severity": "warn",
                               "label": ISSUE_LABELS["cta_similar"],
                               "detail": f"초안 #{other.get('id')}"})
                break
    return issues


def review_drafts(drafts: list[dict]) -> dict[int, list[dict]]:
    """초안 목록 전체를 한 번에 검사한다(운영자 화면·API 공용)."""
    index = build_sentence_index(drafts)
    out: dict[int, list[dict]] = {}
    for draft in drafts:
        out[int(draft.get("id") or 0)] = context_issues(draft, index=index, others=drafts)
    return out


def build_draft(post: dict, recent: list[dict]) -> dict:
    verified = config.parse_kst(post["verified_at"])
    published = config.parse_kst(post["published_at"]) if post.get("published_at") else None
    topic = post.get("topic", "filing")
    intro = INTRO.get(topic, INTRO["filing"]).format(source=post["source_name"])
    meta_line = (
        (f"원문 발표 {config.fmt_kst(published, '%Y-%m-%d %H:%M')} KST · " if published else "")
        + f"클레어덱스 확인 {config.fmt_kst(verified, '%Y-%m-%d %H:%M')} KST"
    )

    seo_title = content.seo_title_for(post)
    keywords = content.keywords_for(post)
    # 글 단위 고유 주소(/p/<id>) — 블로그에서 우리 글로 오는 링크는 해시 주소가 아니라 이 글 주소로 보낸다.
    # P0-2: utm_campaign 에 글 id 를 넣어 어느 글이 유입을 만들었는지까지 본다.
    campaign = f"p{int(post['id'])}" if post.get("id") else "naver_blog"
    web_link = utm.tag_url(config.WEB_URL, "naver_blog", campaign=campaign)
    if post.get("id"):
        web_link = utm.tag_url(f"{config.PUBLIC_BASE_URL.rstrip('/')}/p/{int(post['id'])}",
                              "naver_blog", campaign=campaign)
    telegram_cta, web_cta, sim = pick_cta(post, recent)

    image_abs = f"{config.PUBLIC_BASE_URL}{post.get('image_path') or ''}"
    alt = post["title"].replace('"', "'")

    summary_html = "".join(f"<li {LI}>{line}</li>" for line in post["summary_lines"])
    source_html = (
        f'<p {P}>{post["source_name"]} · {post["source_grade"]} · 확인 시각 '
        f'{config.fmt_kst(verified, "%Y-%m-%d %H:%M")} KST</p>'
        f'<p {LINK_P}><a href="{post["source_url"]}" target="_blank" rel="noopener">원문 링크 열기 ↗</a></p>'
    )
    image_html = (
        f'<div style="text-align:center;margin:26px 0 8px;">'
        f'<a href="{config.TELEGRAM_URL}" target="_blank" rel="noopener">'
        f'<img src="{image_abs}" alt="{alt}" style="max-width:100%;border-radius:12px;border:1px solid #e6e1d5;">'
        f"</a></div>"
        f'<p style="font-size:13px;color:#8a877c;text-align:center;margin:0 0 10px;">'
        f'이미지를 누르면 클레어덱스 텔레그램 채널 <a href="{config.TELEGRAM_URL}" target="_blank" '
        f'rel="noopener">t.me/Clare_PerpDEX</a> 로 이동합니다.</p>'
        # 본문 중간에도 속보 안내를 한 번 더 둔다(이미지만 보고 나가는 독자를 잡는다).
        f'<p style="font-size:14px;line-height:1.7;background:#f7f4ec;border:1px solid #e6e1d5;'
        f'border-radius:10px;padding:12px 14px;margin:0 0 26px;color:#2f2d28;">'
        f'발표 직후 3줄 요약은 텔레그램 채널에서 가장 먼저 받아보실 수 있습니다. '
        f'<a href="{config.TELEGRAM_URL}" target="_blank" rel="noopener">텔레그램 실시간 속보 ↗</a></p>'
    )

    body_html = (
        '<div style="font-family:\'Apple SD Gothic Neo\',\'Malgun Gothic\',sans-serif;">'
        f"<p {P}>{intro}</p>"
        f'<p style="font-size:12.5px;color:#8a877c;margin:-6px 0 16px;">{meta_line}</p>'
        f"<h2 {H2}>핵심 3줄 요약</h2>"
        f"<ul style=\"margin:0 0 18px;padding-left:18px;\">{summary_html}</ul>"
        f"{image_html}"
        f"<h2 {H2}>시장 영향 한 줄 해석</h2>"
        f"<p {P}>{post['market_impact']}</p>"
        f"<h2 {H2}>원문 출처</h2>"
        f"{source_html}"
        f"<h2 {H2}>이런 소식, 더 빠르게 받아보세요</h2>"
        f"<p {P}>{telegram_cta}</p>"
        f'<p {LINK_P}><a href="{config.TELEGRAM_URL}" target="_blank" rel="noopener">텔레그램 속보 채널 열기 ↗</a></p>'
        f"<h2 {H2}>클레어덱스에서 더 깊이 보기</h2>"
        # v75 — 하단 직행 CTA 1줄: 이 글의 과거 사례(1일·3일)와 내 포지션 핵심포인트로 바로 넘긴다.
        f'<p {P}>{web_cta} <a href="{web_link}" target="_blank" rel="noopener" '
        'style="font-weight:700;color:#8a6d1a;text-decoration:underline;">'
        '이 속보의 1일·3일 실제 흐름 보기 →</a></p>'
        f"{content.COMPLIANCE_HTML}"
        "</div>"
    )

    body_text = "\n".join(
        [
            intro,
            meta_line,
            "",
            "[핵심 3줄 요약]",
            *[f"- {line}" for line in post["summary_lines"]],
            "",
            "[시장 영향 한 줄 해석]",
            post["market_impact"],
            "",
            "[원문 출처]",
            f"{post['source_name']} · {post['source_grade']} · 확인 {config.fmt_kst(verified, '%Y-%m-%d %H:%M')} KST",
            "",
            post["source_url"],
            "",
            "[텔레그램 속보]",
            telegram_cta,
            "",
            config.TELEGRAM_URL,
            "",
            "[클레어덱스에서 더 깊이 보기]",
            f"{web_cta} {web_link}",
            "",
            *config.LEGAL_NOTICES,
            config.DISCLAIMER,
        ]
    )

    return {
        "post_id": post["id"],
        "seo_title": seo_title,
        "keywords": keywords,
        "body_html": body_html,
        "body_text": body_text,
        "telegram_cta": telegram_cta,
        "web_cta": web_cta,
        "image_path": post.get("image_path"),
        "created_at": config.iso_kst(),
        "_similarity": sim,
    }


def run(rebuild: bool = False) -> dict:
    db.init_db()
    conn = db.connect()
    if rebuild:
        conn.execute("DELETE FROM naver_drafts")
        conn.commit()
        print("[초안] 기존 초안을 모두 지우고 다시 생성합니다.")

    posts = db.posts_without_drafts(conn)
    if not posts:
        total = db.count_drafts(conn)
        conn.close()
        print(f"[초안] 새로 만들 글이 없습니다. (전체 초안 {total}건)")
        return {"created": 0, "total": total}

    created = 0
    worst_sim = 0.0
    for post in posts:
        recent = db.recent_drafts(conn, 10)
        draft = build_draft(post, recent)
        sim = draft.pop("_similarity")
        worst_sim = max(worst_sim, sim)
        db.insert_draft(conn, draft)
        created += 1
        print(f"  + post #{post['id']} → 초안 «{draft['seo_title']}» · CTA 유사도 {sim:.2f}")

    total = db.count_drafts(conn)
    conn.close()
    print("")
    print("=" * 72)
    print(f"초안 생성 완료 · 신규 {created}건 · 전체 {total}건 · 최근 10건 대비 CTA 최대 유사도 {worst_sim:.2f}")
    print("=" * 72)
    if worst_sim >= CTA_SIMILARITY_MAX:
        print(f"[경고] 일부 CTA 문구가 최근 글과 {CTA_SIMILARITY_MAX:.2f} 이상 겹칩니다. 문구 라이브러리 보강이 필요합니다.")
    return {"created": created, "total": total, "worst_similarity": worst_sim}


def run_check() -> dict:
    """초안 문맥 검사만 실행 — 붙여넣기 전에 빠진 안내·중복 문장을 출력한다."""
    db.init_db()
    conn = db.connect()
    drafts = db.list_drafts(conn)
    conn.close()
    issues = review_drafts(drafts)
    total = 0
    for draft in drafts:
        found = issues.get(int(draft.get("id") or 0), [])
        total += len(found)
        mark = "!" if any(i.get("severity") == "bad" for i in found) else "·"
        print(f"[{mark}] #{draft['id']} {draft['seo_title'][:48]}")
        for issue in found:
            extra = f" ({issue['count']}건)" if issue.get("count") else ""
            print(f"      - {issue['label']}{extra}" + (f" · {issue['detail']}" if issue.get("detail") else ""))
    print(f"\n초안 {len(drafts)}건 · 경고 {total}건")
    return {"drafts": len(drafts), "issues": total}


def main() -> int:
    parser = argparse.ArgumentParser(description="네이버 블로그 SEO 초안 생성기")
    parser.add_argument("--rebuild", action="store_true", help="기존 초안을 지우고 전체 재생성")
    parser.add_argument("--check", action="store_true", help="초안 문맥 검사만(생성 없이)")
    args = parser.parse_args()
    if args.check:
        run_check()
        return 0
    run(rebuild=args.rebuild)
    return 0


if __name__ == "__main__":
    sys.exit(main())
