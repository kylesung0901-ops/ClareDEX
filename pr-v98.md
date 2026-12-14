# v98 — 기존 릴스 백필 학습 + 소재 우선순위 보완 (v97 후속)

v97 에서 붙인 **인스타 조회수 학습 루프**와 **매일 최대이슈 소재**의 두 구멍을 메웁니다.

1. 학습 장부가 비어 있으면 **이미 올라가 있던 릴스(51만·41만·25만 포함)를 모른 채** 시작했습니다.
2. 그날 최대이슈가 **소형 개별주 공시(유상증자·전환사채)** 로 뽑혀, 코인·거시·대형주 뉴스보다
   조회수가 안 나오는 소재로 릴스를 만들 수 있었습니다.

## 1. 기존 릴스 초기 학습 동기화 — `ig_reels_learn.py`

- `backfill_recent_reels(limit=30, ...)` 신규 — `ig_reels_publish.list_recent_media()` 로 인스타 계정의
  최근 릴스(`media_product_type == REELS` 또는 `media_type == VIDEO`)를 조회해 `reels_learning.json` 에
  **아직 없는 `media_id`만** 장부에 편입합니다.
  - 캡션·permalink·timestamp 로 `topic`·`hook_style`·`title_lines` 를 추론(`classify_backfill_entry`):
    - `"오늘도 같이 맞은 우리"` / `"안 산 사람 손"` / `비트코인 -8.53%`·`이더리움 -6.20%` 나열형
      → `hook_style="price_repeat"` (조회수 100~200대였던 패턴 → 수집되면 가중치 0.25까지 하락)
    - `"억단위"`·`"친구"` → `friend_vs_me`, `"코인러"`·`"주식러"` → `stock_vs_coin`, `"단타"`·`"손절"` → `scalper_me`
    - 이슈(topic)는 `kimp` / `btc_move` / `eth_move` / `onchain` / `macro` — `sns_breaking.max_issue()` 가 쓰는 이름과 동일
  - 편입한 각 릴스에 대해 `fetch_reels_insights(media_id)` 로 성과(조회·도달·좋아요·댓글·공유·저장)를
    **즉시 수집·점수화**하고, 게시 후 경과 시간에 맞는 구간(6h/24h/72h)에 넣습니다.
    (게시 6시간이 안 된 릴스만 `backfill` 임시 구간 → 정상 루프가 6h에 다시 받습니다.)
  - 끝에 `recompute_weights()` 로 성과 기반 가중치를 다시 계산·저장합니다.
- `collect_insights_and_learn()` — 학습 장부가 비었거나(`not reels`) 아직 백필한 적이 없으면(`last_backfill` 없음)
  **자동으로 1회 백필**합니다. 토큰이 없으면 `last_backfill` 을 남기지 않고 조용히 skip(다음 tick 에 재시도).
- CLI: `python3 ig_reels_learn.py backfill [--limit 30] [--no-insights]`
- `sns_studio.HOOK_STYLES` 에 `price_repeat` 설명 추가(어드민/요약 표기용).

## 2. 소형 개별주 공시보다 코인·거시·대형주 — `sns_breaking.py`

- `PUBLIC_INTEREST_KEYWORDS` 신규 — 코인(비트코인 2.4 · 이더리움 2.2 · 솔라나 · 리플 · ETF · 고래 · 청산 · 김프 ·
  온체인 · 바이낸스 · 업비트 …), 거시(연준/FOMC · 금리 · CPI · PCE · 고용 · 트럼프 · 관세 · 환율 · 나스닥 ·
  S&P500 · 코스피 · 한국은행 …), 주요 대형주(엔비디아 2.4 · 테슬라 2.2 · 애플 · 마이크로소프트 · 아마존 · 메타 ·
  삼성전자 · SK하이닉스)에 명확한 가산점. 시장 충격 키워드와 겹치는 단어는 한 번만 세도록
  `ISSUE_KEYWORDS` 로 합쳐 계산합니다.
- `STOCK_DISCLOSURE_MARKERS` 신규 — `[기재정정]` · `주요사항보고서` · `유상증자결정` · `전환사채권발행` ·
  `단일판매`·`공급계약` · `최대주주변경` · `코스닥` 등. `is_small_stock_disclosure()` 는
  **공시 표지는 있는데 대중 키워드가 하나도 없을 때**만 참입니다(대형주가 주체면 공시라도 대중 소재).
- `shock_score()` — 코인·거시·대형주 가산점 반영, 소형주 공시는 `DISCLOSURE_SHOCK_FACTOR(0.35)` 만큼 감산.
- `max_issue()` — 후보를 (점수, 대중 관심사 여부)로 모아, **대중 관심사 후보가 하나라도 있으면 그중에서만** 고릅니다.
  공시성 후보는 점수도 `DISCLOSURE_ISSUE_FACTOR(0.45)`. 온체인 인사이트도 같은 기준으로 비교해,
  공시성 후보가 대중 인사이트를 밀어내지 못하게 했습니다. 반환 신호에 `issue_tier`(public|disclosure)·
  `public_interest`·`stock_disclosure` 를 남겨 어드민·텔레그램에서 이유를 볼 수 있습니다.
- `shock_keywords()` 는 **시장 충격 키워드만** 유지(가격이 움직인 '이유'용), 후보의 원인 줄은 `keyword_hits()`
  (코인·대중 키워드 포함)를 씁니다 — "삼성전자 실적 발표"처럼 기존 목록에 없던 A급 소재도 후보가 됩니다.

### 기존 계약 유지
- S급만 급속보(`detect`), A급은 충격 키워드 1.4 이상일 때만 최대이슈 후보 — 그대로.
- `tests/test_sns_schedule.py`, `tests/test_breaking_alerts.py`, `tests/test_reels_issue_and_learning.py` 의
  기존 계약(가격 급변 시 원인 없음 → `cause_keywords=[]`, A급>인사이트 우선 등) 모두 유지.

## 테스트

```
python3 -m pytest -q tests/test_sns_autopilot.py tests/test_sns_studio.py \
    tests/test_pr_bgm_meme_variety.py tests/test_utm.py tests/test_reels_issue_and_learning.py
→ 148 → 160 passed (신규 12건 포함)
```

추가로 `tests/test_reels_issue_and_learning.py` 에
① 기존 릴스 백필 + 인사이트 수집 + `price_repeat` 저가중치 학습,
② `프리티 유상증자` 같은 소형주 공시보다 코인/거시/대형주 이슈가 `max_issue()` 에서 선택되는지,
③ 대중 이슈가 없을 때는 공시만으로도 후보가 되는지(과차단 방지)를 검증합니다.
전체 스위트(테스트 1316 통과 · 26 실패)의 실패 26건은 이 변경 이전 커밋에서도 동일하게 실패하는
환경 의존 테스트(공유 `data/claredex.db` 상태·카드 렌더 자산)입니다.

## 배포 후 (VPS에서 1회)

```bash
cd /root/claredex-v2 && git fetch origin && git pull --ff-only origin live-prod-snapshot \
  && docker compose build && docker compose up -d
docker exec claredex-v2 python ig_reels_learn.py backfill     # 기존 릴스 즉시 편입(선택)
docker exec claredex-v2 python ig_reels_learn.py summary      # 어떤 훅이 터졌는지 확인
```

배포하지 않아도 다음 1시간 tick(`run_reels_learning_tick`)에서 자동으로 1회 백필됩니다
(`INSTAGRAM_ACCESS_TOKEN`·`IG_USER_ID` 가 .env 에 있을 때).
