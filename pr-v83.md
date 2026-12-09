# v83 — 메타 광고 10종 맞춤 랜딩 · 실물 증거 3종 · 홈 확인 포인트 게이트

메타 광고(`utm_campaign=deficiency_v2`, `utm_content={{ad.name}}`) 10종이 집행 중인데, 광고가 약속한 결핍과 가입 화면 첫 문장이 달라 광고를 누른 사람이 자기 이야기가 아니라고 느끼고 나갔습니다. 홈(`/`)은 구경만 하다 상단 텔레그램 버튼으로 빠지는 구멍도 있었습니다. 4가지를 전부 반영했습니다.

## 1. 광고 맞춤 랜딩 (`/signup.html`)
- `utm_content`(및 `utm_term`)를 알파벳 대소 구분 없이 부분 매칭해 **10종 광고별 배지·헤드라인(두 줄)·서브카피**를 1:1로 바꿉니다.
- `01_정보지체_원문먼저` … `10_체크리스트_3단계` 전부. 모르는 값이면 기존 포지션/공시 메시지 그대로.
- 광고 약속에 맞는 맛보기 카드(원문 라이브·전자책·과거 사례)에 금색 포커스를 주고 `view_ad_landing`으로 계측합니다.
- 가입 `POST /api/signup`의 `utm_content` 저장은 기존 경로 그대로 동작(테스트로 확인).

## 2. 먼저 납득시키고 번호 받는 실물 증거 3종
번호 입력(STEP 1) 바로 위에 고밀도로:
1. **전자책 1장 실제 발췌** — 앞 2줄 선명(`희석률·납입일·전환가액`), 핵심 수치 3줄은 `blur` + `🔒 10초 인증 후 1~3장 전체 열람`.
2. **최근 공시 유형의 과거 1일·3일** — `/api/posts?limit=1`의 실제 최신 글 제목 아래 `발표일 종가 대비 1일 •••% · 3일 •••%` 구조와 `번호 인증 후 바로 열기`. 수치는 블러만, 지어내지 않습니다.
3. **실시간 신뢰 바** — `/api/stats` 오늘 포착 건수 · `/api/latency` 발표→게시 중앙값 · `SOLAPI 본인인증`. API 실패/0건이면 `포착 중`·`실측 공개`로 폴백(허수 0).

## 3. 홈 확인 포인트 게이트 (`/`)
- 비로그인: 제목·출처·시각·3초 결론은 읽고, **`확인 포인트`는 첫 낱말 1~2개만 보이고 나머지는 블러** + `10초 번호 인증으로 원문 확인 포인트 열기 →`(`/signup.html?from=home_checkpoint`).
- 로그인 회원(로컬 표시·서버 30일 쿠키 tier): 100% 선명. 피드 카드와 상세 모달 모두 같은 규칙.
- **첫 HTML(SSR)에도 같은 게이트**를 넣어 잠긴 글이 잠깐 선명하게 보이는 플래시를 없앴습니다.
- 히어로의 `텔레그램 실시간 속보` 버튼 제거 → `내 종목 알림 켜기 · 10초 무료` 하나로 집중(푸터 텔레그램 링크는 유지).
- 포지션 진단 잠금 CTA를 `휴대폰 인증(10초)으로 내 포지션 진단 전체 열기`로 정리(무료 위험 숫자·티저는 그대로, 세부 체크리스트·순서도는 인증 후).

## 4. 함께 고친 것 (발견)
- v1 정보 카드(`numbers: {"items": [...]}`)가 최근 글에 섞이면 `_public_card_slim`·`card._card_texts`가 예외로 죽어 **홈 SSR 전체가 정적 HTML로 폴백**되던 문제를 수정했습니다. 두 스키마(목록/`items`)를 모두 처리하고 `locked_count`는 보존합니다. → 홈이 다시 서버 프리로드(실시간 통계·글·회원 등급)로 렌더됩니다.

## 보존
- v81: `전자책 발송 및 핵심 안내 수신 동의 [필수]` · 동의 전 문자/가입 차단 · `광고 전화` 0건 · 동의 모달 `*` 각주.
- v82: 원형 로고(`logo-circle.png`) · `og-claredex.png` · 푸터.
- 금지어(매수·매도·수익 보장·타점 등) 0건 유지, 모든 숫자는 실측 API만.

## 검증
| 항목 | 결과 |
|---|---|
| `pytest` (4묶음) | **1,145 passed · 2 skipped · 74 subtests**, 실패 0 |
| `pytest tests/security/` | **35 passed** |
| `verify.py` | **915/921** — 남은 6건은 로컬 검증 DB에 라이브 글 30건을 넣어 생긴 데이터 항목(썸네일·초안·macro·해시) |
| `tests/test_v83_conversion_upgrade.py` | **13 passed · 12 subtests** |
| 가로 넘침 | 390×844·1280×800 × UTM 10종 `scrollWidth == innerWidth`, 모바일 헤드라인 ≤92px |
| 첫 화면 | 390×844 `#phone` y≈614 · `#sendSmsBtn` y≈685 · 동의 줄 노출 |

## 화면
`downloads/claredex-v83/` — `signup-utm07-mobile.png` · `signup-preview-mobile.png` · `home-gate-mobile.png` · `home-hero-desktop.png` (+ default/utm07 desktop, home-detail guest/member)

## 배포
```
cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build
```
배포 뒤: `https://www.claredex.com/signup.html?utm_content=07_%EC%9C%A0%EC%83%81%EC%A6%9D%EC%9E%90_CB%EA%B3%B5%EC%8B%9C%EC%95%8C%EB%A6%BC` 첫 줄 `DART 접수 순간 내 폰으로` · 홈 상단 텔레그램 버튼 없음 · 비로그인 홈 카드 `확인 포인트` 블러.
