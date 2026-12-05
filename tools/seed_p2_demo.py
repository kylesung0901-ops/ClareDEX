"""P2 화면 확인용 샘플 DB — 게이팅(비회원 흐림/회원 전체)과 개인화 화면을 실제 서버로 본다.

운영 DB 는 건드리지 않는다:
    CLAREDEX_DB_PATH=/tmp/p2-demo.db python tools/seed_p2_demo.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import card  # noqa: E402
import config  # noqa: E402
import content  # noqa: E402
import db  # noqa: E402

VERIFIED = "2026-12-05T16:31:00+09:00"


def make_card() -> dict:
    return card.make_card(
        card_type="dart-supply",
        one_line="서한, 성당우방아파트 재건축 1,642.8억 확정 (매출 대비 38.2%)",
        what_happened="서한이 단일판매·공급계약 체결을 DART에 공시했습니다.",
        numbers=[
            {"label": "계약금액", "actual": 164_283_791_700, "unit": "원",
             "derived": "매출 대비 38.2%", "source_field": "계약금액 총액(원)"},
            {"label": "최근 매출액", "actual": 430_000_000_000, "unit": "원",
             "source_field": "최근 매출액(원)"},
            {"label": "계약기간", "actual": 15, "unit": "개월",
             "derived": "2026-12 ~ 2028-02", "source_field": "계약기간"},
        ],
        context=["이 회사 최근 12개월 공급계약 공시 2건",
                 "이번 계약은 최근 3년 중 두 번째 규모"],
        history={"basis": "같은 유형 공시 뒤 다음 거래일", "n": 8, "period": "2024~2026",
                 "metric": "다음 거래일 등락", "median": 1.2, "min": -4.1, "max": 6.3,
                 "up": 5, "down": 3, "formula": "(종가/전일 종가-1)*100",
                 "disclaimer": "과거 사례이며 미래를 예측하지 않습니다"},
        affected=[{"symbol": "서한", "name": "서한", "market": "코스닥", "why": "직접",
                   "relation": "직접"}],
        next_checkpoints=[{"when_kst": "2027-03-02", "what": "납입일"},
                          {"when_kst": "2027-04-16", "what": "신주 상장 예정일"}],
        source={"name": "금감원 DART", "url": "https://dart.fss.or.kr/",
                "grade": "1차 공식", "published_at": "2026-12-05T16:29:00+09:00",
                "verified_at": VERIFIED},
        confidence="확정", confidence_reason="원문 표 3개 칸 파싱",
        importance="A", importance_reason="매출 대비 38.2%",
    )


def main() -> int:
    db.init_db()
    card_data = make_card()
    base = dict(
        category="kr-stock", source_name="금감원 DART", source_grade="1차 공식",
        source_url="https://dart.fss.or.kr/", verified_at=VERIFIED,
        summary_lines=["서한이 1,642.8억원 규모 공급계약을 공시했습니다.",
                       "최근 매출액 대비 38.2%, 원문 표에서 확인했습니다."],
        market_impact="다음 거래일 수급과 건설주 비교에 쓰이는 숫자입니다. 방향을 단정하지 않습니다.",
        tags=["서한"], published_at="2026-12-05T16:29:00+09:00", topic="kr-filing",
        importance="A", conclusion=card_data["one_line"], key_numbers=[], affected_assets=["서한"],
        created_at=VERIFIED, status="published", card=card_data, card_version="v1",
        image_path=None,
    )
    posts = [
        dict(base, title="서한, 성당우방아파트 재건축 1,642.8억 확정",
             source_hash=content.sha256_url("https://dart.fss.or.kr/demo-p2-1"),
             dedupe_key="demo-p2-1"),
        dict(base, title="서한, 매출 대비 38.2% 공급계약 공시",
             source_url="https://dart.fss.or.kr/2", summary_lines=["두 번째 예시 글입니다."],
             source_hash=content.sha256_url("https://dart.fss.or.kr/demo-p2-2"),
             dedupe_key="demo-p2-2", market_impact="확인할 것",
             published_at="2026-12-05T11:00:00+09:00"),
        dict(base, title="BTC -7% 단계 급변, 펀딩비·김프 같이 보기",
             category="coin", source_name="업비트", tags=["BTC"], affected_assets=["BTC"],
             source_url="https://upbit.com/", summary_lines=["예시 글입니다."],
             source_hash=content.sha256_url("https://upbit.com/demo-p2-3"),
             dedupe_key="demo-p2-3", importance="A",
             published_at="2026-12-05T09:00:00+09:00"),
    ]
    ids = []
    with db.session() as conn:
        for post in posts:
            pid, _ = db.insert_post(conn, post)
            if pid:
                ids.append(pid)
        user = db.upsert_user(conn, email="p2-demo@claredex.test", phone="010-8800-7701",
                              phone_verified=True, watchlist=["서한"])
        if user:
            db.set_telegram_chat(conn, int(user["id"]), "10001")
            db.set_briefing_subscription(conn, int(user["id"]), True)
    print(json.dumps({"posts": ids, "user_id": user["id"] if user else None,
                      "db": str(config.DB_PATH)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
