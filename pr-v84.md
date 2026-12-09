## 🧹 고객 화면에서 개발 지표·외부 출처 걷어내기 (v84)

### 배경 — 운영자 지시

홈 하단 `공개 속도 실측 · Latency Ledger` 캡처(`5.7분` · `금감원 DART 5.8분` · `업비트 5.6분`)를 가리키며:

> "이런건 개발쪽인데 고객들한테 이런부분을 보여줄 필요가 있어? 출저까지 보이잖아 / 클레어덱스에서 모든게 다 해결되어야 되는데"

내부 계측값과 외부 사이트 이름이 고객 화면에 그대로 나오면 "클레어덱스에서 다 해결된다"는 인상이 깨진다. 고객 화면에서만 걷어내고, API 는 모니터링·검증용으로 남긴다.

### 변경

| 영역 | 파일 | 전 → 후 |
|---|---|---|
| 홈 실측 위젯 | `public/index.html` | `<section class="latency" id="latency">`(제목 `공개 속도 실측 · Latency Ledger`, `5.7분`, 출처별 행) **완전 삭제** — 광장 아래에서 곧바로 `공식 일정` 으로 이어진다(52px 간격) |
| 홈 위젯 JS | `public/index.html` | `fmtMinutes` · `renderLatency` · `loadLatency`(`/api/latency` fetch) · `watchLatencyView`(`latency_ledger_view`) 제거 |
| 홈 SSR | `server.py` | `_ssr_latency` · `_minutes_label` 제거, `blocks["latency"]` 제거 |
| 홈 preload | `server.py` | `build_home_preload` 에서 `db.latency_ledger()` 호출과 `"latency"` 필드 제거 — 외부 출처 이름이 `__CLAREDEX_PRELOAD__` JSON 으로도 나가지 않는다(홈 렌더 DB 조회 1회 감소) |
| 스타일 | `public/assets/style.css` | `.latency*` 규칙 4블록 제거(`.latency-sub` 는 `.deriv-sub` 로 정리) |
| API 유지 | `server.py` | `GET /api/latency` 그대로 — 응답 계약(`window`=20 · `sample` · `median_minutes` · `sources` · `rows`) 불변. 주석·모듈 docstring 에 "내부 실측(모니터링·검증용) · 고객 화면 비노출" 명시 |
| 가입 신뢰 바 | `public/signup.html` | `발표→게시 N분` · `SOLAPI 본인인증` → **`오늘 N건 공식 원문 실시간 포착` · `10초 휴대폰 간편 인증`**. `/api/latency` fetch 제거(로딩 1회 감소), `/api/stats` 만 사용. 값이 0/실패면 숫자를 만들지 않고 `오늘 공식 원문 실시간 포착 중` |
| 에셋 버전 | HTML 7 · admin 2 · `server.py` · `verify.py` · 테스트 18 | `?v=20261209v83` → **`?v=20261209v84`** |
| 테스트 | `tests/test_v84_hide_dev_metrics.py` (신규 9) | 정적 마크업·스타일·SSR·preload·서버 응답·브라우저 화면(홈/가입 390×844·1280×900)에서 `Latency Ledger`·`공개 속도 실측`·`실측 중앙값`·`발표→게시`·`SOLAPI` 0건, `/api/latency` 200·`window`=20 유지, 캡처 저장 |
| 기존 테스트 정리 | `test_p1_permalink_backfill_latency` · `test_v83_conversion_upgrade` · `test_pr51_readability` · `test_pr53_wording` | 홈 위젯 노출 → **비노출 + API 유지** 계약, 신뢰 바 고객 문구 계약, 메인 섹션 9→8개, `pr-v83.md` 금지어 1건 정리 |
| 자체 검증 | `verify.py` | `id="latency"`·`공개 속도 실측` 이 홈에 **없음**을 확인하도록 뒤집고, `.latency-body` 스타일 부재 확인 추가. `/api/latency` 검사는 유지 |

### 검증

| 항목 | 결과 |
|---|---|
| `python3 -m pytest -q` (6묶음 실행, 58파일) | **1,131 passed · 26 skipped · 86 subtests** — 남은 1건은 변경 전과 동일한 환경 문제(샌드박스 DB 에 공개 글 0건 → `/api/posts` 빈 배열, 원본 코드에서도 동일 실패) |
| `python3 -m pytest tests/security/ -q` | **35 passed** |
| `python3 -m pytest tests/test_v84_hide_dev_metrics.py -q` | **9 passed** |
| `python3 verify.py` | **809/829** — 실패 20건 전부 빈 DB(수집 글 0건). v84 항목 PASS: `GET /api/latency: 최근 20건 실측 지연 중앙값 · 출처별 최근 기록 — 표본 0건` · `메인: 공개 속도 실측(개발 지표·외부 출처) 미노출` · `스타일: … (v84: 실측 위젯 스타일 제거)` |
| 홈 흐름 | 모바일 390×844: `#plaza` 아래 → `#calendar` 위 간격 **52px**(= `.schedule { margin-top: 52px }`). 빈 자리·잔여 여백 없음 |
| 가입 신뢰 바(실서버) | `오늘 공식 원문 실시간 포착 중 · 10초 휴대폰 간편 인증` — `SOLAPI`·`발표→게시` 0건 |
| 화면 | `downloads/claredex-v84/` — `home-mobile-full.png` · `home-mobile-plaza-to-calendar.png`(예전 위젯 자리) · `home-desktop-plaza-to-calendar.png` · `home-desktop-first-screen.png` · `signup-mobile-first-screen.png` · `signup-mobile-full.png` · `signup-desktop-first-screen.png` · `home-main-desktop.png` |

### 배포

```
cd /root/claredex-v2 && git fetch origin live-prod-snapshot && git reset --hard origin/live-prod-snapshot && docker compose up -d --build
```

배포 뒤 확인: `https://www.claredex.com/` 에 `공개 속도 실측`·`Latency Ledger`·출처별 `5.x분` 행이 없고, `https://www.claredex.com/signup.html` 신뢰 바가 `오늘 N건 공식 원문 실시간 포착 · 10초 휴대폰 간편 인증` 이며, `https://www.claredex.com/api/latency` 는 계속 200.
