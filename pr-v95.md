# v95 — 투자 계산기(물타기·손익비·청산가) + 상단 실시간 게이지 바 · 알림 종

sigbtc.pro 의 '실용 계산기 + 실시간 지표'를 클레어덱스 톤(페이퍼·네이비·샴페인 골드)으로 옮겼습니다.
계산 결과는 그대로 번호 DB(휴대폰 OTP 가입)로 이어지고, 게이지·알림 종은 서버가 이미 수집한 실제 값만 보여 줍니다.

## 1. `/calculator.html` — 투자자 실용 계산기 (`public/calculator.html` 신설)

- 라우트: `/calculator.html` · `/calculator` · `/calculator/` (server.py).
- 탭 3종, 입력하는 즉시 결과가 바뀝니다(버튼 없음 · localStorage 에 마지막 입력 저장).
  1. **물타기·평단가** — 현재 평단가·보유 수량·추가 매수 예정가·추가 투자금 →
     새 평단가 · 총 투자금 · 총 보유 수량 · **본전까지 필요 수익률**(추가 매수 예정가 대비) · 평단가 변화.
  2. **손익비·목표가** — 진입가·목표가·손절가·투자금 →
     예상 수익/손실액 · 손익비(R:R) · **손익분기 승률 1/(1+R:R)** · 손익비(보상÷위험).
  3. **선물 청산가** — 롱/숏 · 진입가 · 레버리지 1~100x →
     예상 청산가(롱 `진입가×(1−1/L)`, 숏 `진입가×(1+1/L)`) · 청산까지 여유폭(100/L %) · 1% 변동 손익.
- 결과 카드 바로 아래 CTA: **"방금 계산한 조건 저장 + 알림 받기"** →
  `/signup.html?from=calculator&calc=avg|rr|liq&...` 로 계산 요약(평단·필요 수익률·손익비·청산가)을 넘깁니다.
- `signup.html` 은 그 요약을 카드 안에 그대로 보여 주고 **STEP 2(번호 입력) 카드를 바로 연다** —
  마케팅 필수 동의·자동 체크·OTP 발송→6자리 확인→가입 완료 구조는 v94 그대로.
- `signup.html` 첫 화면(1탭 진단)은 그대로 두고, 진단 카드 아래 한 줄 링크(`투자 계산기 열기 →`)로만 연결.
- 계산기 페이지 자체에 3종 고지·계산 기준(수수료·세금·펀딩비·유지증거금 미반영) 명시. 매수·매도·보장·호재/악재 등 금지 표현 0건.

## 2. 상단 실시간 시장·공시 게이지 바 (`/api/gauge` + `assets/gauge.js`)

- 신규 경량 엔드포인트 `GET /api/gauge`:
  `items` = 공포탐욕(지수·구간·막대 위치) · 김프(부호) · BTC 롱 비율(숏은 100−롱) · 오늘 포착 건수(+국내 공시 건수),
  `alerts` = 최근 **S/A등급 5건**(제목·등급·시각·`/p/<id>`), `alerts_new`(24시간 내), `poll_seconds`(20초).
- **가짜·랜덤 숫자 금지**: 값은 `get_market_payload()`(업비트·바이낸스/OKX·공포탐욕 수집값)와 DB(오늘 확인 건수·DART)뿐.
  수집 실패 지표는 `null` → 화면 `—`, 막대 없음. 같은 입력이면 같은 출력(단위 테스트로 고정).
- `gauge.js`: index 는 첫 HTML 프리로드로 네트워크 전에 먼저 칠하고, 15~30초(서버 값)마다 다시 받아
  막대는 CSS transition, 숫자는 rAF 트윈으로 부드럽게 갱신. 탭이 숨겨져 있으면 요청하지 않음.
- 배치: `index.html`(시세 리본 아래) · `signup.html`(헤더 바로 아래) · `calculator.html`.
  모바일 390×844 에서 **한 줄 33px**(60px 미만) · 라벨은 짧은 이름(공포탐욕/김프/롱/오늘) · 넘치면 가로 스크롤.

## 3. 알림 종 `🔔 새 공시 알림` (공통 헤더)

- 클릭 → 최근 S/A등급 5건 드롭다운(등급 배지·상대 시각·글 링크) + 하단 **"내 종목 실시간 알림 켜기 →"**(`/signup.html?from=alert_bell`).
- 24시간 내 새 건수는 빨간 배지로. 바깥 클릭·Esc 로 닫힘, `aria-expanded`/`aria-controls` 유지.
- 버튼 이름은 분석 라벨에 등록: `calculator_signup` · `calculator_diag` · `calc_header` · `diag_calculator` · `bell_signup`.

## 4. 네비게이션·기타

- 공통 헤더 `투자 계산기` 메뉴: index · signup · briefing · post · terms · privacy · calculator.
  (모바일은 기존 규칙대로 `.main-nav` 숨김 → 푸터 링크 + 가입 화면의 계산기 링크로 진입.)
- `sitemap.xml` 에 `/calculator.html` 추가.
- 화면 문구에서 **'문자' 약속은 쓰지 않는다**(v81 규칙 유지) — 알림은 웹 푸시이고 문자 발송 기능이 없기 때문. CTA 는 "도달하면 바로 알려드립니다"·"도달 알림 받기".
- 에셋 버전 `?v=20261214v95` 로 통일(index·signup·briefing·post·terms·privacy·offline·calculator·admin).

## 검증

- 신규 `tests/test_v95_calculator_realtime_bar.py` (30건): 계산기 3종 수식·마크업·CTA 파라미터(브라우저 실측 포함),
  `/api/gauge` 모양·오늘 건수 일치·S/A 5건 최신순·`gauge_items` 단위(경계·null·동일 입력), 라우트 3종 200, sitemap, 프리로드,
  게이지 높이(≤60px)·4칸·실숫자, 알림 종 5건·Esc 닫힘, 모바일 가로 넘침 0, JS 오류 0.
- 기존 v94(`test_v94_onetap_diagnose.py`) 포함 v70~v94 테스트 전부 통과.
- 전체 `pytest tests`: 실패는 **환경 요인 28건**뿐이며 base(`5f39095`)에서도 동일하게 실패
  (한글 폰트 없음 → 이미지 렌더 14건, 빈 DB·날짜 경과로 인한 14건: 공포탐욕 일정·품질 통계 등).
- 스크린샷(390×844 · 1440×900): `downloads/claredex-v95/` — `calculator-mobile-top.png` · `calculator-avg-desktop.png` ·
  `calculator-rr-mobile.png` · `calculator-liq-mobile.png` · `calculator-bell-mobile.png` · `home-mobile-top.png` ·
  `home-bell-desktop.png` · `signup-mobile-top.png` · `signup-from-calculator-mobile.png`
