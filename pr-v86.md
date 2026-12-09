## 무엇을

가입 카드(`public/signup.html`) `STEP 1 · 10초` 줄 바로 아래, `휴대폰 번호` 입력 바로 위에 **네온사인 테두리 큰 제목 + 결핍 소구점 + 가치 배지**를 넣고, 배너에 커서를 올리면 **커서 위로 반투명 '출렁이는 차트' 카드**가 따라오게 했습니다. (v86)

### 1) 네온 훅 배너 `#signupHookBanner`
- 큰 제목 2줄(390px에서 정확히 2줄, 각 줄 `nowrap`):
  - `10초 가입하고` — 골드 네온
  - `실시간 속보 · **전자책** 바로 받기` — 화이트 코어 + 시안 네온
- 결핍 소구점: `남들 기사 보고 움직일 때, 원문 3초 결론과 전자책은 이미 내 폰에.`
- 가치 배지: `🎁 전자책 1~3장 무료` · `🔔 S등급 실시간 공시` (금지어 0건)
- 스타일: `1.5px` 시안 네온 테두리 + 4중 글로우 + 상단 네온 라인 + 4.4s 은은한 펄스, `prefers-reduced-motion` 이면 정지

### 2) 커서 위 플로팅 차트 `#signupHookChart`
- 데스크톱: `mouseenter`/`mousemove` 로 커서 **바로 위 16px**, 가로 중앙 정렬(화면 밖 클램프)로 따라다니는 유리 카드
  - `position: fixed` · `background: rgba(11, 18, 32, .78)` · `backdrop-filter: blur(10px)` · `pointer-events: none`
  - 카드(`.sg-form-dark`)의 `backdrop-filter` 가 fixed 기준을 만들기 때문에 마크업은 카드 밖(문서 끝)에 둡니다
- 안에는 **실제 SVG 차트**: 골드 파동(46점) + 에메랄드 점선 추세 + 캔들 6개 + 끝점 펄스 도트를 `requestAnimationFrame` 으로 갱신
- 터치: 배너 우측 **미니 라이브 스파크라인** 상시 + 배너 탭 시 배너 위에 3.2초 표시
- `prefers-reduced-motion`: 파동 정지(정지 그림은 유지), 루프는 카드가 보이거나 스파크라인이 화면에 들어올 때만

### 3) 첫 화면 사수
- 390×844: 배너 111px를 넣고도 `#phone` `724~780` · `인증번호 받기` `796~844` (스크롤 0)
- 세로 ≤920px 데스크톱: 히어로·증거 블록·카드 여백을 1~8px 조여 1440×900 / 1280×800 에서 `#phone`·`#sendSmsBtn` 첫 화면 유지(스크롤 0). 1080p 이상은 기존 여백 유지
- 기존 계약 유지: `test_signup_above_fold_v69`, `test_v83_conversion_upgrade::test_evidence_and_first_screen_fit`, `test_v85_signup_ux` 통과

### 4) 에셋·검증
- `?v=20261209v85` → `?v=20261209v86` (HTML 7 · admin 2 · server.py · verify.py · 테스트)
- 신규 `tests/test_v86_signup_hook.py` 11 passed · `verify.py` v86 5항목 PASS

## 검증
| 항목 | 결과 |
|---|---|
| `pytest` (60파일, 6묶음) | 1,153 passed · 24 skipped · 1 failed(빈 DB `/api/posts`, v84·v85와 동일 환경 조건) |
| `pytest tests/security/` | 35 passed |
| `test_v86_signup_hook.py` | 11 passed |
| `python3 verify.py` | 814/834 (실패 20 = 빈 DB 글·초안) |
| 호버 실측(1280×860) | 208×113 · 커서 위 16px · 가로 중앙 오차 0 · 260ms 간 파동 `d` 변화 · 이탈 시 숨김 |
| 화면 | `downloads/claredex-v86/` (아래 이미지) |

**스크린샷**: `downloads/claredex-v86/signup-mobile-first-screen.png` · `signup-mobile-card.png` · `signup-mobile-tap-chart.png` · `signup-desktop-card.png` · `signup-desktop-hover-chart.png`

## 배포
`cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build`
