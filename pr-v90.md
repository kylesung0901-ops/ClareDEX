# v90 — 가입 화면 「체험 먼저」 개편 · 스팸 인상 제거(단정한 데이터 서비스 톤)

base: `live-prod-snapshot` (v89 `8da2eff` 위)

## 왜

메타 광고 유입자가 **v88 배포 뒤에도** 가입 화면에서 전화번호 입력칸을 누르지 않고 떠났다(4분 246초 체류 후 이탈 / 4~14초만 보고 이탈).
원인은 두 가지로 정리됐다.

1. **공짜 가치 체험 0** — 전자책 1장 발췌와 최근 공시 사례가 전부 블러(`•••`)인 상태에서, 다짜고짜 번호와 필수 동의부터 요구했다.
2. **이벤트/리딩방 톤** — 네온사인 테두리 큰 제목 + 선물 이모지(🎁) 배지 + 노란 버튼 + 깨알 안내 4줄이 '스팸 / 리딩방 DB 수집 창'처럼 보였다.

## 1. 구조 전환 — 실제 가치 1건을 먼저 열어 준다

히어로 아래·번호 입력 위에 **블러 없는 체험 카드(`#sgExperience`)** 를 넣었다. 값은 전부 DB 실데이터다.

- **최신 핵심 공시 1건 전체 공개** — 원문 제목, `3초 결론`, **핵심 숫자 2개**(라벨·값·비교/파생값), 확인 시각, 등급(S/A/B).
- **같은 유형 과거 사례 1건** — 발표일 종가 대비 **실제 1일·3일** 흐름(업비트·Yahoo 일봉, `history_insights.build_cases`). 표본이 없으면 그 줄을 감춘다.
- **전자책 1장 실제 문장**(2줄)은 그대로 열고, **2장·3장 · PDF 전체 · 실시간 알림만** `인증 후 바로 열람` 으로 잠근다.
- 하단 신뢰 줄: `오늘 N건 공식 원문 포착` · `이 카드는 번호 없이 열려 있습니다`.
- UTM(`utm_content` 10종) 맞춤 헤드라인·소구점 매칭은 그대로 동작하고, 강조 대상(data-focus)만 체험 카드 블록으로 옮겼다.

### 서버 — `GET /api/signup-proof` (신규)
- 반환: `{ post: {id,title,conclusion,numbers[2],importance,source_name,verified_at,url}, case: {title,date,asset,d1,d3,series,proxy}, today, note }`
- 최신 공개 글 중 **카드 숫자가 있는 글**을 우선 고른다(예전 카드의 게이팅 형태 `{items:[…]}` 도 읽는다).
- 10분 캐시. 값을 모르면 그 줄을 비운다 — **숫자를 만들어 넣지 않는다**.
- `export_static.py` 가 같은 함수로 `public/data/signup-proof.json` 스냅샷을 만든다(정적 미리보기에서도 동일 화면).

## 2. 디자인 리모델링 — 이벤트 톤 제거 (tupl.kr 감각)

| 걷어낸 것 | 바꾼 것 |
|---|---|
| 네온사인 시안 테두리·펄스 애니메이션(`.sg-hook`, `sgHookPulse`) | 한 줄 제목(`.sg-form-title`) — "이 원문의 다음 공시부터 내 폰으로" |
| 선물 이모지 가치 배지(`🎁 전자책 1~3장 무료`, `🔔 S등급 실시간 공시`) | 카드 안 장식 이모지 0건(확인 표시 `✓` 만 남김) |
| 커서를 따라오는 반투명 유리 차트 팝업(`#signupHookChart`) + 살아 있는 SVG 파형 | 없음 (DOM·CSS·JS 모두 삭제) |
| 노란 그라데이션 CTA(`.btn-gold`) | 먹색 단일 버튼(`.btn-ink`, `--navy`) — 높은 대비, 이벤트 느낌 없음 |
| 다크 네온 히어로(방사형 골드 글로우·격자) | 종이색 바탕(`--paper`) · 먹색 타이포 · 1px 괘선 · 얕은 그림자 |
| 폼 카드 안내 4줄(`인증번호는 5분간…`, `비밀번호 입력 없이…`, `앱 설치 없이…`, 강점 줄) | **2줄**: 강점 한 줄(`.safe-line`) + 안내 한 줄(`.fast-note`). 비밀번호 없음은 STEP 줄(`비밀번호 없이 · 번호 + 6자리면 끝`)과 가입 완료 화면이 맡는다 |
| 금색 발췌 박스 배경 | 중화(카드 안에서 한 번 더 강조하지 않음) |

3종 고지(유사투자자문업자·개별 상담 불가·원금 손실)와 사업자 푸터(`주식회사 웨일파트너스`)는 그대로다.

## 3. 보존한 계약 (v81 · v85 · v88)

- 휴대폰 번호 + 6자리 SMS OTP 필수, 비밀번호 단계 없음(`await doSignup()` → 가입 완료).
- 번호 입력 시 `전자책 발송 및 핵심 안내 수신 동의 [필수]` 자동 체크, `[보기]` 모달(하단 `*` 각주) 유지.
- `bellForm` GET 새로고침 3중 차단(`method="post"` · `action="javascript:void(0)"` · `onsubmit="return false;"` · `<head>` 조기 리스너).
- 번호 칸 Enter/완료 → `#sendSmsBtn.click()` → 6자리 자동 확인.
- 모바일 자동 포커스 없음(`pointer: coarse` 가드).

## 4. 밀도 실측 (390×844 · 1440×900 · 1280×800)

| 화면 | 체험 카드 | 번호 입력 | 인증번호 받기 |
|---|---|---|---|
| 390×844 | y 227–593 (한 화면에 전부 읽힘) | y 709 (bottom 765) | y 779–827 |
| 1440×900 | y 257–605 | y 709 (bottom 768) | bottom 768 |
| 1280×800 | y ~250–585 | y 708 (bottom 767) | bottom 767 |

→ 모바일에서 **체험 카드를 읽고 바로 아래에서 번호를 넣고 인증번호를 받을 수 있다**(스크롤 0으로 셋 다 보인다). 짧은 노트북(1280×800)에서도 유지되도록 `max-height: 920px` 밀도 규칙을 추가했다.

## 5. 검증

| 명령 | 결과 |
|---|---|
| `python3 -m pytest tests/test_v90_signup_experience.py -q` | **12 passed** (정적 계약 + 임시 DB 시드 API 실측 + 390×844/1440×900 브라우저 실측) |
| `python3 -m pytest tests -q` (A–M / N–Z 2회) | **1,043 passed · 2 skipped · 8 failed** — 실패 8건은 클린 클론(`8da2eff`)에서 **동일하게 실패**(`test_g2_p2a` 알림 6건, `test_p1_card_v1`·`test_p2_gating` 카드 품질 2건) |
| `python3 verify.py` | **925/933** — 남은 8건은 운영 DB 픽스처(썸네일·초안·월간 KPI)가 없는 환경에서 v89 기준선과 같은 항목 |
| 스크린샷 | `downloads/claredex-v90/signup-mobile-top.png` · `signup-mobile-form.png` · `signup-desktop.png` (+ `signup-laptop.png` · `signup-mobile-utm07.png`) |

### 테스트 변경 (v90이 대체한 계약)
- `tests/test_v86_signup_hook.py` — v86 네온 훅 계약 → **v90 폐기 계약**(훅·이모지·차트 0건, 한 줄 제목, 카드 글로우 없음)으로 다시 쓴다.
- `tests/test_v83_conversion_upgrade.py` — 블러 3줄/마스크 2개 → **블러 없는 실제 값 1건**, HTML에 수치를 박지 않고 서버 값만 쓰는 계약.
- `tests/test_v88_signup_enter_mobile.py` — 모바일 flex order(폼 먼저) → **체험 카드 → 폼 카드** 순서 계약.
- `tests/test_v85_signup_ux.py` · `test_v87_signup_copy.py` · `test_v79_signup_friction.py` · `test_v84_hide_dev_metrics.py` · `test_v71_signup_landing.py` — 안내 1줄·신뢰 줄·전자책 미끼 위치 문구를 v90 화면에 맞춤.
- `tests/test_v90_signup_experience.py` — 신규.

## 6. 배포 뒤 확인

- `curl -s https://www.claredex.com/signup.html | grep -c 20261212v90` → 6 이상
- `curl -s https://www.claredex.com/api/signup-proof | head -c 400` → `post.title`·`numbers` 2개, (시세가 잡히면) `case.d1/d3`
- 첫 화면: 히어로 → **체험 카드(실제 원문 1건 + 전자책 1장 문장)** → STEP 1 번호 입력 → 인증번호 받기.
- 다음 광고 유입에서 **번호 입력 도달률**과 `view_ad_landing → phone_focus` 이벤트를 확인한다.
