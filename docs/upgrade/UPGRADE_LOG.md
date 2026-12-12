# v91 — 「내 종목 10초 무료 진단 → 휴대폰 인증」 퍼널 (2026-12-12)

## 1. 진단 (v90 배포 뒤에도 번호 입력 전 이탈)
| 관찰 | 원인 | 수정 |
|---|---|---|
| 광고 유입자가 범용 속보·전자책만 보고는 **내 번호를 넣을 이유를 못 찾고** 이탈 | 첫 화면의 가치가 "남의 원문 1건"이라 **내 종목과 무관**했다 | 히어로 아래 첫 인터랙션을 **내 종목·구간·고민 → 4단계 확인 순서**로 바꿨다. 1단계 요약은 번호 없이 열리고, 2~4단계(대응 시나리오)·과거 사례·전자책 1~3장은 `인증 후 즉시 열람` |
| 가입 뒤 약속한 것을 실제로 주는지 확인할 방법이 없음 | 잠금만 있고 해제 화면이 없었다 | 가입 완료 화면에 `#diagUnlocked` — 방금 진단한 종목의 **1~4단계 전체**를 회원 세션으로 한 번 더 불러와 실제로 연다(잠금 박스도 '전체 열람 열림'으로 바뀐다) |
| 운영자가 전화할 때 맥락이 없음 | 가입 DB 에 종목·구간·고민이 없었다 | `users.diagnosis_*` 저장 + 어드민 회원/리드 목록 한 줄 + 텔레그램 가입 알림 `· 진단: [삼성전자 · -15% 이상 물림 · 추가 매수 여부]` |

## 2. 서버
- `POST /api/diagnose-preview` 신규 (`diagnose.py`) — 실제 `posts` DB 에서 종목/키워드(제목·태그·영향자산·요약)로 최근 원문을 찾아 `related_post`(실제 제목·접수 시각·URL·카드 숫자)·`summary_one_line`·`checkpoint_1`·`risk_label` 을 만든다. 관련 글이 없으면 **시장 최신 원문을 맥락으로** 쓰고 `related_post: null` 로 둔다(허수 금지).
- 2~4단계(`checkpoints`)·`past_case`(같은 유형 과거 1일·3일 실측)·`next_event` 는 `include_locked` + **회원 세션 쿠키가 있을 때만**. 비회원 요청은 `unlocked:false` 로 잠금을 서버가 지킨다.
- 입력 검증: 빈 종목 `ticker_required` · 잘못된 구간/고민 `invalid_pnl_band`/`invalid_concern` → 400. IP 10분 40건 제한(`diagnose`).
- 법적 안전선: 생성 문장은 **원문 숫자·접수 시각·과거 변동폭·계산식·본인 기준선 비교**만 담고, `BANNED_PHRASES`(매수·매도·목표가·보장·호재·악재·무조건…) 검사를 통과한 것만 내보낸다. 9개 조합 전수 검사 테스트 포함.
- `POST /api/signup` 에 `diagnosis_context` (선택) — 형식이 맞으면 `users.diagnosis_ticker/pnl_band/concern/risk_label/at` 에 저장. 형식이 틀리면 **가입은 그대로 진행**하고 저장만 건너뛴다. 텔레그램·CSV·어드민 응답에 함께 실린다.
- 방문자 트래킹: `diagnose_start` · `diagnose_result` · `diagnose_unlock` 세 단계를 `/api/track` 마이크로 단계로 등록(어드민 방문자 여정에서 보인다).

## 3. 화면 (v90 톤 유지)
- 히어로 → **STEP 1 `#sgDiagnose`**: 종목 입력 + 인기 칩 6종(삼성전자·SK하이닉스·BTC·ETH·엔비디아·테슬라) + 내 구간 3버튼 + 지금 고민 3버튼 + `10초 무료 진단 시작 →` + `종목 진단 건너뛰고 바로 번호 입력 →`.
- **STEP 2 `#diagResult`**: 위험 라벨 · 종목·구간·고민 · 한 줄 요약 · 관련 원문 링크 · **체크포인트 1(선명)** · 잠금 2~4 + 과거 유사 사례 + 전자책 1~3장 · `휴대폰 인증하고 2~4단계 열기 ↓` → 바로 아래 폼. 폼 제목이 `[종목] 진단 리포트 전체 열람 + 다음 급변 공시 알림 받기` 로 바뀌고 1px 먹색 테두리로 이어진다.
- v90 체험 카드(`#sgExperience`)는 **폼 아래 신뢰 근거**로 내려 컴팩트 유지(내용·잠금 문구 그대로).
- v91에서 **자동 포커스 제거**(데스크톱 포함) — 첫 화면 스크롤과 `signup_phone_start` 오집계를 막는다.

## 4. 밀도 실측 (스크롤 0)
| 화면 | 진단 카드 | #phone | #sendSmsBtn |
|---|---|---|---|
| 390×844 | 227–607 | 709–765 | 777–825 |
| 1440×900 | 262–699 | 801–860 | 801–860 |
| 1280×800 | 229–630 | 732–791 | 732–791 |

## 5. 검증
| 명령 | 결과 |
|---|---|
| `pytest tests/test_v91_diagnose_funnel.py -q` | **25 passed** (마크업 계약 13 · API·가입 저장 10 · 브라우저 E2E 4 — 그중 2개는 스크린샷) |
| `pytest tests` (2회 분할) | **1,267 passed · 24 skipped · 9 failed** — 실패 9건은 클린 클론(`0f32725`)과 **완전히 동일**(G2 알림 6 · 카드 품질 1 · 내부 필드 1 · 등급 분포 1) |
| `verify.py` | **826/847** — 실패 21건이 클린 클론(818/839)과 **목록까지 동일**(전부 '수집된 글 없음' 계열) |
| 스크린샷 | `downloads/claredex-v91/` — diagnose-mobile-step1(390×844) · diagnose-mobile-step2(390×844) · diagnose-desktop(1440×900) · diagnose-success(가입 뒤 1~4단계 열람) |

## 6. 대체된 계약
- v90 "체험 카드가 번호 입력 바로 위" → **진단 카드 → 번호 폼 → 체험 카드** 순서. `test_v90`·`test_v86`·`test_v88`·`test_v83`·`test_v79`·`test_v71` 의 순서 단언을 현행화(핵심 계약 — OTP·동의·Enter·폼 3중 차단 — 은 그대로).
- v88 "데스크톱은 #phone 자동 포커스" → 폐기(자동 포커스 없음). `test_v88` 이 그 계약을 검사한다.
- `test_v71` 금지어 검사: 종목 진단의 선택지 「물타기 여부」는 사용자가 고르는 분류 이름이라 그 라벨 하나만 제외하고 나머지 문면은 그대로 검사한다.

# v90 — 가입 화면 「체험 먼저」 · 스팸 인상 제거 (2026-12-12)

## 1. 진단 (v88 배포 뒤에도 번호 입력 전 이탈)
| 관찰 | 원인 | 수정 |
|---|---|---|
| 4분(246초) 읽다가 / 4~14초만 보고 번호 칸을 누르지 않고 이탈 | 공짜 가치 체험 0 — 전자책 발췌·최근 공시가 전부 블러(`•••`)인 채로 번호·필수 동의부터 요구 | 히어로 아래 **블러 없는 체험 카드 1건**: 최신 원문 1건 전체(3초 결론·핵심 숫자 2개·확인 시각) + 같은 유형 과거 사례 1건의 **실제 1일·3일** + 전자책 1장 실제 문장. 나머지(2·3장·PDF·실시간 알림)만 `인증 후 바로 열람` |
| '스팸/리딩방 DB 수집 창' 인상 | 네온사인 테두리·선물 이모지(🎁)·노란 버튼·깨알 안내 4줄 | 네온 훅·호버 차트·🎁 배지·노란 CTA 전부 제거. 종이색 바탕 · 먹색 타이포 · 1px 괘선 · 먹색 버튼(`.btn-ink`). 안내는 강점 1줄 + 유효 1줄 |

## 2. 서버
- `GET /api/signup-proof` 신규 — 최신 공개 글(카드 숫자 우선) + 같은 유형 과거 사례 1건 + 오늘 확인 건수. 10분 캐시, 값이 없으면 그 줄을 비운다(허수 금지).
- `export_static.py` → `public/data/signup-proof.json` 스냅샷(정적 미리보기 동일 화면).

## 3. 밀도 실측
| 화면 | 체험 카드 | #phone | #sendSmsBtn |
|---|---|---|---|
| 390×844 | 227–593 | bottom 765 | 779–827 |
| 1440×900 | 257–605 | bottom 768 | bottom 768 |
| 1280×800 | 250–585 | bottom 767 | bottom 767 |

→ 체험을 읽고 그 자리에서 번호 입력·인증번호 받기까지 **스크롤 0**.

## 4. 검증
| 명령 | 결과 |
|---|---|
| `pytest tests/test_v90_signup_experience.py -q` | 12 passed |
| `pytest tests -q` (2회 분할) | 1,043 passed · 2 skipped · 8 failed — 실패 8건은 클린 클론(`8da2eff`)과 동일(알림 6 · 카드 품질 2) |
| `verify.py` | 925/933 — 남은 8건은 운영 DB 픽스처 없음(기준선과 동일 계열) |

## 5. 대체된 계약
- v86 네온 훅(`#signupHookBanner`·`#signupHookChart`·`sgHookPulse`·🎁 배지) → 폐기. `tests/test_v86_signup_hook.py` 를 '재유입 금지' 계약으로 다시 씀.
- v88 모바일 flex order(폼 먼저) → 폐기. 체험 카드 → 폼 카드 순서.
- v83 블러 발췌(3줄) + 마스크(2개) → 폐기. 블러 없는 실제 값 1건.

# 클레어덱스 반복 업그레이드 기록

매 회차: ① 지난 회차 확인 → ② 현재 상태 숫자 측정(`METRICS.md`) → ③ 점수로 1~3개 선정(`BACKLOG.md`)
→ ④ 구현 → ⑤ 숫자로 검증 → ⑥ 기록·PR. 이 문서는 그 기록의 본문이다.

## 릴스 BGM 5종 로테이션 · 밈 다양화 — 2026-12-09 KST — PR [#103](https://github.com/kylesung0901-ops/ClareDEX/pull/103) (머지 `182194d`)

### 0. 배경 — 사용자 지시
"밈 영상도 계속 다른 것으로 써주고, **음악이 항상 똑같아. 다른 음악도 진행해서 만들어 줘**".
렌더러는 매번 `_synthesize_beat()` 의 같은 6음계 신스 비트를 쓰고 있었고, GIPHY 는 쿼리당 4개만 받아 최근 24개만 기억해 같은 밈이 금방 다시 나왔다.

### 1. 변경 내용
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| BGM 소스 | `assets/bgm/*.mp3`(신규 5종, 7.2MB) · `sns_studio.py` | 합성 비트 1종 → **트랙 5종**(트랩·다크 펑크·로파이·신스웨이브·테크 하우스, 각 ~1분). `Dockerfile` 은 `COPY assets ./assets` 라 이미지에 포함, `.gitignore` 미해당 |
| 트랙 선택 | `choose_bgm_track()` | 프리셋(mood)·분위기 태그 매칭 + `recent_bgm_tracks` 회피. 5종 한 바퀴 뒤엔 가장 오래된 트랙부터 → 연속 중복 0 |
| 트랙 가공 | `extract_bgm_track()` | 임의 시작 지점부터 `duration` 만큼 컷 + 페이드인/아웃 + `loudnorm(-15 LUFS)` → `beat.wav` (나레이션 있으면 기존 믹스) |
| 폴백 | `build_reel_audio()` | `assets/bgm` 없음/ffmpeg 실패 시에만 `_synthesize_beat()` — 기존 렌더·테스트 동작 보존 |
| 상태 기록 | `sns_autopilot.py` | `recent_bgm_tracks`(KEEP 10) 신설, `_remember_reel` 이 실제 트랙 기록, `_reel_step` 이 회차 시각을 `seed` 로 전달 |
| 밈 이력 | `sns_autopilot.py` | `REEL_MEME_KEEP` 24 → **60**(릴스 20편분) |
| 검색 후보 | `giphy_clips.py` | `search_ids` 8 → 16(최대 24) · `fetch_for_query` 후보 `limit×3`(최소 18) 중 `exclude` 걸러낸 것만 내려받음 · `ensure_for_queries` limit 4 → 6 |
| 쿼리 다양화 | `giphy_clips.py` | `QUERY_VARIANTS`(날짜·템플릿·시드별 변형, 시드 없으면 기존 응답) · `SIGNAL_QUERIES`(비트코인·이더리움·급등·급락·공포·etf·금리·청산 → 가운데 컷) · `MOOD_QUERIES` 한국어·코인·매크로 키 추가 |
| 선택 | `pick_clip()` | 후보 목록 전체를 해시에 넣어 캐시가 쌓이면 선택도 달라짐(같은 seed 면 동일) |

### 2. 검증
- 신규 `tests/test_pr_bgm_meme_variety.py` **24 passed** — 파일 실재·gitignore·프리셋 선택·연속 중복 0(12회 × 3프리셋)·ffmpeg 페이드/정규화(mean −15.2dB, max −1.5dB)·폴백·후보 16~24·exclude·pick 다양성·시그널 매핑·회차별 쿼리 변화·상태 이력·`_reel_step` 전달.
- 전체 `pytest` **1099 passed / 43 skipped**. 실패 9건은 변경 전과 동일한 샌드박스 환경 문제(playwright 미설치 7 · 로컬 HTTP 서버 404 2).
- 실제 9초 렌더: `bgm_track=bgm_trap_hype`, 시작 33.108s, `audio_ok=true`(max −1.0dB / mean −15.4dB), 렌더 5.2초. 다음 렌더는 다른 트랙.

### 3. 배포
`cd /root/claredex-v2 && git pull --ff-only origin live-prod-snapshot && docker compose build && docker compose up -d` (이미지에 mp3 포함 → 재빌드 필요).

---

## 전자책·핵심 안내 수신 동의 필수화 v81 — 「광고 전화 0건」 삭제 · 모달 정합 — 2026-12-09 KST — PR [#102](https://github.com/kylesung0901-ops/ClareDEX/pull/102) (머지 `1f40602`)

### 0. 배경 — 운영자 결정
운영자가 "마케팅동의는 필수로 진행되게 해야돼 / 그래야 전화를 걸수가 있거든", 이어 "이부분을 상대방이 정말 너그럽게 보고 잘 넘어갈수 있게 센스있게 만들어야 돼 / 어쨋든 받아야 되니까", "전화는 해야돼 / 그래서 광고 전화 0건 이런것은 없애줘"라고 지시했다. 합의된 구현은 **가입(STEP 1)의 전자책·핵심 안내 수신 동의를 필수로** 두고, 전화·문자 안내까지 가능한 동의를 받는 것이다.

### 1. 변경 내용
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| 동의 줄 | `signup.html` | `마케팅 활용 동의 [선택]` → **`전자책 발송 및 핵심 안내 수신 동의 [필수]`** (`#marketingConsentRow`, 금색 `consent-req` 배지) |
| 보조 설명 | `signup.html` `#consentWhy` | `선택 · 미동의해도 가입·알림은 그대로 …` → **`전자책 무료 발송 · S등급 급변 요약 · 맞춤 안내를 위해 필요하며, 원할 때 언제든 수신 거부하실 수 있습니다`** |
| 체크 전 차단(프론트) | `signup.html` | `marketingOk()` · `requireMarketingConsent()` · `#marketingErr(role=alert)` · `is-missing` 강조. `#sendSmsBtn` 은 문자 발송 요청 **전에**, `doSignup()` 은 `/api/signup` 호출 **전에** 막는다. 동의 모달의 `동의하고 닫기`는 체크+안내 해제 |
| 체크 전 차단(서버) | `server.py` | 신규 회원(`existing is None`)이고 `marketing_agreed` 가 true 가 아니면 **400 `marketing_consent_required`**. `_parse_consent_flag()` 로 `"false"`·`"0"` 문자열도 미동의로 해석(bool("false") 우회 차단). 이미 있는 회원의 2단계 설정 저장은 동의를 다시 요구하지 않고 기존 동의를 지우지 않는다 |
| 「광고 전화 0건」 삭제 | `signup.html` · `index.html` | 첫 화면 안심 한 줄 → `원할 때 언제든 수신 거부 가능 · 10초 인증 후 바로 열람` · 유효시간 줄 → `인증번호는 5분간 유효합니다 · 언제든 수신 거부할 수 있습니다` · FAQ Q/A → `안내가 계속 오는 거 아니에요?` / `받기로 하신 안내만 … 메시지·메일의 수신 거부 링크나 마이페이지에서 언제든` · 최종 CTA → `받기로 하신 안내만 발송 · 앱 설치 없이 웹 푸시 · 언제든 수신 거부`. 메인 `광고 전화 없음`·`광고 전화는 보내지 않습니다`도 같은 취지로 교체(공개 HTML 전체에서 `광고 전화` 0건) |
| 동의 모달 | `signup.html` `#consentModal` | `선택 사항`·`동의와 무관하게 그대로` 문구 제거 → 필수 동의 안내, 혜택 중심 문구(전자책·개정판·S등급 급변 3줄 요약·주간 시장 정리·맞춤 안내), `5. 동의 거부 시 제한 및 철회`, `전송 매체: … SMS, 전화 안내(동의한 경우)`, 회사명 `주식회사 웨일파트너스`·**시행일 2026-12-09**. 본문 맨 아래 **중앙·11.5px 흐린 톤** `* 본 마케팅 활용 동의 시 광고성 정보 안내 및 해당 플랫폼의 서비스·혜택 관련 안내 연락(전화·문자·알림 등)이 진행될 수 있으며, 원하실 경우 언제든 수신 거부 및 동의 철회를 요청하실 수 있습니다.` (`style.css .consent-footnote`) |
| 2단계 전자책 카드 | `signup.html` `#ebookCard` | 이중 동의 체크 없이 **1클릭 `전자책 받기 요청` 유지**. 안내만 `수신에 동의하셨습니다 · 개정판이 나오면 가장 먼저 알려 드립니다.` |
| 에셋 버전 | HTML 8 · admin 2 · `verify.py` · 테스트 18 | `?v=20261209v80` → **`?v=20261209v81`** |
| 테스트 | **`tests/test_v81_marketing_required.py`(신규 14)** · 기존 13개 파일 정합(동의 없는 신규 가입 전제 → `marketing_agreed: True`) · `verify.py v81_checks()` 신설 | 화면 가드 위치(문자 발송·가입 요청보다 앞)까지 순서로 검증 · API 400/201/403 · DB `marketing_agreed=1`+시각 · 어드민 동의 조회 · 철회 시 0 · 모바일 390×844 실측 |

### 2. 검증
- `pytest` **1101 passed** · 24 skipped (실패 2건은 이 작업과 무관한 환경 문제 — 빈 DB에 수집 글이 없어 `/api/posts` 가 비고 `/p/1` 이 404. 변경 전 `git stash` 상태에서도 동일하게 실패함을 확인).
- `pytest tests/security/` **35 passed**.
- `python3 verify.py` **808/828** — 실패 20건 전부 "수집된 글 없음"에서 파생(신규 DB)이며 v81 검증 항목은 전부 통과.
- 화면 실측(390×844): `downloads/claredex-v81/consent-required-mobile.png`(체크 전 안내·강조) · `consent-checked-mobile.png`(체크 후 문자 발송) · `signup-complete-mobile.png`(가입 완료·1클릭 전자책) · `consent-modal-top-mobile.png` · `consent-modal-footnote-mobile.png` · `consent-modal-footnote-desktop.png`.

### 3. 운영·동의 관리 메모
- 동의는 가입 시 필수로 받고, 이력은 `users.marketing_agreed` · `marketing_agreed_at` 에 남는다. 어드민 `#members` · CSV 에서 바로 확인·활용한다.
- 철회 경로는 모달 5항·6항 그대로 — 메시지 수신 거부 안내, 마이페이지, 문의처(claredex.com@gmail.com). 철회 시 광고성 정보 전송만 중단되고 속보·브리프 열람과 이미 받은 전자책은 그대로다.
- 야간(오후 9시~오전 9시) 광고성 정보는 사전 동의 없이 보내지 않는다(모달 6항). 전화 안내도 같은 기준을 지킨다.
- 전화·문자 등 안내 연락은 동의 범위에 포함되며 모달 본문 맨 아래 참조(*)에 명시했다.
- 개인정보처리방침(`privacy.html`)의 목적·철회 조항은 동의를 전제로 쓰여 있어 이번 변경과 모순되지 않는다(수정 없음).

---

---

## 어드민 모바일 UI 전면 수정 v80 — 표 라벨(data-label) · 2열 카드 · 가로 넘침 0 — 2026-12-09 KST — PR [#101](https://github.com/kylesung0901-ops/ClareDEX/pull/101)

### 0. 배경 — 운영자가 폰으로 연 어드민
12/09 낮, 운영자가 `https://www.claredex.com/admin/` 모바일 캡처를 보내며 두 가지를 지적했다.
- `#visitors`(방문자·유입경로) 표가 카드로 쌓이면서 **왼쪽 항목 이름이 아예 안 보이고** 숫자(`14`, `67`, `1`, `1.5%`, `3 / 11`, `27.3%`)만 위아래로 나열.
- 어드민 **모든 메뉴에서 글자·블록이 우측에서 잘리거나 가로로 넘침**, 위아래·좌우 셀 여백이 모바일과 맞지 않음.

### 1. 원인
| 증상 | 원인 |
|---|---|
| 라벨이 사라짐 | 카드형 표의 항목 이름을 `#view-members td:nth-child(1)::before { content: "이메일" }` 처럼 화면별·열번호별로 손으로 박아 두었다. 채널별 가입률·최근 방문자 여정·포지션 진단 퍼널·알림 발송 이력·활성 세션 표에는 규칙이 없었고, 회원 표는 열이 10개로 늘면서 `상태` 라벨이 빠졌다 |
| 여정 표 넘침 | `table.data.wide { min-width: 1080px }` 이 미디어쿼리 **밖**에 있어 모바일 `min-width: 0` 보다 우선 → 390px 화면에 1080px 표 |
| 개요 표 잘림 | `table.data.compact { min-width: 380px }` > 360px 기기의 패널 폭(338px) |
| 활성 세션 표 넘침 | `table.table` 에는 모바일 규칙이 아예 없어 470px 폭 그대로 |
| 글자 붙음 | KPI 보조줄이 `display:flex` 라 `가입 0 명 · 완료 0 명` 이 조각나고, 수집 수치 띠는 `카드 글 점검0` 처럼 붙었다 |

### 2. 변경 내용
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| 표 라벨 | `public/admin/app.js` | `decorateTableLabels()` — `thead th` 글자를 각 `td[data-label]` 로 옮기고, `MutationObserver`+rAF 로 페이지·검색·폴링 뒤 다시 그려진 표에도 적용. 값은 `.td-val` 로 묶어 오른쪽 열에만 쌓이게 |
| 카드형 표 | `public/admin/admin.css` | `td { display:grid; grid-template-columns: 84px minmax(0,1fr) }` · `td::before { content: attr(data-label) }` · 380px 이하 74px. 손으로 박아 둔 `nth-child` 라벨 규칙 24줄 삭제 |
| 고정 폭 해제 | `admin.css` `@media (max-width:760px)` | `table.data`·`table.data.wide`·`table.data.compact`·`table.table` `min-width: 0`, `table-scroll`/`table-wrap` `overflow-x: visible`, 긴 URL·UTM·기기명 `overflow-wrap: anywhere` |
| 나머지 모바일 | `admin.css` | KPI 보조줄 `display:block`, 수집 수치 띠(이름/값 양끝 카드), 모달(백드롭 12px 안 100% 폭), 퀘스천 프리셋·배지·태그 줄바꿈, 표 안 버튼 줄바꿈, `.view{overflow-x:hidden}` 안전망 |
| 에셋 버전 | HTML 8개 · admin 2개 · `verify.py` · 테스트 13개 | `?v=20261209v79` → **`?v=20261209v80`** |
| 테스트 | **`tests/test_v80_admin_mobile.py`(신규 6 · 하위 34)** · `tools/audit_admin_mobile.py`(측정 도구) | 390×844·360×800 에서 11개 탭 순회 · 라벨 = 머리글 · 화면 밖 요소 0 · 잘린 요소 0 · 긴 값 주입 시에도 카드 안 |

### 3. 측정값 (Playwright 실측, 전 → 후 · 두 뷰포트 합산)
| 화면 | 항목 | 전 | 후 |
|---|---|---|---|
| 방문자·유입경로 | 라벨 없는 칸 | 37 | **0** |
| 방문자·유입경로 | 화면 밖으로 나간 요소 | 10 | **0** |
| 회원 관리 | 라벨 없는 칸(10번째 `상태`) | 50 | **0** |
| 알림 발송 운영 | 라벨 없는 칸 | 120 | **0** |
| 보안·설정(활성 세션) | 넘친 요소 | 27~28 | **0** |
| 문의·Pro 리드 | 넘친 요소(.wide 1080px) | 4 | **0** |
| 대시보드 | 잘린 표(.compact 380px) | 2 | **0** |
| 대시보드(360×800) | 넘친 요소 | 14 | **0** |
| 전 탭 · 두 뷰포트 | `document.scrollWidth > innerWidth` | 0 | **0** |
| 데스크톱 1440×900 | 표 표시 방식 | `table` | `table`(그대로) |
| 회귀 | `pytest` **1146 passed**(2 skipped) · `pytest tests/security/` **35 passed** · `verify.py` **905/905** | | |
| 화면 | `downloads/claredex-v80/` — `vp-visitors-top.png` · `visitors-channel.png` · `visitors-journey.png` · `vp-members.png` · `vp-overview.png` · `vp-posts.png` · `vp-alerts.png` · `vp-security.png` · `vp-comments.png` · `vp-leads.png` · `vp-blog.png` · `vp-system.png` · `drawer-390.png` · `login-360.png` · `modal-post-390.png` (수정 전: `downloads/claredex-v80-before/`) | | |

### 4. 머지·배포
- PR [#101](https://github.com/kylesung0901-ops/ClareDEX/pull/101) → `live-prod-snapshot` 머지 커밋 **`59be5d8`** (2026-12-09 KST). Vercel 체크 3건 모두 통과.
- 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 확인 값: 폰에서 `/admin/` → 방문자·유입경로 표에 `유입 채널 / 방문자 / 세션 / 가입(회원 세션) / 가입률 / 7일 재방문 / 재방문율` 라벨 표시 · 어느 탭에서도 우측 잘림 없음 · `admin.css?v=20261209v80`·`app.js?v=20261209v80`.

---

---

## 가입 전환 v79 — 설치 배너 제거 · 첫 화면 실제 속보/전자책 · 비밀번호 단계 제거 · 2026-12-09 KST — PR [#99](https://github.com/kylesung0901-ops/ClareDEX/pull/99) (`23ecad4`)

### 0. 배경 — 광고 유입 5명, 번호 입력 0명
12/09 오전 메타 광고 `deficiency_v2` 모바일 유입 5명이 `/signup.html` 에 들어왔지만 아무도 번호를 넣지 않았다.
- 2명은 `assets/install.js` 가 띄운 PWA 설치 배너(`pwa_install_tap`)를 누르고 그대로 이탈.
- 나머지는 인앱 브라우저 첫 화면에 실제 속보·전자책 맛보기 없이 번호·인증번호·비밀번호 3단계 허들을 만났다.

### 1. 변경 내용
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| 가입창 설치 배너 | `public/assets/install.js` | IIFE 맨 앞 `if (/signup/i.test(String(location.pathname || ""))) return;` — 가입 화면에서는 `beforeinstallprompt` 리스너·배너·SW 등록을 아예 만들지 않는다. index·post·briefing 배너는 그대로 |
| 첫 화면 실속보 | `signup.html` `#sgLive` · `loadLiveProof()` | 번호 입력 바로 위에 `GET /api/posts?limit=1` 실제 최신 글 1건 — 등급 배지(S/A/B) · 확인 시각 · 제목 1줄 · `3초 결론` 2줄(`card.one_line` → `conclusion` → `key_numbers[0]`). 실패 시 수치 없이 “지금 올라오는 공식 공시·속보를 3초 결론으로 정리해 두었습니다” 폴백 |
| 전자책 맛보기 | `signup.html` `.proof-ebook` · `style.css` | 표지 썸네일 34px + 「실전 매매 바로 적용 매매법」 + `1장 · 공시 숫자로 급등 전조 읽기` + `무료 PDF` 배지. 기존 골드 혜택 칩(`.sg-gift`)은 같은 문구 중복을 없애고 이 행으로 합침. 가입 완료(`sg-done`) 뒤 숨김 |
| 비밀번호 단계 제거 | `signup.html` | `STEP 2 · 로그인 비밀번호`(`#pwWrap`)·`PASSWORD_MIN`·`showPasswordStep`·`pwToggle`·`password_required` 분기 삭제. `#verifySmsBtn` 성공 직후 `await doSignup()` → 인증번호 6자리만으로 `stepSetup` 전환 |
| 서버 가입 | `server.py POST /api/signup` | 비밀번호 미입력(생략·빈 문자열) 허용. 보낸 경우에만 4자 이상 검증 + PBKDF2 해시. 기존 비밀번호가 있는 회원의 설정 저장은 그대로(지우지 않음). 응답에 `password_set` 추가. OTP 확인 `verification_required` 는 유지 |
| 로그인 안내 | `server.py POST /api/login` · `index.html` | 비밀번호 없이 가입한 회원은 `409 password_not_set` + `reset_url=/signup.html?mode=reset` → 로그인 창이 재설정(인증번호 1회)으로 자동 이동. 로그인 안내문을 같은 흐름으로 수정 |
| 화면 문구 | `signup.html` | `비밀번호 입력 없이 가입됩니다 · 이 기기에서는 30일 유지, 다른 기기에서는 같은 번호로 인증번호만 다시 받으면 됩니다` · 완료 화면 `로그인 창의 비밀번호 재설정에서 원할 때 정할 수 있습니다` |
| 에셋 버전 | HTML 6개 · admin 2개 · `verify.py` · 테스트 13개 | `?v=20261209v78`·`?v=20261204v56` → **`?v=20261209v79`** (install.js 포함 29곳) |
| 테스트 | **`tests/test_v79_signup_friction.py`(신규 16)** · v72·v75·v71·p0·engagement 정합성 | 설치 배너(가입 0/메인 1) · 첫 화면 0스크롤 · 실제 글 렌더 · OTP만으로 가입 · `CompleteRegistration` · 비밀번호 미저장 · UTM·동의 저장 · 비밀번호 없는 로그인 409 |

### 2. 보안·기존 계약 유지
- 가입은 여전히 휴대폰 OTP 필수(`verification_required`), 비밀번호를 **보낸** 경우의 계약(4자 이상·PBKDF2 해시·번호+비밀번호 로그인·재설정 문자 1회·`purpose=login` 차단)은 v72 그대로 — `tests/test_v72_password_required.py`·`tests/security/` 35건 통과.
- Meta Pixel `CompleteRegistration` 은 실제 서버 가입(previewMode 아님)에서만 발화. 브라우저 테스트에서 `fbq` 호출을 직접 확인.
- 미리보기는 공개 API(`/api/posts`)의 비회원 응답만 사용 — 잠긴 숫자·카드 본문을 우회로 싣지 않는다(게이팅 그대로).

### 3. 측정값
| 항목 | 결과 |
|---|---|
| 회귀 | `pytest` **1105 passed**(2 skipped, 30 subtests) · `pytest tests/security/` **35 passed** · `verify.py` **905/905** |
| 텔레그램 가입 알림 | 비밀번호 없는 가입(v79)에서도 `sendMessage` 정확히 1통 — `test_admin_alert_telegram` 16 passed (PR [#100](https://github.com/kylesung0901-ops/ClareDEX/pull/100)) |
| 모바일 390×844 (스크롤 0) | 휴대폰 번호 `y=534` · 인증번호 받기 `y=606–654` (개편 전 402 / 474) — 미리보기 168px 를 넣고도 첫 화면 안 |
| 데스크톱 1440×900 | 번호 `y=690` · 버튼 `y=741–800` |
| 설치 배너 | 모바일 UA + `beforeinstallprompt` 발생 → `/signup.html` **0개** · `/` **1개** |
| OTP만 가입 E2E | 번호 → 인증번호 6자리 → `#stepSetup` 표시 · `#stepPhone` 숨김 · `password_hash` 없음 · `utm_source=meta` 저장 · `fbq` 에 `CompleteRegistration` |
| 비밀번호 없는 로그인 | `409 password_not_set` + `reset_url=/signup.html?mode=reset` |
| 화면 | `downloads/claredex-v79/` — `v79-baseline-mobile.png` · `01-signup-first-mobile.png` · `01-signup-first-desktop.png` · `02-signup-complete-mobile.png` · `00-signup-no-install-banner-mobile.png` · `00-home-install-banner-mobile.png` |

### 4. 머지·배포
- PR [#99](https://github.com/kylesung0901-ops/ClareDEX/pull/99) → `live-prod-snapshot` 머지 커밋 **`23ecad4`** (2026-12-09 KST). Vercel 체크 3건 모두 통과.
- 후속(테스트 전용): PR [#100](https://github.com/kylesung0901-ops/ClareDEX/pull/100) → 머지 커밋 **`a5e6c54`** — 비밀번호 없는 가입의 텔레그램 알림 1통 확인.
- 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 확인 값: `assets/install.js?v=20261209v79` · `/signup.html` 에 설치 배너 없음 · 첫 화면에 실제 최신 속보 1건 + 전자책 1장 · 번호 → 인증번호 6자리 → 바로 `가입 완료` · 신규 가입 텔레그램 알림 1건.

---

## 사업자 푸터 · 이용약관 · 개인정보처리방침 — 2026-12-09 KST — v78

### 0. 배경
사업자등록증이 확정됐다(주식회사 웨일파트너스 · 대표 성민성 · 883-86-02824 · 법인 131111-0698232).
그런데 사이트 하단 푸터는 `© 2026 웨일파트너스` 한 줄과 `문의: AdminContact@claredex.com` 뿐이라
상호·대표자·등록번호·소재지가 없었고, 이용약관·개인정보처리방침 화면은 아예 없었다(가입 동의 모달에
마케팅 활용 동의만 있었다). 광고를 집행하는 단계에서 요구되는 기본 요건을 화면에 갖춘다.

### 1. 사업자 하단 푸터 (모든 공개 화면 통일)
| 항목 | 내용 |
|---|---|
| 사업자 줄 | `주식회사 웨일파트너스 · 대표 성민성 · 사업자등록번호 883-86-02824 · 법인등록번호 131111-0698232` |
| 소재지 | `경기도 성남시 분당구 느티로 22, B동 2412호(정자동, 백궁동양파라곤)` |
| 하단 줄 | `© 2026 주식회사 웨일파트너스 · 클레어덱스` + `이용약관 · 개인정보처리방침 · 문의 claredex.com@gmail.com` |
| 문의 메일 | `AdminContact@claredex.com` → `claredex.com@gmail.com` (푸터·JSON-LD·가입 동의 모달·서버 오류 문구·VAPID 기본 주소·수집기 User-Agent) |
| 적용 화면 | `public/index.html` · `signup.html` · `briefing.html` · `post.html` · `terms.html` · `privacy.html` (같은 `<footer class="site-footer">` · 같은 `.col` 폭) |
| 톤 | 기존 면책 문구(유사투자자문업 아님·원금 손실·참고 자료)는 그대로 두고 사업자 정보만 덧붙였다 |

### 2. 이용약관 `/terms.html` · `/terms`
- 운영사 주식회사 웨일파트너스 · 서비스명 클레어덱스(ClareDEX).
- 서비스 내용: DART·SEC EDGAR·연준·BLS·BEA·거래소 공지 원문의 3줄 요약, 거시지표·공식 일정, 관심자산·포지션 진단,
  S/A등급 및 지표 조건 웹 푸시, 아침 브리핑·복기, 전자책·문의 응대, 커뮤니티(투표·댓글·한 줄 광장).
- 투자 정보 고지: 참고 자료이며 개별 투자자문·투자일임·종목 추천이 아니고, 수익을 보장하지 않으며,
  판단과 결과의 책임은 이용자 본인에게 있다. 과거 사례는 미래를 예측하지 않는다.
- 휴대폰 번호 인증 가입(만 14세 미만 불가) · 금지행위 · 게시물 · 지식재산권 · 변경·중단 · 이용 제한·해지 ·
  면책 · 준거법(대한민국 법령)·분쟁해결 · 시행일 2026-12-09 · 사업자 정보/문의.

### 3. 개인정보처리방침 `/privacy.html` · `/privacy`
| 구분 | 실제 코드 기준 항목 |
|---|---|
| 필수 | 휴대폰 번호, 인증번호 발송·검증 기록, 비밀번호(해시로만 저장) |
| 자동 수집 | 접속 IP, 쿠키·세션, 이용 기록(화면·체류·클릭), UTM 유입 파라미터, 기기·브라우저 |
| 선택 | 이메일·성함/닉네임·관심자산, 마케팅 동의 이력, 웹 푸시 구독 정보, 문의 연락처·내용, 커뮤니티 게시물 |
| 포지션 진단 | 업로드 이미지(분석 직후 삭제), 익명 토큰 결과(7일) |

- 목적: 본인확인·로그인, 공시·지표·일정 웹 푸시, 전자책·문의 응대, 통계 분석, 광고 전환 측정(Meta Pixel).
- 보유: 탈퇴·삭제 요청 시까지(접속 기록 최대 3개월) + 전자상거래법상 기록 기간.
- 제3자 제공·위탁: 솔라피(SMS OTP) · 호스팅어 VPS(인프라) · 이메일(SMTP/Gmail) · 브라우저 푸시 서비스 ·
  생성형 AI(공개 원문만, 개인정보 미전송) · 메타 픽셀(광고 성과, 번호·이메일·이름은 전송하지 않음).
- 권리: 열람·정정·삭제·처리정지·탈퇴(이메일 요청, 10일 이내) · 마케팅 동의 철회 · 웹 푸시 해제 · 쿠키 거부.
- 개인정보 보호책임자 성민성 · 시행일 2026-12-09.

### 4. 서버·화면 연결
`server.py` GET 라우트에 `/terms`·`/terms/`·`/terms.html`, `/privacy`·`/privacy/`·`/privacy.html` 추가(로그인 없이 200).
가입 화면의 동의 모달 문의처에 `개인정보처리방침 전문 보기` 링크, 가입 버튼 아래 한 줄
`가입하면 이용약관과 개인정보처리방침에 동의한 것으로 봅니다`(두 문서 링크). 두 문서는 메인과 같은 헤더·푸터·
다크/라이트 톤을 쓰고, 법률 문서용 `legal-*` 스타일(목차·표·고지 박스)을 `style.css` 에 추가했다.

### 5. 에셋 버전
`?v=20261209v78` — index·signup·post·briefing·admin 콘솔·terms·privacy(`verify.py` 버전 계약·기존 테스트 단언 포함).

---

## 신규 가입 텔레그램 즉시 알림(@kylesungplan_bot) · 어드민에서 토큰 연결·검증 · 2026-12-09 KST — v78

### 0. 배경
가입 알림은 `server.py` 에 이미 있었지만 세 가지가 어긋나 있었다.
1. **가입이 아닐 때도 울렸다** — `/api/signup` 은 가입 뒤 2단계 설정 저장(관심자산·알림)과
   비밀번호 재설정 흐름에서도 다시 호출되므로, 같은 회원이 설정을 저장할 때마다 '신규 가입' 알림이 또 갔다.
2. **알아야 할 것이 빠졌다** — 본문에 마케팅 동의·유입 출처(`utm_*`)·어드민 링크가 없어서,
   어느 캠페인이 가입을 만들었는지 폰에서는 알 수 없었다.
3. **연결이 `.env` 뿐이었다** — 봇 토큰을 넣으려면 VPS `.env` 를 고치고 컨테이너를 다시 빌드해야 했고,
   채팅창에 토큰을 올려 확인하는 것 말고는 방법이 없었다(대표님이 가장 꺼리는 방식).

### 1. 가입·전화번호 등록에서만 한 통
| 상황 | 알림 | 근거 |
|---|---|---|
| 새 번호로 가입 (`/api/signup` → 새 회원) | `🎉 클레어덱스 신규 가입` 1통 | `signup_alert_kind(existing) == "signup"` |
| 기존 회원(이메일만)이 번호를 처음 붙임 | `📱 클레어덱스 전화번호 등록` 1통 | `existing["phone"]` 이 비어 있음 → `"phone"` |
| 같은 회원의 재로그인(`/api/login`) | 없음 | 로그인 경로는 알림을 부르지 않는다 |
| 같은 회원의 설정 저장(`/api/signup` 재호출) | 없음 | 이미 번호가 있는 회원 → `None` |
- 발송은 지금처럼 **데몬 스레드**(`notify_admin_signup`, 타임아웃 5초) — 가입 응답 시간·성공률은 그대로다.
- 알림이 실패해도 가입은 성공한다(예외를 스레드 안에서 삼킨다).

### 2. 본문
```
🎉 [클레어덱스 신규 가입]
· 휴대폰: 010-1234-5678
· 마케팅 동의: 동의            ← 미동의 / 값이 없으면 미동의
· 유입: instagram · cpc · 12월런칭 · 릴스A   ← 없으면 '직접 유입'
· 시각: 2026-12-09 01:05 KST
· 성함/닉네임: 홍길동
· 이메일: a@b.co
· 관심자산: BTC, NVDA
· 비상벨: 김프 +3.0% 이상
→ https://www.claredex.com/admin/#members
```
- 유입 출처는 **DB 에 남은 첫 유입**(`users.utm_*`)을 우선 쓰고, 없으면 이번 요청 값을 쓴다 — 재방문이 캠페인을 덮지 않는다.

### 3. 연결 — 우선순위와 어드민 칸
| 순위 | 어디 | 값 |
|---|---|---|
| 1 | 어드민 `/admin/#security` 저장값 (`site_settings.admin_alert_telegram_*`) | 봇 토큰 · chat id |
| 2 | `.env` | `ADMIN_ALERT_TELEGRAM_BOT_TOKEN` · `ADMIN_ALERT_TELEGRAM_CHAT_ID` |
| 3 | `.env` (예전 이름) | `ADMIN_TELEGRAM_BOT_TOKEN` · `ADMIN_TELEGRAM_CHAT_ID` |
| 4 | `.env` (마지막 fallback) | `TELEGRAM_BOT_TOKEN` · `TELEGRAM_CHAT_ID` |
- **봇 토큰과 chat id 가 둘 다 있어야** 보낸다. 공개 채널용 `TELEGRAM_CHANNEL_ID` 는 개인 알림에 쓰지 않는다.
- 봇 토큰은 형식(`123456789:AA…`)을 확인해 저장하고, **API 응답·화면·감사 로그·오류 문구 어디에도 원문으로 나가지 않는다**(`123456789:••••••••Dsaw`).
  텔레그램 오류 문구에는 요청 URL(토큰 포함)이 섞여 오므로 한 번 더 지운다.
- 어드민 칸 버튼: **봇 연결 저장** · **내 채팅 ID 가져오기**(`getUpdates`) · **테스트 알림 보내기** · **연결 해제**.
- API: `GET/POST /api/admin/telegram` · `POST /api/admin/telegram/test` · `POST /api/admin/telegram/discover` (모두 운영자 세션, 비로그인 401).

### 4. 처음 연결 순서 (대표님용)
1. BotFather 에서 `@kylesungplan_bot` 토큰 확인 → `/admin/#security` **신규 가입 알림 (텔레그램)** 의 토큰 칸에 붙여넣기.
2. 텔레그램에서 `@kylesungplan_bot` 에게 `/start` 한 번 보내기.
3. **내 채팅 ID 가져오기** → 채팅 ID가 자동으로 채워진다(직접 넣어도 된다).
4. **봇 연결 저장** → **테스트 알림 보내기** → 폰에서 확인. VPS 재빌드는 필요 없다.

### 5. 에셋 버전
`?v=20261209v78` — 관리자 콘솔 `app.js`·`admin.css`(이번 변경)와 공개 페이지(같은 날 머지된 약관·방침 PR)가 같은 버전을 쓴다.

### 6. 검증
| 항목 | 결과 |
|---|---|
| `python3 -m pytest tests -q` | **1088 passed**, 30 subtests (신규 `tests/test_admin_alert_telegram.py` **15건** · 약관 PR 과 합친 수치) |
| `python3 verify.py` | **902/902 통과** · `tests/security` 35 passed (텔레그램 블록: 본문 5항목 · 미동의/직접 유입 · 알림 시점 · 마스킹 · 신규 env · fallback · chat id 없음) |
| 외부 HTTP | 텔레그램 API 를 로컬 스텁으로 대체해 **실제 전송 payload**(`/bot<토큰>/sendMessage`, `chat_id`, `text`)를 검사 · 401 거절 시 사유가 API·화면에 남는지 |
| 가입 e2e | 미리보기 인증번호로 실제 가입 → 스텁이 `sendMessage` 1건 수신(번호·동의·유입·시각·링크) → 재로그인·설정 저장 → **추가 0건** |
| 어드민 저장값만으로 | env 없이 토큰·chat id 저장 → 가입 알림 발송 · 테스트 발송 · `getUpdates` 채팅 ID 찾기 · 401(비로그인) · 400(형식 오류) |
| 브라우저 실측(Playwright) | 1440×900 · 390×844 `/admin/#security` — 칸·배지·상태 문구, 형식 오류 안내, 채팅 ID 자동 채움(`555000111`), 저장 후 마스킹(`987654321:••••••••9abc`), 테스트 성공·실패(`텔레그램이 보내지 못했습니다: Bad Request: chat not found`), 콘솔 예외 0 · 가로 넘침 0(`.table-wrap` 수정) |

### 7. 남은 확인
- 대표님이 한 번만 연결하면 된다(§4). 그전까지 알림은 **나가지 않는다**(설정이 없으면 조용히 건너뛴다).
- 같은 봇을 회원용 단방향 알림(`CLAREDEX_TELEGRAM_ALERT_*`)에 쓰지 않는다 — 그 봇은 회원 DM 전용이다.
- 웹훅이 걸린 봇은 `getUpdates` 가 비어 있을 수 있다. 그때는 채팅 ID를 직접 넣으면 된다.

### 8. 머지·배포
- PR [#98](https://github.com/kylesung0901-ops/ClareDEX/pull/98) → `live-prod-snapshot` 머지 커밋 **`6cdfff3`** (2026-12-09 01:51 KST).
  Vercel 미리보기 체크 2건은 무료 플랜 배포 한도(`Deployment rate limited — retry in 24 hours`)로 실패했다 — 코드 문제가 아니고, 실제 사이트는 VPS 컨테이너에서 돈다.
- VPS 수동: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 `/admin/#security` → **신규 가입 알림 (텔레그램)** 에서 토큰 연결(§4). `.env` 는 비워 두어도 된다.

---

## 휴대폰 자동 하이픈 · 전자책 '받기 요청' 1클릭 · 운영자 문의 알림 · 2026-12-08 KST — v77

### 0. 배경
전자책 PDF 를 사이트에 올리지 않고 **대표가 직접 발송**하기로 했다. 그런데 가입 완료 카드는
`전자책 파일 등록 대기 중 · 등록 즉시 안내드립니다` 라는, 약속도 없고 어색한 '대기' 문구를 보여 줬고,
발송 요청을 받아도 운영자가 알 방법이 없었다(어드민을 열어 봐야 보인다).
또 가입·로그인 화면의 휴대폰 번호 칸이 숫자만 받아 `01012345678` 로 남아, 입력 중 모양이 어수선했다.

### 1. 휴대폰 번호 자동 하이픈 (`public/assets/phone-format.js` 신규)
| 항목 | 내용 |
|---|---|
| 적용 범위 | 두 페이지의 `input[type="tel"]` 전체 — 가입 `#phone` · 로그인 `#loginPhone` · 재설정 `#resetPhone` · Pro 신청 `#proPhone`. 문의 `#inquiryContact` 는 텔레그램·이메일도 받는 `type="text"` 라 빠진다 |
| 규칙 | 11자리 `010-1234-5678` · 10자리 `010-123-4567` · 8·9자리(입력 중) `010-1234-5` · 최대 11자리 |
| 붙여넣기 | `01012345678` · `010-1234-5678` · `+82 10-1234-5678` · `0082 10 1234 5678` → 모두 `010-1234-5678` |
| 백스페이스 | 하이픈 바로 뒤에서 누르면 하이픈이 아니라 **그 앞 숫자**가 지워지고 커서가 자연스럽게 이어진다 |
| 그 밖 | `maxlength` 가 13 미만이면 13으로 올린다(13자리 = `010-1234-5678`) · blur·자동완성도 정리 |
| 서버 | `authflow.normalize_phone` 이 하이픈·국가번호를 그대로 흡수한다(`/api/auth/send-sms-otp`·`/api/signup`·`/api/login` 변경 없음) |

### 2. 가입 완료 카드 — 1클릭 '전자책 받기 요청' (`public/signup.html`)
- `public/ebook.pdf` 가 **없을 때**: 안내 `가입하신 번호로 담당자가 순차 발송해 드립니다` + 버튼 `전자책 받기 요청`.
  누르면 가입하며 받은 번호·이름·유입 출처를 그대로 실어 `POST /api/leads {kind:"ebook_request"}` 로 접수하고
  `접수 완료 · 가입하신 번호로 순차 발송해 드립니다` 로 바뀐다(버튼 비활성). Meta 픽셀은 `Lead` +
  커스텀 `EbookRequested` 를 함께 쏜다. '대기 중' 문구는 0건.
- `public/ebook.pdf` 가 **있을 때**: 지금처럼 `전자책 열기` 로 바로 열린다(HEAD 확인 후 새 창).
- 같은 번호로 여러 번 눌러도 `status='waiting'` 리드는 한 건만 만든다(`db.find_waiting_lead`).
  운영자가 `발송완료` 로 바꾸면 같은 번호의 새 요청은 새 건으로 쌓인다 → **발송해야 할 건만 남는다**.
- `/api/ebook` 의 `note` 도 `가입하신 번호로 담당자가 순차 발송해 드립니다.` 로 맞췄다.

### 3. 운영자 문의 알림 (웹 푸시 + 텔레그램)
| 항목 | 내용 |
|---|---|
| 저장 | 새 테이블 `admin_push_subscriptions` (회원 구독 `push_subscriptions` 와 분리) |
| 발송 | 리드·문의가 저장되면 `notify_admin_new_lead()` 가 데몬 스레드로 운영자 기기 전체에 푸시 1건 + 텔레그램(설정 시) |
| 푸시 본문 | 전자책: 제목 `📩 새 전자책 발송 요청` · 본문 `010-****-1234 님이 전자책을 요청했습니다` · 클릭 시 `/admin/#leads` (문의·Pro 대기도 같은 형식) |
| 개인정보 | 알림에는 **마스킹한 번호**만 싣는다(잠금화면에 전체 번호를 남기지 않는다) |
| 만료 정리 | 404/410 구독은 `active=0` 으로 내려 다음 발송에서 건너뛴다 |
| API | `GET /api/admin/push/status` · `POST /api/admin/push/subscribe` · `POST /api/admin/push/test` (모두 운영자 세션 필요 · 비로그인 401 · 교차 출처 403) |

### 4. 어드민 `/admin/#leads`
- 채널 필터에 `전자책 요청`, 상태 필터에 `발송완료` 추가. 전자책 요청은 붉은 `전자책 요청` 배지 + `보내기 전` 배지로 구분.
- 헤더에 **`이 기기에서 문의 푸시 알림 켜기`** 버튼: 브라우저 권한 → Service Worker(`/sw.js`) → VAPID 구독 →
  `/api/admin/push/subscribe` 저장 → 곧바로 테스트 알림 1건. 이 기기가 켜져 있으면 `이 기기로 받는 중 · 등록 기기 N대` 로 표시.
- 리드 요약줄에 `전자책 요청 N · Pro 대기 N · 문의 N`.

### 5. 에셋 버전
`?v=20261208v77` — index·signup·post·briefing·admin 콘솔(`verify.py` 버전 계약·기존 테스트 단언 포함).

### 6. 검증
| 항목 | 결과 |
|---|---|
| `python3 -m pytest tests -q` | **1048 passed**, 30 subtests (신규 `tests/test_v77_phone_ebook.py` **29건**) |
| `python3 verify.py` | **874/874 통과** (v77 블록 22건: 자산 로드 · '대기 중' 0건 · 400/201 · 중복 · 발송완료 뒤 새 건 · 어드민 401/배지/상태 · 푸시 구독·상태 · 콘솔 버튼) |
| `python3 -m pytest tests/security -q` | **35 passed** |
| 브라우저 실측(Playwright) | `01012345678` 타이핑 → `010-1234-5678` · 13자리 초과 잘림 · `+82`/`0082` 붙여넣기 정규화 · 하이픈 뒤 백스페이스로 숫자 삭제 후 이어 입력 · 로그인/재설정 칸 동일 · 페이지 오류 0 |
| 가입 e2e | 실제 가입(테스트 인증번호) → 전자책 카드 `받기 요청` 클릭 → `leads` 1행(kind=ebook_request, phone, utm_source=threads, status=waiting, cta_id=signup_ebook_request) · 화면 `접수 완료` |

### 7. 남은 확인
- **운영자 푸시는 대표님이 각 기기에서 한 번 켜야 한다** — 서버 VAPID 키는 이미 운영 중이다(`/api/push/public-key` 200).
  PC 크롬·폰 크롬에서 `/admin/#leads` → `이 기기에서 문의 푸시 알림 켜기` → 테스트 알림 확인.
- 어드민 여는 기기가 늘면 버튼을 기기마다 한 번씩 눌러 두면 된다(등록 기기 N대로 표시).
- `public/ebook.pdf` 를 나중에 올리면 카드는 자동으로 `전자책 열기` 로 돌아간다(코드 수정 불필요).
- 전자책 구역의 판매 문구 `가입 완료 즉시 열람 가능` 은 이번 범위 밖이라 그대로 두었다 — 직접 발송이면 `가입 후 번호로 발송` 으로 바꾸는 편이 정확하다.

### 8. 머지·배포
- PR [#94](https://github.com/kylesung0901-ops/ClareDEX/pull/94) → `live-prod-snapshot` 머지 커밋 **`e43dbed`** (2026-12-08 23:47 KST). Vercel 체크 3건 통과.
- VPS 수동: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`

---

## 메타 광고 전환·픽셀·유입 출처 — 광고비가 어느 캠페인에서 가입을 만들었는지 · 2026-12-08 KST — v76

### 0. 배경
메타(인스타·페이스북) 광고를 실제로 집행하려면 세 가지가 필요했다.
(1) 광고관리자가 **전환(가입)을 최적화 신호로** 볼 수 있게 픽셀·이벤트를 심는 것,
(2) 광고로 들어온 회원이 **어느 캠페인에서 왔는지** DB·CSV에 남는 것,
(3) 인스타·페북 **인앱 브라우저**에서 웹 푸시가 안 켜질 때 가입이 끊기지 않게 안내하는 것.
전에는 (1)(2)가 없었고(픽셀 0줄, 회원 표에 유입 출처 없음), (3)은 인앱 브라우저에서도 "푸시 켜기" 버튼만 보여 줬다.

### 1. 메타 픽셀 동적 연동 (`server.py` · `db.py`)
| 항목 | 내용 |
|---|---|
| 설정 위치 | `site_settings.meta_pixel_id` (`.env META_PIXEL_ID` 대체) — 숫자 5~20자리만 |
| 주입 범위 | `/` · `/signup.html` · `/p/<id>` · `/briefing.html` 의 `</head>` 직전 1회. **미설정이면 0줄**, 관리자 콘솔·오프라인 껍데기에는 넣지 않는다 |
| 픽셀 코드 | 표준 기본 코드(`connect.facebook.net/en_US/fbevents.js`) + `fbq('init', ID)` + `fbq('track','PageView')` + `<noscript>` 이미지 |
| CSP | `Content-Security-Policy-Report-Only` 의 `script-src` 에 `connect.facebook.net`, `connect-src` 에 `connect.facebook.net`·`www.facebook.com` 추가 |
| 어드민 API | `GET /api/admin/settings` → 지금 페이지에 실제로 들어가는 값(출처 `settings`/`env`/`none`) · `POST /api/admin/settings {meta_pixel_id}` — 숫자가 아니면 400 `invalid_pixel_id`, 빈 값은 끄기, 저장 즉시 반영(캐시 없음) |

### 2. 가입 퍼널 이벤트 (`public/signup.html`)
| 시점 | 이벤트 | 파라미터 |
|---|---|---|
| 페이지 진입 | `ViewContent` | `content_name=클레어덱스 가입 · 전자책`, `content_category=signup` |
| 인증번호 발송 성공 | `InitiateCheckout` + 커스텀 `OtpRequested` | `content_name=휴대폰 인증 시작` |
| 가입 완료(`/api/signup` 201) | `CompleteRegistration` + `Lead` | `content_name`, `content_category`(cta_id), `status=true`, `marketing_consent=agreed/declined`, `watchlist_count` |
| 문의 접수(`/api/leads`) | `Lead` | `content_category=inquiry` |

픽셀이 없으면 `fbq` 자체가 없어 호출은 조용히 넘어간다(`typeof window.fbq !== "function"` 가드). 실제 브라우저에서 네트워크를 막고 확인한 큐: `PageView → ViewContent → InitiateCheckout → OtpRequested → CompleteRegistration → Lead`.

### 3. 회원별 광고 유입 출처 (`db.py` · `server.py` · 어드민)
- `users` 에 `utm_source` · `utm_medium` · `utm_campaign` · `utm_content` · `referrer` · `attribution_at` 추가(마이그레이션은 `PRAGMA table_info` 확인 후 `ALTER TABLE` — 기존 회원은 NULL).
- `assets/track.js` 가 `utm_content` 까지 읽고, **이 기기의 첫 유입을 `localStorage(claredex_first_touch)`** 에 한 번만 박아 둔다(탭을 닫았다 다시 와도 광고 출처 유지). 가입 화면은 `acquisition()` 으로 URL → 탭 → 기기 순으로 모아 `/api/signup` 에 함께 보낸다.
- `db.upsert_user(attribution=…)` 는 **출처가 비어 있는 회원만** 채운다 — 재방문·설정 저장이 첫 캠페인을 덮지 않는다(광고 효율 집계 보존).
- 어드민 `#members` 에 `유입 출처` 열(`facebook` + `paid_social · claredex_signup_v76`), CSV 에 `유입출처(utm_source)`·`매체`·`유입캠페인`·`유입콘텐츠`·`첫 유입 주소` 열.

### 4. 인앱 브라우저(인스타·페이스북) 대응
- `navigator.userAgent` 의 `FBAN|FBAV|FB_IAB|Instagram` 을 감지하면 **가입 완료 화면**에 안내 카드를 띄운다 — "인스타·페이스북 안에서 열려 알림만 켜지지 않습니다" + `크롬·사파리로 열기`(Android `intent://…package=com.android.chrome`, iOS `x-safari-https://` — **utm 을 그대로 실어** 캠페인 귀속 유지) + `주소 복사`.
- ② 이 기기 푸시 블록에도 한 줄 안내를 붙인다. 웹 푸시 CTA 를 숨기지는 않는다(인앱이라도 홈 화면 추가 뒤에는 동작).

### 5. 전자책·마케팅 동의 문구 (선택 동의 원칙 유지)
- 동의 1줄: `선택 · 미동의해도 가입·알림은 그대로 · 동의하면 전자책 개정판·S등급 급변 3줄 요약·주간 정리를 먼저 받습니다`
- 동의 전문 상단에 `동의하시면 받는 것` 박스(전자책 개정판 알림 · S등급 급변 3줄 요약 · 주간 시장 정리).
- 전자책 카드: `전자책 — 가입하면 바로` + `마케팅에 동의하시면 개정판이 나올 때 가장 먼저 알려 드립니다.`
- **사전 체크 없음 · 미동의도 가입 가능** 그대로(`test_p0_signup_security` 통과).

### 6. 에셋 버전
`?v=20261208v76` — index·signup·post·briefing·admin 콘솔(`verify.py` 버전 계약·기존 테스트 10개 파일의 단언 포함).

### 7. 검증
| 항목 | 결과 |
|---|---|
| `python3 -m pytest tests -q` | **1019 passed**, 20 subtests (신규 `tests/test_v76_meta_ads.py` **19건** 포함) |
| `python3 verify.py` | **852/852 통과** (v76 블록 26건: 미설정 0줄 · 401 · 400 · 주입 4면 · 콘솔 제외 · users 열 6 · CSV · 회원 API · 퍼널 이벤트 · 인앱 안내 · 동의 원칙 · 문구 · 끄기) |
| `python3 tests/security/*` | 6파일 **35건 OK** (PR #90 보안 수정·0바이트 블러·솔라피 OTP 필수 계약 그대로) |
| 실측 스크린샷 | `/workspace/downloads/claredex-v76/` — 인앱 안내 카드(모바일), 가입 STEP 1/발송 후/완료/전자책, PC 동의 전문, 어드민 광고 패널·회원 목록 유입 열 |
| 브라우저 실측 | 인앱 UA에서 안내 카드 노출·`intent://` 링크에 utm 유지 · 일반 크롬에서는 숨김 · 390px 가로 넘침 0 · 페이지 오류 0 · 픽셀 큐 6개 이벤트 · 픽셀 미설정 시 `fbq undefined` + 가입 정상 |

### 8. 남은 확인
- **전자책 파일**: `public/ebook.pdf` 가 아직 없다 — 광고에서 "전자책 즉시"를 약속하면 가입 완료 화면은 정직하게 `등록 대기 중`을 보여 준다. 광고 집행 전에 파일 등록이 필요하다.
- VPS `.env`에 `META_PIXEL_ID` 를 **넣을 필요 없다** — 어드민 `#security` 화면에서 저장하는 값이 우선한다(둘 다 있으면 어드민 값).

### 9. 머지·배포
- PR [#93](https://github.com/kylesung0901-ops/ClareDEX/pull/93) → `live-prod-snapshot` 머지 커밋 **`6246b6d`** (2026-12-08 22:42 KST). Vercel 체크 3건 통과.
- VPS 수동: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 확인: ① `/admin/#security` 에 `광고 전환 추적 (메타 픽셀)` 패널이 보이는지 ② 픽셀 ID 저장 뒤 라이브 `/signup.html` HTML 에 `fbq('init',` 이 한 번 들어가는지 ③ 어드민 `#members` 에 `유입 출처` 열.
- 메타 광고관리자 > 이벤트 관리자에서 `PageView`·`ViewContent`·`InitiateCheckout`·`CompleteRegistration`·`Lead` 가 보이면 연동 완료(광고 심사 전 이벤트 테스트도 가능).

---


## 글로벌(영어) 텔레그램 미러 — 이미지는 그대로, 글만 영어로 · 2026-12-08 KST — PR #91

### 1. 요청
> "한국인들한테 보내는 클레어덱스 이미지+글을 해외용 글로벌 텔레그램에도 같이 보내줘. 이미지는 그대로 보내고 글만 영어로 번역해서."

- 대상: 봇 `@ClareDEXGlobal_bot` · 그룹 `t.me/claredex_global/4`(포럼 토픽 4)
- 토큰은 코드에 넣지 않는다 — `.env` 환경변수 3줄로만 켠다.

### 2. 변경
| 항목 | 파일 | 내용 |
|---|---|---|
| 글로벌 미러 모듈 | `telegram_global.py` (신규) | 설정(`TELEGRAM_GLOBAL_*`) · 번역(Gemini→OpenAI) · `sendPhoto`(공개 URL → 실패 시 같은 PNG 파일 업로드) · 캡션 1024자 · `message_thread_id` · 예외 격리 · CLI `check`/`translate` |
| 한국어 발송 훅 | `sns_autopilot.py` `publish_telegram` | 한국어 `sendPhoto`/`sendMessage` 가 **성공한 뒤** `mirror()` 호출, 결과는 `global` 키. 미러 예외는 `_mirror_global` 에서 닫아 한국어 결과(`ok`·`status`)를 바꾸지 않는다 |
| 이미지 경로 전달 | `sns_autopilot.run` | 공개 URL 로 실패하면 같은 파일로 재시도하도록 `photo_path` 도 넘긴다 |
| 상태 표시 | `sns_autopilot.status`·`_print_status` | `global_mirror`(채널·토픽·번역기) 한 줄 — 토큰 값은 표시하지 않는다 |
| 검증 | `verify.py` 5-4 | ① 설정 없음 → 호출 0건 ② 같은 이미지 + 영어 캡션 + `message_thread_id=4` ③ 번역 실패 → 생략 ④ 미러 예외 → 한국어 발행 유지 ⑤ 1:1 알림·아침 브리핑은 미러 금지 |
| 문서 | `.env.example`(신규) · `.gitignore` · `DEPLOY.md` 3-3 · `README.md` | 환경변수 3줄(+번역기 키)과 배포 뒤 확인 명령 |
| 문구 가드 | `docs/upgrade/UPGRADE_LOG.md` | v74 기록의 금지어 1건을 '진입가 제시'로 바꿔 `test_pr53_wording` 회복(뜻은 그대로) |

### 3. 그대로 둔 것
- **한국어 채널 본문·이미지·발송 시점**: 변경 없음. 미러는 성공 뒤에만 돌고, 어떤 실패도 한국어 발송 결과·상태 저장을 건드리지 않는다.
- **회원 1:1 봇 알림·아침 브리핑 DM**: 미러하지 않는다 — 개인 대화를 공개 그룹에 올리지 않는다.
- **영어만**: 번역에 실패하면 한국어를 글로벌에 올리지 않고 사유만 남긴다.
- **2026-12-07 결정 유지**: 텔레그램에 면책 문구를 붙이지 않는다 — 번역 프롬프트도 권유·면책 문구를 추가하지 말라고 명시.

### 4. 검증
| 항목 | 결과 |
|---|---|
| `python3 -m pytest -q` | **934 passed**, 10 failed / 30 skipped — 실패 10건은 변경 전과 같은 환경 항목(naver_publish 7건 playwright 미설치 · p0_compliance·p2_admin 서버 HTTP · pwa_install 1건). 변경 전 12건 중 `test_pr53_wording` 은 이번에 해소 |
| 새 단위 테스트 | `tests/test_telegram_global_mirror.py` **24건 통과** — 번역(주입·Gemini 페이로드·OpenAI 폴백·한글 잔존 거부·이미 영어면 통과) · 같은 이미지(URL·파일 업로드·URL 실패 시 파일 재시도) · `message_thread_id` · 1024자 자름 · 미설정 · 번역 실패 · 미러 예외 · 한국어 발송 무영향 · 상태 표시 |
| `python3 verify.py` | **717/739** — 실패 22건은 전부 빈 DB(수집 글 0건)에서 파생되는 글 목록·API 항목과 `index.html`·`signup.html` 인라인 JS 괄호 검사(이번 PR 이 손대지 않은 파일·데이터) |
| 새 verify 5-4 | **5/5 통과** |
| 발송 페이로드 | `sendPhoto` `photo`=한국어와 **같은 URL** · `caption`=영어 번역문 · `message_thread_id`=4 · `/bot<토큰>/sendPhoto`(로그에는 `***`) |

### 5. 남은 확인 (실발송)
- 작업 환경에 봇 토큰·`GEMINI_API_KEY` 가 없어 **실제 글로벌 그룹 발송·실번역은 미실행**이다. VPS 에서 `docker exec claredex-v2 python telegram_global.py check`(설정) · `... translate "본문"`(번역문, 전송 없음)으로 확인한다.
- 다음 급속보에서 같은 차트 이미지가 `t.me/claredex_global/4` 에 영어 캡션으로 한 장 더 올라오면 반영 완료.

### 6. 머지·배포
- PR [#91](https://github.com/kylesung0901-ops/ClareDEX/pull/91) → `live-prod-snapshot` 머지 커밋 **`bb79c7d`** (2026-12-08 20:06 KST). Vercel 체크 3건 통과.
- 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 전 `.env` 3줄 추가 후 `docker compose up -d`(재시작) 필요 — 환경변수는 재시작 때 읽힌다.

---

## 회원 유입·가입 전환 3종 — v75 · 2026-12-08 KST

### 0. 배경 — 들어온 사람이 가입할 이유를 첫 화면에서 못 봤다
어드민 14일 숫자: 순방문자 16명(67세션) 중 12명(60세션)은 대표님·테스트(직접 접속), 외부 유입은 쓰레드 2·네이버 블로그 1·인스타 1·텔레그램 1. 가입 화면에 온 17세션 중 11세션이 **전화번호 입력 전**에 나갔고, 인증번호 발송 전 이탈은 83.3%였다. 원인은 두 가지로 좁혔다 — (1) 메인은 로그인 없이 다 보여 '가입할 이유'가 피드 아래에 없었다, (2) 가입 첫 화면에 비밀번호 부담이 섞여 번호 입력 전에 멈췄다.

### 1. 메인 히어로 안 잠금 맛보기 (`#tasteReward`)
| 자리 | 내용 |
|---|---|
| 위치 | 히어로 왼쪽 열, CTA·오늘 확인 속보 카드 **바로 아래**(모바일 390px 첫 화면 553px 지점) |
| 비회원 | 같은 유형 과거 공시 3건의 1일·3일 자리를 `•••` 잠금 알약으로만 — 응답 본문에 수치·날짜 0바이트 |
| 회원 | 실제 사례 날짜·자산·1일·3일 등락(`_ssr_taste_card`, 30분 캐시) |
| CTA | `휴대폰 인증(10초)으로 1일·3일 실제 등락 열기 →` · `/signup.html?from=taste&next=/%23taste&cta_id=early_taste` |

### 2. 가입 첫 화면 번호·인증 우선 (`public/signup.html`)
- STEP 1에서 비밀번호 문구를 걷어내고 `인증번호는 5분간 유효합니다 · 광고 전화 0건`만 남겼다. 인증번호를 보내면 번호 칸이 접히고(`.is-sent`), 확인이 끝나면 마스킹된 번호 한 줄(`010-****-5678` + 번호 변경)만 남긴 뒤 **STEP 2 · 로그인 비밀번호**가 열린다(`.is-verified`). 390×844에서 번호·발송·인증번호·비밀번호·가입 버튼 모두 스크롤 없이 보인다.
- `public/ebook.pdf`가 없을 때: `/api/ebook`이 `available:false`를 주고, 완료 카드는 `전자책 파일 등록 대기 중 · 등록 즉시 가입하신 번호로 안내드립니다` + 버튼 `등록 대기 중`으로 바뀐다. 클릭 시 HEAD 재확인 — 404 화면을 열지 않는다.

### 3. SNS·블로그 직행 CTA (본문 도배 없이)
| 채널 | 방식 | 링크 |
|---|---|---|
| 쓰레드 | 본문 발행 뒤 **답글 1줄**(`reply_to_id`) | `/p/{id}` 또는 `/signup.html` + `utm_source=threads&utm_medium=social&utm_campaign=breaking` |
| 텔레그램 | 본문은 그대로, **인라인 버튼** 1개(`reply_markup`) | `utm_source=telegram` |
| 네이버 블로그 | 글 하단 CTA **1줄**로 압축(제목 `클레어덱스에서 더 깊이 보기` 유지) | `/p/{id}?utm_source=naver_blog&utm_medium=social&utm_campaign=p{id}` |

설정: `SNS_DIRECT_CTA=0|off` 면 답글·버튼을 끄고, `SNS_DIRECT_CTA_TARGET=signup|position|post` 로 목적지를 고른다(기본: 글 번호가 있으면 그 글, 없으면 가입 화면).

### 4. 에셋 버전
`?v=20261208v75` — index·signup·post·briefing·admin 콘솔까지 같은 값.

### 5. 검증
| 항목 | 결과 |
|---|---|
| `python3 -m pytest tests -q` | **1000 passed**, 20 subtests (신규 `tests/test_v75_funnel.py` 26건 포함, PR #91 글로벌 미러 24건 포함) |
| `python3 verify.py` | **826/826 통과** |
| `python3 -m pytest tests/security -q` | **35 passed** (보안 수정 6건·0바이트 블러 원칙 그대로) |
| 실측 스크린샷 | `/workspace/downloads/claredex-funnel-v75/` — 390px·1440px 첫 화면, 맛보기 카드, 가입 STEP 1/발송 후/STEP 2/완료(전자책 대기) |
| 부수 수정 | 관리자 `missed-events/scan`의 DART RSS 대기 20s→8s(점검 응답 40.8s→29.5s), `docs`의 금지어 표기 정리 |

### 6. 머지·배포
- PR [#92](https://github.com/kylesung0901-ops/ClareDEX/pull/92) → `live-prod-snapshot` 머지 커밋 **`1679453`** (2026-12-08 22:10 KST). Vercel 체크 3건 통과. PR #91(글로벌 미러)과 `sns_autopilot.publish_telegram`에서 합쳐졌다 — 같은 함수가 `button`·`photo_path` 를 함께 받는다.
- VPS 수동: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 확인: 라이브 `/` HTML에서 `tasteReward`와 `v=20261208v75`, `/api/ebook` 응답 `available:false`.

---

## 커뮤니티·투표·댓글·종목 광장 — 고객이 머무는 자리 만들기 · 2026-12-07 KST — v74

### 0. 배경 — 속보는 읽고 나가는데, 남을 자리가 없었다
사용자 지시: "클레어덱스 어드민페이지 제대로 확인해서 리버스 엔지니어링 관점으로 어떤것부터 진행해서 고객들이 더 재미를 붙일까
그리고 소통할까 그리고 댓글을 달아서 고객들이 어떻게 하면 커뮤니티의 장이 될까 이 부분을 제대로 기획하고 아이디어 내어서 구현해 줘"

1·2·3안을 모두 구현했다. 제약은 그대로 지켰다.

- 화면은 단순하게(더덕더덕 붙이지 않기) — 각 블록은 한 가지 일만 한다.
- 매수·매도 추천·진입가 제시 등 리딩방 오해 문구 금지 — 새 문구 전부 `p2.scan_text` 통과.
- **가짜 회원·가짜 댓글·가짜 표 금지** — 모든 숫자는 DB 의 실제 기록에서만 나온다.

### 1. 1초 관점 투표 (`post_votes`)
| 자리 | 내용 |
|---|---|
| 글 페이지 `/p/<id>` | 본문·잠금 보상 아래 `1초 관점 투표` — `이 이슈, 시장에 어떤 영향일까요?` + **긍정 요인 / 신중·관망 / 단기 변동** |
| 상세 모달 | 반응 버튼 위 같은 블록(같은 `assets/social.js` 부품) |
| 1인 1표 | `voter_key = sha256(IP + 브라우저 토큰)` 앞 40자 · `(post_id, voter_key)` UNIQUE. 원문 토큰·IP 는 저장하지 않는다 |
| 즉시 결과 | `POST /api/posts/<id>/votes` → 선택지별 표수·%(합 100) |

### 2. `/p/<id>` 댓글·대댓글 + 가입 전환
- 읽기는 누구나. **비회원이 쓰려 하면** `10초 휴대폰 인증으로 의견 남기기 →`(`/signup.html?from=comment&next=/p/<id>`)로 바뀐다(입력 폼을 숨기고 가입 문만 보인다).
- `post_comments.user_id` 추가 — 회원 댓글은 서버가 정한 표시 이름을 쓰고(입력한 이름은 무시해 사칭을 막음), 익명 댓글은 `user_id NULL` 로 남는다(기존 동작 보존).
- `_community_payload()` 가 댓글마다 `display_name`·`badges`·`member` 를 붙인다. 쿼리는 회원 수와 상관없이 2번.

### 3. 종목별 한줄 광장 (`plaza_posts`)
- 메인 `최신 속보` 아래 **`종목별 한줄 광장`** — BTC · ETH · 삼성전자 · SK하이닉스 · NVDA · 연준·금리 칩. 칩을 누르면 그 종목의 한 줄로 전환되고 칩에 실제 건수가 붙는다.
- 읽기는 누구나(`GET /api/plaza`), 쓰기는 휴대폰 인증 회원(`POST /api/plaza`). 비회원 401 `member_required` + 가입 링크, 120자·2자 이상, IP 60초 3건 제한.

### 4. 활동 뱃지 · 닉네임
- 뱃지는 **실제 DB 활동만** 센다: 댓글 3건 이상 `토론 참여`, 광장 3건 이상 `종목 광장`, 오늘(또는 어제)부터 연속 활동 `연속 출석 N일`, 그 밖에 활동이 있으면 `첫 의견`. 화면에는 최대 2개.
- 표시 이름은 **설정 닉네임 → 성함 → `투자자·0000`**(회원 번호 기반, 개인정보 없음).
- 회원은 댓글 자리에서 `닉네임 변경` — `POST /api/me/nickname`(2~16자, 전화번호·이메일·링크·`운영자`/`클레어덱스` 사칭 거부).

### 5. 어드민 '오늘의 토론 질문' 1클릭
- `/admin/#comments` 상단 패널: 글 고르기(최근 공개 글) → **프리셋 5종 중 하나를 누르면 즉시 등록**, 직접 입력 + `질문 띄우기`, `내리기`.
- `posts.discussion_question` / `discussion_question_at` 에 저장. 글 상단·댓글 최상단에 **`CLAREDEX 공식 질문`** 배지로 고정되고, 그 글 투표의 질문이 된다(운영자가 쓴 질문으로 1초 투표).
- `/admin/#posts` 각 줄의 `질문` 버튼으로 그 글을 들고 댓글 관리 화면의 패널로 이동한다.

### 6. 버전·검증
- 에셋 버전 `?v=20261207v74`(index·signup·briefing·post·admin · `verify.py` 버전 계약 · 기존 테스트 8개 파일의 버전 단언 포함). 새 공용 스크립트 `assets/social.js`.
- `pytest`: **913건 통과**(2 skipped) — 신규 `tests/test_v74_community.py` 34건(투표 1인 1표·비율·40자 키, 뱃지 규칙·연속 출석·닉네임 검증, 광장 저장/한도/종목, SSR 투표·댓글·공식 질문·광장, 실서버 HTTP 투표·회원 댓글 이름/뱃지·비회원 가입 유도·광장·어드민 질문·에셋 버전, 금지어 0건).
- `verify.py`: **818/818 통과** — 신규 v74 블록 30건(실서버 투표·댓글·광장·질문·문구·마크업).
- 실측(Playwright 390×844 · 1440×900): `/p/<id>` 투표·댓글(비회원 가입 문 / 회원 입력 폼), 메인 종목별 한줄 광장, 어드민 질문 패널 → `downloads/claredex-v74/01~12*.png`.

---

## 어드민 로그인 30일 유지 — 세션을 SQLite 로 (재배포해도 안 풀림) · 2026-12-07 KST — v73

### 0. 배경 — PC에서 로그인해도 배포할 때마다 다시 로그인
사용자 지시: "클레어덱스 어드민 PC 에서 로그인한번하면 계속 유지되게 해 줘. 왜 계속 재로그인을 해야돼."

원인은 세 가지가 겹친 것이었다.

| # | 원인 | 위치 |
|---|---|---|
| 1 | 어드민 세션을 프로세스 메모리 `dict` 에만 저장 → `docker compose up -d --build` 로 컨테이너가 새로 만들어질 때마다 전부 만료 | `server.py` `_admin_sessions` |
| 2 | 세션 TTL 이 12시간(`43200`)이고 쿠키도 세션 쿠키가 아니라 `Max-Age=43200` 이라 하루만 지나도 다시 로그인. sliding renewal 없음 | `ADMIN_SESSION_TTL = 12 * 3600` |
| 3 | 콘솔 스크립트가 **401 이 아닌 오류**(재기동 중 502/503 HTML·네트워크 끊김·JSON 아님)도 '세션 만료'로 처리해 로그인 화면으로 넘겼다 | `public/admin/app.js` `api()` → `showLogin()` |

### 1. 서버 — DB 영속 세션 + 30일 + sliding renewal
- `db.py`: `admin_sessions` 테이블 추가(`token_hash` PK · ip · ua · created_at · last_seen · last_seen_ts · renewed_at · expires_at). `data/claredex.db` 는 이미 `./data:/app/data` 볼륨이라 컨테이너 재생성에도 남는다.
- 토큰 원문은 저장하지 않는다 — `sha256(token)` 지문만. 세션 목록의 `id`(10자)도 지문 앞자리다.
- `ADMIN_SESSION_TTL = 30일(2592000초)` · 쿠키 `Max-Age=2592000` · `HttpOnly` · `SameSite=Lax` · HTTPS(`X-Forwarded-Proto: https`)에서만 `Secure`.
- **sliding renewal**: 세션을 쓰면(1시간에 한 번) 만료를 `now + 30일` 로 다시 밀고 쿠키도 같은 값으로 재전송한다. `_is_admin()` 이 연장 여부를 판단해 `Set-Cookie` 를 `/admin/` HTML·JSON 응답에 함께 붙인다. `last_seen` 쓰기는 60초 간격.
- 로그아웃 `POST /api/admin/logout` → DB 행 즉시 삭제 + `Max-Age=0` 쿠키(그대로). 비밀번호 변경 시 다른 세션 폐기도 DB 기준. 만료 행은 검증·로그인·목록 조회 때 정리한다.
- TOTP 2FA·로그인 잠금(10회/5분)·새 IP 알림·감사 로그는 그대로.
- `/api/admin/session`·로그인 응답에 `persistent: true` 추가(만료 `expires_in` = 2592000).

### 2. 화면 — 401 일 때만 로그인 화면
- `public/admin/app.js`: `TransientError` 도입. 502/503/504·네트워크 끊김·JSON 아님은 '일시 장애'로 보고 **재연결 배너**(`#connBanner`)만 띄운 채 세션 확인을 자동 재시도한다(부팅 시 최대 5초 간격). 로그인 화면으로 보내는 건 **401 뿐**.
- `public/admin/index.html`: 재기동 중 502 에는 "서버가 잠시 재기동 중입니다" 안내만 하고 입력한 비밀번호를 지우지 않는다(기존에는 정적 프리뷰 문구가 뜨고 입력이 날아갔다). 푸터 문구 12시간 → 30일.
- `public/admin/console.html` + `admin.css`: 연결 배너 마크업·스타일. 보안 패널 세션 행은 `30일 · sliding renewal`.

### 3. 버전·검증
- 에셋 버전 `?v=20261207v73`(index·signup·briefing·post·admin, `verify.py` 버전 계약 포함).
- `pytest`: **881건 통과** — 신규 `tests/test_admin_session_persist_v73.py` 11건(30일 쿠키 · **서버 프로세스 재시작 후 세션 유지** · `db.init_db()` 재적용 후 유지 · sliding renewal · 만료 세션 401+정리 · 로그아웃 즉시 삭제 · 세션 목록/취소 · 화면 계약).
- `verify.py`: **790/790 통과** — 신규 2건(`Max-Age=2592000`·`expires_in 30일`, `admin_sessions` 행 존재).
- 실측(로컬 서버 재시작 시뮬레이션): 로그인 → `Set-Cookie: ... Max-Age=2592000` → 프로세스 종료·재기동 → `/api/admin/session` `authenticated:true` · `/api/admin/overview` 200 · `/admin/` 콘솔 본문 → 로그아웃 → DB 행 0.

---

## 가입 비밀번호 필수 · 로그인 전용화 (솔라피 문자 비용 0원) · 2026-12-07 KST — PR [#87](https://github.com/kylesung0901-ops/ClareDEX/pull/87)

### 0. 배경 — 로그인마다 인증번호를 다시 받아 문자 비용이 계속 나갔다
사용자 지시: "인증번호 다시 받으면 솔라피에서 돈이 계속 나가잖아. 가입할 때만 인증번호 받아서 확인하게 해주고(최초 가입일 때만),
그 이후 로그인은 비밀번호도 필수로 진행하게 해서 해당 비밀번호로 로그인하게 해 줘."
가입 시 비밀번호가 '선택'이어서 비워 두는 회원이 생기고, 그 회원의 재방문은 번호 인증(문자)으로만 가능했다.

### 1. 가입 — 인증번호 1회 + 비밀번호 필수
| 자리 | 변경 |
|---|---|
| 첫 화면(1단계) | `#phone` + `#sendSmsBtn(인증번호 받기)` 그대로 → **0스크롤 계약(v69) 유지**(모바일 390×844·데스크톱 1440×900 실측) |
| 인증 직후 | 인증번호 칸은 접히고 `#pwWrap`(로그인 비밀번호 · `필수` 배지)이 펌쳐짐. 4자 이상을 넣어야 `[가입 완료]`가 열린다(그 전에는 "비밀번호를 정하면 가입 완료"로 비활성) |
| 2단계 설정 | `이메일 · 성함 · 비밀번호(나중에 설정 · 선택)`에서 비밀번호를 빼고 `이메일 · 성함(선택)`만 남김 |
| 서버 | `POST /api/signup`: OTP 확인 뒤 `password`가 없거나 4자미만이면 `400 password_required` / `400 invalid_password` — 회원·세션이 만들어지지 않는다. 이미 비밀번호가 있는 회원의 2단계 설정 저장은 비밀번호를 다시 받지 않는다(`db.user_has_password`) |

### 2. 로그인 — 번호 + 비밀번호 전용 (문자 0원)
- 로그인 모달은 처음부터 `휴대폰 번호 + 비밀번호`뿐이다. `POST /api/login`은 비밀번호가 없으면 `400 password_required`, 틀리면 `401 bad_password`.
- `POST /api/auth/send-sms-otp`(+ 별칭 `/api/auth/send-otp`)는 `purpose`를 본다: `signup`·`reset`만 문자를 보낸다.
  `purpose=login`(또는 없는 값)은 **솔라피 발송 전에** `400 password_login_required` 로 막고 번호+비밀번호 로그인·재설정 주소를 함께 준다.
  `purpose`를 보내지 않는 기존 호출은 `signup`으로 본다(호환).
- 비밀번호를 잊은 경우만 예외: `/?reset=1` → 인증번호 1회 → `/api/password-reset` → 새 비밀번호로 자동 로그인.
  비밀번호 없이 만들어진 구회원은 로그인 시 `409 password_not_set` + 재설정 안내를 받고, 재설정 1회 뒤부터 비밀번호로 들어온다.

### 3. 버전·검증
- 에셋 버전 `?v=20261207v72`(index·signup·briefing·post·admin, `verify.py` 버전 계약 포함).
- `pytest`: 869건 통과(신규 `tests/test_v72_password_required.py` 17건 — API·purpose 차단·재설정·마크업·Playwright 실측).
- `verify.py`: 788/788 통과(가입 비밀번호 필수·purpose=login 차단·별칭·가입 직후 로그인 확인 포함 7건 추가).
- 스크린샷: `downloads/claredex-v72/01~04-*.png` (모바일 390×844 · 데스크톱 1440×900)
  — 첫 화면 0스크롤, 인증 후 비밀번호 필수, 로그인 모달(비밀번호만 · OTP 로그인 없음).

---

## 가입 페이지 스토리텔링 랜딩 · 전자책 리드 마그넷 · 2026-12-07 KST — PR [#86](https://github.com/kylesung0901-ops/ClareDEX/pull/86)

### 0. 배경 — 첫 화면은 줄였는데, 번호를 넣을 이유가 없었다
v69로 첫 화면을 '번호 + 인증번호'만 남겼지만 퍼널은 여전히 번호 입력 전에 끊겼다(7세션 중 7세션).
번호를 넣을 **이유(미끼)** 와, 넣기 전에 읽을 **이야기**가 없었던 것이 원인으로 판단.
미스터마켓 구조(결핍 훅 → 폰 목업 → 3단 스토리텔링 → Q&A → 반론 FAQ → 최종 CTA)를 빌리되,
클레어덱스의 실제 무기로 채우고, 사용자가 지시한 **전자책 리드 마그넷**을 붙였다.

### 1. 첫 화면 (0스크롤 계약 유지)
| 요소 | 내용 |
|---|---|
| 배경 | 네이비·차콜 + 골드. PC는 `min-height: calc(100vh - 64px)`로 첫 화면 전체가 다크 |
| 뱃지 | `원문 공시·포지션 진단 · 무료` |
| 헤드라인 | `내 포지션 흔들리는 이유, 아직도 기사 나온 뒤에 찾으세요?` (모바일 2줄 / PC 3줄) |
| 혜택 칩 | `🎁 가입 즉시 무료 제공 · 「실전 매매 바로 적용 매매법」 전자책` |
| 폼 | `#phone` + `#sendSmsBtn(인증번호 받기)` + 6자리 OTP(발송 후 펼침) + `광고 전화 0건 · 인증 후 10초 만에 바로 열립니다` + 마케팅 동의(선택) 1줄 |
| 목업 | 잠금화면 3건: DART 공급계약 3초 결론 / 과거 사례 1일·3일 / 내 포지션 4단계 순서도 · `[예시]` 각주 |

실측(Playwright): 모바일 390×844에서 인증번호 버튼 하단 **523px**, PC 1440×900에서 **615px**, scrollY 0.

### 2. 3단 스토리텔링 + 문의 + 최종 CTA
1. **클레어덱스만의 4가지**(원문 3초 결론 / 같은 유형 과거 사례 3건 / 내 포지션 핵심포인트·순서도 / 잠든 사이 S등급 푸시) + `기사 뒤지는 시간은 줄고, 판단할 근거만 남습니다`
2. **전자책 섹션**(아래 3절)
3. **3문 3답** — 기습 공시 → 3초 결론 푸시 / 공포탐욕·김프 극단 → 과거 7일 통계 / FOMC·CPI 새벽 → 잠금화면 3줄
4. **FAQ 3개**(유료 전환·광고 전화 반론 포함) → **문의 블록** → **최종 CTA** `뒤늦게 기사 보던 습관, 오늘 끝내세요` + `지금 내 번호로 10초 만에 열기 ↑`

- 문의는 새 API를 만들지 않고 기존 `POST /api/leads`(`kind:"inquiry"`, `contact`, `interest`, `note`)에 그대로 접수한다.
  실측: 201 + `문의를 접수했습니다. 영업일 기준 하루 안에 답변드립니다.`
- 최종 CTA는 이동 없이 `#phone` 으로 스크롤 + 포커스(실측 scrollY 0 · activeElement `phone`).

### 3. 전자책 리드 마그넷 — 「실전 매매 바로 적용 매매법」
| 자리 | 구현 |
|---|---|
| 표지 | HTML/CSS로 3D 북(책등·종이 두께·골드 프레임·무료 씰)을 그려 **1200×1644 PNG**(투명 배경)로 렌더 → `public/assets/ebook-cover.png` |
| 히어로 | 번호 입력 카드 바로 위 혜택 칩(`🎁 가입 즉시 무료 제공`) |
| 스토리 | 왼쪽 표지 / 오른쪽 1~3장 구성 소개 + `가입 완료 즉시 열람 가능` + `전자책 받으러 10초 인증 →` |
| 가입 완료(2단계) | 상단 `🎁 「실전 매매 바로 적용 매매법」 전자책 받기` 카드 + `전자책 열기` |
| 배포 파일 | `/ebook.pdf` HEAD 확인 → 있으면 새 창으로 열고, 없으면 `전자책 파일을 준비하고 있습니다` 안내(404 화면 없음). **`public/ebook.pdf` 를 올리면 코드 수정 없이 켜진다** |

- 문구는 `특정 종목 추천이나 수익을 약속하는 자료가 아니라, 공식 원문과 지표를 읽는 기준을 정리한 참고 자료입니다` 로 사실 범위만 적었다.
  금지어(`수익 보장`·`매수/매도 추천`·`AI 투자 비서`·`카톡으로 매일 발송`·리딩방식 시점 표현) 0건.

### 4. 유지한 계약
- `tests/test_signup_above_fold_v69.py` 3건 통과(0스크롤 boundingBox · 포지션 진입 카피 · 폼 순서)
- `from=position` / `from=derivatives` / `from=post` 헤드라인 전환 + `next` 복귀, OTP 서버 검증(400/403), 2단계 온보딩, 마케팅 동의 선택, 3종 고지
- 바뀐 문구 1건: 안심 한 줄 `광고 전화·스팸 없음` → `광고 전화 0건`(v71 승인 문구). 그에 맞춰 `tests/test_web_push.py`·`verify.py` 의 낡은 문자열 단언을 새 문구로 갱신.

### 5. 버전·검증
| 항목 | 결과 |
|---|---|
| `python3 -m pytest tests -q` | **852 passed, 16 subtests** (신규 `tests/test_v71_signup_landing.py` 19건) |
| `python3 verify.py` | **781/781** (v71에서 '광고 전화 0건'·`auth-shell` 단언 3건을 새 구조에 맞게 갱신) |
| 컴플라이언스 | `position_diag.check_display_copy(signup.html)` → `[]` |
| 실측 | 390×844 · 1440×900 가로 넘침 0, JS 오류 0, 문의 201, 전자책 카드 노출 |
| 에셋 버전 | `?v=20261207v71` (HTML 6종 + verify.py + 기존 테스트 5종 상수) |

### 6. 실측 화면 (`downloads/claredex-v71/`)
`signup-hero-pc.png` · `signup-hero-mobile.png` · `signup-story-mobile.png` · `signup-story-pc.png` ·
`signup-ebook-pc.png` · `signup-ebook-mobile.png` · `signup-step2-ebook-mobile.png` ·
`signup-step2-ebook-card.png` · `signup-inquiry-mobile.png`

### 7. 머지·배포
- PR [#86](https://github.com/kylesung0901-ops/ClareDEX/pull/86) → `live-prod-snapshot` 머지.
- 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 확인 값: `/signup.html` 에셋 `?v=20261207v71` · 다크 히어로 + `🎁 가입 즉시 무료 제공` 칩 · 스크롤 아래 전자책 섹션 · FAQ 아래 문의 블록.
- 남은 일: 실제 배포할 전자책 PDF를 `public/ebook.pdf` 로 올리면 2단계 `전자책 열기`가 바로 동작한다.

---

## 잠금 보상 2종 — 파생지표·개별 글 실제 과거 사례 · 2026-12-07 KST — PR [#85](https://github.com/kylesung0901-ops/ClareDEX/pull/85)

### 0. 배경 — 소셜 유입에는 '지금 열리는 한 가지'가 없었다
기존 잠금 카드는 ① 포지션 진단 ② 숫자 해석(card) 글이 있는 상세에만 붙었다.
인스타·쓰레드·네이버 블로그 유입이 처음 닿는 **파생지표 센터**와 **`/p/{id}`**에는
"10초 인증하면 지금 바로 열리는 것"이 없었고, v69에서 첫 화면을 번호+인증번호로 줄인 만큼
두 자리에 잠금 보상을 붙여 휴대폰 인증(마케팅 동의 포함)으로 이어지게 한다.

### 1. 무엇을 열리게 했나
| 자리 | 잠금 콘텐츠 | 근거 데이터 |
|---|---|---|
| 파생지표 센터 하단 | 지금 공포탐욕 **같은 구간**에 있었던 과거 날들의 **그 뒤 7일 BTC 변동** — 표본·중앙값·범위·출발가 회복 N/M·최근 5일 | 공포탐욕 일별 기록(Alternative.me) + BTC 업비트 KRW 일봉 종가(실패 시 Yahoo BTC-USD) |
| `/p/{id}` 3초 결론 아래 | 같은 자산·같은 유형(topic)·같은 카테고리 순으로 고른 **과거 공시·속보 최대 3건**, 발표일 종가 대비 **1일·3일** 실제 흐름 | 업비트 일봉(코인) · Yahoo Finance 일봉(미국·국내 주식·지수). 일봉이 없는 종목은 `시장 대표 · KOSDAQ/KOSPI/나스닥/BTC`로 명시 |

- 표본이 3건 미만이면 통계를 만들지 않는다(`compute_market_insight` → None). 임의 숫자 금지.
- 유사 사례가 0건인 글은 회원 화면에 "같은 유형의 과거 공시·속보가 아직 3건 미만"을 그대로 적는다.
- 가격은 **발표일(KST) 종가 → 다음 거래일/3번째 거래일 종가**로 계산하며, 그 산식을 화면 하단에 적는다.

### 2. 보안 — 비회원 응답 0바이트
- 비회원 HTML: 블러 막대(`.ppc-bar`)만. 잠긴 중앙값·범위·사례 날짜·목록은 문자로 존재하지 않는다.
- 비회원 API: `/api/market/history-insights` → `locked:true` + `preview{fng,band,n,teaser}`만,
  `/api/posts/<id>/past-cases` → `locked:true` + 안내 문구만. `insight`·`cases` 키 자체를 넣지 않는다.
- 미리보기에서 허용한 유일한 수치는 **횟수**(`공포탐욕 10 이하 최근 7회`) — 결핍을 보여 주는 최소 정보.
- 회원 판정은 기존 세션 쿠키(`_member_user` → `p2.tier_of`) 그대로. 새 권한 체계를 만들지 않았다.

### 3. 가입 화면 연결
- CTA: `/signup.html?from=derivatives&next=/%23derivatives&cta_id=deriv_history`
  · `/signup.html?from=post&next=/p/{id}&cta_id=post_cases`
- `from=derivatives` → eyebrow `DERIVATIVES · 10초 인증 · FREE`, 제목 `지금 구간과 같은 과거 사례 · 그 뒤 7일 변동, 10초 인증으로 바로 열기`,
  완료 화면 복귀 링크 `파생지표 과거 사례 바로 열기 →`
- `from=post` → eyebrow `POST · 10초 인증 · FREE`, 제목 `이 속보와 같은 유형의 과거 사례, 10초 인증으로 바로 열기`,
  복귀 링크 `보던 속보의 과거 사례 바로 열기 →`
- 마케팅 동의 1줄: `선택 · 미동의해도 가입·알림은 그대로 · 동의 시 S등급 급변·내 종목 요약 외 이벤트 소식도 받습니다`
  — 선택 동의·미체크 가능 원칙 유지. **"동의 시 우선 발송"처럼 코드에 없는 혜택을 약속하지 않았다**(브리프 예시 문구에서 바꾼 이유).

### 4. 버전·검증
| 항목 | 결과 |
|---|---|
| `python3 -m pytest tests -q` | **833 passed, 16 subtests** (신규 `tests/test_v70_locked_rewards.py` 17건 포함) |
| `python3 verify.py` | **781/781** — `v70 잠금 보상` 12항목 추가 |
| 비회원 홈 HTML 0바이트 | 중앙값·범위·사례 날짜 8개 값 검사 → 노출 0 |
| 비회원 API | `locked:true`·`insight`/`cases` 없음 |
| 회원 해제 | 홈 `data-locked="0"` + 실제 중앙값 / `/p/<id>` `data-unlocked="1"` + 3건 |
| 금지어 | `p2.scan_text` 0건 · `p2.scan_notices` ok |
| 에셋 버전 | `?v=20261207v70` (HTML 6종 + verify.py + 기존 테스트 4종 상수) |

### 5. 실측 화면 (Playwright · 모바일 390×844 · 데스크톱 1440×900)
| 화면 | 파일 |
|---|---|
| 파생지표 잠금 | `downloads/claredex-v70/derivatives-locked.png` · `derivatives-locked-desktop.png` |
| 글 잠금 | `downloads/claredex-v70/post-locked.png` · `post-locked-desktop.png` |
| 글 해제(회원) | `downloads/claredex-v70/post-unlocked.png` · `post-unlocked-desktop.png` |
| 파생지표 해제(회원) | `downloads/claredex-v70/derivatives-unlocked.png` · `derivatives-unlocked-desktop.png` |
| 가입 진입 맥락 | `downloads/claredex-v70/signup-deriv.png` · `signup-post.png` |
- JS 오류 0 · CTA 가로 넘침 0 · 회원 글 카드 `같은 유형의 과거 사례 3건`.

### 6. 머지·배포
- PR [#85](https://github.com/kylesung0901-ops/ClareDEX/pull/85) → `live-prod-snapshot` 머지 커밋 **`ed316b5`** (2026-12-07 12:5x KST, Vercel 3체크 통과). 머지 직후 라이브 `/`·`/signup.html` 은 아직 `?v=20261207v68` — **PR #83(v69)도 아직 VPS에 반영되지 않았다**(2026-12-07 13:0x 실측). 재빌드 1회로 v69+v70이 함께 올라간다.
- 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 확인 값: 라이브 `/` 에셋 `?v=20261207v70` · 비회원 파생지표 아래 `잠금 보상 · 휴대폰 인증 10초` 카드 ·
  비회원 `/p/<id>` 3초 결론 바로 아래 잠금 카드 · 로그인 세션에서 같은 자리에 표본·중앙값·1일/3일 사례.
- 참고: 첫 회원 요청은 외부 시세를 한 번 받아 1~2초 더 걸릴 수 있다(서버 시작 시 백그라운드로 미리 계산).

---

## 가입 첫 화면 10초 인증 개편 · 2026-12-07 12:00 KST — PR [#83](https://github.com/kylesung0901-ops/ClareDEX/pull/83) (`6b7e905`)

### 0. 배경
7일 퍼널에서 가입 화면에 온 7세션이 **전부 전화번호 입력 전에 이탈**(80% 가설 포함).
원인은 첫 화면(above the fold)을 관심자산 10개 카드가 전부 차지하고 전화번호 입력란이
스크롤 아래에 있던 것. 1안(사용자 승인 완료)으로 첫 화면을 번호·인증번호만 남긴다.

### 1. 변경
- 첫 화면: 휴대폰 번호 + **[인증번호 받기]**(기존 `번호 확인` 변경) + 안심 한 줄. 자동 포커스.
  모바일 390px은 입력·버튼 세로 적층. 인증번호 확인이 끝나면 별도 버튼 없이 **즉시 가입 완료**
  (서버 `400 phone_required`·`403 verification_required` OTP 검증은 그대로).
- 관심자산·3초 브리핑·푸시 미리보기·1초 비상벨·이메일/성함/비밀번호 → 가입 완료 직후
  **2단계 설정** 화면으로 이동. `이 설정 저장하기` / `나중에 설정하고 속보 보기 →`.
- 포지션 진단 진입(`from=position`·`next=/?diag=`)에서 카드 제목을 포지션 맥락으로 바꾸고
  가입 완료 뒤 `진단한 포지션 핵심포인트 · 순서도 바로 열기 →`로 복귀.
- 에셋 버전 `?v=20261207v69`. 신규 실측 테스트 `tests/test_signup_above_fold_v69.py`.

### 2. 검증
| 항목 | 결과 |
|---|---|
| `pytest` 전체 | **814 passed, 2 skipped, 16 subtests** |
| `verify.py` 전체 | **768/768** |
| Above-the-fold 실측(Playwright) | 모바일 390×844 · 데스크톱 1440×900 모두 `#phone`·`#sendSmsBtn` boundingBox 뷰포트 안(스크롤 0), 버튼 문구 `인증번호 받기` |
| E2E | 발송(테스트 코드) → 6자리 확인 → 즉시 가입 완료(DB 확인) → 2단계 설정 저장 / 포지션 진입 맥락·복귀 링크 `/?diag=<토큰>` |
| CI | Vercel 3체크 통과 |

### 3. 머지·배포
- PR [#83](https://github.com/kylesung0901-ops/ClareDEX/pull/83) → `live-prod-snapshot` 머지 커밋 **`6b7e905`** (2026-12-07 12:00 KST).
- 배포는 VPS 수동: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 확인 값: 라이브 `/signup.html` 에 `인증번호 받기` 문구와 에셋 쿼리 `?v=20261207v69`, 스크롤 없이 번호 입력란이 보이면 반영 완료. 이탈률 효과는 어드민 퍼널 감시 notes 로 추적.

---

## 1회차 · 2026-12-05 22:48 KST

### 0. 이번 회차 범위
- 첫 회차라 "지난 회차 효과 판정"은 없다. 기준선은 `METRICS.md` 1회차 행.
- 기준 문서: 사용자가 붙여넣은 `# 클레어덱스 반복 업그레이드 명령` + 기획서 `prompt_2026-12-05`(P0~P3).
- 브랜치: `live-prod-snapshot` (시작 커밋 `714ef44`, PR #70) → 이번 회차 PR #71 (`10562b4`) 머지.

### 1. 측정에서 드러난 것 (근거는 METRICS.md)
| # | 발견 | 값 | 출처 |
|---|---|---|---|
| 1 | P1 카드 배포(18:17) 이후 국내 공시 발행 0건 → 배포 전 글은 카드가 없다 | 최근 7일 296건 중 카드 3건(1.0%), 최근 200건 3건(1.5%) | 어드민 `#posts` 품질 · `/api/posts?limit=200` 직접 계산 |
| 2 | "영향을 줄 수 있습니다" 템플릿이 그대로 | 최근 200건 중 190건(95%) | 위와 같음 |
| 3 | 빗썸·바이낸스 공지 수집이 **중단**됨 | `#system` 22:40 `bithumb: fail: 'affected_assets'` · `binance: fail` · 최신 빗썸 글 03:40(P1 머지 18:17 이전) | 어드민 `#system` |
| 4 | 놓친 사건 경고가 **오탐 + 자동 해소 없음** | open 2건(BTC −7.19%·ETH −8.58% "5% 단계 글 없음")인데 ±7%·±10% 카드 글은 이미 존재 | 어드민 `#system` · `/api/admin/missed-events` |
| 5 | 가입 퍼널 | 가입화면 8 → 전화 입력 0 → 가입완료 0 (14일) | 어드민 `#visitors` |
| 6 | CTA 보드 | 클릭 0건 | 어드민 `#visitors` `cta_funnel: []` |
| 7 | 등급 | S 38 · A 254 · B 5 → S/A 98.3% | 어드민 `#posts` 등급 분포 |

### 2. 이번 회차에 고른 것 (점수 = 영향×확실성÷난이도)
1. **B-01 거래소 공지 수집 복구** — 25.0점. "깨진 것 먼저" 원칙.
2. **B-03 놓친 사건 오탐 제거 + 자동 해소** — 7.5점. 회차 명령이 예시로 든 항목.
3. **B-02 기존 국내 공시 글 카드 백필** — 6.7점. "가입해야 보이는 가치"의 본체.

B-04(`영향을 줄 수 있습니다` 전수 교체, 8.0점)는 점수는 높지만 ①백필이 먼저 카드·영향 문구를 다시 쓰고 ②남은 글의 대체 문구를 유형별로 설계해야 해서 **2회차 1순위**로 넘겼다.

### 3. 변경 내용
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| 거래소 공지 KeyError | `content.py` `exchange_notice_post` | 대상 자산이 없는 공지(점검·네트워크)에서 `post["affected_assets"]` → **KeyError → 수집 전체 중단**. `post.get("affected_assets") or []` 로 고쳐 글 생성 계속 |
| 카드 파서 미정의 변수 | `card.py` `dart_card` | 숫자를 못 읽은 공시에서 `_fallback_numbers(body)` → **NameError**(`body` 미정의) → 카드 생성 실패. `text` 로 수정 |
| 카드 숫자 오파싱 | `card.py` `parse_dart` | `최근매출액(원)`·`매출액대비(%)`(공백 없음) 표기를 못 읽어 **"매출 대비 630만 %"** 가 나옴(29999). 표기 변형 추가 + 금액·수량·비율 상한 검증(`_plausible`)으로 말이 안 되는 값은 버림 |
| 빈 금액 표기 | `card.py` `dart_card` | `자기주식 소각 ()`처럼 빈 괄호가 나오던 문장을 값이 있을 때만 붙이게 수정 |
| 카드 백필 | `collector.py` `backfill_cards` · `db.py` `card_backfill_candidates`/`apply_card_backfill`/`card_coverage` | 카드 없는 최근 10일 국내 공시 글을 DART 원문에서 다시 파싱해 카드·결론·핵심 수치·확인 항목을 채운다. 게이트 통과분만, 카드가 이미 있으면 덮어쓰지 않음. 수집기가 **10분마다 5건**씩 자동 처리, 어드민 `#posts` "카드 채우기" 버튼으로 10건 즉시 |
| 놓친 사건 판정 | `p2.py` `coin_cover` + `detect_missed_events` | 급변 글은 단계가 오르면 기존 글을 갱신하므로 제목 숫자 대신 **카드 stage**로 판정(±10% 글이 ±5%를 덮음). 반대 방향은 덮지 않음 |
| 경고 자동 해소 | `server.py` `_resolve_covered_findings` + `run_missed_event_scan`, `db.card_coverage` | 글이 나오면 열린 경고를 자동으로 `resolved`. 스캔 응답에 `resolved` 추가, 감사 로그에 "새 경고 n · 해소 n" |
| 어드민 | `public/admin/console.html` · `app.js` · `admin.css` | `#posts` 카드 품질 패널에 **카드 채우기(10건)** 버튼 + 결과 문구(채움/확인/건너뜀, 최근 10일 카드 %) |
| 컴플라이언스 스캐너 | `p2.py` `BANNED_PATTERNS` | `사라`가 `사라지지 않습니다`까지 잡던 오탐 수정(단독 단어만), `수급 개선 기대` 추가 |
| 자산 버전 | HTML 6개 · `verify.py` · 테스트 3개 | `?v=20261205v61` |

### 4. 수락 기준 측정값
| 항목 | 수락 기준 | 측정 | 결과 |
|---|---|---|---|
| 거래소 공지 수집 | `#system` 이 `fail` 이 아니고 새 공지 글이 생성 | 수정 전(22:40 라이브): `bithumb: fail: 'affected_assets'`, `binance: fail`. 수정 후 같은 함수로 실수집: 빗썸 공지 5건 수신·4건 채택, 바이낸스 60건·41건 채택, 글 생성 예외 0 | 통과(로컬 실수집) |
| 카드 백필 | 최근 글 카드 보유율 ≥ 30%, 백필 카드 게이트 100% 통과, 지어낸 값 0 | 실제 공시 20건 표본: **17건 카드 생성·게이트 통과(85%)**, 3건 `numbers_empty`로 차단(저장 안 함), 예외 0. 표본 표본: 공급 4/4 · 유상증자 4/4 · CB 4/4 · 자사주 4/4 · 관리 1/1. (라이브 카드 보유율은 배포 후 수집기가 채우며 재측정) |
| 오파싱 방지 | 매출 대비 비율이 말이 되는 범위 | 29999가 630만 % → **3.81%**(원문 표기와 일치). 20건 표본에서 1e14 초과 값 0 | 통과 |
| 놓친 사건 | 같은 조건 재스캔 시 open 0, 카드 stage 로 판정 | 단위 테스트: stage 10 카드가 5% 경고를 덮음(오탐 0) · 반대 방향은 덮지 않음 · open 경고 자동 해소 1/1. 라이브는 다음 30분 스캔에서 open 2 → 0 예상 | 통과(테스트) / 라이브 대기 |
| 회귀 | `pytest` 100% · `verify.py` 100% | **pytest 692 passed**(+9) · **verify.py 718/718** | 통과 |
| 컴플라이언스 | 금지어 0건 · 3종 고지 | 라이브 홈·가입·글 상세·브리핑 4쪽 스캔 **0건**, 3종 고지 4쪽 모두 포함. 스캐너 오탐 1건(사라지지) 수정 | 통과 |
| 보안 | 비로그인 `/api/alerts` 401 | 라이브 `GET /api/alerts?phone=01000000000` → **401 `unauthorized`**(가입 여부 미노출) | 통과 |

### 5. 되돌리는 방법
- 코드: 이 PR 커밋 revert.
- 카드 백필(데이터): 추가형이라 `UPDATE posts SET card=NULL, ... WHERE id IN (…)` 로 되돌릴 수 있고, 원문·게이트 근거는 카드 안에 남는다. 삭제·덮어쓰기 없음(카드가 있는 글은 조건 `card IS NULL` 로 제외).
- 자동 해소: 해소된 경고는 `system_findings.status`·`resolved_at` 만 바뀐다(원문 행 보존).

### 6. 승인 필요·보류
- ECOS 수집 키(B-09): 운영 `.env` 입력은 사용자 몫. 지금 `ecos: no-key`.
- 네이버 자동 발행(B-11): 사용자가 12-05 "현행 자동 유지" 결정 → 이번 회차 변경 없음.
- Pro·유료·양방향 댓글(B-12): 변호사 검토 전 보류.
- 알림 폴백(B-05): SMS는 비용 발생 → 선택지와 추천을 다음 회차 보고에 올린다.

### 7. 다음 회차 후보 (상위 3)
1. **B-04** `영향을 줄 수 있습니다` 카드 없는 글·거래소·매크로 문구 전수 교체 — 8.0점 (최근 200건 190건)
2. **B-03 잔여** 라이브 재스캔으로 open 2 → 0 확인 + 카드 백필 커버리지 재측정 — 7.5점
3. **B-10** 등급 재조정(S/A 98.3%) — 백필이 카드 등급을 다시 매기므로 효과 측정 뒤 3.0점

---

## 2회차 · 2026-12-05 23:50 KST — PR #72 (`27faf90`)

### 0. 이번 회차 범위
- 1회차 PR #71(`10562b4`)이 23:13경 VPS에 반영돼 라이브가 `?v=20261205v61`로 올라온 상태에서 시작.
- 이번 회차 PR 은 `live-prod-snapshot` 기준 새 기능 브랜치 → `live-prod-snapshot` 으로 머지.
- 목표: **유입 → 가입 → 재방문 → 매출** 관점에서 1회차가 건드리지 않은 표면(공유 카드·공유 링크·가입 복귀·채널 계측)을 고친다. 결제·유료 기능은 구현하지 않는다(승인 필요).

### 1. 측정에서 드러난 것 (근거는 METRICS.md 2회차 행)
| # | 발견 | 값 | 출처 |
|---|---|---|---|
| 1 | 가입 화면 8세션 → 번호 입력 0 → 가입 완료 0 (1회차와 동일) | 100% 이탈 | 어드민 `#visitors` |
| 2 | 독자 공유 링크에 UTM 이 없어 공유 유입이 '직접 접속'에 섞임 | UTM 없는 세션 94.3% | 어드민 `#visitors` |
| 3 | 갱신된 글의 공유 카드(og:image) 숫자가 **옛 값** | `31577` 글 제목 −10.48% ↔ 카드 이미지 −3.10% | 라이브 `/p/31577` + `/images/posts/31577.png` |
| 4 | 공유 카드에 '3초 결론·핵심 수치'가 없고 제목·출처만 있음 | 카드 = 제목 + 1줄 발췌 | 카드 실물 |
| 5 | sitemap 이 최근 200건까지만 | 공개 글 323건 중 200건 | 라이브 `/sitemap.xml` |
| 6 | 카드 보유율이 백필로 오르는 중 | 1.5% → **5.0%**(10/200), 최근 수집 `filled 4 / checked 5` | 어드민 `#posts`, `#collector` |
| 7 | `영향을 줄 수 있습니다` 템플릿 잔존 | 183/200 (91.5%) | `/api/admin/posts` 직접 계산 |
| 8 | 놓친 사건 open 0 — 1회차 수정이 라이브에서 동작 | open 0 · resolved 2 (23:15) | `/api/admin/missed-events` |
| 9 | 거래소 공지 수집 정상화 | `bithumb ok(5·4)`, `binance ok(60·4)` | `/api/admin/collector` |
| 10 | 알림 24h 7건 전부 `no_subscription` | 운영자 계정 푸시 미구독 | `/api/admin/alerts-ops` |
| 11 | 경쟁 tupl.kr 은 '오늘의 한 장' 4종 + **아침 국내 공시 요약(26건, 유형별 뜻풀이)** | 하루 6~8건, 최신 6시간 전 | `tupl.kr` 실측 |

### 2. 이번 회차에 고른 것 (점수 = 영향×확실성÷난이도)
1. **B-13 공유 카드(OG) 고도화 + 신선도** — 10.0점. 유입이 SNS·블로그 링크 미리보기에서 시작되는데 카드가 옛 숫자를 보여 주면 첫인상이 틀린다.
2. **B-14 공유 링크 UTM + 텔레그램/X 공유 + sitemap 확장** — 6.0점. 94.3% '직접 접속'을 채널별로 갈라야 다음 개선의 효과를 잰다.
3. **B-15 글 → 가입 → 그 글로 복귀(next)** — 4.0점. 가입 화면 8세션 100% 이탈의 원인 중 하나인 '가입하면 보던 것을 잃는다'를 없앤다.
4. **B-16 어드민 채널별 가입률·7일 재방문·Pro 신호** — 3.3점. 위 1~3의 효과를 한 표에서 확인할 수 있게 한다.

B-04(`영향을 줄 수 있습니다` 전수 교체, 8.0점)는 이번에도 **3회차 1순위**로 넘겼다. 이유: 공유 카드가 '3초 결론'을 앞세우게 되면서, 카드가 없는 옛 글의 결론이 접수 안내 문장이라는 점이 더 크게 드러난다(아래 3-4의 카드 실물 참고). 문구 설계와 기존 글 재작성(데이터 변경)을 함께 해야 해서 별도 회차로 잡는 편이 안전하다.

### 3. 변경 내용
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| 공유 카드 디자인 | `thumbnail.py` `render` | 제목+출처 → **제목 · 3초 결론 밴드 · 핵심 수치 2줄 · 등급 배지 · 확인 시각**. 결론은 카드 `one_line` → 글 결론 → 숫자 있는 요약 순으로 고르고, 접수 안내('…공시했습니다')는 결론으로 쓰지 않는다. 수치는 카드 숫자 `display`+`derived`, 없으면 숫자·단위가 있는 `key_numbers` 만(표 껍데기 제외). 1200×630 고정, 아래에서 위로 쌓아 푸터와 겹치지 않게 배치 |
| 카드 신선도 | `collector.py` `share_card_digest` · `refresh_share_cards` · `refresh_share_card` | 글 저장 때 1회 그린 뒤 방치 → 글 내용 지문(제목·결론·수치·등급·출처·확인시각)을 `data/share_cards_state.json` 에 남기고 **달라진 글만 재렌더**. 수집기가 10분마다 40장까지, 배포 직후엔 기존 카드가 모두 새 디자인이라 약 1시간 반~2시간에 최근 14일 카드가 새로 그려진다. 급변 단계 갱신(`update_shock_post`) 직후에는 그 글 1장을 즉시 다시 그린다 |
| 공유 링크 UTM | `public/index.html`·`public/post.html` `shareUrl()` | 공유 주소 = 정규 주소 그대로 → **`?utm_source=share&utm_medium=native\|copy\|telegram\|x&utm_campaign=post_{id}`**. canonical·og:url 은 그대로(검색엔진 정규 주소 유지) |
| 공유 버튼 | `public/post.html` + `assets/style.css` | '공유하기' 하나 → 그 아래 **텔레그램·X 로 보내기** 두 링크(작은 글씨, 새 창). 클릭도 `post_share_click` 으로 기록 |
| 공유 채널 분류 | `db.py` `SOURCE_UTM_RULES` | 알 수 없는 UTM → '기타' → **`share` 계열 = '링크 공유'** 채널로 따로 집계(독자 공유 vs 직접 접속) |
| sitemap 확장 | `server.py` `build_sitemap` | 최근 200건 · 일반 urlset → **공개 글 전체(최대 2,000)** + 글마다 `image:image`(og:image) + `lastmod` 를 `verified_at` 기준으로 |
| 가입 복귀 | `public/post.html`·`public/signup.html`·`public/index.html` | 글의 가입 링크가 `next=/p/{id}` 를 달고, 가입 완료 화면에 **'보던 속보로 돌아가기 →'**. `next` 는 사이트 안 주소(`/`로 시작, `//`·제어문자·`/signup` 제외)만 허용. 상세 모달의 게이트·관심종목·하단 CTA 도 같은 `next` 를 붙인다 |
| 어드민 채널 표 | `db.py` `visitor_analytics` · `public/admin/{console.html,app.js,admin.css}` | 유입 표(방문자만) → **채널별 방문자·세션·가입(회원 세션)·가입률·7일 재방문/재방문율** 표 + 그 위에 **Pro 대기 신청·1:1 문의·7일 재방문율** 3칸 |
| 자산 버전 | HTML 6개 · `verify.py` · 테스트 3개 | `?v=20261205v61` → `?v=20261205v62` |

### 4. 수락 기준 측정값
| 항목 | 수락 기준 | 측정 | 결과 |
|---|---|---|---|
| 공유 카드 | 1200×630, '3초 결론'+핵심 수치 포함, 접수 안내를 결론으로 쓰지 않음 | 실데이터 4종 렌더: ETH 급락 카드 = 결론 `ETH -10.48% … ±10% 하락 단계` + 수치 2줄 / 유상증자 카드 = `신주 8,094,713주 · 희석 58.16%` + 수치 2줄 / 카드 없는 공시 = 표 껍데기 수치 제외. 크기 1200×630 | 통과(실렌더) |
| 카드 신선도 | 글 내용이 바뀌면 그 카드만 다시 그린다 | 5건 삽입 → 1회차 3장(limit 3)·2회차 1장·3회차 0장. 제목 변경 후 다음 실행에서 그 1장만 재렌더. 급변 갱신 직후 1장 즉시 재렌더 | 통과 |
| 공유 유입 | 공유 링크에 UTM, 채널이 '링크 공유'로 분류 | `utm_source=share` → `db.classify_source` = **'링크 공유'**, 레퍼러가 t.me 면 '텔레그램' 우선. 글 페이지 텔레그램/X 공유 URL 에 UTM 확인(브라우저 실행) | 통과 |
| 가입 복귀 | 글 → 가입 → 그 글로 복귀, 외부 주소 차단 | `?next=%2Fp%2F9` 로 가입 완료까지 실행: `#returnToPost` 표시·`href=/p/9`. `//evil.com`·`http://`·줄바꿈은 버린다 | 통과(E2E) |
| sitemap | 공개 글 전체 + 이미지 | 로컬 230건 삽입 시 `<loc>` 233개(고정 3 + 글 230), `image:loc` 포함 | 통과 |
| 어드민 | 채널별 가입률·7일 재방문·Pro 신호가 한 표 | 로컬 렌더: 채널 표 7열 + Pro·문의·재방문 3칸(스크린샷 확인) | 통과 |
| 회귀 | `pytest` 100% · `verify.py` 100% | **pytest 709 passed**(+17) · **verify.py 725/725**(+7) | 통과 |
| 컴플라이언스 | 금지어 0건 · 3종 고지 · 비로그인 `/api/alerts` 401 | 1회차와 같은 스캐너 기준 0건 · 4쪽 고지 유지(문구 변경 없음) · 비로그인 401 유지 | 통과 |

### 5. 되돌리는 방법
- 코드: 이 PR 커밋 revert.
- 공유 카드(이미지): 새 카드는 같은 파일을 덮어쓴다. 되돌리려면 해당 커밋의 이전 `thumbnail.py` 로 다시 그리면 된다(원본 글 데이터는 그대로). `data/share_cards_state.json` 을 지우면 다음 실행이 전부 다시 그린다.
- sitemap·UTM·가입 복귀·어드민: 모두 화면·링크 수준이라 revert 로 원복. DB 스키마 변경 없음.

### 6. 승인 필요·보류
- **Pro 유료화**: 결제 연동·유료 기능은 구현하지 않았다. 가격안·결제 흐름·전환 지점·유사투자자문업 적법성·광고/제휴/B2B 매출원 검토안은 이번 보고서 5장에 선택지 2~3개+추천으로 정리했다. **2024-08-14 시행 자본시장법 개정**으로 유사투자자문업자는 단방향 채널·불특정 다수·개별성 없는 조언만 가능하고, SNS·오픈채팅 등 **양방향 유료 회원제는 투자자문업(등록)** 으로 규율된다(위반 시 3년 이하 징역 또는 1억원 이하 벌금). Pro 는 '1:1 상담·종목 추천·목표가'가 없는 **정보·알림 도구**로만 설계해야 한다.
- **ECOS 키**: 여전히 `ecos: no-key`. 운영 `.env` 입력은 사용자 몫.
- **알림 폴백**: 24h 7건 전부 `no_subscription`. (A) 웹 푸시만 유지 + 켜기 안내 강화(무료, 추천) / (B) SMS 폴백(건당 비용) / (C) 텔레그램 봇 연결(토큰 필요).
- 개인정보: 어드민 `#members`/`#leads`/CSV 전체 표시(PR #70) 유지. 보고서·로그·커밋·비로그인 API에 연락처를 적지 않았다.

### 7. 다음 회차 후보 (상위 3)
1. **B-04** `영향을 줄 수 있습니다`·접수 안내 결론 전수 교체 — 8.0점. 공유 카드가 '3초 결론'을 앞세우면서 카드 5.0% 밖 183건의 결론이 비어 보인다. 대체 문구는 사실·확인 항목만.
2. **B-17 아침 8시 '국내 공시 요약' 카드** — 7.0점. DART 214건/7일을 유형별(수주·유상증자·CB·자사주·최대주주)로 묶어 하루 1장. tupl.kr 이 이미 이 형식으로 재방문을 만들고 있다(12-04 26건).
3. **B-18 '오늘의 한 장' 시장 종합**(코인·미국·국내 3줄) — 5.0점. 지금은 단건 속보만 있고 하루를 묶는 해설이 없다. tupl 의 '오늘의 X' 4종과 정면 비교된다.

---

## 3회차 · 2026-12-06 00:20 KST — PR #73 (`feat/round3-quality-digest`)

### 0. 이번 회차 범위
- 시작 시점 라이브는 **`?v=20261205v62`** — 2회차 PR #72가 이미 VPS에 반영된 상태였다(어드민 실측으로 확인). 그래서 3회차 측정은 1·2회차 효과가 섞인 숫자다(`METRICS.md` 3회차 행).
- 브랜치 `feat/round3-quality-digest` → `live-prod-snapshot` 으로 PR #73.
- 목표: ① 최근 200건의 **90%가 전망성 상용구로 끝나는 글**을 사실 확인 항목으로 바꾸고 ② tupl.kr 이 재방문을 만드는 **'아침 국내 공시 요약'** 자리를 같은 데이터로 채우고 ③ 첫 화면에서 **이미 아는 값을 '불러오는 중'으로 두는 모순**을 없앤다. 결제·유료 기능은 구현하지 않는다.

### 1. 측정에서 드러난 것 (근거는 METRICS.md 3회차 행)
| # | 발견 | 값 | 출처 |
|---|---|---|---|
| 1 | 카드 없는 글의 '시장 영향'이 전망성 상용구 | 최근 200건 중 **180건(90.0%)** `영향을 줄 수 있습니다` | `/api/admin/posts` 직접 계산 |
| 2 | 그 글들의 문장이 기사 내용과 무관하게 동일 | 예: "…같은 업종 종목과 나스닥 성장주 수급에 영향을 줄 수 있습니다" | 글 상세 |
| 3 | 하루를 묶는 글이 없다 | 단건 속보만 · tupl 은 12-04 아침 공시 26건을 유형별 요약(하루 6~8건) | `tupl.kr` 실측 |
| 4 | DART 7일 214건이 개별 글 214개로만 남음 | 유형별 건수·회사명을 한 장에 볼 곳이 없음 | `/api/weekly-report` |
| 5 | 첫 HTML 에 김프·펀딩비·미결제약정이 `—/불러오는 중` | 바로 위 LIVE 바에는 `김치프리미엄 +4.49%`가 이미 있음 | 라이브 `/` 소스 |
| 6 | 가입 퍼널 그대로 | 가입 화면 8 → 완료 0 (14일) · CTA 0 | 어드민 `#visitors` |
| 7 | 2회차 계측은 살아남 | 채널 표 7열 · 7일 재방문 55.6%(5/9) · UTM 태그 5.6% 산출 | 어드민 `#visitors` |
| 8 | 카드 보유율 6.5%로 소폭 상승 | 13/200 (2회차 5.0%) | `/api/admin/posts` |
| 9 | 같은 공시가 두 글·같은 알림이 두 행 | 서울전자통신 유상증자 30274·30275 · 알림 12·13번 | 글 목록 · `#alerts-ops` |

### 2. 이번 회차에 고른 것 (점수 = 영향×확실성÷난이도)
1. **B-04 `영향을 줄 수 있습니다` → `확인할 것` 전수 교체** — 10.0점. 글이 90% 걸려 있고, 우리 제품의 약속("공시했다에서 끝나지 않는다")이 그 문장에서 무너지고 있었다.
2. **B-17 아침 국내 공시 요약(하루 1장)** — 6.7점. 이미 수집 중인 DART 접수분을 묶기만 하면 되고(추가 수집 0), tupl 이 재방문을 만드는 바로 그 형식이다.
3. **B-08 첫 HTML 파생지표 실제 값** — 10.0점(난이도 1). 위 바에 값이 있는데 아래 칸이 `불러오는 중`이면 첫 3초에 화면이 미완성으로 보인다.

B-18('오늘의 한 장' 시장 3줄)은 B-17과 자리가 겹치고 코스피·나스닥 지수 데이터 라이선스 확인이 필요해 다음으로 넘겼다(B-17이 그 자리의 절반을 사실 요약으로 먼저 채운다).

### 3. 변경 내용
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| DART 확인 항목 | `content.py` `dart_type_ext`·`dart_impact_line` | 공시명 키워드로 **9유형**(수주·유증·CB·자사주·관리종목·무상증자·실적·최대주주·기타)을 가르고 유형별 "확인할 것 — 신주 수·발행가액·납입일·상장 예정일(원문 표)"로 교체 |
| SEC·연준·거래소·거시 확인 항목 | `content.py` `SEC_CHECK`·`FED_CHECK`·`EXCHANGE_CHECK`·`MACRO_CHECK`·`RSS_SOURCES.impact` | "…영향을 줄 수 있습니다" 전망 문장 → 서식·항목별 확인 항목(예: 8-K 2.02 → 매출·이익 수치와 직전 분기 비교) |
| 시세·김프·공포탐욕 글 | `content.py` `market_shock_post` | "나스닥 성장주 심리에 닿을 수 있습니다" → "업비트 시세 관측값. 확인할 것 — …" |
| 저장된 글 재작성 | `collector.py` `rewrite_vague_impact` · `db.py` `vague_impact_candidates`·`apply_impact_wording`·`vague_impact_count` | 배포 전 글 180건을 수집기가 **10분마다 60건**씩 다시 씀. 카드 있는 글은 카드 확인 항목, 없는 글은 제목·출처·접수 시각만 사용(없는 수치를 만들지 않음). 상용구가 사라진 글은 다시 건드리지 않음 |
| 카드 확인 항목 문장부호 | `content.py` `card_checkpoint_line` | "…+0.46% 확인할 것: …" → "…+0.46%. 확인할 것: …" |
| 아침 공시 요약 | **`digest.py` (신규)** | 직전 영업일 DART 접수분을 유형별로 묶어 하루 1장. 06~11시 슬롯, 접수 8건 미만이면 발행 안 함, `source_hash`·`dedupe_key` 로 하루 1건 고정, 카드 게이트 통과분만, 웹 푸시·SNS 로 내보내지 않음 |
| 수집기 연결 | `collector.py` `run` | SNS 발행 뒤에 `digest.publish_due` 호출 → `#collector` 에 `digest` 상태 줄 |
| 브리핑 진입 | `briefing.py` `_digest_block` · `public/briefing.html` | 브리핑 응답에 `digest`(제목·결론·유형 3줄·permalink) · '국내 공시 요약' 카드 + '3초 결론 보기 →' |
| 첫 화면 SSR | `server.py` `_ssr_patch_pulse` | 김프·펀딩비·미결제약정 3칸을 첫 HTML 에 실제 값·출처·확인 시각으로. 값이 없으면 기존 자리표시자 유지 |
| 화면 라벨 | `public/index.html`·`signup.html` | '시장 영향' → '확인 포인트'(피드·상세·메타·가입 화면), fallback 문장도 사실 문장으로 |
| 자산 버전 | HTML 6개 · `verify.py` · 테스트 3개 | `?v=20261205v62` → `?v=20261205v63` |
| 테스트·검증 | `tests/test_round3_upgrade.py`(신규 18) · `verify.py`(+7) | 문구·재작성 멱등성·요약 그룹/슬롯/중복·브리핑 링크·SSR |

### 4. 수락 기준 측정값
| 항목 | 수락 기준 | 측정 | 결과 |
|---|---|---|---|
| 문구(B-04) | 새 글·기존 글이 `영향을 줄 수 있습니다` 0건, 대체 문구는 사실·확인 항목만 | 템플릿 6묶음 전수 스캔 **0건** · 라이브 200건 복제 DB 재작성 **185→0** · 재실행 대상 0 · 금지어(p2.BANNED_PATTERNS) 0 | 통과(로컬·실데이터) |
| 공시 요약(B-17) | 하루 1장 · 유형 6종 건수+회사명+금액 · 브리핑/피드 진입 · 게이트 통과 | 12-04 75건 → 유형 7종, 카드 게이트 0, 품질 100점, 1200×630 카드. 같은 슬롯 2회 호출 → 글 1건. 06~11시 밖 발행 0. 브리핑 `digest` 노출 | 통과 |
| 첫 화면(B-08) | 첫 HTML 에 실제 값 또는 `확인 중`(거짓 로딩 없음) | `derivKimp +4.63%` · `derivFunding +0.0083%` · `derivOi 119,031 BTC` · `불러오는 중` 3칸 제거. 값이 없을 때는 자리표시자 유지 | 통과 |
| 회귀 | `pytest` 100% · `verify.py` 100% | **pytest 727 passed**(+18) · **verify.py 732/732**(+7) | 통과 |
| 컴플라이언스 | 금지어 0건 · 3종 고지 · 비로그인 `/api/alerts` 401 | 새 문장·요약 카드 전체 스캔 0건(테스트로 고정) · 고지 문구 변경 없음 · 401 유지 | 통과 |
| 라이브 반영 | 배포 후 90% → 0% | **미완**(VPS 재빌드 필요). 배포 뒤 첫 10분 실행부터 60건씩, 약 30분이면 180건 교체 | 대기 |

### 5. 되돌리는 방법
- 코드: PR 커밋 revert.
- 문구 재작성(데이터): `UPDATE posts SET market_impact = …` 로 덮어쓴 값이다. 되돌리려면 revert 뒤에도 문장은 남으므로 **원래 상용구로 되돌리지 않는다**(되돌릴 이유가 없으면 그대로 두는 편이 낫다). 필요하면 `data/` 백업에서 `market_impact` 열만 복구.
- 공시 요약(데이터): `topic='daily-digest'` 글 1건/일. 지우려면 그 글을 `hidden` 으로 바꾸면 된다(삭제 불필요).
- 첫 화면 SSR·라벨: 화면 수준이라 revert 로 원복. DB 스키마 변경 없음.

### 6. 승인 필요·보류
- **ECOS 키(B-09)**: 여전히 `ecos: no-key`. 운영 `.env` 입력은 사용자 몫.
- **알림 폴백(B-05)**: 24h 7건 전부 `no_subscription`, 같은 이벤트 2행. (A) 웹 푸시만 + 켜기 안내(무료, 추천) / (B) SMS 폴백(건당 비용) / (C) 텔레그램 봇(토큰 필요).
- **Pro 유료화**: 이번에도 구현하지 않았다. 이번 회차의 공시 요약은 **무료** 공개다. Pro 전환 지점 ③(아침 요약)과 겹치므로, 유료화 시 무료/Pro 경계를 다시 정해야 한다(승인 뒤 별도 회차).
- **개인정보**: 어드민 `#members`/`#leads`/CSV 전체 표시(PR #70) 유지. 보고서·로그·커밋·비로그인 API에 연락처를 적지 않았다(요약 글은 회사명·금액만).
- **경쟁사 고지**: tupl.kr 바닥에는 유사투자자문업 신고번호(2023-06-29)가 실제로 표기돼 있다. 우리 고지는 사용자가 직접 넣기로 한 상태(2026-12-02)라 이번에도 건드리지 않았다.

### 7. 다음 회차 후보 (상위 3)
1. **B-19 영어 원문 문장이 요약에 섞임**(6.0) — 아마존 8-K 글 3줄 요약에 `(the “Company”) completed …` 영문이 그대로. 최근 200건 2건.
2. **B-20 같은 공시 두 글**(3.0) — 서울전자통신 유상증자 30274·30275처럼 접수문·카드문이 따로 남아 피드가 같은 사건으로 두 번 찬다.
3. **B-05 알림 이력 중복·폴백**(4.0) — 24h 7건 전부 `no_subscription`, 같은 이벤트 2행. 위 승인 항목과 함께 결정 필요.

### 8. 머지
- PR [#73](https://github.com/kylesung0901-ops/ClareDEX/pull/73) → `live-prod-snapshot` 머지 커밋 `aaae206` (2026-12-06 00:16 KST).
- 라이브 반영은 VPS 재빌드 뒤다. 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 직후 첫 10분 실행에서 `wording` 줄이 60건씩 줄고, 08시 슬롯에 `digest` 글이 1건 나온다.

---

## 4회차 · 2026-12-06 22:10 KST — PR [#75](https://github.com/kylesung0901-ops/ClareDEX/pull/75) (`433b8c0`)

### 0. 이번 회차 범위
- 시작 시점 라이브는 **`?v=20261205v63`** — 3회차 PR #73이 배포됐고, 그 위에 **PR #74(휴대폰 번호 + 솔라피 OTP 필수 가입)** 까지 반영된 상태다(어드민 실측으로 확인). 그래서 이번 회차 숫자는 1~3회차 효과가 모두 섞인 값이다(`METRICS.md` 4회차 행).
- 브랜치 `feat/round4-queue-wording-tracking` → `live-prod-snapshot`.
- 지킨 것: PR #74(가입 필수 휴대폰 OTP)와 PR #70(어드민 `#members`/`#leads`/CSV 전체 표시)은 건드리지 않았다. 삭제·대량 발송·결제·유료 기능 없음.

### 1. 측정에서 드러난 것 (근거는 `METRICS.md` 4회차 원자료)
| # | 발견 | 값 | 출처 |
|---|---|---|---|
| 1 | 카드 백필이 **대기열 맨 앞에서 막혀 있다** | 21:40 `cards: filled 0 / checked 5 · skip 5` … 00:14 이후 모든 실행이 같은 값 | 어드민 `#collector` |
| 2 | 그런데 카드로 만들 수 있는 글이 121건 남아 있다 | 최근 200건 중 카드 없음 151건 = 지원 유형 121(수주 55·자사주 23·유증 21·관리 13·CB 9) + 비지원 30 | `/api/posts?limit=200` + `card.dart_type` |
| 3 | 카드 보유율이 목표(≥30%)의 1/3 | 17/200 = **8.5%** (3회차 6.5%) | `/api/posts?limit=200` |
| 4 | 3줄 요약에 **영어 원문 문장**이 그대로 | 5줄/4글(아마존 8-K·테슬라 8-K·SEC 보도자료 2건) | 최근 200건 직접 검사 |
| 5 | 어드민 CTA 보드가 비어 있다 | 14일 클릭 **0** 인데 가입 화면 도달 13세션 | 어드민 `#visitors` `cta_funnel: []` |
| 6 | CTA 계측이 **홈에만** 있다 | `post.html`·`briefing.html` 에 클릭 집계 코드 없음 · 브리핑은 `var T = window.ClareDEXTrack \|\| null` 로 defer 스크립트보다 먼저 잡아 **모든 브리핑 이벤트 0건** | 소스 · `analytics` 에 `briefing_open` 0 |
| 7 | 가입 퍼널이 처음 움직였다 | 가입 화면 13 → 번호 입력 2 → OTP 1 → **완료 1**(신규 1명) — 3회차까지 0 | 어드민 `#visitors` 퍼널·`signup_steps` |
| 8 | 3회차 문구 교체는 라이브에서 완전 적용 | `영향을 줄 수 있습니다` **0/200** · `확인할 것` 200/200 | `/api/posts?limit=200` |
| 9 | 3회차 공시 요약·첫 화면 SSR도 반영 | 12-06 08:00 `12월 4일 국내 공시 요약 — 73건` 1건 · 첫 HTML `derivKimp +4.16%` | 라이브 글·홈 소스 |
| 10 | 놓친 사건 경고 2건 | BTC +5.12%(21:23)·ETH +5.95%(12:32) "단계 글 없음" — 시세가 5% 위에 머문 구간에서 10분 실행이 그 전에 지나가 생긴 것 | 어드민 `#missed-events` |
| 11 | 알림 24h 4건 전부 `no_subscription` | 운영자 계정 푸시 미구독 | 어드민 `#alerts-ops` |

### 2. 이번 회차에 고른 것 (점수 = 영향×확실성÷난이도)
1. **B-22 카드 백필 대기열 정체** — 12.5점. "깨진 것 먼저" 원칙. 카드 보유율은 가입해야 보이는 가치의 본체이고, 공유 카드의 3초 결론도 카드에서 나온다.
2. **B-19 원문 영어 문장 제거** — 6.0점. 한국어 3초 요약 안에 읽을 수 없는 영어 문장이 섞여 있다.
3. **B-23 CTA 클릭 계측 복구(홈·상세·브리핑)** — 6.0점. 퍼널 숫자는 매일 보는 화면인데 클릭 보드가 비어 있어 어느 버튼이 가입을 만드는지 알 수 없다.

B-21(월요일 요약 공백)은 이번에 손대지 않았다. 원인을 확인한 결과 "직전 영업일 1일" 창이 일요일 접수 1건을 골라 `최소 8건 미만`으로 멈추는 구조라, 남은 데이터가 없을 때 글을 만드는 것이 오히려 중복·빈 요약이 된다. 주말 접수분을 잃지 않게 하려면 '마지막 요약 이후 접수분 누적' 창으로 바꾸는 별도 회차가 맞다(아래 7번).

### 3. 변경 내용
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| 카드 백필 대기열 | `collector.py` `backfill_cards` · `remember_skip` `_backfill_excluded_ids` | 건너뛴 글을 다시 시도 대상에 그대로 두어, 최신 5건이 지원 밖 유형이면 매 실행이 같은 5건만 보고 끝났다 → **건너뛴 글 id·사유·시각을 `data/card_backfill_state.json` 에 적고 유예 기간(지원 밖 30일·그 외 72h) 동안 대상에서 제외**. 상태 파일은 DB 옆에 두어 테스트 DB와 함께 격리된다 |
| 백필 조회 | `db.py` `card_backfill_candidates`(exclude_ids) · `card_backfill_pending` | `WHERE ... AND id NOT IN (…)` 로 대기열을 건너뛴다. `대기 n`(남은 대상 수)를 따로 센다 |
| 백필 상태 줄 | `collector.py` `run` · `server.py` `/api/admin/cards/backfill` · `public/admin/app.js` | `filled 0 / checked 5 · skip 5` → `filled 3 / checked 5 · skip 2 (unsupported_type 2) · fail 0 · 대기 96`. 어드민 '카드 채우기' 결과 문구에도 사유·대기 표시 |
| 영어 원문 줄 | `content.py` `fact_sentences(require_korean)` · `english_figure_line` · `fact_or_figure` | 원문 영어 문장이 3줄 요약·핵심 수치에 들어갔다 → **한글이 없는 문장은 요약 줄에서 제외**, 영어만 있는 본문은 `원문 표기 수치 — $13,000,000,000 · 0.75%` 한 줄로. 발행 판단(원문 수치 유무)은 `require_korean=False` 로 예전 기준 유지 |
| 저장된 글 재작성 | `collector.py` `rewrite_english_facts` · `db.py` `english_fact_candidates`·`apply_summary_rewrite`·`english_fact_count` | 배포 전 글 4건의 영어 줄을 수집기가 10분마다 40건씩 걷어 낸다. 결론·영향 자산만 남으면 원문 수치 한 줄을 결론 아래에 둔다. 이미 고친 글은 다시 건드리지 않음(멱등) |
| CTA 클릭 계측 | `public/assets/track.js` `watchClicks`·`ctaIdFor` · `public/index.html` | 홈 인라인 핸들러만 존재 → **track.js 공통 함수**(`data-cta` → 없으면 링크의 `cta_id`/`from` → 없으면 요소 id)로 옮겨 홈·상세·브리핑에서 모두 집계. index 인라인 핸들러 제거(중복 방지) |
| 브리핑 계측 | `public/briefing.html` | `var T = window.ClareDEXTrack \|\| null`(defer 스크립트보다 먼저 실행돼 **항상 null**) → `tracker()` 로 매번 찾고, 파싱 시점 이벤트는 `pendingTrack` 에 담아 DOMContentLoaded 에 flush |
| 가입 링크 이름 | `index.html`·`post.html`·`briefing.html`·`signup.html` (17곳) | `data-cta` 없는 가입 링크 17개(헤더·아하·피처드·전환바·계획·시뮬레이터·상세·푸터·글·브리핑·가입완료)에 이름 부여 |
| CTA 라벨 | `db.py` `CTA_LABELS` | `header_signup`·`footer_signup`·`featured_cta`·`convert_bar`·`post_signup`·`briefing_signup` 등 14개 한글 라벨 |
| 자산 버전 | HTML 5개 · `verify.py` · 테스트 3개 | `?v=20261205v63` → `?v=20261206v64` |
| 테스트·검증 | `tests/test_round4_upgrade.py`(신규 16) · `verify.py`(+11) | 대기열·유예 기간·후보 조회·영어 줄·멱등 재작성·가입 링크 이름·track.js/watchClicks·브리핑 defer |

### 4. 수락 기준 측정값
| 항목 | 수락 기준 | 측정 | 결과 |
|---|---|---|---|
| 카드 백필(B-22) | 막힌 대기열이 움직이고, 지원 유형 글에 카드가 채워진다 · 지어낸 값 0 | 라이브 최근 200건을 로컬 복제 DB 에 넣고 **실제 DART 원문**으로 25회 실행(limit 5). **1회차가 라이브 증상을 그대로 재현**(checked 5 · skip 5 = unsupported_type 4 · gate:numbers_empty 1), 2회차부터 진행 → **카드 17 → 105/200 (8.5% → 52.5%)**, 남은 대기 26. 카드 게이트 위반 저장 0건 | 통과 |
| 백필 상태 | 유예 기간이 지나면 다시 대상 | 단위 테스트: 지원 밖 30일·그 외 72h, 2020년 기록은 즉시 대상 복귀. 상태 파일은 DB 옆 | 통과 |
| 영어 원문(B-19) | 새 글·저장된 글 모두 요약 줄에 영어 문장 0 | 8-K·SEC 보도자료 실본문 표본: 요약·핵심 수치 영어 0줄, `원문 표기 수치` 1줄. 발행 판정은 `published` 유지(예전엔 영어 문장의 숫자로 통과). 저장 글 재작성 1회차 1건 → 2회차 0건(멱등) | 통과 |
| CTA 계측(B-23) | 실제 클릭이 버튼 이름으로 기록 · 가입 링크 누락 0 | Chromium(로컬 정적 서버 + `/api/track` 목)에서 클릭: `header_signup`·`hero_signup`·`featured_cta`·`hero_aha`·`post_signup`·`briefing_signup` 모두 `cta_click`+`click_cta` 기록, 브리핑은 `briefing_open` 까지 기록. 가입 링크 17곳 중 `data-cta` 누락 0 | 통과 |
| 회귀 | `pytest` 100% · `verify.py` 100% | **pytest 749 passed**(+22) · **verify.py 743/743**(+11) | 통과 |
| 컴플라이언스 | 금지어 0건 · 3종 고지 · 비로그인 `/api/alerts` 401 | 라이브 홈·가입·브리핑·글 상세 스캔: 위반 0(원시 매칭 2건은 “매수·매도 권유**가 아닙니다**” 부정 문장과 HTML 주석) · 4쪽 고지 유지 · `/api/alerts?phone=…` **401** | 통과 |
| 라이브 반영 | 배포 후 `filled > 0`, 대기 감소, `briefing_open` 생성 | **미완**(VPS 재빌드 필요). 배포하면 첫 10분 실행부터 5건씩, 25회(약 2시간)에 카드 105/200 수준 | 대기 |

### 5. 되돌리는 방법
- 코드: 이 PR 커밋 revert.
- 카드 백필(데이터): 추가형이다. 채운 카드는 `UPDATE posts SET card=NULL, …` 로 되돌릴 수 있고, `data/card_backfill_state.json` 을 지우면 다음 실행이 전부 다시 시도한다. 원문·게이트 근거는 카드 안에 남는다.
- 영어 줄 재작성(데이터): `summary_lines`·`key_numbers` 문자열 교체다. 되돌려도 영어 원문이 다시 보이므로 권장하지 않는다(원문 `source_url` 은 그대로).
- CTA 계측·가입 링크 이름: 화면·스크립트 수준이라 revert 로 원복. DB 스키마 변경 없음.

### 6. 승인 필요·보류
- **ECOS 키(B-09)**: 여전히 `ecos: no-key`. 운영 `.env` 입력은 사용자 몫.
- **알림 폴백(B-05)**: 24h 4건 전부 `no_subscription`. (A) 웹 푸시만 + 켜기 안내(무료, 추천) / (B) SMS 폴백(건당 비용) / (C) 텔레그램 봇(토큰 필요).
- **Pro 유료화**: 이번에도 구현하지 않았다. 대기 신청 0명 · 회원 1명이라 순서는 여전히 ① 퍼널 ② 재방문 ③ 대기명단.
- **개인정보**: `#members`/`#leads`/CSV 전체 표시(PR #70)·휴대폰 OTP 필수(PR #74) 유지. 보고서·로그·커밋·비로그인 API 에 연락처를 적지 않았다(카드 백필 상태 파일에는 글 id·사유만).

### 7. 다음 회차 후보 (상위 3)
1. **B-21 주말/월요일 요약 공백** — 지금은 `target_day` 가 '가장 최근 접수일' 하나를 골라, 일요일 접수 1건이면 `최소 8건 미만`으로 멈추고 토요일 접수분은 어느 요약에도 들어가지 않는다. '마지막 요약 이후 접수분 누적' 창 + 범위 제목(`12월 5~7일 국내 공시 요약`)으로 바꾼다.
2. **B-20 같은 공시 두 글**(접수문 + 카드문) — `insert_post` DART 중복 조건을 카드 제목까지 확장. 최근 200건 3쌍.
3. **B-18 '오늘의 한 장' 시장 3줄** — 코인·미국·국내를 하루 1장으로. 지수 사용 라이선스 확인이 선행.

### 8. 머지
- PR [#75](https://github.com/kylesung0901-ops/ClareDEX/pull/75) → `live-prod-snapshot` 머지 커밋 `433b8c0` (2026-12-06 21:53 KST).
- 라이브 반영은 VPS 재빌드 뒤다. 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 직후 첫 10분 실행부터 `cards: filled 5 · 대기 121` 처럼 대기열이 줄고, 약 2시간(10분마다 5건)이면 최근 10일 카드가 50%를 넘는다. `english` 줄과 CTA 보드 첫 클릭은 배포 뒤 생성된다.

### 9. 4회차 추가 수정 — 상승 급변 단계가 갱신되지 않던 문제 (PR [#76](https://github.com/kylesung0901-ops/ClareDEX/pull/76))

배포 전 실측을 정리하다 발견한, 지금 화면에 보이는 오류다.

| 발견 | 값 | 출처 |
|---|---|---|
| BTC가 전일 종가 대비 **+8.37%** 인데 화면의 급변 글은 **12:30의 +3.71%(±3% 단계)** 그대로 | 최신 `BTC` 급변 글 제목 vs `/api/market` `btc_krw delta` | 라이브 `/api/posts` · `/api/market` |
| 수집기는 21:50 실행에서 `shock ok(btc_surge, eth_surge, kimp_high)` 라고 적었지만 새 글·갱신 0 | `new_posts 0`, 급변 글 제목 불변 | 어드민 `#collector` |
| 원인: 글 주소의 키는 **규칙 id**(`btc_surge`)인데, 갱신할 글을 찾는 코드는 **방향 이름**(`btc_rise`)으로 찾았다 | `db.find_shock_post` → 항상 `None` → 새 글 생성 → 같은 `source_hash` 로 중복 처리되어 버려짐 | 코드 · 로컬 복제 DB 재현 |
| 그래서 '놓친 사건' 경고 2건도 사실은 맞는 경고였다(BTC ±5%·ETH ±5% 급변 글이 없음) | open 2 | 어드민 `#missed-events` |

**변경**: `db.find_shock_post` 가 날짜·심볼 접두(`claredex-shock-{day}-{symbol}_`)로 후보를 찾고 방향을 `surge/rise/up` · `drop/fall/down` 으로 함께 판정한다. `collector.run` 의 급변 상태 줄도 실제로 **새 글/갱신**한 것만 `ok (…)` 에 적고, 아무것도 못 했으면 `none (사유)` 로 적는다(예전에는 건너뛴 신호까지 `ok` 로 보였다).

**수락 기준**: 같은 날 같은 방향 글을 찾아 `±3% → ±7%` 로 갱신 · 반대 방향·다른 날은 덮지 않음 · 상태 줄이 실제 결과와 일치. 단위 테스트 3건(`test_round4_upgrade.py` `ShockStageUpgradeTest`) · `verify.py` 1건으로 고정. `pytest` **752 passed** · `verify.py` **744/744**.

**배포 뒤 기대**: 다음 10분 실행에서 BTC 급변 글 제목이 `+8.37% (64,327,000원) — ±7% 상승 단계` 로 바뀌고, '놓친 사건' BTC 경고가 자동 해소된다(1회차 자동 해소 로직).

---

## 5회차 · 2026-12-06 23:05 KST — PR [#77](https://github.com/kylesung0901-ops/ClareDEX/pull/77) (`feat/round5-position-diag`)

### 0. 이번 회차 범위
- 시작 시점 라이브는 **`?v=20261206v64`** — 4회차 PR #75·#76이 배포된 상태(어드민 실측). 그래서 이번 회차 기준선 숫자에는 1~4회차 효과가 모두 섞여 있다.
- 사용자 지시의 본체는 **신규 기능 「내 포지션 시장관점 진단」**이다. 위치는 첫 화면의 S급 속보(히어로 증거 카드)와 크립토 파생지표 센터 **사이**.
- 지킨 것: **PR #74(휴대폰 번호 + 솔라피 OTP 필수 가입)** 와 **PR #70(어드민 전체 연락처 표시)** 는 건드리지 않았다. 삭제·대량 발송·결제·Pro 출시 없음.
- 4회차 백로그에서 **B-21(주말·월요일 요약 공백)** 과 **B-20(같은 공시 두 글)** 을 함께 처리했다.

### 1. 측정에서 드러난 것 (근거는 `METRICS.md` 5회차 원자료)
| # | 발견 | 값 | 출처 |
|---|---|---|---|
| 1 | 가입 퍼널이 처음 완주했지만 여전히 얇다 | 가입 화면 14 → 번호 입력 3 → OTP 1 → **완료 1** | 어드민 `#visitors` |
| 2 | CTA 보드에 첫 클릭이 생겼다 | `header_signup` 1클릭 → 가입 화면 1세션 | 어드민 `#visitors` |
| 3 | 카드 백필이 배포 뒤 다시 움직인다 | 17 → **23/200(11.5%)** · `filled 3 / checked 5 · 대기 192` | `/api/posts?limit=200` · `#collector` |
| 4 | 4회차 문구·영어 줄 수정은 라이브에서 완전 적용 | `영향을 줄 수 있습니다` **0/200** · `확인할 것` 200 · 영어 원문 줄 **0건** | `/api/posts?limit=200` |
| 5 | 놓친 사건 경고가 0이 됐다 | open 0 · BTC +7.82% 경고 22:34 자동 해소 | `#missed-events` |
| 6 | 공시 요약은 12-04 1건뿐, 주말 접수분을 담을 창이 없다 | 12-06 08:00 `12월 4일 … 73건` · 12-05·12-06 국내 공시 글 0 | 라이브 글 목록 |
| 7 | 파생지표·김프·펀딩비·미결제약정은 이미 첫 화면에 실시간으로 있다 | BTC +7.66% · 김프 +4.02% · 펀딩 -0.0092% · OI 31,333 BTC | `/api/market` |
| 8 | 알림은 여전히 전부 `no_subscription` | 24h 4건 | `#alerts-ops` |
| 9 | 등급 S/A 97.7% | S 39 · A 257 · B 6 · C 1 | `#grade-distribution` |

### 2. 이번 회차에 고른 것
1. **신규: 내 포지션 시장관점 진단** — 사용자 지시 1순위. 기존 시장 데이터(김프·펀딩비·미결제약정·롱숏·24h 고저)를 이미 가지고 있어, 차트 캡처에서 포지션 숫자만 받으면 바로 '내 숫자 ↔ 시장'을 견줄 수 있다.
2. **B-21 주말·월요일 요약 공백** — 내일 월요일 08:00 전에 반영해야 효과가 있는 항목. 마지막 요약 이후 접수분을 누적하는 창으로 바꾼다.
3. **B-20 같은 공시 두 글** — 4회차 잔여 3쌍. 접수문·카드문이 겹치면 카드문 하나만 남긴다.

### 3. 변경 내용
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| 진단 엔진 | **`position_diag.py` (신규)** | 차트 캡처/직접 입력 → 거래소·종목·롱숏·진입가·현재가·레버리지·증거금·손익·청산가만 화이트리스트로 추출. 청산 거리·실효 레버리지·명목가치·24h 변동폭 대비 거리·미실현 손익률을 입력값과 실제 시장값으로만 계산 |
| 업로드 프라이버시 | `position_diag.privacy_prepare_image` · `/api/position/analyze` | 원본은 메모리에서만 읽고, **EXIF·앱 메타데이터를 지운 사본(긴 변 1600px 이하 JPEG)** 만 비전 모델로 보낸 뒤 원본·사본 모두 즉시 버린다(디스크 0바이트). 계좌·UID·잔고·주문번호 키는 화이트리스트에서 버리고 텍스트는 마스킹 |
| 비전 연동 | `position_diag.extract_with_vision` | `GEMINI_API_KEY`/`GOOGLE_API_KEY` → Gemini 2.5 Flash, 없으면 `OPENAI_API_KEY` → gpt-4o-mini. 키가 없거나 호출이 실패하면 **직접 입력 폼**으로 넘어간다(이번 환경은 키 미설정 → 폼 경로로 검증) |
| 무료 결과 | `position_diag.public_result` · `public/index.html` · `public/assets/position.js` | 시장 요약(출처·확인 시각 KST) + 위험 숫자 4칸 + 같은 종목 최근 확인 글 + 과거 통계 1줄(표본 3건 미만이면 숨김) |
| 잠금 체크포인트 | `position_diag.build_checkpoints` · `build_result` | 상승·하락·횡보(청산가 방향·시장 방향·비용·포지션 숫자) 시나리오, 과거 유사 국면 통계, 리스크 점검, 다음 주요 일정(FOMC·CPI 등 `calendar.json` 실제 일정). 행동 지시 문장은 생성하지 않음 |
| 블러 보안 | `server.py` `_position_result_json` · `public/assets/position.js` | 비가입자 응답에는 **`checkpoints` 키 자체가 없다**. 프론트는 정적 더미 문구만 `backdrop-filter: blur`로 가린다. 로그인 세션에서만 서버가 본문을 내려주고, `?diag=` 복귀 시 블러 해제 애니메이션 |
| 공유 카드 | `position_diag.render_share_card` · `GET /api/position/card/<token>.png` | 1200×630 PNG. 심볼·방향·거래소·청산 거리·실효 레버리지·미실현 손익률만. 계좌·UID·잔고·진입가/현재가 절대값 없음. `utm_source=share&utm_medium=position_card` 링크 |
| 저장·보관 | `db.py` `position_diags` · `store_diag` · `purge_position_diags` | 익명 토큰 1건/행. 이미지·이름·번호·IP 없음. **7일 뒤 행과 공유 카드 파일을 함께 자동 삭제** |
| 계측 | `db.MICRO_STAGE_*` · `public/assets/track.js` · `/api/admin/analytics` · `public/admin/*` | `position_headline_view`(헤드라인 A/B) · `position_start` · `position_upload` · `position_result` · `position_blur_click` · `position_unlock` · `position_share_save`. 어드민 '방문자' 화면에 포지션 퍼널 + 헤드라인 A/B 표. 계측 경로·접근 로그의 `diag` 토큰은 `[redacted]`로 지운다 |
| 헤드라인 A/B | `index.html` · `position.js` | 3안(A 급락 질문 / B 캡처 한 장 / C -7% 청산가)을 기기별 무작위 고정, 노출·결과·해제를 헤드라인 키로 집계 |
| 가입 복귀 | `position.js` · `signup.html` | 잠금 CTA = `signup.html?next=/?diag=<token>` · 가입 완료 버튼 문구 '보던 진단 결과로 돌아가기 →' · 로그인 모달에서도 즉시 해제 |
| 오늘 건수 | `server.py` `build_home_preload` · SSR `position-count` | 실제 DB 오늘 건수. 0이면 숨김 |
| 주말 요약(B-21) | `digest.py` `window` · `summarize(start,end)` · `publish_due` | '가장 최근 접수일 하루' → **'마지막 요약 이후 ~ 어제(KST)' 누적 창**. 여러 날 창은 제목 `12월 5~6일 국내 공시 요약 — N건`, 접수 1건부터 발행(하루 창은 기존 8건 기준 유지) |
| 같은 공시 두 글(B-20) | `db.dart_filing_identity` · `insert_post` · `dedupe_dart_posts` · `collector.run` | 회사·공시 유형·접수일이 같고 한쪽만 카드가 있으면 같은 사건으로 판정. 카드문이 나중에 오면 접수문을 `hidden`(삭제 아님)으로 숨기고, 카드문이 이미 있으면 접수문을 저장하지 않는다. 수집기가 10분마다 최근 14일 60건을 점검 |
| 자산 버전 | HTML 6개 · `verify.py` · 테스트 3개 | `?v=20261206v64` → `?v=20261206v65` |
| 테스트·검증 | `tests/test_round5_upgrade.py`(신규 17) · `verify.py`(+14) | 위험 계산·금지어·마스킹·공개 응답 무누설·보관/삭제·A/B 퍼널·주말 창·중복 통합·HTTP 인증 경계 |

### 4. 수락 기준 측정값
| 항목 | 수락 기준 | 측정 | 결과 |
|---|---|---|---|
| 진단 계산 | 입력값·실제 시장값으로만, 없는 값을 만들지 않음 | 장기 예시: 청산 거리 **4.38%** · 실효 레버리지 **10.00배** · 24h 변동폭 8.78% 대비 **0.5배** · 손익률 **-60.0%**(입력 손익÷증거금). 숏·계산 청산가·청산가 반대편 경고 단위 테스트 통과 | 통과 |
| 비가입자 무누설 | 비로그인 응답에 체크포인트 본문 0바이트 | HTTP: 동의 없는 요청 400 · 직접 입력 200 응답에 `checkpoints` 키 없음(`청산가 방향` 문자열 0) · 비로그인 GET도 동일 · 비로그인 unlock **401**. Playwright 네트워크 캡처 2건(비회원) 누설 **0** | 통과 |
| 로그인 해제 | 로그인 세션에서만 본문, 복귀 시 블러 해제 | `POST /api/login` 쿠키로 GET → `unlocked:true` · 시나리오 **4개** · `?diag=` 복귀 페이지에서 체크포인트 렌더(스크린샷) · unlock 200 | 통과 |
| 업로드·프라이버시 | jpg/png/webp · 8MB · 동의 필수 · 원본 즉시 파기 | 매직바이트 검사, 8MB 초과 400, 동의 없음 400, PIL 재인코딩으로 EXIF 제거·1600px 축소 단위 테스트. 원본·사본 모두 요청 처리 중 `b""` 로 버리고 디스크에 쓰지 않음 | 통과 |
| 공유 카드 | 마스킹된 PNG + 로고 + UTM | 실렌더 1200×630 **55.7KB** · 계좌/UID/잔고/절대 가격 없음 · `utm_source=share&utm_medium=position_card` | 통과 |
| 이벤트 계측 | 6개 이벤트가 DB·API·어드민에 연결 | 단위 테스트에서 `position_headline_view`·`start`·`result`·`unlock` 이벤트/세션 집계, A/B 표 산출. `position_upload`·`blur_click`·`share_save` 는 같은 enum·라벨로 등록. 어드민 `#visitors` 패널은 배포 뒤 첫 클릭부터 숫자 | 통과(로컬) / 라이브 대기 |
| 주말 요약(B-21) | 마지막 요약 이후 접수분이 빠지지 않고, 하루 창의 8건 기준은 유지 | 금요일 요약 뒤 토·일 3건 → 월요일 08:05 실행 시 창 `12-05~12-06` · 제목 `12월 5~6일 … 3건` · `dart-digest:2026-12-05_2026-12-06` 1건. 하루 창 1건은 기존처럼 `최소 8건 미만`으로 차단 | 통과 |
| 같은 공시 두 글(B-20) | 카드문 하나만 남고 접수문은 사라진다(삭제 아님) | 접수문 먼저 → 카드문 저장 시 접수문 `hidden`·카드문 `published`. 기존 두 글 상태에서 정리 함수가 1건 숨김. 단위 테스트 | 통과 |
| 컴플라이언스 | 금지어 0 · 고지 유지 · 1:1 자문 없음 | 생성 문장 전체 `position_diag.banned_hits` 0 · `p2.scan_text` 0 · 고정 고지 2곳(결과·카드) · '과거 사례이며 미래를 예측하지 않습니다' · 비로그인 `/api/alerts` 401 유지 | 통과 |
| 회귀 | `pytest` 100% · `verify.py` 100% | **pytest 768 passed**(+16) · **verify.py 759/759**(+15) | 통과 |
| E2E | PC 1440 · 모바일 390 전체 흐름 + 스크린샷 | 업로드 → 확인 폼 → 무료 결과 → 블러 → 로그인 복귀 해제 → 공유 카드 저장. 스크린샷 22장 `downloads/claredex-position-diag/` · 모바일 가로 넘침 0px | 통과 |
| 라이브 반영 | 배포 뒤 섹션·이벤트·주말 창 동작 | **미완**(VPS 재빌드 필요). 배포하면 첫 화면에 섹션이 뜨고, 진단 1건부터 `오늘 N명`·어드민 퍼널이 채워진다. 월요일 08:00 실행은 새 창 규칙을 쓴다 | 대기 |

### 5. 되돌리는 방법
- 코드: 이 PR 커밋 revert. `position.js`·`position_diag.py`·섹션 마크업·CSS·어드민 패널이 함께 사라진다.
- 데이터: `position_diags` 행은 익명 토큰뿐이라 `DELETE FROM position_diags` 로 즉시 비울 수 있고, 7일 뒤 자동 삭제된다. `public/images/position/*.png` 는 런타임 카드(저장소 미포함).
- B-20으로 숨긴 접수문: `UPDATE posts SET status='published' WHERE id IN (…)` 로 되살릴 수 있다. 삭제한 글은 없다.
- B-21 요약: 새 창으로 만든 요약 글 1건을 `hidden` 으로 두면 다음 실행이 다시 만든다. 기존 `dart-digest:YYYY-MM-DD` 키는 그대로 호환된다.

### 6. 승인 필요·보류
- **비전 모델 키**: 이 작업 환경에는 `GEMINI_API_KEY`/`OPENAI_API_KEY` 가 없다. 지금은 업로드 시 '직접 확인·수정 폼'으로 동작하고, 키를 운영 `.env` 에 넣으면 같은 경로가 자동 추출로 바뀐다. 키 입력은 사용자 몫(월 비용 발생).
- **Pro/유료 경계**: 개별 포지션 진단은 **무료**다. 이 기능을 유료로 옮기면 '개별성'이 강해져 유사투자자문업(단방향·불특정 다수)이 아니라 **투자자문업**으로 해석될 위험이 커진다. 변호사 검토 전 유료화하지 않는다.
- **소셜 로그인**: PR #74 이후에도 카카오·구글·네이버 로그인은 미연동. 가입은 휴대폰 OTP만.
- **ECOS 키·알림 폴백**: 4회차와 동일. 24h 4건 전부 `no_subscription`.
- **개인정보**: `#members`/`#leads`/CSV 전체 표시(PR #70)·휴대폰 OTP 필수(PR #74) 유지. 진단 저장에는 이미지·이름·번호·IP·계좌를 넣지 않았다. 보고서·로그·커밋에도 연락처를 적지 않았다.

### 7. 다음 회차 후보 (상위 3)
1. **비전 키 연결 후 실제 캡처 20장 추출 정확도 측정** — 지금은 폼 경로만 검증했다. 거래소별 표기(업비트·바이낸스·OKX) 차이를 표본으로 잰다.
2. **진단 → 가입 전환 계측 읽기** — 배포 2~3일 뒤 `position_result` 대비 `position_blur_click`·`signup_complete`·`position_unlock` 비율을 보고, 잠금 문구/CTA 위치를 A/B 한다.
3. **B-18 '오늘의 한 장' 시장 3줄** — 진단 결과의 시장 요약과 같은 데이터로 하루 1장. 지수 라이선스 확인이 선행.

### 8. 5회차 추가 수정 — 메인 히어로 2줄 교체 (사용자 선택 · 같은 PR #77)

사용자가 5회차 작업 중 히어로 제목을 **2줄 고정**으로 즉시 교체하도록 선택했다(1안).

| 항목 | 전 → 후 |
|---|---|
| 문구 | 3줄 `뉴스는 '공시했다'에서 끝납니다.` / `클레어덱스는 매출 대비 몇%, 희석 몇%,` / `과거엔 어땠는지까지.` → **2줄** `남들이 기사로 읽을 때 이미 늦습니다.` / `원문 숫자와 내 종목 연결까지, 단 3초.` |
| 서버 기본값 | `server.HERO_DEFAULT_MAIN` 2줄 · `hero_main_lines()` 는 입력한 줄 수 그대로(기본 2줄) · 어드민 편집기 placeholder 도 2줄 |
| 줄 고정 | `@media (min-width: 361px)` → **360px**. 360~390px 모바일과 1440px 데스크톱에서 각 줄 `white-space: nowrap` · 컬럼 폭 기준 `min(6.05cqw, 32px)` 유지(가장 긴 2번째 줄 23자 기준) |
| 테스트·검증 | `test_pr69_hero_3lines.py`(2줄 계약) · `test_quality_editorial_leads.py` · `test_p2_gating_personalization_admin.py` · `verify.py`(2줄·360px) |

**측정 (Chromium 실렌더)**: 360px → 각 줄 `getClientRects().length=1`, h1 높이 47.22px(=2×23.61px), 가로 넘침 0 / 390px → 1줄씩, 51.66px(=2×25.83px), 넘침 0 / 1440px → 1줄씩, 77.81px(=2×38.90px), 넘침 0. 스크린샷 `downloads/claredex-position-diag/hero-360.png`·`hero-390.png`·`hero-1440.png`, 측정 JSON `hero-lines.json`.

### 9. 머지
- PR [#77](https://github.com/kylesung0901-ops/ClareDEX/pull/77) → `live-prod-snapshot` 머지 커밋 `6045de0` (2026-12-06 23:02 KST).
- 후속 PR [#78](https://github.com/kylesung0901-ops/ClareDEX/pull/78) — 계측 경로·접근 로그에서 진단 토큰 제거, 머지 커밋 `9aba771` (23:12 KST).
- 라이브 반영은 VPS 재빌드 뒤다. 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 직후: 첫 화면에 포지션 진단 섹션이 뜨고(오늘 0명이면 건수 숨김), 첫 진단부터 어드민 '방문자' 포지션 퍼널이 채워진다. 월요일 08:00 공시 요약은 새 누적 창(토·일)을 쓴다.

---

## 5회차 6번째 개선 · 2026-12-06 23:45 KST — PR [#79](https://github.com/kylesung0901-ops/ClareDEX/pull/79) (`feat/round5-market-map-keypoint`)

### 0. 배경 — 사용자가 결과 화면을 보고 짚은 3가지

라이브(배포 전 로컬) 결과 화면 캡처를 사용자가 보고, **"위(위험 숫자)와 중간(시장 표)이 따로 놀아 고객 머릿속에 지도가 안 그려지고, 휴대폰 OTP까지 해서 열어볼 FOMO가 없다"**고 지적했다. 요구는 세 가지였다.

1. 무료 **'내 포지션 기준 시장 지도'** 3줄을 위험 숫자와 시장 표 **사이**에 넣는다(내 숫자로 연결, 방향 단정·매매 지시 없이).
2. 잠금 섹션 제목을 **`지금 이 포지션의 핵심포인트`**로 바꾸고 `핵심` 단어를 넣는다(투명 모자이크는 유지).
3. 블러 위 안내를 추상 문구 대신 **내 종목·내 배수·시장 숫자·다가오는 일정을 찍은 예고 3줄**로 바꿔 FOMO를 만든다.

지적 3곳을 직접 표시한 주석 이미지: `downloads/claredex-position-diag/annotated-feedback.png` (PIL로 빨간 점선 밴드·밑줄·말풍선 3개, 원본 캡처 위에 그림. 생성 스크립트 `make_annotation.py`).

### 1. 변경 내용
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| 무료 중간 지도 | **`position_diag.build_market_map`(신규)** · `public_result["market_map"]` | 위험 숫자와 시장 표 사이에 **3줄**(① 오늘 폭 ↔ 내 청산선 ② 쏠림·가격·비용 ③ 지금 내 자리). 모든 문장이 내 입력값·실제 시장값으로만 계산되고, 값이 비면 그 줄을 다른 사실로 바꾸거나 지도 자체를 숨긴다(없는 숫자 0건). 예: `내 40.00배 포지션에서 오늘 24시간 변동폭은 8.85%(59,303,000원~64,915,000원)로, 내 청산선까지 거리 3.05%의 2.9배입니다.` |
| 시장값 확장 | `market_snapshot` · `_long_pct` | 롱 계정 비율(`values.long_pct`, 없으면 `롱/숏` 표시 `70 : 30` 파싱)과 김치프리미엄(`values.kimchi_premium` → 없으면 표 행 값)을 스냅샷에 함께 담는다 |
| 핵심포인트 명칭 | `build_checkpoints` · `public_result["locked"]["title"]` · `index.html` · `position.js` | `지금 이 포지션에서 확인해야 할 체크포인트` → **`지금 이 포지션의 핵심포인트`**. 화면 제목은 `핵심포인트`만 빨간 형광 밑줄(`em`) |
| FOMO 예고 3줄 | **`position_diag.build_checkpoint_teaser`(신규)** · `public_result["locked"]["teaser*"]` · `#posTeaserHead`·`#posTeaserList` | 추상 문구 `상승·하락·횡보 시나리오별 확인 지표…` 삭제. `이 3가지를 모르고 버티면, 숫자가 바뀌는 순간 확인할 기준이 없습니다.` + ① 오늘 변동폭 대비 내 배수가 닿는 위험 가격 3개(청산가 포함) ② 롱 70 : 숏 30 · 김프 +4.02% 구간에서 확인할 지표 2개와 펀딩비 정산 금액 ③ 다음 일정(12/08 22:30 국제무역수지, 12/10 04:00 FOMC) 전 증거금·펀딩비 체크 4개 |
| 화면 렌더 | `public/assets/position.js` · `style.css` | `renderMarketMap`(번호·라벨·문장) · `renderTeaser`(예고 3줄). 지도는 금색 헤어라인 카드, 예고는 번호 배지 목록. 모바일 390px에서 가로 넘침 0px |
| 계측 라벨 | `db.py` | `position_blur_click` → `핵심포인트 잠금 클릭`, `position_unlock` → `포지션 진단 · 핵심포인트 열기`(이벤트 키는 그대로) |
| 자산 버전 | HTML 6개 · `verify.py` · 테스트 3개 | `?v=20261206v65` → `?v=20261206v66` |
| 테스트·검증 | `tests/test_round5_upgrade.py`(+4) · `verify.py`(+4) | 지도 3줄·값 연결·시장 없음 폴백·중복 줄 방지, 예고 3줄이 글 제목을 일정으로 쓰지 않음, 공개 응답에 지도는 있고 본문은 없음, 잠금 제목 `핵심포인트`, HTML에 지도·예고 자리 존재 |

### 2. 보안·준법 (기존 경계 그대로)
- 비가입자 응답에 **`checkpoints` 키 0개 · `scenarios` 키 0개**, 본문 문자열(`청산가 방향`, `청산 거리는`) 0건 — 예고 3줄은 무료 화면에 이미 보이는 숫자와 `calendar.json` 일정만으로 만든다.
- 금지어(`매수·매도·손절·호재·악재·보장·확실·무조건` 등) 생성 문장 전체 0건 — `ensure_compliant`를 지도·예고 문장에 모두 적용.
- 고정 고지 유지(`본 내용은 시장 정보와 일반적인 관점 제공이며…`) · PR #74 휴대폰 OTP 필수 가입 유지 · PR #70 연락처 표시 유지. 이미지·계좌·UID 저장 없음.

### 3. 측정값
| 항목 | 결과 |
|---|---|
| 무료 지도(실데이터) | 3줄 · `8.85% vs 청산선 3.05% = 2.9배` · `롱 70% : 숏 30% · 김프 +4.02% · 펀딩 -0.0056%` · `현재가 63,126,000원 = 오늘 범위의 68% 지점, 저점까지 -6.06% · 고점까지 +2.83%` |
| 예고 3줄(같은 진단) | 3줄 · ① `오늘 변동폭 8.85% 대비 내 40.00배 포지션이 닿는 위험 가격 3개(청산가 61,200,000원 포함)` ② `롱 70 : 숏 30 · 김프 +4.02% 구간에서 확인할 지표 2개와 펀딩비 정산 금액` ③ `다음 미 10월 국제무역수지(12/08 22:30 KST) 전에 확인할 증거금·펀딩비 체크 4개` |
| 잠금 제목 | `지금 이 포지션의 핵심포인트`(화면 `핵심포인트` 빨간 밑줄) · 투명 블러 유지 · 가입 후 같은 3가지가 시나리오 4개 + 리스크 점검 + 일정으로 열림 |
| 회귀 | `pytest` **772 passed**(+4) · `verify.py` **762/762**(+4) |
| 화면 | PC 1440 `pc-map-and-keypoint.png` · 모바일 390 `mobile-map-and-keypoint.png` · 해제 `pc-unlocked.png`·`mobile-unlocked.png` · 가로 넘침 **0px** |

### 4. 머지·배포
- PR [#79](https://github.com/kylesung0901-ops/ClareDEX/pull/79) → `live-prod-snapshot` 머지 커밋 `1d3723a` (2026-12-06 23:36 KST).
- 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 첫 진단 결과에서 위험 숫자 아래 3줄 지도가 보이고, 잠금 제목이 `지금 이 포지션의 핵심포인트`, 블러 위 예고 3줄에 내 숫자가 찍혀 있어야 한다.

## 모바일 업로드 수정 · 2026-12-06 23:58 KST — PR [#80](https://github.com/kylesung0901-ops/ClareDEX/pull/80) (`fe17283`)

### 0. 배경 — 사용자가 폰에서 짚은 것
2026-12-06 23:48, 갤럭시에서 포지션 진단 업로드 박스를 눌렀더니 갤러리 선택창 없이 **삼성 카메라가 바로** 떴다(캡처: `attachments/2026-12-06/IMG_20261206_234815_547-*.jpg`). 사용자 말: "모바일에서 클릭하면 사진을 찍어서 바로 할 수도 있게 하지만 보통 사람들이 화면에 캡쳐해서 이미지를 업로드한단 말이야 모바일에서 이게 안돼 이거 제대로 되게 해 줘".

### 1. 변경 내용
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| 메인 업로드 input | `public/index.html` `#posFile` | `accept="image/jpeg,image/png,image/webp" capture="environment"` → **`capture` 제거**, `accept="image/jpeg,image/png,image/webp,image/*"` |
| 드롭존 문구 | `index.html` · `style.css` | `차트 캡처를 끌어오거나 눌러서 올리기` → **`눌러서 차트 캡처 올리기`** · `JPG · PNG · WEBP · 8MB 이하 · 휴대폰 촬영 가능` → **`갤러리 · 파일 · 카메라에서 고르기`** + **`PC는 끌어다 놓기 · JPG·PNG·WEBP 8MB 이하`**(두 줄 고정) |
| 동의 게이트 | `public/assets/position.js` | 동의 전에 고른 이미지를 버리지 않는다 — `state.pendingFile` 로 잡아 두고 동의 체크(`change`) 순간 그 파일로 분석. 갤러리를 두 번 열지 않는다 |
| 회귀 테스트 | **`tests/test_position_upload_input.py`(신규 8)** | `#posFile`에 `capture` 없음 · `image/*` accept · 파일 input 어디에도 `capture` 없음 · 드롭존 클릭이 그 input을 연다 · `getUserMedia` 0 · 안내 문구 · pending 파일 흐름 |
| verify.py | `verify.py` | 포지션 업로드 검사가 `capture="environment"` **있음**을 요구하던 것을 **"메인 input에 capture 없음"**으로 뒤집음 |
| 자산 버전 | HTML 6개 · `verify.py` · 테스트 3개 | `?v=20261206v66` → **`?v=20261206v67`** |

### 2. 검증
- `pytest` **780 passed**(+8) · `verify.py` **762/762**.
- 모바일 390px(Android UA · touch) Playwright: `#posFile` `capture=null` · 드롭존 클릭 → 파일 선택창(filechooser) 열림 · 스크린샷 선택 → "고른 이미지는 그대로 두었습니다" → 동의 체크 → `/api/position/analyze` 1회 호출 · 확인 폼 표시 · 페이지 오류 0.
- PC 1440 · 모바일 390 가로 넘침 0px. 드롭존 캡처 `browser/claredex-position-upload-mobile.png` · `-pc.png`.

### 3. 머지·배포
- PR [#80](https://github.com/kylesung0901-ops/ClareDEX/pull/80) → `live-prod-snapshot` 머지 커밋 **`fe17283`** (2026-12-06 23:58 KST).
- 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 폰에서 업로드 박스를 누르면 **갤러리 · 파일 · 카메라** 선택창이 뜨고, 스크린샷을 고르면 동의 체크 후 바로 분석돼야 한다. 라이브 확인 값: `assets/position.js?v=20261206v67`.

## 포지션 진단 현물/선물 · 자동시세 · 관점 확인 순서도 · 2026-12-07 00:45 KST — PR [#81](https://github.com/kylesung0901-ops/ClareDEX/pull/81)

### 0. 배경 — 사용자가 보낸 모바일 캡처 3장과 지시
2026-12-07 00:09, 갤럭시 캡처 3장(`attachments/2026-12-07/IMG_20261207_000934_927` · `000934_943` · `000935_228`)과 함께 즉시 구현 지시. 원문 요지: "이미지 업로드 했으면, 이미지 업로드 완료라고 표시를 해줘 … 현재가격은 시세를 알잖아 … 현물이면 레버리지를 물어볼필요가 없고 선물이면 레버리지만 물어보면 되지 현물 선물 로도 분류해서 클릭해서 결과값 나오게 해 줘 … 가입안한사람들은 핵심 포인트를 그 내용을 더 잘 만들어서 내용을 더 길게해서 모자이크 처리해주고 순서도 … 그것도 궁금하게 만들게 모자이크 처리 … 중요한것은 인증번호 받아서 핸드폰번호로 가입하게 만드는게 그게 가장 중요해 소구점=결핍 포인트".
추가 지시: ① 올린 사진이 선물(레버리지·롱숏·청산가)이면 자동으로 선물로 분류해 그대로 동작 ② 현물/선물 토글은 사진 업로드·직접 입력보다 먼저 ③ 진단 카운터는 "실제 누적 합계, 10건 이상일 때만" (3안) — **가짜·랜덤 숫자 금지**.

### 1. 변경 내용
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| 업로드 완료 | `index.html` `#posUploadStatus` · `position.js` `showUploadStatus` · `style.css` | 파일 선택 즉시 드롭존 안에 `✓ 이미지 업로드 완료` · 파일명 · 용량 · 썸네일. 동의 전 `아래 동의 체크박스를 누르면 바로 분석합니다`(빨간 굵게), 체크 후 `동의 확인됨 — 이 이미지로 바로 분석합니다`. 드롭존 `다른 이미지로 바꾸려면 누르세요` |
| 현물/선물 토글 | `index.html` `#posTypeBar` · `position.js` `setMarket` · `style.css` | `.pos-card` 맨 위, 업로드 박스·`직접 입력` 버튼보다 앞. `선물(레버리지)`/`현물` · 결과 화면에서는 숨김 |
| 현물 입력 | `index.html` `data-market="spot"`(보유 수량·투자금) · `position.js` | 현물이면 포지션·레버리지·청산가·증거금·미실현 손익 숨김(disabled). `진입가`→`매수 평균가`, 현재가·수량·투자금만. 제출 버튼 `수익률·자리 확인` |
| 현물 계산 | `position_diag.compute_risk` | `market_type=spot`: 실효 레버리지 **1.00배**, `liq=None`, 청산 거리 없음, 수익률=(현재가−평균단가)/평균단가, 명목=수량×평단 또는 투자금, 평가금액=수량×현재가, `range_position_pct`(24h 밴드 내 위치) |
| 현물 문장 | `_build_spot_market_map` · `_build_spot_checkpoints` · `build_checkpoint_teaser`(현물 분기) | 청산 대신 ① 오늘 범위 안 자리 ② 평균단가 대비 ③ 김프·선물 수급(참고). 체크리스트 `평균단가 출처 · 수수료·거래세 · 밴드 위치 · 김프` |
| 사진 자동 분류 | `VISION_PROMPT` · `clean_extraction` · `normalize_market_type` | 프롬프트에 `market_type`(spot/futures) + 판단 근거(레버리지>1·롱숏·Liq. Price·Futures/Perp/Cross/Isolated → futures). 현물이면 읽힌 레버리지·청산가·롱숏·증거금은 버림 |
| 즉시 계산 | `position_diag.ready_for_analysis` · `missing_fields` · `server._handle_position_analyze` · `position.js autoSubmit` | symbol·current + (선물: leverage|margin / 현물: entry)면 `ready=true` → 실시간 시세 확인 후 확인 버튼 없이 바로 분석. 결과 위 `차트에서 바로 — 값 수정` |
| 현재가 자동 | **`GET /api/market/quote`(신규)** · `position_diag.quote_price` · `position.js fetchQuote` | 업비트/빗썸=KRW, 바이낸스/OKX/바이비트=USDT. 거래소 API 실패 시 순차 대체(OKX·Bybit·Binance.US), 그래도 실패하면 `/api/market` 캐시 환산(`converted` 표시). 5초 캐시 · 사용자가 고친 값은 덮지 않음 · `시세로 채우기` |
| 순서도 | **`position_diag.build_flowchart`(신규)** · `server`(member 한정) · `position.js renderFlowchart` | 01 현재 위치·변동폭 → 02 수급·비용 → 03 다음 일정·지표 → 04 상승·하락 분기(포지션 방향에 맞춰 청산 거리 증감 정확 표기). 현물/선물 맞춤, 실제 값 인용, 금지어 필터 통과 |
| 모자이크 확장 | `index.html #posLockedBody` · `.pos-blur-flow` · `style.css` | 더미 12블록(최대 470px)으로 확장. 하단에 4단계 순서도 미리보기(라벨·회색 자리표시)를 가입 후 열릴 구조로 노출 |
| CTA | `public_result.locked.cta` · `index.html` `#posUnlockCta` | `휴대폰 인증(10초)으로 핵심포인트 · 순서도 열기 →` + `번호 + 인증번호 6자리면 끝 — 이메일·비밀번호 없이` (PR #74 OTP 가입) |
| 누적 카운터 | `db.position_total_count` · `bump_position_total` · `server.build_home_preload` · `_ssr_position_count` · `/api/position/today` · `position.js showCount` | `site_settings.position_diag_total` 실제 +1(7일 행 삭제와 무관). **10건 미만 배지 숨김**, 10건 이상 `누적 N건 진단 완료`. 난수·가짜 증가 0 |
| 공유 카드 | `render_share_card` | 배지 `BTC · 현물` / `BTC · 선물 롱` 구분. 현물은 청산가 대신 평균단가 대비·24h 변동폭·밴드 내 위치 |
| 자산 버전 | HTML 6개 · `verify.py` · 테스트 3개 | `?v=20261206v67` → **`?v=20261207v68`** |
| 테스트 | **`tests/test_pr81_position_spot_flow.py`(신규 33)** · `test_round5_upgrade`(2) · `test_position_upload_input`(1) | 시장 분류·현물 계산·현물 문장·순서도 4단계/분기/금지어·비로그인 0바이트·시세 캐시/환산/실패·누적 10건 기준·UI 계약 |

### 2. 보안·준법 (기존 경계 유지)
- 비가입자 응답에 `checkpoints`·`flowchart` **키 자체 없음**(0바이트) — 테스트·verify에서 두 시장 모두 확인. 로그인 세션에만 본문.
- 순서도·현물 문장 전체 `ensure_compliant` 통과: 매수·매도·손절·물타기·확실·보장 0건. 분기 문장은 "상승/하락 시 청산 거리가 늘어나는/줄어드는 방향"으로만 서술.
- 시세 API는 종목·거래소만 받고 개인정보를 저장하지 않는다(5초 캐시 키: 종목|거래소|시장).
- 누적 카운터는 실제 저장 성공 횟수만. 테스트에서 "10건 미만 → 배지 없음 / 10건 → 누적 10건 / 행 삭제 후에도 12건 유지" 확인.
- 이미지 원본 즉시 파기 · 계좌/UID/잔고 미저장 유지. PR #74 OTP 필수 가입·PR #70 연락처 표시 유지.

### 3. 측정값
| 항목 | 결과 |
|---|---|
| 회귀 | `pytest` **813 passed**(+33) · `verify.py` **768/768** |
| 업로드 배지(실렌더) | `✓ 이미지 업로드 완료` · `v68-chart-sample.png · 11KB` · `아래 동의 체크박스를 누르면 바로 분석합니다` · 썸네일 표시 |
| 토글 위치 | `#posTypeBar` 하단 ≤ `#posDrop` 상단 (사진·직접 입력보다 먼저) |
| 현물 폼 자동 현재가 | 업비트 BTC `64,010,000원 · 12/07 00:31 KST 자동 입력` · `자동` 배지 · 제목 `포지션 값을 입력해 주세요` |
| 현물 결과 | `BTC 현물 · 수익률과 지금 자리` · 평균단가 대비 `-8.71%` · 밴드 내 `82%` · 실효 레버리지 `1.00배` · 청산 위험 `없음` |
| 잠금 화면 | 본문 높이 **470px** · 순서도 미리보기 4단계(가시) · CTA 2줄로 줄바꿈, 가로 넘침 **0px** |
| 로그인 해제 | 순서도 `4단계` · 분기 `2개` · `BTC 선물 롱 · 지금 숫자로 만든 4단계` / 현물 `BTC 현물 · …` |
| 누적 배지 | 로컬 실제 누적 5건 → **배지 숨김**(10건 미만). 테스트로 10건 표시·행 삭제 후 유지 확인 |
| 선물 자동 분류 E2E | 추출 응답(레버리지 10·롱·청산가 61,200,000원·진입 68,000,000원) 주입 → 토글 `선물` 자동 선택 · 폼 값 채움 · **확인 버튼 없이** `BTC 선물 롱 · 위험 숫자` 결과 · `차트에서 바로` 안내 · 현재가는 실시간 46,763 USDT로 갱신 |
| 화면 | `downloads/claredex-position-diag/v68-pc-upload-complete.png` · `v68-mobile-upload-complete.png` · `v68-pc-spot-form-autoprice.png` · `v68-pc-spot-result.png` · `v68-mobile-futures-locked-flowchart.png` · `v68-mobile-futures-result.png` · `v68-mobile-unlocked-flowchart.png` · `v68-mobile-unlocked-spot-flowchart.png` · `v68-pc-unlocked-flowchart.png` |

### 4. 머지·배포
- PR [#81](https://github.com/kylesung0901-ops/ClareDEX/pull/81) → `live-prod-snapshot` 머지 커밋 **`7ba26af`** (2026-12-07 00:38 KST). Vercel 체크 2건은 배포 횟수 제한(`build-rate-limit`)으로 실패했고 코드 검증과 무관하다.
- 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 확인 값: `assets/position.js?v=20261207v68` · 입력 영역 맨 위 `선물(레버리지)/현물` 토글 · 사진 선택 즉시 `이미지 업로드 완료` · 현물 선택 시 레버리지·청산가 숨김·현재가 자동 · 비가입자 잠금은 470px 모자이크 + 4단계 순서도 미리보기 + `휴대폰 인증(10초)…` CTA · 로그인 세션에서 순서도 4단계·분기 2개.

## 텔레그램 면책 문구 제거 · 2026-12-07 11:15 KST — PR [#82](https://github.com/kylesung0901-ops/ClareDEX/pull/82)

### 1. 요청
> "그냥 그대로 해당 코인 및 경제 관려된것만 브리핑하면 돼 / 왜 밑에 불필요하게 클레어덱스는 유사투자자문업자로 정식 금융투자업자가아니다 이런말 쓰지마 / 그냥 해당 속보에 대한 이미지와 해당 사실에 대한 글만 올려주면 돼"

텔레그램으로 나가는 글(채널 속보·회원 1:1 알림·아침 브리핑) 하단에 붙던 3종 고지 한 줄을 없앤다. 화면(웹) 고지는 건드리지 않는다.

### 2. 변경
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| 채널 속보·인사이트 캡션 | `sns_autopilot.py` `publish_telegram` | 본문 + `\n\n` + `TELEGRAM_NOTICE` → **본문 그대로**(sendPhoto 캡션·sendMessage 동일) |
| 회원 1:1 봇 알림 | `telegram_alerts.py` `send_message` | 본문 + 3종 고지 → **본문 그대로** |
| 아침 브리핑 DM | `telegram_alerts.py` `_briefing_text` | 하단 ` · `.join(`LEGAL_NOTICES`) 줄 삭제(개인 브리핑·공통 브리핑 두 갈래 모두) |
| 상수 | `config.py` | `TELEGRAM_NOTICE` 삭제 — 텔레그램 전용 값이었고 다른 사용처 0곳 |

### 3. 그대로 둔 것
- 웹 푸터 3종 고지: `public/index.html`·`public/signup.html`·`public/briefing.html`, 글 상세 `server.POST_COMPLIANCE` — 컴플라이언스 점검기(`p2.scan_text`·`verify.py`) 기준 유지.
- 네이버 초안(`naver_drafts.py`)의 3종 고지.
- 텔레그램 브리핑의 짧은 한 줄 `개별 투자 상담 불가 · 과거 사례는 미래를 예측하지 않습니다.`
- 이미 발행된 채널 메시지의 과거 문구(수정·삭제하지 않음).

### 4. 검증
| 항목 | 결과 |
|---|---|
| `python3 -m pytest -q` | **790 passed**, 9 failed / 14 skipped — 실패 9건은 변경 전 `live-prod-snapshot`(stash 후 동일 실행)과 **동일**(`test_naver_publish` 7건 playwright 미설치 · `test_p0_compliance_perf::HttpGzipTest` · `test_pwa_install` 1건 서버 404) |
| `python3 verify.py` | **691/712** — 실패 21건도 변경 전과 동일(수집 글 0건 빈 DB · node 미설치) |
| 변경 테스트 | `test_sns_autopilot`(캡션 == 본문) · `test_insights_collector`(캡션에 `유사투자자문업자` 없음) · `test_p2b_briefing_stats_recap_bot`(브리핑에 `유사투자자문업자`·`신고번호` 없음) |
| 실발송 페이로드 | 채널 `sendPhoto.caption`·봇 `sendMessage.text` 모두 본문 그대로(고지 0건), 아침 브리핑 텍스트도 0건 |

### 5. 머지·배포
- PR [#82](https://github.com/kylesung0901-ops/ClareDEX/pull/82) → `live-prod-snapshot` 머지 커밋 **`28fec84`** (2026-12-07 11:15 KST). Vercel 체크 2건 + Preview Comments 통과.
- 배포는 VPS 수동: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 확인 값: 다음 급속보의 텔레그램 캡션 끝에 `유사투자자문업자` 문구가 없고, 사진+사실 글만 보이면 반영 완료.

## 공식 원형 로고 · 메신저 공유 OG 이미지 · 2026-12-09 KST — v82 · PR [#104](https://github.com/kylesung0901-ops/ClareDEX/pull/104)

### 1. 요청
> 첨부한 공식 로고(검정 배경 · 흰 원형 테두리 · 화살표 · `CLARE DEX`)를 **원형으로 크롭**해 사이트 로고로 쓰고, 카카오톡·텔레그램 공유 이미지도 새 로고로 바꿔 달라. (추가 확인) "밑에 하단 푸터도 그렇게 해주고" — 푸터의 노란 마름모도 헤더와 같은 원형 로고로.

### 2. 변경
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| 원형 투명 로고 | `public/assets/logo-circle.png` (신규) | 512×512 RGBA. 원본 1024² 에서 중심·반지름 자동 감지(중심 512,509.5 · r 469.5) → 4× 슈퍼샘플 + 프리멀티플라이드 리샘플. 흰 테두리 바깥만 alpha=0, 2% 여백 |
| 공유 카드 | `public/assets/og-claredex.png` (신규) | 1200×630 딥 네이비 그라데이션 + 중앙 원형 로고(404px) + 하단 `CLAREDEX.COM`. 위·아래 100px 여백으로 카카오 2:1 크롭에서도 잘리지 않음 |
| 옛 경로 | `public/images/og-claredex.png` | 같은 그림으로 교체 — 이미 캐시된 공유 링크도 새 로고가 뜨게 |
| 파비콘·PWA | `public/favicon.ico`(신규) · `public/icons/*.png` | 16/32/48/64 ICO, 192·512 any(로고 82%), 192·512 maskable(66%), apple-touch 180(84%) — 모두 원형 로고 기준 재생성 |
| 헤더·푸터 | `index` · `signup` · `briefing` · `post` · `terms` · `privacy` | `<span class="brand-mark">`(노란 마름모 9px) → `<img class="brand-mark" src="/assets/logo-circle.png?v=20261209v82">` 28px(모바일 26 · 가입 다크 헤더 30 · 푸터 24) `border-radius:50%`. 페이지당 헤더·푸터 2곳 |
| 어드민 | `admin/index.html` · `admin/console.html` · `admin.css` | `.login-mark` 13px 마름모 → 30px 원형 로고, `.side-mark` 11px → 26px. 어드민 `<head>` 파비콘 추가 |
| 오프라인 | `offline.html` | 네이비 사각 + 금색 마름모 → 원형 로고 24px |
| 정렬 | `assets/style.css` | `.footer-top` `align-items: baseline → center` (24px 로고가 문장과 같은 선상) |
| 파비콘 링크 | 6개 페이지 `<head>` | 인라인 SVG 마름모 → `/favicon.ico` + `/assets/logo-circle.png?v=…` |
| 서버 | `server.py` | `/favicon.ico` 404 → `public/favicon.ico` 서빙. 글 상세 기본 OG `/images/…` → `/assets/og-claredex.png?v=20261209v82`. JSON-LD `author`·`publisher` 에 `logo`(ImageObject 512×512) |
| 공유 메타 | 6개 페이지 | `og:image`·`twitter:image` 새 URL + `og:image:type/width/height`. **briefing·terms·privacy 는 og:image·twitter 카드가 아예 없어 신규 추가** |
| SW 캐시 | `public/sw.js` | `claredex-shell-v58` → `v82` — 설치된 PWA 가 옛 아이콘을 계속 쓰지 않게 |
| 에셋 버전 | HTML 8 · admin 2 · `verify.py` · 테스트 19 | `?v=20261209v81` → **`?v=20261209v82`** |
| 테스트 | `tests/test_v82_logo_og.py` (신규 18) | 투명 모서리(alpha=0)·원 면적 0.70~0.75·흰 테두리/검은 원판 · OG 1200×630·어두운 배경·중앙 로고 · 6페이지 헤더/푸터/OG/파비콘 · 어드민 · PWA 아이콘 · 실서버 200(로고·OG·파비콘) |
| 도구 | `tools/build_logo_v82.py` · `tools/shoot_v82_logo.py` | 원본 → 에셋 재생성기(중심·반지름 자동 감지) · 헤더/푸터 캡처기 |

### 3. 검증
| 항목 | 결과 |
|---|---|
| `python3 -m pytest -q` | **1,143 passed** · 24 skipped · 2 failed — 실패 2건은 변경 전과 동일한 환경 문제(빈 DB: `/api/posts` 0건 · `/p/1` 404) |
| `python3 -m pytest tests/security/ -q` | **35 passed** |
| `python3 verify.py` | **808/828** — 실패 20건 전부 빈 DB(수집 글 0건) 기존 항목. `GET /assets/og-claredex.png → 200 image/png 91KB` · `OG 이미지 1200×630` · 아이콘 5종 200 · 매니페스트 any/maskable PASS |
| `tests/test_v82_logo_og.py` | **18 passed** |
| 투명 모서리 | (0,0)·(511,0)·(0,511)·(511,511)·변 중앙 alpha=0, 원 면적 0.724 |
| 실서버 | `/assets/logo-circle.png?v=20261209v82` 200 · `/assets/og-claredex.png?v=20261209v82` 200 1200×630 · `/favicon.ico` 200 |
| 가로 넘침 | 320·360·390·768px × 5화면 `scrollWidth == innerWidth`, 로고 26/28/30px · `border-radius 50%` |
| 화면 | `downloads/claredex-v82/` — `header-index-desktop.png` · `header-signup-desktop.png` · `header-index-mobile.png` · `header-signup-mobile.png` · `footer-index-desktop.png` · `footer-index-mobile.png` · `footer-logo.png` · `footer-logo-index-desktop.png` · `footer-logo-signup-desktop.png` · `admin-login-desktop.png` · `offline-page.png` · `logo-circle.png` · `og-claredex.png` · `assets-preview.png` |

### 4. 머지·배포
- PR [#104](https://github.com/kylesung0901-ops/ClareDEX/pull/104) → `live-prod-snapshot` 머지 커밋 **`6dac675`** (2026-12-09 KST). Vercel 체크 2건은 배포 횟수 제한(`build-rate-limit`)으로 실패 — 코드 검증과 무관.
- 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 확인 값: 헤더·푸터 로고가 원형(검은 원판 + 흰 테두리) · `https://www.claredex.com/assets/og-claredex.png?v=20261209v82` 200 · 카카오·텔레그램 미리보기에 새 카드(카카오는 [OG 캐시 삭제](https://developers.kakao.com/tool/clear/og) 후).

## 메타 광고 10종 맞춤 랜딩 · 실물 증거 3종 · 홈 확인 포인트 게이트 · 2026-12-09 KST — v83 · PR [#105](https://github.com/kylesung0901-ops/ClareDEX/pull/105)

### 1. 요청
> 라이브 `/`와 `/signup.html` 역설계 진단 결과 4가지 — ① 광고 10종 맞춤 랜딩 ② 먼저 납득시키고 번호 받는 실물 맛보기 ③ 홈 가입 유도형 게이트 ④ 검증·스크린샷·PR — **"이거 4개 다 진행해 줘"**.
> 광고는 `utm_campaign=deficiency_v2`, `utm_content={{ad.name}}` 의 10종(`01_정보지체_원문먼저` ~ `10_체크리스트_3단계`)이 `활동 중`.

### 2. 변경
| 영역 | 파일 | 전 → 후 |
|---|---|---|
| 광고 맞춤 랜딩 | `public/signup.html` | `AD_LANDINGS` 10종 + `utm_content`·`utm_term` 부분 매칭. 배지·헤드라인(두 줄 span)·서브카피가 광고별로 바뀌고, 약속에 맞는 맛보기 카드(`live`·`ebook`·`case`)에 금색 포커스. 모르는 값·포지션/글/파생지표 유입은 기존 문구 유지. `view_ad_landing` 계측 |
| 실물 증거 ① 전자책 | `public/signup.html` · `style.css` | 「실전 매매 바로 적용 매매법」 **1장 핵심 발췌** — 앞 2줄 선명(`희석률·납입일·전환가액`), 핵심 수치 3줄 `blur(3.2px)` + `🔒 10초 인증 후 1~3장 전체 열람` 배지 |
| 실물 증거 ② 과거 사례 | `public/signup.html` | 최근 공시(`/api/posts?limit=1` 실측 제목) 아래 `발표일 종가 대비 1일 •••% · 3일 •••%` 구조 + `번호 인증 후 바로 열기`. 숫자는 블러만, 지어내지 않음 |
| 실물 증거 ③ 신뢰 바 | `public/signup.html` | `/api/stats` 오늘 확인 건수 · `/api/latency` 발표→게시 중앙값 · `SOLAPI 본인인증` 한 줄. API 실패/0건이면 `포착 중`·`실측 공개`로 폴백(허수 0) |
| 홈 확인 포인트 게이트 | `public/index.html` · `server.py` | 비로그인: `확인 포인트` 첫 낱말 1~2개(≤12자)만 보이고 나머지는 `blur(4.2px)`, `10초 번호 인증으로 원문 확인 포인트 열기 →`(`/signup.html?from=home_checkpoint`). 회원(`isMember`·서버 쿠키 tier)은 100% 선명. 피드 카드·상세 모달 모두 같은 규칙. **첫 HTML(SSR)에도 같은 게이트**를 넣어 잠깐 선명하게 보이는 플래시 제거 |
| 홈 히어로 이탈 차단 | `public/index.html` | `텔레그램 실시간 속보` 버튼 제거 → `내 종목 알림 켜기 · 10초 무료` 하나로 집중. 푸터 텔레그램 링크는 유지 |
| 포지션 진단 게이트 | `public/index.html` · `position_diag.py` | CTA `휴대폰 인증(10초)으로 내 포지션 진단 전체 열기`, 안내 `핵심 요약은 위에 무료 · 세부 체크리스트·순서도는 인증 후`. 무료 위험 숫자·티저 3줄은 그대로, 세부 핵심포인트·체크리스트는 잠금 |
| 홈 SSR 복구(발견) | `server.py` · `card.py` | v1 정보 카드(`numbers: {items:[…]}`)가 최근 글에 섞이면 `_public_card_slim`·`card._card_texts` 가 `TypeError/AttributeError` 로 죽어 **홈 SSR 전체가 정적 HTML 폴백**되던 문제 수정. 두 스키마(목록/`items`) 모두 처리, `locked_count` 보존 |
| 에셋 버전 | HTML 8 · admin 2 · `server.py` · `verify.py` · 테스트 18 | `?v=20261209v82` → **`?v=20261209v83`** |
| 테스트 | `tests/test_v83_conversion_upgrade.py` (신규 13) | 10종 UTM 헤드라인 전환·390px 3줄 이내·가로 넘침 0 · 증거 3종/blur 계약 · 홈 guest 잠금 vs 회원 해제 · 상세 모달 · 히어로 텔레그램 제거 · v81 동의·v82 로고/OG 유지 · `utm_content` 저장 · 동의 없이 가입 400 |
| 기존 테스트 정리 | `test_g2_p2a…`·`test_growth_preload_cta`·`test_pr51_readability`·`test_pr81…`·`test_pwa_install` | 히어로 CTA 4종 → 가입 1종, 포지션 CTA 문구, 404 글 건너뛰기(빈 DB) 계약으로 갱신 |

### 3. 검증
| 항목 | 결과 |
|---|---|
| `python3 -m pytest -q` (4묶음 실행) | **1,145 passed · 2 skipped · 74 subtests** — 실패 0 |
| `python3 -m pytest tests/security/ -q` | **35 passed** |
| `python3 verify.py` | **915/921** — 남은 6건은 로컬 검증 DB에 라이브 글 30건을 넣어 생긴 데이터 항목(썸네일·초안 0·`macro` 0건·8건 해시). 코드 검사·가입·결제·보안·SSR 911→915 통과 |
| `tests/test_v83_conversion_upgrade.py` | **13 passed · 12 subtests** |
| 가로 넘침 | 390×844 · 1280×800 × UTM 10종 `scrollWidth == innerWidth` (0건), 모바일 헤드라인 높이 ≤92px(2~3줄) |
| 첫 화면 | 390×844: `#phone` y≈614 · `#sendSmsBtn` y≈685(둘 다 화면 안) · 동의 줄 하단 노출. 1280×800: `#phone` y≈702 · 버튼 y≈702 |
| 실측 값 | 로컬: `오늘 32건 원문 포착 · 발표→게시 4.8분 · SOLAPI 본인인증` (라이브 `/api/stats` 70건 · `/api/latency` 4.8분과 같은 소스) |
| 화면 | `downloads/claredex-v83/` — `signup-utm07-mobile.png` · `signup-preview-mobile.png` · `home-gate-mobile.png` · `home-hero-desktop.png` (+ `default-mobile/desktop`, `utm07-desktop`, `home-detail-guest/member-mobile`) |

### 4. 머지·배포
- PR [#105](https://github.com/kylesung0901-ops/ClareDEX/pull/105) → `live-prod-snapshot` 머지 커밋 **`963c1cf`** (2026-12-09 18:30 KST).
- 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 확인 값: `https://www.claredex.com/signup.html?utm_content=07_%EC%9C%A0%EC%83%81%EC%A6%9D%EC%9E%90_CB%EA%B3%B5%EC%8B%9C%EC%95%8C%EB%A6%BC` 첫 줄이 `DART 접수 순간 내 폰으로` · 홈 상단에 텔레그램 버튼 없음 · 비로그인 홈 카드 `확인 포인트`가 블러.

## 개발 지표·외부 출처 고객 화면 제거 v84 — 홈 `공개 속도 실측 · Latency Ledger` 삭제 · 가입 신뢰 바 고객 문구 — 2026-12-09 KST — PR [#106](https://github.com/kylesung0901-ops/ClareDEX/pull/106)

### 1. 요청
> 홈 하단 `공개 속도 실측 · Latency Ledger` 캡처(`5.7분` · `금감원 DART 5.8분` · `업비트 5.6분`)를 가리키며 — "이런건 개발쪽인데 고객들한테 이런부분을 보여줄 필요가 있어? 출저까지 보이잖아 / 클레어덱스에서 모든게 다 해결되어야 되는데".

### 2. 변경
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| 홈 실측 위젯 | `public/index.html` | `<section class="latency" id="latency">` + 제목 `공개 속도 실측 · Latency Ledger` + 출처별 행 **삭제**. 광장 → 공식 일정이 52px 간격으로 바로 이어진다 |
| 홈 위젯 JS | `public/index.html` | `fmtMinutes`·`renderLatency`·`loadLatency`(`/api/latency` fetch)·`watchLatencyView` 제거 |
| 홈 SSR·preload | `server.py` | `_ssr_latency`·`_minutes_label`·`blocks["latency"]` 제거. `build_home_preload` 의 `db.latency_ledger()` 호출·`"latency"` 필드 제거 → 외부 출처 이름이 preload JSON 으로도 나가지 않고 홈 렌더 DB 조회 1회 감소 |
| 스타일 | `public/assets/style.css` | `.latency*` 규칙 4블록 제거(`.latency-sub` → `.deriv-sub` 정리) |
| API 유지 | `server.py` | `GET /api/latency` 는 그대로(모니터링·검증용). `window`=20 · `sample` · `median_minutes` · `sources` · `rows` 계약 불변, docstring·주석에 "내부 실측 · 고객 화면 비노출" 명시 |
| 가입 신뢰 바 | `public/signup.html` | `발표→게시 N분`·`SOLAPI 본인인증` → `오늘 N건 공식 원문 실시간 포착` · `10초 휴대폰 간편 인증`. `/api/latency` fetch 제거(로딩 1회 감소), `/api/stats` 만 사용. 0건·실패면 `오늘 공식 원문 실시간 포착 중` |
| 에셋 버전 | HTML 7 · admin 2 · `server.py` · `verify.py` · 테스트 18 | `?v=20261209v83` → **`?v=20261209v84`** |
| 테스트 | `tests/test_v84_hide_dev_metrics.py` (신규 9) | 정적 마크업·스타일·SSR·preload·서버 응답·브라우저 화면(390×844·1280×900)에서 `Latency Ledger`·`공개 속도 실측`·`실측 중앙값`·`발표→게시`·`SOLAPI` 0건, `/api/latency` 200·`window`=20 유지, 홈·가입 캡처 |
| 기존 테스트 정리 | `test_p1_permalink_backfill_latency` · `test_v83_conversion_upgrade` · `test_pr51_readability` · `test_pr53_wording` | 홈 위젯 노출 → 비노출+API 유지 계약, 신뢰 바 고객 문구 계약, 메인 섹션 9→8개, `pr-v83.md` 금지어 1건 정리 |
| 자체 검증 | `verify.py` | `id="latency"`·`공개 속도 실측` 홈 부재 확인으로 뒤집고 `.latency-body` 스타일 부재 추가. `/api/latency` 검사는 유지 |

### 3. 검증
| 항목 | 결과 |
|---|---|
| `python3 -m pytest -q` (6묶음, 58파일) | **1,131 passed · 26 skipped · 86 subtests** — 남은 1건은 샌드박스 DB 공개 글 0건(`/api/posts` 빈 배열)으로 원본 코드에서도 동일 실패 |
| `python3 -m pytest tests/security/ -q` | **35 passed** |
| `tests/test_v84_hide_dev_metrics.py` | **9 passed** |
| `python3 verify.py` | **809/829** — 실패 20건 전부 빈 DB. PASS: `GET /api/latency: 최근 20건 … 표본 0건` · `메인: 공개 속도 실측(개발 지표·외부 출처) 미노출` · `스타일: … (v84: 실측 위젯 스타일 제거)` |
| 홈 흐름 | 390×844: `#plaza` 하단 → `#calendar` 상단 간격 **52px**, 잔여 여백 0 |
| 가입 신뢰 바(실서버) | `오늘 공식 원문 실시간 포착 중 · 10초 휴대폰 간편 인증` — `SOLAPI`·`발표→게시` 0건 |
| 화면 | `downloads/claredex-v84/` — `home-mobile-full.png` · `home-mobile-plaza-to-calendar.png` · `home-desktop-plaza-to-calendar.png` · `home-desktop-first-screen.png` · `signup-mobile-first-screen.png` · `signup-mobile-full.png` · `signup-desktop-first-screen.png` · `home-main-desktop.png` |

### 4. 머지·배포
- PR [#106](https://github.com/kylesung0901-ops/ClareDEX/pull/106) → `live-prod-snapshot` 머지 커밋 **`d02044d`** (2026-12-09 18:55 KST). 커밋 `55df613`.
- 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 확인 값: 홈에 `공개 속도 실측`·`Latency Ledger`·출처별 `5.x분` 행 없음 · 가입 신뢰 바가 `오늘 N건 공식 원문 실시간 포착 · 10초 휴대폰 간편 인증` · `/api/latency` 200 유지.

## 가입 동의 줄 카드 하단 이동 · 번호 입력 자동 체크 · 6자리 자동 확인 v85 — 2026-12-09 KST — PR [#107](https://github.com/kylesung0901-ops/ClareDEX/pull/107)

### 1. 요청
> 가입 카드 캡처(`STEP 1 · 10초` · 동의 박스 · `가입하면 이용약관과 개인정보처리방침에 동의한 것으로 봅니다.` · `앱 설치 없이 웹 푸시로…`)를 보내며 —
> "전자책 발송 및 핵심 안내 수신 동의 필수 [보기] 이 버튼 첨부한 해당 박스 가장 밑에 넣게 해 줘 / 이 글자가 해당 강조하는 박스는 없어도 되고 / `앱 설치 없이 웹 푸시로 받으며…` 위 글자 문구처럼 글자크기를 똑같이 해 주고 / 이 해당 글자 바로 밑에 … 이 문구가 있으면 돼 / 그리고 `가입하면 이용약관과 개인정보처리방침에 동의한 것으로 봅니다.` 이 문구는 삭제해줘 어차피 사업자 하단 푸터에 클릭하는 버튼 있잖아 중복으로 여기에 넣지마 / 그리고 인증번호 받기에 번호 누르면 번호가 들어가는 순간 … 자동으로 클릭하게 해 줘 / 그리고 인증번호 받고 바로 가입하게끔 마무리해 줘"

### 2. 변경
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| 동의 줄 위치 | `public/signup.html` | 인증번호 칸 아래(번호·인증번호 사이) → **가입 카드 맨 아래**. `앱 설치 없이 웹 푸시로 받으며…` 문단 **바로 밑**에 `#marketingConsentRow` |
| 동의 줄 스타일 | `public/assets/style.css` | `border`+`background` 강조 박스 → **없음**(`consent-plain`: `background: none; border: 0; padding: 0`). 글자 크기는 `.auth-fine`(푸시 안내)과 같은 **11px** |
| 장황한 부연 줄 | `public/signup.html` · `style.css` | `#consentWhy`("전자책 무료 발송 · S등급 급변 요약 · 맞춤 안내를 위해 필요하며…") **삭제**. 상세는 `[보기]` 모달 그대로 |
| 중복 약관 줄 | `public/signup.html` | `가입하면 이용약관과 개인정보처리방침에 동의한 것으로 봅니다.` **삭제**(푸터·모달과 중복). 약관·방침 링크는 푸터·모달에 유지 |
| 자동 체크 | `public/signup.html` JS | `#phone` input·blur 마다 `maybeAutoCheckConsent()` — 번호가 3자리(`010`) 들어오면 `#marketing` 자동 체크(금색 체크 펄스 1회). 사용자가 직접 해제하면 `consentOptOut` 으로 **되살리지 않음**. `[보기]` 모달의 `동의하고 닫기` 는 해제 상태를 푼다. `인증번호 받기` 직전 한 번 더 확인(브라우저 자동완성 대비) |
| 자동 확인 | `public/signup.html` JS | `#smsCode` input 에서 숫자만 6자리로 정리, 6자리가 차면 **0.35초 뒤 `#verifySmsBtn` 클릭** → 기존 인증 리스너가 그대로 `doSignup()` 실행. 같은 값 재전송 방지(`smsAutoCode`), 지우면 초기화. Enter 로도 즉시 확인 |
| 기존 가드 | `public/signup.html` | v81 `marketingOk()`·`requireMarketingConsent()` 가드 **유지** — 손으로 끈 사람은 여전히 문자 발송·가입이 막힌다 |
| 에셋 버전 | HTML 9 · admin 2 · `server.py` · `verify.py` · 테스트 18 | `?v=20261209v84` → **`?v=20261209v85`** |
| 테스트 | `tests/test_v85_signup_ux.py` (신규 11) | 카드 맨 아래 위치(푸시 문단 바로 밑, 그 사이 요소 0)·강조 박스 없음(computed `background`·`border`·`box-shadow`)·글자 크기 11px 일치·부연 줄/약관 줄 삭제·자동 체크·수동 해제 존중·6자리 자동 확인(확인 버튼 클릭 없이 가입 완료)·모바일 390×844·데스크톱 1280×860 |
| 기존 테스트 정리 | `test_v81_marketing_required` · `test_v78_legal_footer` · `test_v70_locked_rewards` | 동의 전 차단 → **자동 체크 후 진행·수동 해제 시 차단** 계약으로 갱신, 약관 고지 줄 → 삭제+푸터·모달 링크 계약, `consent-why` → `consent-plain` 계약 |
| 자체 검증 | `verify.py` | `consent-plain` 위치·`consent-why` 부재·중복 약관 줄 삭제 확인으로 뒤집음 |

### 3. 검증
| 항목 | 결과 |
|---|---|
| `python3 -m pytest` (59파일, 6묶음) | **1,177 passed · 24 skipped · 1 failed** — 실패 1건은 샌드박스 DB 공개 글 0건(`/api/posts` 빈 배열)으로 v84와 동일한 환경 조건 |
| `python3 -m pytest tests/security/ -q` | **35 passed** |
| `tests/test_v85_signup_ux.py` | **11 passed** |
| `python3 verify.py` | **809/829** (v84와 동일) — v85 항목 PASS: `가입 화면: 수신 동의 줄(강조 박스 없는 카드 하단)` · `v85 가입 화면: 중복 약관 동의 줄 삭제` · `v85 가입 화면: 동의 ‘필수’ 표시 · 번호 입력 시 자동 체크` |
| 실측 값(390×844) | 동의 줄 `background: rgba(0,0,0,0)` · `border: 0px` · `box-shadow: none` · 라벨 11px = 푸시 문구 11px · 푸시 문단 아래 간격 5px · 카드 바닥까지 12px |
| 가입 흐름 | 번호 입력 → 동의 자동 체크 → `인증번호 받기` → 6자리 입력만으로 **확인 버튼 없이** 가입 완료(`가입 완료 · 받을 알림만 고르면 끝`) · DB `marketing_agreed=1` |
| 수동 해제 | 동의를 끄고 번호를 다시 넣어도 꺼진 채 유지, `인증번호 받기` 가 문자를 보내지 않고 안내 표시 |
| 화면 | `downloads/claredex-v85/` — `signup-mobile-card-before.png` · `signup-mobile-card-autocheck.png` · `signup-mobile-otp.png` · `signup-mobile-complete.png` · `signup-desktop-card-before.png` · `signup-desktop-card-autocheck.png` · `signup-desktop-otp.png` · `signup-desktop-complete.png` |

### 4. 머지·배포
- PR [#107](https://github.com/kylesung0901-ops/ClareDEX/pull/107) → `live-prod-snapshot` 머지 커밋 **`8dfc957`** (2026-12-09 22:25 KST). 커밋 `b80a5a2`.
- 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 후속 다듬기 PR [#108](https://github.com/kylesung0901-ops/ClareDEX/pull/108) → 머지 커밋 **`ed04bc0`** (2026-12-09 22:40 KST): 박스 없는 동의 줄에 남던 `.is-missing` 빨간 그림자 제거(`box-shadow: none`), 미체크 안내 문구를 `전자책·핵심 안내 수신 동의(필수)에 체크해 주세요. 언제든 수신 거부하실 수 있습니다.` 로 축약.
- 배포 뒤 확인 값: `/signup.html` 카드 맨 아래에 강조 박스 없는 `전자책 발송 및 핵심 안내 수신 동의 (필수) [보기]` · `가입하면 … 동의한 것으로 봅니다` 없음 · 번호를 넣으면 체크가 자동으로 켜짐 · 6자리 입력 후 [확인] 없이 가입 완료.

## 가입 카드 네온사인 큰 제목 · 결핍 소구점 · 가치 배지 · 커서 위 플로팅 차트 v86 — 2026-12-09 KST — PR [#109](https://github.com/kylesung0901-ops/ClareDEX/pull/109)

### 1. 요청
> 가입 카드 캡처(`STEP 1 · 10초` / `번호 + 인증번호 6자리면 끝` / `휴대폰 번호`)를 보내며 —
> "큰 제목 같은거 만들어줘. `가입하고 실시간 속보 및 전자책받기` 이러면서 제목을 살려줘. 그래야 바로 전화번호 넣고 욕심때문에 바로바로 가입하지. / 시선을 사로잡는 제목과 **소구점=결핍 포인트**를 제대로 잡는 문구로 제목을 눈에 띄는 색깔로 **네온싸인 테두리**도 넣어서 바로 만들어 주면 돼."

추가 지시(같은 회차) —
> ① **욕심의 값(가치 체감) 명시**: 배너 안에 "이걸 지금 가입해서 얻어가는 가치"가 체감되도록 가치 배지/서브 강조. 수익 보장 표현 금지.
> ② **제목 호버 시 커서 위 반투명 '출렁이는 차트' 플로팅 팝오버**: `mousemove` 로 커서 바로 위에 유리 질감(`rgba(11,18,32,.78)` · `backdrop-filter: blur(10px)` · `pointer-events: none` · `position: fixed`) 카드가 따라다니고, 안에는 실제 SVG 차트가 위아래로 출렁인다(`prefers-reduced-motion` 존중). 모바일은 탭/미니 라이브 스파크라인. 데스크톱 동작을 Playwright로 캡처.

### 2. 변경
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| 네온 훅 배너 | `public/signup.html` | 없음 → `#signupHookBanner` 를 **`STEP 1 · 10초` 줄 바로 아래, `휴대폰 번호` 라벨 바로 위**에 배치 |
| 큰 제목(2줄 고정) | `public/signup.html` | `10초 가입하고`(골드 네온) / `실시간 속보 · **전자책** 바로 받기`(화이트 코어 + 시안 네온, `전자책` 시안). 각 줄 `nowrap` → 390px에서도 정확히 2줄 |
| 결핍 소구점 | `public/signup.html` | `남들 기사 보고 움직일 때, 원문 3초 결론과 전자책은 이미 내 폰에.` (11px) |
| 가치 배지 | `public/signup.html` · `style.css` | `🎁 전자책 1~3장 무료`(골드) · `🔔 S등급 실시간 공시`(에메랄드) 두 칩. 금지어(목표가·호재/악재·보장·수익률·매수/매도) 0건 |
| 네온 스타일 | `public/assets/style.css` | `border: 1.5px solid rgba(126,240,255,…)` + 4중 `box-shadow` 글로우 + 상단 네온 라인(`::before`) + `sgHookPulse` 4.4s 펄스. `prefers-reduced-motion` 이면 펄스 없음 |
| 호버 플로팅 차트 | `public/signup.html` · `style.css` | `#signupHookChart`(문서 끝, `position: fixed` — 카드의 `backdrop-filter` 가 fixed 기준을 만들기 때문) · `mouseenter`/`mousemove` 로 커서 위 16px, 가로 중앙 정렬·화면 밖 클램프 · `mouseleave` 180ms 페이드아웃 |
| 살아 있는 차트 | `public/signup.html` JS | SVG 파동(골드 `path` 46점) + 에메랄드 점선 추세 + 캔들 6개 + 끝점 펄스 도트를 `requestAnimationFrame` 으로 매 프레임 갱신. 카드가 보이거나 스파크라인이 화면에 들어올 때만 루프(백그라운드 탭·모션 최소화 시 정지) |
| 터치 대응 | `public/signup.html` JS/CSS | 배너 우측 **미니 라이브 스파크라인**(56×20) 상시 표시 + `pointerup`(pointerType=touch) 탭 시 배너 위에 차트 3.2초 표시 |
| 데스크톱 높이 조율 | `public/assets/style.css` | 세로 ≤920px 데스크톱에서 히어로·증거 블록·카드 여백을 1~8px씩 조여 `#phone`·`#sendSmsBtn` 이 첫 화면(1280×800·1440×900) 안에 남게 함. 1080p 이상은 기존 여백 유지 |
| 모바일 조율 | `public/assets/style.css` | 카드 margin-top 16→12, step-head 14→11, 히어로 lead 10→8 — 390×844에서 배너 111px를 넣고도 `인증번호 받기` 버튼이 화면 안(796~844)에 남음 |
| 에셋 버전 | HTML 7 · admin 2 · `server.py` · `verify.py` · 테스트 21 | `?v=20261209v85` → **`?v=20261209v86`** |
| 테스트 | `tests/test_v86_signup_hook.py` (신규 11) | 위치·2줄 고정·금지어 0·가치 배지·네온/모션 계약·유리 카드 스타일·`fixed` 격리·rAF/포인터 계약 + 브라우저(390×844 · 1280×860): 2줄 상자·첫 화면 피트·호버 위치(커서 위 16px·가로 중앙)·파동 변화·커서 추적·이탈 시 숨김·터치 탭·모션 최소화 정지 |
| 자체 검증 | `verify.py` | v86 항목 5개 추가: 배지 위치 · 2줄+결핍 문구 · 가치 배지 · 네온 테두리·펄스·모션 최소화 · 호버 차트·미니 스파크라인 |

### 3. 검증
| 항목 | 결과 |
|---|---|
| `python3 -m pytest` (60파일, 6묶음) | **1,153 passed · 24 skipped · 1 failed** — 실패 1건은 샌드박스 DB 공개 글 0건(`/api/posts` 빈 배열)으로 v84·v85와 같은 환경 조건 |
| `python3 -m pytest tests/security/ -q` | **35 passed** |
| `tests/test_v86_signup_hook.py` | **11 passed** |
| 기존 계약 유지 | `test_signup_above_fold_v69` **passed**(모바일 390×844 · 데스크톱 1440×900 스크롤 0) · `test_v83_conversion_upgrade::test_evidence_and_first_screen_fit` **passed**(390×844 · 1280×800) · `test_v85_signup_ux` **11 passed** |
| `python3 verify.py` | **814/834** — 실패 20건 전부 빈 DB(글·초안) 항목. v86 5개 PASS |
| 실측(390×844) | 배너 `576~687`(111px) · `#phone` `724~780` · `#sendSmsBtn` `796~844` · 스크롤 0 · 제목 각 줄 1줄 상자(넘침 0) |
| 실측(1440×900 / 1280×800) | `#phone` `793~851` / `736~794`, `#sendSmsBtn` 동일 행, 스크롤 0 |
| 호버 실측(1280×860) | 카드 208×113 · `position: fixed` · `rgba(11, 18, 32, 0.78)` · `blur(10px)` · `pointer-events: none` · 커서 위 16px · 가로 중앙 오차 0px · 260ms 간 `d` 값 변화(파동 실제 동작) · 이탈 420ms 뒤 `hidden` |
| 터치 실측(390×844) | 탭 → 차트 표시·파동 변화, 3.4초 뒤 자동 닫힘 |
| 화면 | `downloads/claredex-v86/` — `signup-mobile-first-screen.png` · `signup-mobile-card.png` · `signup-mobile-hook.png` · `signup-mobile-tap-chart.png` · `signup-desktop-card.png` · `signup-desktop-hover-chart.png` |

### 4. 머지·배포
- PR [#109](https://github.com/kylesung0901-ops/ClareDEX/pull/109) → `live-prod-snapshot` 머지 커밋 **`eef60e1`** (2026-12-09 23:13 KST). 커밋 `ff1ad2e`(+PR 본문 `e8dcd3d`). Vercel `clare-dex-8upp` 는 배포 횟수 제한(24시간 후 재시도)으로 fail, `claredex` 프리뷰는 pass.
- 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 확인 값: `/signup.html` 카드의 `STEP 1 · 10초` 아래에 시안 네온 테두리 2줄 제목 + 가치 배지, 배너에 마우스를 올리면 커서 위에 반투명 차트 카드가 따라오고, 모바일 배너 우측 스파크라인이 움직인다.

## 가입 버튼 아래 문구 개선 — '수신 거부' 제거 → 클레어덱스 강점 한 줄 v87 — 2026-12-09 KST — PR [#110](https://github.com/kylesung0901-ops/ClareDEX/pull/110)

### 1. 요청
> 가입 화면에서 `인증번호 받기` 버튼 바로 아래 초록 체크 줄(`원할 때 언제든 수신 거부 가능 · 10초 인증 후 바로 열람`)을 캡처해 보내며 —
> "수신 거부라는 말은 빼주는게 낫지 않아? **그것은 본인이 나중에 알아서하는거지** / **클레어덱스 자랑할만한 텍스트로 그냥 한줄로** 다시 채워줘"

### 2. 변경
| 항목 | 파일 | 전 → 후 |
|---|---|---|
| 버튼 바로 아래 초록 체크 줄 | `public/signup.html` | `원할 때 언제든 수신 거부 가능 · 10초 인증 후 바로 열람` → **`공식 원문 3초 요약 · 내 종목 급변 알림 무료`** |
| 그 아래 보조 줄 | `public/signup.html` | `인증번호는 5분간 유효합니다 · 언제든 수신 거부할 수 있습니다` → **`인증번호는 5분간 유효합니다 · 인증 즉시 바로 열람`** |
| 법적 고지 | `public/signup.html` · `terms.html` · `privacy.html` | 유지 — `[보기]` 모달 `6. 광고성 정보 전송 방법 및 수신 거부` · `동의 후에도 언제든지 마이페이지 또는 메시지·메일의 수신 거부 안내` · `수신 거부 및 동의 철회를 요청하실 수 있습니다` · 개인정보처리방침 `마케팅 활용 동의는 … 언제든지 철회` |
| 에셋 버전 | HTML 9 · `server.py` · `verify.py` · 테스트 23 | `?v=20261209v86` → **`?v=20261209v87`** |
| 테스트 | `tests/test_v87_signup_copy.py`(신규 9) · `test_v71_signup_landing` · `test_v81_marketing_required` · `test_web_push` | 옛 문구 계약(`원할 때 언제든 수신 거부 가능 …`) → 새 문구 계약 |
| 자체 검증 | `verify.py` | v87 항목 1개 추가 — 초록 줄·보조 줄 문구 동일성 + 구간 내 `수신 거부` 0건 + 법적 고지 유지 |

### 3. 검증
| 항목 | 결과 |
|---|---|
| `python3 -m pytest` (61파일, 7묶음) | **1,185 passed · 2 skipped · 0 failed** |
| `python3 -m pytest tests/security/ -q` | **35 passed** |
| `tests/test_v87_signup_copy.py` | **9 passed** (정적 6 · 브라우저 3) |
| `python3 verify.py` | **815/835** — 실패 20건은 전부 빈 DB(글·초안) 항목, v87 항목 PASS |
| 실측(390×844) | 초록 줄 1줄 상자 · 보조 줄 1줄 상자 · 넘침 0 · 초록 줄은 `인증번호 받기` 버튼 아래 8px · `#phone` 첫 화면 안 · 스크롤 0 |
| 실측(360×800 · 1280×900) | 두 줄 모두 1줄 · 넘침 0 |
| 구간 계약 | `#phone` ~ `#marketingConsentRow` 사이 `수신 거부` **0건** |
| 금지어 | `목표가·호재·악재·보장·수익률·오를 것·매수·매도·리딩방` **0건** |
| 화면 | `downloads/claredex-v87/` — `signup-mobile-card.png`(390 카드) · `signup-mobile-button-copy.png`(버튼+두 줄) · `signup-mobile-390x844.png` · `signup-mobile-360-card.png` · `signup-desktop-card.png` |

### 4. 머지·배포
- PR [#110](https://github.com/kylesung0901-ops/ClareDEX/pull/110) → `live-prod-snapshot` 머지 커밋 **`6136591`** (2026-12-09 23:56 KST). 커밋 `1b3f031`. Vercel `clare-dex-8upp`·`claredex` 프리뷰 모두 SUCCESS.
- 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 확인 값: `/signup.html` 의 `인증번호 받기` 버튼 아래가 `✓ 공식 원문 3초 요약 · 내 종목 급변 알림 무료` 한 줄, 그 아래 `인증번호는 5분간 유효합니다 · 인증 즉시 바로 열람`. `[보기]` 모달의 수신 거부 안내는 그대로.

---

## 글로벌(영어) 텔레그램 — 한글 이미지·김치프리미엄 필터 · 2026-12-10 KST — PR #111

### 1. 요청
> "지금 이것은 한글이미지인데 / 그리고 김치프리미엄은 한국만 아는것인데 / 이것은 앞으로 한글로 된 이미지는 필터링해서 / 클레어덱스 글로벌에는 올리지마 / 이것은 영어로만 보는 해외권만 보는 텔레그램 채널이란 말이야 / 수정해 줘"

- 캡처: `@claredex_global` 포럼 토픽 4 에 한국어 속보 차트(`속보` · `비트코인 +6.54% 급등` · `6,796만원` · `김치프리미엄 +1.93%` · `공포탐욕 5` · `업비트 KRW 30분봉`)와 `Kimchi premium` 이 든 영어 번역문이 그대로 올라간 상태.
- 원인: `sns_breaking.render_visual` 이 그리는 속보 차트는 **라벨·부제·제목이 전부 한국어**(`속보`·`지금 …원`·`저점`·`24시간 전`·`업비트 …`, 제목 자리에 한국어 헤드라인 원문)이고, `telegram_global.mirror` 가 그 이미지를 **그대로** 글로벌에 올리고 있었다(2026-12-08 "이미지는 그대로" 요청의 결과).

### 2. 변경
| 항목 | 파일 | 내용 |
|---|---|---|
| 한글 이미지 차단 | `telegram_global.py` `mirror(photo_lang=…)` | `photo_lang="en"`(en·en-us·en_us·eng·english)로 **영문임이 확인된 이미지만** `sendPhoto`. 기본값·`ko`·모르는 값은 사진을 떼고 영어 글만 `sendMessage` — 결과에 `photo_dropped: "korean_image_filtered"`. 이미지 언어를 모르면 차단 쪽으로 본다 |
| 한국 전용 지표 차단 | `telegram_global.py` `KOREA_ONLY_RE` | `김치프리미엄`·`김치 프리미엄`·`김프`·`Kimchi premium`·`kimchi_premium`·`KIMP`. **원문**에 있으면 번역 호출 전에, **번역문**에 살아나면 발송 전에 건너뛴다 — `{"ok": false, "status": "skipped", "reason": "korea_only_topic_filtered", "stage": "source"/"translation", "match": …}` |
| 발행 경로 | `sns_autopilot.publish_telegram`·`_mirror_global` | `photo_lang` 인자 추가(기본 없음 = 한글 이미지). `run()` 은 차트의 `lang` 을 넘기고, 한국어 차트는 `photo_lang="ko"` 로 확실히 막는다 |
| 차트 언어 표시 | `sns_breaking.render_visual` | 반환값에 `"lang": "ko"` — 이 그림이 한국어라는 사실을 호출 쪽에 남긴다 |
| 상태 표시 | `telegram_global.status`·`_print_status` | `english_image_only`·`korea_only_topic_filter` + `check` 출력에 필터 한 줄 |
| 문서 | `README.md` | 채널 표·글로벌 미러 설명을 새 규칙으로 |
| 테스트 | `tests/test_telegram_global_mirror.py` | 24 → **32건**. 영문 이미지만 사진 · 한글 이미지(기본·`ko`·`zh`)는 사진 없이 글만 · 한글 PNG 업로드 0건 · 원문/번역문 김치프리미엄 차단 · 김프 글은 한국어 채널만 · 표기별 필터 규칙 · 발행 경로(`run`)가 `photo_lang="ko"` 를 넘기는지 |
| 자체 검증 | `verify.py` 5-4 | 5 → **8건**. 영문 이미지 발송 · 한글 이미지 → 사진 없이 영어 글만 · 김치프리미엄 원문/번역문 차단 · 발행 경로 전체(한국어=사진+글, 글로벌=글만) |

### 3. 판단 (2026-12-08 요청을 어떻게 뒤집었나)
- **사진은 절대 안 올리고, 글은 영어로 계속 보낸다.** 속보 차트는 예외 없이 한국어라 "한글 이미지면 글 전체 skip" 으로 막으면 글로벌 채널이 사실상 빈 채널이 된다(그림 생성이 실패한 글만 남음). 사용자가 문제 삼은 것은 **한글 이미지**이므로 사진만 떼고 영어 번역문은 그대로 보낸다.
- **김치프리미엄은 글 자체를 막는다.** 해외 독자가 모르는 한국 전용 지표라 영어로 옮겨도 뜻이 서지 않는다.
- 나중에 글로벌에도 이미지를 살리려면 영문 라벨 차트를 따로 그려 `photo_lang="en"` 으로 넘기면 된다(이번 범위 아님).
- 한국어 채널(`publish_telegram` 의 `ok`·`status`)은 전과 동일 — 미러 실패·차단은 `global` 키에만 남는다.

### 4. 검증
| 항목 | 결과 |
|---|---|
| `python3 -m pytest -q` | **1,163 passed · 58 skipped · 8 failed** — 실패 8건은 변경 전 `live-prod-snapshot` 에서 **동일하게** 실패하는 환경 항목(`test_naver_publish` 7건 playwright 미설치 · `test_p0_compliance_perf::test_public_api_hides_internal_fields` 1건) |
| `tests/test_telegram_global_mirror.py` | **32 passed** |
| `python3 verify.py` | **817/839** — 실패 22건 전부 빈 DB(수집 글 0건) 파생 글·API 항목과 `index.html`·`signup.html` 인라인 JS 괄호 검사(변경 전 `live-prod-snapshot` 767/788 에서도 같은 항목 21건이 실패; 이번 PR 이 손대지 않은 파일·데이터) |
| 새 verify 5-4 | **8/8 통과** |
| 발송 페이로드(한국어 차트) | `sendMessage` `text`=영어 번역문 · `photo` 없음 · `photo_dropped=korean_image_filtered` · `message_thread_id=4` |
| 발송 페이로드(영문 이미지) | `sendPhoto` `photo`=URL · `caption`=영어 · `message_thread_id=4` |

### 5. 남은 확인 (실발송)
- 작업 환경에 봇 토큰·번역기 키가 없어 **실제 글로벌 발송은 미실행**이다. VPS 에서 `docker exec claredex-v2 python telegram_global.py check`(필터 줄 포함)로 확인한다.
- 다음 급속보에서 글로벌 토픽 4 에 **사진 없이 영어 글만** 올라오면 반영 완료. 한국어 채널은 지금처럼 사진+한국어.

### 6. 머지·배포
- PR [#111](https://github.com/kylesung0901-ops/ClareDEX/pull/111) → `live-prod-snapshot` 머지 커밋 **`859fb54`** (2026-12-10 01:34 KST). 커밋 `0b1740b`. Vercel `clare-dex-8upp`·`claredex` 프리뷰 모두 SUCCESS.
- 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 확인 값: 다음 급속보에서 `t.me/claredex_global/4` 에 사진 없이 영어 글 한 건, 김프 속보는 글로벌에 0건.

## 가입 막힘 2종 · 모바일 첫 화면 번호 입력 · 2026-12-12 KST — PR #112 (v88)

### 1. 요청
> "가입이 막히는 버그 2개랑 모바일 첫 화면에서 번호 입력칸이 안 보이는 것 좀 고쳐줘"
> "똑같은 일 번복하면 절대 안 되. 이거 심각한데?" — 같은 증상이 다시 나오지 않도록 **코드 테스트에 영구 포함** 요구.

- 증상 ①: `#phone` 에 번호를 넣고 키보드 `Enter`(모바일 키보드 `완료`)를 누르면 `<form id="bellForm">` submit 이 먼저 발생해 `doSignup()` 이 돌고 **"휴대폰 인증을 먼저 완료해 주세요"** 만 떴다. 인증번호 발송이 시작되지 않았다.
- 증상 ②: `<form id="bellForm">` 에 `method`·`action` 이 없어, JS 본문이 뜨기 전 제출은 `/signup.html?phone=&smsCode=…` **GET 새로고침**이 됐다(어드민 방문자 여정에 그 기록이 남아 있었다). `#phone` 의 `autofocus` 도 모바일 인앱 브라우저에서 키보드를 먼저 띄워 **로드 직후 페이지를 스크롤시킨 채** 열리게 했다.
- 증상 ③: 390×844 에서 전자책 발췌 카드 + 최근 공시 과거 사례 카드(276px)가 히어로 아래를 차지해 `#phone` 은 y=724, `#sendSmsBtn` 은 y=796~**844(뷰포트 경계에 잘림)**. 주소창이 있는 실제 폰에서는 번호 입력이 보이지 않았다.

### 2. 변경
| 항목 | 파일 | 내용 |
|---|---|---|
| Enter = 다음 단계 | `public/signup.html` | `enterAdvancePhoneStep()` 추가. `#phone` keydown(Enter) 과 `#bellForm` submit 이 모두 `e.preventDefault()` 후 → `#smsCodeWrap` 닫힘 = `#sendSmsBtn.click()` / 열림 + `#smsCode` 6자리 = `#verifySmsBtn.click()` / 그 외 = "인증번호 6자리를 입력해 주세요". `flow.phoneVerified` 일 때만 `doSignup()` |
| GET 제출 원천 차단 | `public/signup.html` | `<form id="bellForm" method="post" action="javascript:void(0)" novalidate onsubmit="return false;">` + `<head>` 에 submit **캡처 조기 차단** 리스너(본문 스크립트가 죽어도 방어) |
| 자동 포커스 정리 | `public/signup.html` | `#phone` `autofocus` 속성 제거. `matchMedia("(pointer: coarse)")` 이거나 `innerWidth <= 768` 이면 자동 포커스 없음, 데스크톱은 기존과 같은 `focus()`(화면에 보이면 스크롤 없음) |
| 모바일 첫 화면 | `public/assets/style.css` | `<=960px` 에서 `.sg-hero-copy{display:flex;flex-direction:column}` + `order`: 배지 1 → 헤드라인 2 → 리드 3 → **`#sgFormCard` 5** → 로그인 6 → `.sg-proof` 7. 카드는 삭제 없음. 상단 여백 18/12px 로 압축 |
| 에셋 버전 | HTML 9 · `server.py` · `verify.py` · 테스트 23 | `?v=20261209v87` → **`?v=20261212v88`** |
| 테스트 | `tests/test_v88_signup_enter_mobile.py` (신규 10건) | 아래 3항목 영구 포함 |
| 스크린샷 도구 | `tools/shoot_v88.py` | 로컬 서버 + Playwright 로 390×844·1440×900 첫 화면 캡처 + `metrics.json` |

### 3. 판단
- **모바일은 순서만 바꾼다.** 증거 카드(전자책 발췌·과거 사례)는 v83 에서 "먼저 납득시키고 번호를 받는다"는 이유로 넣은 것이라 지우지 않고, 첫 화면 계약(`#phone`·`#sendSmsBtn` 0스크롤)을 우선해 폼 카드를 위로 올렸다. 데스크톱은 손대지 않는다(증거 카드가 위, 번호 입력이 아래 — 기존 그대로).
- **DOM 순서는 그대로 둔다.** CSS `order` 만 바꿔 `test_v79` 의 "미리보기가 번호 입력보다 위(DOM)" 계약과 SEO·스크린리더 읽기 순서를 깨지 않는다.
- **Enter 는 '가입'이 아니라 '다음 칸'이다.** 인증 전 제출은 실패가 아니라 진행이어야 한다. 폼 기본 제출은 어떤 경우에도 막는다(주소창에 번호가 남는 것 자체가 문제).

### 4. 검증
| 항목 | 결과 |
|---|---|
| `tests/test_v88_signup_enter_mobile.py` | **10 passed** (2회 연속 실행 동일) |
| Enter 실측(390×844, Android UA) | `/api/auth/send-sms-otp` 요청 발생 · `#smsCodeWrap` 열림 · URL 에 `phone=`/`smsCode=` 0건 · "휴대폰 인증을 먼저 완료해 주세요" 0건 · 입력값 유지(리로드 없음) |
| 정적 방어 | `method="post" action="javascript:void(0)" onsubmit="return false"` + `<head>` 조기 리스너 확인 |
| 모바일 첫 화면(390×844, scrollY=0) | `#phone` **724→429**, `#sendSmsBtn` **796~844 → 501~549** (`bottom <= 744` 여유까지 확인) |
| 데스크톱(1440×900) | `#phone`·`#sendSmsBtn` 793~851 그대로, 증거 카드가 위 — 회귀 없음 |
| `python3 -m pytest -q` | **1,207 passed · 24 skipped · 9 failed** — 실패 9건은 같은 커밋의 클린 클론(`origin/live-prod-snapshot`)에서 **동일하게 9건** 실패(`test_g2_p2a_derivatives_radar_ics` 6건 = 지난 일정 `event_passed`, `test_p0_compliance_perf`·`test_p1_card_v1`·`test_p2_gating_personalization_admin` 3건 = 로컬 DB 글 0건) |
| `python3 verify.py` | **818/839** — 클린 클론과 동일(21건 전부 "수집된 글 없음" 계열) |

### 5. 머지·배포
- PR [#112](https://github.com/kylesung0901-ops/ClareDEX/pull/112) → `live-prod-snapshot` 머지 커밋 **`e7473c4`** (2026-12-12 12:55 KST). 커밋 `e729450`. Vercel `clare-dex-8upp`·`claredex` 프리뷰 SUCCESS.
- base 가 `main` 이 아니라 `live-prod-snapshot` 인 이유: 이 저장소의 앱(`server.py`·`public/`)은 v75~v87 모든 PR 과 VPS 배포(`DEPLOY.md` §2-1)가 `live-prod-snapshot` 기준이고 `main` 은 2026-04 의 별개 정적 템플릿 이력이다.
- 배포 한 줄: `cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
- 배포 뒤 확인: `curl -s https://www.claredex.com/signup.html | grep -c 20261212v88` → 13. 폰 390×844 에서 첫 화면에 `휴대폰 번호`+`인증번호 받기` 가 보이고, 번호 넣고 키보드 `완료` 를 누르면 인증번호가 발송된다(주소창에 `?phone=` 이 붙지 않는다).

### 6. 남은 확인
- 데스크톱 1366×768(짧은 노트북)은 기존과 같이 `autofocus` 로 살짝 스크롤된 채 열린다. 화면이 짧은 데스크톱도 첫 화면에 번호 입력을 두려면 v89 에서 데스크톱도 폼 카드를 위로 올리는 안이 필요하다(이번 범위 아님).
- 라이브 반영은 VPS 재빌드 뒤에 확인한다.

## 어드민 전체 오류 점검 — 수집기 카드 레이아웃 · 진단 문구 현행화 · 수집 상태/놓친 사건/초안 누적 수정 v89 — 2026-12-12 KST — PR #113

### 0. 배경 — 사용자 지시
어드민 캡처 4장과 함께 "어드민 페이지 전체 오류, 레이아웃 깨짐, 오래된 진단 문구, 기능/API 버그를 전수 점검해 수정" 요청.
추가로 "**자동수집기는 수집하는 것은 알아서 되어야지 왜 제대로 안 되는거야 확인해 줘**" — ① `결과: 실행 중`·`소요 시간: 기록 없음` 이 멈춰 보이는 문제,
② `놓친 사건 탐지` 8건이 왜 미수집으로 남는지, ③ `초안 167` 이 왜 쌓이는지의 원인 확인까지 지시.

### 1. 캡처에서 확인된 화면 문제
| 증상 | 원인 | 수정 |
|---|---|---|
| `급변 속보` 카드 제목이 한 글자씩 세로로 찌그러짐 | `.source-row` 가 `flex` 한 줄 고정 + 제목 `min-width` 없음 → 긴 배지가 제목 폭을 0까지 밀어냄 | `.source-row{flex-wrap:wrap;align-items:flex-start}`, 제목 영역 `.source-main{flex:1 1 128px;min-width:0}` |
| 긴 상태 배지(`none (fng_fear(…(2026-12-12T14:05…`)가 카드 밖으로 잘림 | `.badge{white-space:nowrap}` + 잘라 쓰는 `slice(0,52)` | 배지 `white-space:normal; max-width:100%; overflow-wrap:anywhere` + 사유 정리 함수 `cleanSourceReason()`(규칙 id·중첩 괄호·시각 제거) → `대기 · 극단적 공포 구간(15 이하) 유지 · 직전 지수 5` |
| `대상 블로그` 가 `c / ryptobrothers` 로 끊김 | `blog.naver.com/${id}` 한 덩어리 + 좁은 stat-box | `.stat-box dd.blog-target` 2줄(도메인/아이디) |
| `마지막 상태` 에 `schedule_wait` 원문 노출 | `NAVER_STATUS` 에 크론 상태 코드가 없음 | `schedule_wait=발행 슬롯 대기` 등 4종 라벨 추가 |
| 모바일에서 상태 배지가 제목과 같은 줄에 끼어 좁아짐 | — | `<=620px` 에서 배지가 필요할 때 다음 줄 전체를 씀 |
| 놓친 사건 경고 1건이 화면 절반을 차지 | 카드마다 `확인함` 이 아래 전체 폭 | `.finding-row` 한 줄(내용 + 오른쪽 `확인함`) |
| 데스크톱에서 `카드 글 점검120` 처럼 붙어 보임 | `.collect-stats > div` 규칙이 모바일 미디어쿼리 안에만 있었음 | 기본 규칙으로 승격(이름 ↔ 값 양끝) |

### 2. 오래된 진단 문구 현행화 (`db.build_diagnostics`)
- `가입창 · 번호 입력 전 이탈` 처방이 v79 이전 구조("이메일·성함·비밀번호를 '선택 입력'으로 접어 두고…")를 안내하고 있었다.
- 지금 구조(v79~v88)에 맞춰 다시 씀: **번호 입력란 하나 + 11자리 Enter 발송 + 6자리 자동 확인, 이메일·성함·비밀번호 단계 없음**. 인증번호·완료 단계 처방, 첫 화면·게이트 처방도 현재 화면(통합 알림 미리보기·모바일 첫 화면 번호 입력)에 맞춤.

### 3. 자동 수집이 "제대로 안 되던" 원인과 수정
| 원인(코드로 확인) | 수정 |
|---|---|
| 크론(`collect.sh`)이 `duration_s: null` 로 기록 → 어드민 소요 시간이 **항상 '기록 없음'** | 시작 epoch 를 넘겨 **실제 소요 시간 기록** |
| 실행 중 표시가 서버 메모리에만 있음 → 컨테이너 재시작·프로세스 사망 시 **'실행 중'이 영원히 남고 새 수집을 거부** | `data/collector_job.json` 로 실행 상태 영속 + 기동 시 `recover_collect_job()` 정리 + 3×420초 초과 시 '중단' 표시 |
| 자동 수집(크론)이 도는 동안 어드민은 알 수 없음 | 크론이 같은 job 파일을 쓰고, 어드민은 `collector.lock` 까지 합쳐 **'자동 수집 실행 중 · n초'** 표시 |
| 크론과 수동 실행이 겹쳐 같은 수집을 두 번 실행 | `collector.run()` **실행 락**(`data/collector.lock`, pid 기록 · 죽은 pid/30분 초과는 회수) — 두 번째 호출은 `skip` |
| 놓친 사건 `시총 상위 공시 미수집` 이 **해소 경로 없음** → 한 번 뜨면 손으로 닫기 전까지 계속 남음 | `_resolve_covered_findings` 에 해소 추가(그 회사의 글이 경고 시점 전후로 올라오면 닫음, 옛 `rcept_no` ref 도 제목에서 회사명을 읽어 처리) |
| 정형 B등급 공시(소유상황·임원 보고 등)까지 '미수집' 경고 → 우리가 원래 내지 않는 공시로 목록이 쌓임 | `content.dart_is_major()` 만 경고 + **회사·하루 1건**으로 묶음(ref `dart:{회사}:{날짜}`) |
| 카드 게이트에서 막힌 초안은 카드가 채워져도 **영원히 초안** (백필 대상이 `status='published'` 만, `apply_card_backfill` 은 status 를 안 건드림) | 백필 대상에 초안 포함 + 새 카드가 게이트를 통과하고 다른 품질 플래그가 없으면 **72시간 내 글은 자동 공개**(`db.promote_gated_post`, `review_status=published`, `reviewed_by=collector`) |
| 카피 탭 컴플라이언스 점검이 카드 `history` 가 **목록**일 때 `AttributeError` → 500(빈 응답) | `p2.scan_post` 에서 dict 일 때만 `.get()`, 목록은 고지 문자열 검사 |

### 4. 검증
| 명령 | 결과 |
|---|---|
| `python3 -m pytest tests -q` | **1,233 passed · 24 skipped · 9 failed** — 실패 9건은 클린 클론(`cb31d73`)에서 **동일하게 9건** 실패(일정·날짜 경과로 인한 기존 실패) |
| `python3 -m pytest tests/test_admin_v89.py -q` | **27 passed** (정적 계약 · 진단 문구 · 컴플라이언스/놓친 사건/실행 상태/락/초안 공개 단위 + 1440·390 실측) |
| `python3 verify.py` | **772/792** — 변경 전 클린 클론과 **실패 20건 완전 동일**(전부 "수집된 글 없음" 계열: 로컬에 운영 DB 없음). 정적 검사는 전부 통과 |
| 스크린샷 | `downloads/claredex-v89/` 1440×900 · 390×844 × (수집기·시스템 / 방문자·유입경로 / 대시보드 / 콘텐츠 관리) |

### 5. 배포 뒤 확인
- `curl -s https://www.claredex.com/admin/ | grep -c 20261212v89` → 3
- 어드민 `#system`: 급변 속보 카드 제목이 가로로, 상태 배지가 카드 안에서 줄바꿈. 크론 실행 중에는 `자동 수집 실행 중 · n초`.
- 다음 크론 실행 뒤 `#system` 소요 시간이 `n초`로 표시되고(더 이상 '기록 없음' 아님), `#visitors` 진단 처방이 현재 가입 구조를 안내한다.
