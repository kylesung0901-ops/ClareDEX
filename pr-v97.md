# v97 — 매일 최대이슈 릴스 개편 + 인스타 조회수 자동 학습 루프

터진 릴스(51만·41만·25만) 문법은 그대로 두고, **매일 그날 가장 큰 이슈로 3컷 대본을 만들고**,
**조회수를 자동으로 모아 다음 릴스 소재·훅·BGM을 고르는** 학습 루프를 붙였습니다.

## 1. 소재 발굴 — 긴급속보 우선순위 개편 (`sns_breaking.py`, `sns_schedule.py`, `sns_autopilot.py`)

- `MARKET_SHOCK_KEYWORDS` 신규 — 시장을 흔든 사건만 가중치로(연준/FOMC 3.0 · 금리 인하·인상 2.8 · CPI 2.6 ·
  전쟁·해킹 2.6 · 서킷 3.0 · 관세 2.4 · ETF 2.0 · 대규모 청산 2.2 · 공시 1.6 · 유상증자 1.8 · 상폐 2.6 …).
  - `shock_keywords(text)` / `shock_score(text)` — 긴 키워드를 먼저 세고 중복 계산 없음("금리 인하"가 있으면 "금리" 따로 안 셈).
- `detect()` 우선순위 개편: **시장 충격 S급 공시·속보(70+10×충격점수) → BTC/ETH ±5%(90+변동폭) → 나머지 S급 속보(70) → 김프(60)**.
  - 실제 급속보 판정은 그대로 S급만 — A급은 기존 계약대로 급속보가 아니다(`tests/test_sns_schedule.py` 유지).
- ±5% 급변에는 **원인**을 붙입니다: `issue_cause()` 가 그 시각 최신 S/A급 속보·인사이트에서 원인 키워드를 찾아
  `cause_keywords` / `cause_line` 에 넣습니다. 속보에 없으면 (릴스 경로에서) 캐시된 온체인 인사이트까지 봅니다.
- `max_issue()` 신규 — **±5% 급변이 없는 날에도** 그날 시장에서 가장 큰 이슈 하나를 고릅니다.
  S급은 키워드와 무관하게 후보, A급은 충격 키워드(1.4 이상)가 있을 때만. 온체인 인사이트는 낮은 우선순위로 함께.
  학습한 이슈(topic)별 성과 배수(`topic_weights`)로 잘 나온 이슈를 먼저 고릅니다.
- `sns_autopilot.daily_issue()` / `reels_issue_script()` — 급변이면 그 속보, 없으면 최대이슈 → 릴스 대본.
  `python3 sns_autopilot.py reels [--render]` 로 발행 없이 미리보기.
- 하루 중복 방지 게이트 유지: `sns_schedule.reels_issue_keys()/mark_reels_issue()` 로 오늘 이미 릴스로 쓴 이슈는 건너뜁니다.
  릴스 전용 이슈는 급속보가 아니므로 **급속보 최소 간격(30분)을 잡아먹지 않게** 간격 계산에서 제외했습니다.
- 2026-12-04 원칙 유지: 본문에 주소·브랜드·해시태그 없음(`check_copy`), 정적 프레젠테이션 카드 없음.

## 2. 3컷 대본 — 고정 자막 반복 제거 (`sns_autopilot.py`, `sns_studio.py`)

- `meme_title()` — `"비트코인 -X.XX% / 오늘도 같이 맞은 우리"`, `"비트코인 +X.XX% / 안 산 사람 손"` 복붙 삭제.
  둘째 줄은 ① 원인 키워드(`FOMC 때문?`) ② 사건 키로 고르는 후킹 문구 로테이션으로 만듭니다.
- `issue_story()` 신규 — 그날 속보·최대이슈 → **투자자 1인칭 공감 상황극 3컷**.
  - `GEMINI_API_KEY`/`GOOGLE_API_KEY`(우선) 또는 `OPENAI_API_KEY` 가 있으면 LLM(gemini-2.5-flash / gpt-4o-mini, 12초 타임아웃).
    응답은 JSON 검증(3컷·자막 28자·제목 2줄·주소/브랜드/해시태그 금지) 후에만 사용.
  - 키가 없거나 호출·파싱 실패·타임아웃이면 **동적 템플릿 폴백** — 훅 스타일(나 vs 친구 / 주식러 vs 코인러 /
    단타 시작한 나 / 못 산 사람 / 뉴스 vs 내 계좌)별로 등락·원인·이슈를 녹인 자막·알약·밈 검색어를 만듭니다.
  - 첫 컷 자막이 제목과 똑같이 반복되지 않게 분리(예: 제목 `연준 FOMC 금리 동결 결정` / 자막 `FOMC 속보 떴다`).
- `sns_studio.build_reels_script(story=…)` — 형식(9:16 검은 화면 · 상단 굵은 흰 제목 1~2줄 · GIPHY 밈 3컷 ·
  알약 배지 · 하단 1줄 자막 · BGM 로테이션)은 그대로, 문구만 그날 이슈로 바뀝니다. `hook_style` 도 함께 반환.
- 캡션은 기존대로 링크·해시태그 없는 속보 핵심 3~4줄.
- `FONT_CANDIDATES` 맨 앞에 `/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.ttf` 추가(컨테이너엔 .otf 가 없음 — 기존 후보는 그대로 유지).
  이 컨테이너에서 폰트 문제로 실패하던 렌더 테스트 13건이 이번 PR 에서 함께 통과합니다.

## 3. 인스타 조회수 자동 수집·학습 (`ig_reels_learn.py` 신규, `ig_reels_publish.py`, `server.py`)

- `ig_reels_publish.fetch_reels_insights(media_id, …, opener=)` — Graph API v21.0
  `/{media_id}/insights?metric=views,reach,likes,comments,shares,saved`. `total_value`/`values` 두 응답 모양 모두 처리,
  `views` 미지원 미디어는 `plays` 로 자동 재시도, 토큰 없으면 크래시 없이 skipped dict.
- `ig_reels_publish.list_recent_media(limit=…)` — 최근 게시물/릴스 목록(media_id·시각·캡션·permalink).
- `ig_reels_learn.record_published(...)` — 발행 성공(media_id) 시 `data/reels_learning.json`
  (`IG_REELS_LEARNING_FILE` 로 경로 대체)에 media_id·게시시각·template_id·hook_style·topic·title_lines·bgm_track·giphy_ids·metrics·score 기록.
- `collect_insights_and_learn(...)` — 게시 후 **6h / 24h / 72h** 구간 인사이트를 받아 갱신(놓친 구간은 최신 값으로 닫음, 무한 재시도 없음).
  성과 점수 `views + likes×5 + comments×10 + shares×15 + saved×15`.
- 패턴 학습 — 최근 릴스의 **시나리오(template_id)·훅 스타일·이슈(topic)·BGM** 별 평균 성과를 전체 평균과 비교해
  가중치 0.25 / 0.60 / 1.00 / 1.20 / 1.55 로 산출. 평균 대비 0.6배 미만(예: 단순 ±% 숫자 나열형)은 표본 2편부터 사실상 제외,
  한 편뿐이면 0.85 로만 낮춥니다(우연을 학습하지 않음).
- 학습 연결 — `sns_studio.select_scenario(learning_weights=…)`, `sns_autopilot.issue_story(가중치)`,
  `choose_bgm_track(weights=…)`, `max_issue(topic_weights=…)`. 학습 장부가 고장나도 대본은 그대로 나옵니다.
- `learning_summary()` / `summary_lines()` — 어드민·텔레그램에서 상위·하위 패턴 확인. CLI: `python3 ig_reels_learn.py summary|collect|record`.
- `sns_autopilot` — 인스타 발행 성공 시 `record_published` 자동 호출(실패해도 발행은 유지).
- `server.py` — 알림·운영 루프에 **1시간 주기** `run_reels_learning_tick()` 추가. 따로 감싸 예외가 루프를 멈추지 않게 했고
  `CLAREDEX_REELS_LEARNING=0` / `IG_REELS_LEARNING=0` 으로 끌 수 있습니다.

## 4. 검증

```
pytest tests/test_sns_autopilot.py tests/test_sns_studio.py tests/test_pr_bgm_meme_variety.py \
       tests/test_utm.py tests/test_reels_issue_and_learning.py
→ 148 passed (실행: python3 -m pytest …)
```

- 신규 `tests/test_reels_issue_and_learning.py` — 55건(소재 우선순위·A급 최대이슈·하루 게이트·LLM 폴백·인사이트 조회·
  6h/24h/72h 수집·점수·가중치·요약·발행→학습 기록·서버 루프 안전성).
- 인사이트 수집과 무관한 전체 스위트도 회귀 없음: 기준 커밋(`8f9d4ed`) 실패 39건 → 이 브랜치 26건(폰트 수정으로 13건 해소), **새로 실패한 테스트 0건**.
- 실제 MP4 렌더 확인(로컬): 9초 1080×1920, `template_id=we_are_whales`, `hook_style=friend_vs_me`,
  제목 `연준 FOMC 금리 동결 결정 / 오늘도 나만 몰렀어`, BGM `bgm_trap_hype`, 오디오 정상.

## 5. 배포(VPS) 시 필요한 것

1. `live-prod-snapshot` 머지 후 컨테이너 재빌드·재시작 (`docker compose up -d --build`).
   - 새 모듈 `ig_reels_learn.py` 가 이미지에 포함되어야 합니다. `server.py` 도 바뀌었으니 재시작 필수.
2. `data/` volume 이 유지되는지 확인 — 학습 장부 기본 경로가 `data/reels_learning.json` 입니다.
   volume 이 없으면 재배포마다 학습 기록이 사라집니다(필요하면 `IG_REELS_LEARNING_FILE` 로 영속 경로 지정).
3. 기존 `INSTAGRAM_ACCESS_TOKEN`·`IG_USER_ID` 그대로 사용(새 권한 없음 — 인사이트 읽기도 같은 토큰).
   토큰이 없어도 서버는 조용히 건너뜁니다.
4. LLM 대본을 쓰려면 `GEMINI_API_KEY`(또는 `GOOGLE_API_KEY`) / `OPENAI_API_KEY` 중 하나. 없으면 템플릿 폴백으로 동작.
5. 첫 확인: `docker compose exec app python3 ig_reels_learn.py summary`,
   `docker compose exec app python3 sns_autopilot.py reels` (발행 없이 오늘 대본 미리보기).
