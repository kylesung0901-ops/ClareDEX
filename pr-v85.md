## 요약
가입 카드의 수신 동의 줄을 **카드 맨 아래**로 내리고 강조 박스를 없애며, **번호가 들어오면 동의가 자동으로 체크**되고 **인증번호 6자리만으로 가입이 끝나는** v85 UX 정리입니다.

## 요청 (원문)
> 전자책 발송 및 핵심 안내 수신 동의 필수 [보기] 이 버튼 첨부한 해당 박스 가장 밑에 넣게 해 줘 / 이 글자가 해당 강조하는 박스는 없어도 되고 / `앱 설치 없이 웹 푸시로 받으며, 원할 때 언제든 바로 끌 수 있습니다.` 위 글자 문구처럼 글자크기를 똑같이 해 주고 / 이 해당 글자 바로 밑에 … 이 문구가 있으면 돼 / 그리고 `가입하면 이용약관과 개인정보처리방침에 동의한 것으로 봅니다.` 이 문구는 삭제해줘 어차피 사업자 하단 푸터에 클릭하는 버튼 있잖아 중복으로 여기에 넣지마 / 그리고 인증번호 받기에 번호 누르면 번호가 들어가는 순간 … 자동으로 클릭하게 해 줘 / 그리고 인증번호 받고 바로 가입하게끔 마무리해 줘

## 변경

### 1) 동의 줄 — 카드 맨 아래, 강조 박스 없이, 같은 글자 크기
| | 전 | 후 |
|---|---|---|
| 위치 | 인증번호 칸 아래(번호·인증번호 사이) | **가입 카드 맨 아래** — `앱 설치 없이 웹 푸시로 받으며…` 문단 **바로 밑** |
| 모양 | `border` + `background` 강조 박스, 12px | 박스 없음(`background: none; border: 0; padding: 0`), 글자 **11px**(푸시 안내 문구와 동일) |
| 부연 줄 | `전자책 무료 발송 · S등급 급변 요약 · 맞춤 안내를 위해 필요하며…` | **삭제** (상세는 `[보기]` 모달 그대로) |

- `#marketingConsentRow` 는 `consent consent-line consent-plain` — `필수` 배지와 `[보기]` 는 유지.
- 실측(390×844): `background: rgba(0,0,0,0)` · `border: 0px` · `box-shadow: none` · 라벨 11px = 푸시 문구 11px · 푸시 문단 아래 5px · 카드 바닥까지 12px.

### 2) 중복 약관 문구 삭제
- `가입하면 이용약관과 개인정보처리방침에 동의한 것으로 봅니다.` 줄과 `.auth-legal` 스타일을 가입 화면에서 제거.
- 약관·개인정보처리방침으로 가는 길은 **하단 푸터**와 **동의 `[보기]` 모달**(`개인정보처리방침 전문 보기`)에 그대로 남아 있습니다.

### 3) 번호 입력 → 동의 자동 체크
- `#phone` 에 숫자가 **3자리(010) 들어오는 순간** `#marketing` 이 자동으로 체크됩니다(금색 체크 1회 펄스).
- **사용자가 직접 해제하면 되살리지 않습니다**(`consentOptOut`). `[보기]` 모달의 `동의하고 닫기` 를 누르면 다시 동의 상태가 됩니다.
- `인증번호 받기` 직전 한 번 더 확인합니다(브라우저 자동완성으로 값만 채워진 경우 대비).
- v81 가드(`marketingOk()` → `requireMarketingConsent()`)는 **그대로** — 손으로 끈 사람에게는 문자를 보내지 않고 안내만 띄웁니다.

### 4) 인증번호 6자리 → 자동 확인 → 바로 가입
- `#smsCode` 에 6자리가 차면 **0.35초 뒤 `[확인]` 없이 자동으로 확인**되고, 기존 인증 리스너가 `doSignup()` 을 그대로 호출해 **비밀번호 단계 없이 가입 완료**까지 이어집니다.
- 같은 값 중복 전송 방지(`smsAutoCode`), 지우면 초기화, Enter 로도 즉시 확인.
- 모바일 390×844 · 데스크톱 1280×860 모두 실측 완료.

### 5) 에셋 버전 · 테스트
- `?v=20261209v84` → **`?v=20261209v85`** (HTML 9 · admin 2 · `server.py` · `verify.py` · 테스트 18).
- 신규 `tests/test_v85_signup_ux.py` 11개 — 위치·박스 없음·글자 크기 일치·부연 줄/약관 줄 삭제·자동 체크·수동 해제 존중·6자리 자동 확인·모바일/데스크톱 흐름.
- 기존 계약 정리: `test_v81_marketing_required`(동의 전 차단 → 자동 체크·수동 해제 시 차단), `test_v78_legal_footer`(약관 고지 줄 → 삭제+푸터·모달 링크), `test_v70_locked_rewards`(`consent-why` → `consent-plain`), `verify.py` 3곳.

## 검증
| 항목 | 결과 |
|---|---|
| `python3 -m pytest` (59파일, 6묶음) | **1,177 passed · 24 skipped · 1 failed** — 실패 1건은 샌드박스 DB 공개 글 0건(`/api/posts` 빈 배열)으로 v84와 동일한 환경 조건 |
| `python3 -m pytest tests/security/ -q` | **35 passed** |
| `tests/test_v85_signup_ux.py` | **11 passed** |
| `python3 verify.py` | **809/829** (v84와 동일, 실패 20건 모두 빈 DB) — v85 신규 3항목 PASS |
| 가입 흐름 | 번호 입력 → 자동 체크 → 인증번호 받기 → 6자리 입력만으로 가입 완료 · DB `marketing_agreed=1` |
| 수동 해제 | 동의를 끄면 번호를 다시 넣어도 꺼진 채, 문자 발송 0건 |

## 화면 (로컬 실서버 390×844 · 1280×860)
- `downloads/claredex-v85/signup-mobile-card-before.png` · `signup-mobile-card-autocheck.png` · `signup-mobile-otp.png` · `signup-mobile-complete.png`
- `downloads/claredex-v85/signup-desktop-card-before.png` · `signup-desktop-card-autocheck.png` · `signup-desktop-otp.png` · `signup-desktop-complete.png`
