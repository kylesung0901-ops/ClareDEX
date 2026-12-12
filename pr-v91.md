# v91 — 「내 종목 10초 무료 진단 → 휴대폰 인증」 퍼널

base: `live-prod-snapshot` (v90 `0f32725` 위)

## 왜

메타 광고 유입자가 v90 배포 뒤에도 **번호 입력칸을 누르지 않고** 떠났다. v90은 "남의 원문 1건"을 먼저 보여 줬지만, 광고를 누른 사람이 궁금한 것은 **내 종목**이었다. 그래서 첫 인터랙션을 "읽을거리"가 아니라 **내 종목 맞춤 진단**으로 바꾼다.

1. 내 종목·구간·고민을 직접 고르게 해 **내 결과를 기다리게** 만든다.
2. 1차 요약(체크포인트 1)만 번호 없이 열고, **2~4단계 대응 시나리오·과거 사례·전자책 1~3장**에서 휴대폰 OTP를 받는다.
3. 가입이 끝나면 **약속한 1~4단계를 실제로 열어** 주고, 운영자(어드민·텔레그램)는 전화 전에 **종목·구간·고민**을 바로 본다.

## 1. 서버 — `POST /api/diagnose-preview` (신규, `diagnose.py`)

입력: `ticker`(삼성전자·BTC·엔비디아…) · `pnl_band`(`loss_15_plus` / `flat` / `profit_15_plus`) · `concern`(`average_down` / `stop_or_trim` / `disclosure_risk`) · `include_locked`(선택)

- **실제 `posts` DB** 에서 제목·태그·영향자산·요약으로 종목/키워드를 찾아 `related_post`(실제 제목·접수 시각·`/p/<id>`·카드 숫자) · `related_30d/7d` · `s_count_30d` 를 만든다.
- 관련 글이 없으면 **시장 최신 원문을 맥락으로** 쓰고 `related_post: null`·`market_context` 로 표시한다 — **숫자를 만들지 않는다.**
- 응답 1단계(공개): `risk_label`(데이터에서만: `주의 · 공시 집중` / `확인 · 최근 원문 N건` / `관찰 · 관련 원문 미확인`) · `summary_one_line` · `related_post` · `checkpoint_1` · `locked_checkpoints_count: 3`.
- 응답 2~4단계(`checkpoints`) · `past_case`(같은 유형 과거 원문의 **실제 1일·3일**) · `next_event`(다음 S등급 일정)는 **회원 세션 쿠키가 있을 때만** 내려 준다. 비회원이 `include_locked` 를 보내도 `unlocked: false` 로 잠금을 서버가 지킨다.
- 입력 검증: 빈 종목 `ticker_required`, 잘못된 구간/고민 `invalid_pnl_band`/`invalid_concern` → 400 + `allowed`. IP 10분 40건 제한.
- **법적 안전선**: 생성 문장은 원문 숫자·접수 시각·과거 변동폭·계산식·본인 기준선 비교만 담는다. 매수/매도·목표가·보장·호재/악재 같은 단어는 `BANNED_PHRASES` 로 걸러 내보내지 않는다(9개 조합 전수 테스트).

### 가입 DB · 운영자 맥락
- `POST /api/signup` 에 `diagnosis_context` (선택) → `users.diagnosis_ticker / diagnosis_pnl_band / diagnosis_concern / diagnosis_risk_label / diagnosis_at` 저장(마이그레이션 `ALTER TABLE`). 형식이 틀리면 **가입은 그대로** 진행하고 저장만 건너뛴다.
- 텔레그램 신규 가입 알림에 `· 진단: [삼성전자 · -15% 이상 물림 · 추가 매수 여부]` 한 줄.
- 어드민 `#users` 회원 목록·최근 가입 카드·`#leads` 리드 목록에 `진단: …` 한 줄, CSV 에 `진단 종목·구간·고민·시각` 칸.
- 방문자 여정: `diagnose_start` · `diagnose_result` · `diagnose_unlock` (`/api/track` 마이크로 단계 등록).

## 2. 화면 — `/signup.html`

v90의 종이색(`--paper`) · 먹색 타이포 · 1px 괘선 · 먹색 버튼 톤을 그대로 이어 붙였다.

- **STEP 1 `#sgDiagnose`** (히어로 바로 아래)
  - 종목 입력 + 원클릭 인기 칩 **삼성전자 · SK하이닉스 · BTC · ETH · 엔비디아 · 테슬라**
  - 내 구간 3버튼(물림 / 본전·보합권 / +15% 이상 수익) · 지금 고민 3버튼(물타기 여부 / 손절·비중 축소 / 공시·급변 리스크)
  - `10초 무료 진단 시작 →` · 보조 링크 `종목 진단 건너뛰고 바로 번호 입력 →`
- **STEP 2 `#diagResult`** — 짧은 `원문 대조 중…` 뒤에
  - 위험 라벨 + `삼성전자 · -15% 이상 물림 · 추가 매수 여부` + `다른 종목`
  - 한 줄 요약 + **관련 원문 링크**(실제 제목·시각·출처)
  - **체크포인트 1** — 블러 없이 선명하게
  - **잠금 2·3·4** + `과거 유사 사례 · 전자책 1~3장` = `인증 후 즉시 열람`
  - `휴대폰 인증하고 2~4단계 열기 ↓` → 바로 아래 번호 폼. 폼 제목이 **`[삼성전자] 진단 리포트 전체 열람 + 다음 급변 공시 알림 받기`** 로 바뀌고 먹색 1px 테두리로 결과와 이어진다.
- **가입 완료** — `#diagUnlocked` 에서 방금 진단한 **1~4단계 전체**를 실제로 연다(회원 세션으로 한 번 더 요청). 잠금 박스는 `전체 열람 열림` 으로 바뀐다.
- v90 체험 카드(`#sgExperience`)는 **폼 아래 신뢰 근거**로 내려 컴팩트하게 유지(실제 원문 1건 + 과거 1일·3일 + 전자책 1장 문장).
- v91에서 **자동 포커스 제거**(데스크톱 포함) — 로드 직후 스크롤·`signup_phone_start` 오집계를 막는다.

## 3. 보존한 계약 (v81 · v85 · v88 · v90)

- 휴대폰 번호 + 6자리 SMS OTP 필수, 비밀번호 단계 없음.
- 번호 입력 시 `전자책 발송 및 핵심 안내 수신 동의 [필수]` 자동 체크 + `[보기]` 모달.
- `bellForm` GET 새로고침 3중 차단(`method="post"` · `action="javascript:void(0)"` · `onsubmit="return false;"` · `<head>` 조기 차단) · Enter → `#sendSmsBtn.click()` → 6자리 자동 확인.
- 3종 고지(유사투자자문업자·개별 상담 불가·원금 손실) · 사업자 푸터(`주식회사 웨일파트너스`).
- 에셋 버전 `?v=20261212v91` 일괄 갱신.

## 4. 밀도 실측 (스크롤 0으로 진단 3칸 + 번호 입력 + 인증번호 받기)

| 화면 | 진단 카드 | #phone | #sendSmsBtn |
|---|---|---|---|
| 390×844 | 227–607 | 709–765 | 777–825 |
| 1440×900 | 262–699 | 801–860 | 801–860 |
| 1280×800 | 229–630 | 732–791 | 732–791 |

## 5. 검증

| 명령 | 결과 |
|---|---|
| `pytest tests/test_v91_diagnose_funnel.py -q` | **25 passed** — 마크업 계약 · API(정상/빈값/잠금/금지어 9조합) · 가입 저장·어드민 · 텔레그램 문구 · 브라우저 E2E(칩 → 진단 → 결과 + 잠금 → 번호 → Enter 발송 → 6자리 자동 확인 → 1~4단계 열람) |
| `pytest tests` (2회 분할) | **1,267 passed · 24 skipped · 9 failed** — 실패 9건은 클린 클론(`0f32725`)과 **완전히 동일** |
| `verify.py` | **826/847** — 실패 21건이 클린 클론(818/839)과 **목록까지 동일**(전부 '수집된 글 없음' 계열) |
| 스크린샷 | `downloads/claredex-v91/diagnose-mobile-step1.png` · `diagnose-mobile-step2.png` · `diagnose-desktop.png` (+ `diagnose-success.png` 가입 뒤 1~4단계) |

## 6. 배포 뒤 확인

- `curl -s https://www.claredex.com/signup.html | grep -c 20261212v91` → 6 이상
- `curl -s -X POST https://www.claredex.com/api/diagnose-preview -H 'Content-Type: application/json' -d '{"ticker":"삼성전자","pnl_band":"loss_15_plus","concern":"average_down"}'` → `checkpoint_1`·`locked_checkpoints_count:3`·`checkpoints` 없음
- 첫 화면: 히어로 → **내 종목 10초 무료 진단(3칸)** → 번호 입력 → 인증번호 받기 (스크롤 0)
- 가입 1건 뒤: 어드민 `#users` 에 `진단: 삼성전자 · -15% 이상 물림 · 추가 매수 여부`, 텔레그램 알림에 `· 진단: [...]`
- 다음 광고 유입에서 `diagnose_start → diagnose_result → signup_phone_start → signup_complete` 비율을 본다.
