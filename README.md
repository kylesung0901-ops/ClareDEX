# ClareDEX v2 — 웹 · 수집엔진 · 네이버 블로그 초안기

클레어덱스(웨일파트너스)의 1단계 승인 와이어프레임을 구현한 프로토타입입니다.
**공식 원문만 수집 → 사실만 요약 → 웹 발행 → 네이버 블로그 SEO 초안 생성 → 복사 발행**까지의 파이프라인을 담고 있습니다.

```
collector.py      공식 소스 수집 → SQLite 저장 → 브랜드 썸네일 PNG 생성 → 시장지표 캐시
naver_drafts.py   글마다 네이버 SEO 초안(제목·키워드·본문 HTML·CTA) 생성
server.py         정적 파일 + JSON API 서버 (표준 라이브러리만 사용)
verify.py         DB 무결성 + 실제 HTTP 자체 검증 (171개 항목)
public/           메인 · 회원가입 · 관리자 콘솔(/admin: 대시보드·회원·콘텐츠·수집기·블로그 초안·보안)
data/             claredex.db, market_cache.json, admin_auth.json(비밀번호 해시), admin_totp.json(2FA 시크릿), collector_state.json
calendar.json     공식 일정(기관 원문에서 확인한 발표 시각) — 저장소 루트에서 버전 관리, Dockerfile 로 이미지에 포함
```

## 실행 방법

```bash
cd claredex-v2

python3 collector.py          # 1) 공식 원문 수집 (+ 썸네일·시장지표 캐시)
python3 naver_drafts.py       # 2) 네이버 블로그 SEO 초안 생성
python3 server.py --port 8000 # 3) 서버 실행 → http://localhost:8000
python3 verify.py             # 4) 자체 검증 (임시 포트로 서버를 띄웠다가 종료)
```

- 필수 패키지: Python 3.12 표준 라이브러리 + `Pillow`(썸네일). `lxml`/`matplotlib`은 쓰지 않았습니다.
- 한글 폰트: `/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.otf` 를 사용하며, 다른 환경에서는 `thumbnail.py` 의 `FONT_CANDIDATES` 에 경로를 추가하면 됩니다.
- `.env`(선택): `.env.example` 을 복사해 `ECOS_API_KEY` 를 넣으면 한국은행 기준금리 수집이 활성화됩니다. `DART_API_KEY`(OpenDART 인증키, 구 이름 `OPENDART_API_KEY` 도 인정)가 있으면 OpenDART API 를 먼저 쓰고, **키가 없어도 금감원 '오늘의 공시' RSS 로 국내 공시가 수집됩니다**. 키 없이 동작하는 소스(거래소 공지 포함)는 키와 무관하게 항상 돕니다.

### 회원 로그인 · 운영자 가입 알림 환경변수

| 변수 | 기본값 | 설명 |
|---|---|---|
| `ADMIN_ALERT_TELEGRAM_BOT_TOKEN` | 없음 | 신규 가입 알림 봇 토큰(`@kylesungplan_bot`). 없으면 아래 `ADMIN_TELEGRAM_BOT_TOKEN`→`TELEGRAM_BOT_TOKEN` 순으로 대신 씁니다. **어드민 `/admin/#security` 에 저장한 값이 있으면 그것이 먼저입니다.** |
| `ADMIN_ALERT_TELEGRAM_CHAT_ID` | 없음 | 신규 가입 알림을 받을 개인 chat id. **이 값이 없으면 알림을 보내지 않습니다** — 공개 채널(`TELEGRAM_CHANNEL_ID`)로 잘못 나가는 일을 막습니다. |
| `ADMIN_ALERT_TELEGRAM_API_BASE` | `https://api.telegram.org` | 텔레그램 API 주소. 테스트에서 로컬 스텁을 가리킬 때만 씁니다. |
| `ADMIN_TELEGRAM_BOT_TOKEN` | 없음 | 예전 이름 — `ADMIN_ALERT_*` 가 없을 때 대신 쓰는 운영자 개인 알림 봇 토큰. |
| `ADMIN_TELEGRAM_CHAT_ID` | 없음 | 예전 이름 — `ADMIN_ALERT_*` 가 없을 때 대신 쓰는 운영자 개인 chat id. |
| `CLAREDEX_SESSION_SECRET` | 자동 생성 | 회원 세션 쿠키 서명 키. 없으면 `data/session_secret` 에 만들어 두고 재사용합니다(볼륨에 보존). |
| `CLAREDEX_TELEGRAM_ALERT_BOT_USERNAME` | 없음 | **회원용 단방향 알림 봇** 사용자명. 없으면 연결 링크를 만들지 않습니다(503 `telegram_unconfigured`). |
| `CLAREDEX_TELEGRAM_ALERT_BOT_TOKEN` | 없음 | 위 봇의 BotFather 토큰. |
| `CLAREDEX_TELEGRAM_WEBHOOK_SECRET` | 없음 | `/api/telegram/webhook/<secret>` 경로 비밀값. 없으면 웹훅 없이 5분 폴링만 합니다. |
| `CLAREDEX_STATS_FETCH` | `1` | `0` 이면 과거 반응 통계를 외부 캔들 API 없이 캐시로만 계산합니다(오프라인·검증용). |
| `CLAREDEX_ALERT_OPS` | `1` | `0` 이면 알림 운영 루프(아침 요약·복기 기록·아침 브리핑·봇 폴링)를 띄우지 않습니다(테스트용). |

회원은 **휴대폰 번호 + 비밀번호(4자 이상)** 로 다시 로그인합니다. 로그인에는 문자를 보내지 않아 비용이 0원이고, 성공하면 서명된 `claredex_member_session` 쿠키(`HttpOnly; SameSite=Lax`)로 **30일 동안** 로그인 상태가 유지됩니다.
비밀번호는 **선택 사항**입니다 — 가입은 ① 관심자산 1탭 → ② 휴대폰 번호 → ③ 인증번호 6자리, 세 번이면 끝나고 이메일·성함·비밀번호는 접힌 ‘선택 입력’에 있습니다. 비워 두면 이 기기에서 30일 유지되고, 다른 기기에서는 문자 인증으로 로그인하며 나중에 비밀번호를 설정할 수 있습니다(`POST /api/login` 은 `password_not_set` 409 로 안내).
비밀번호는 `users.password_hash` 에 **PBKDF2-HMAC-SHA256(200,000회) + salt** 로만 저장합니다.
비밀번호를 잊었으면 로그인 창의 **비밀번호를 잊으셨나요?** → 문자 인증 1회로 재설정합니다(`POST /api/password-reset`).

### 운영자 화면(`/admin`) 비밀번호

`/admin/` 은 **운영자 전용 관리자 콘솔**이며 로그인 게이트 뒤에 있습니다.

- **최초 비밀번호**: `ADMIN_PASSWORD` 환경변수(또는 `.env`). 코드에 기본값은 **없습니다**. `ADMIN_PASSWORD` 도 `data/admin_auth.json` 도 없으면 기동할 때마다 `secrets.token_urlsafe(16)` 임의 비밀번호를 **한 번만** 만들어 `data/admin_auth.json` 에 해시로 저장하고, 그 값을 **기동 로그에 1회만** 표시합니다(로그를 보관·공유하지 마세요).
- **변경**: 로그인 후 **보안 · 설정 → 비밀번호 변경**. 현재 비밀번호를 확인한 뒤 새 비밀번호를 `data/admin_auth.json` 에 **PBKDF2-HMAC-SHA256 + salt(240,000회)** 해시로 저장합니다(권한 0600). 이 파일은 docker 볼륨(`./data:/app/data`)에 있어 **컨테이너를 재시작해도 유지**되며, 파일이 있으면 `ADMIN_PASSWORD` 보다 우선합니다.
- **복구**: 비밀번호를 잊었으면 서버에서 `data/admin_auth.json` 을 지우고 컨테이너를 재시작하면 `.env` 의 `ADMIN_PASSWORD` 로 돌아갑니다. `ADMIN_PASSWORD` 도 없으면 새 임의 비밀번호가 발급되어 기동 로그에 1회 표시됩니다.
- **2단계 인증(선택)**: 로그인 후 **보안 · 설정 → 2단계 인증**에서 `2FA 켜기` → 인증 앱(Google Authenticator · 1Password 등)에 **수동 키 32자** 또는 `otpauth://` URI를 등록 → 앱의 **6자리 코드**를 넣고 `2FA 활성화`. 표준 TOTP(RFC 6238 · SHA1 · 30초 · ±1칸)이며 **외부 패키지 없이 표준 라이브러리만** 씁니다. **켜지 않은 기본 상태에서는 기존 비밀번호 로그인과 100% 똑같이 동작**하고, 켜면 `/api/admin/login` 이 비밀번호 + 6자리 코드를 함께 요구합니다(`totp_required`). 시크릿은 `data/admin_totp.json`(0600)에 저장됩니다.
- **2FA 복구**: 인증 앱을 잃어버렸으면 서버에서 `data/admin_totp.json` 을 지우고 컨테이너를 재시작하면 2FA 가 꺼진 상태(비밀번호만)로 돌아갑니다. 다른 사람이 시크릿을 복사하지 않았는지 확인한 뒤 다시 켜세요.
- 세션은 무작위 토큰이며 `HttpOnly; SameSite=Lax` 쿠키(**30일**, HTTPS 에서 `Secure`)로 전달됩니다. 토큰은 `data/claredex.db` 의 `admin_sessions` 테이블에 **sha256 지문으로만** 저장되어 **컨테이너 재빌드·재시작에도 로그인이 유지**됩니다(v73). 콘솔을 쓰면 1시간에 한 번 만료가 30일 뒤로 다시 밀리고(sliding renewal) 쿠키도 함께 갱신됩니다. 로그아웃하면 DB 에서 즉시 지워지고, 비밀번호를 바꾸면 현재 기기를 뺀 나머지 세션은 즉시 종료됩니다.
- 같은 IP에서 5분에 10회 이상 틀리면 잠시 `429` 로 차단합니다. IP 를 바꿔 가며 퍼붓는 시도는 **전역(계정) 잠금**이 따로 막습니다 — 15분에 20회 실패하면 5분부터 시작해 최대 1시간까지 지수적으로 잠깁니다. 클라이언트 IP 는 신뢰 프록시(Traefik)가 붙인 `X-Forwarded-For` 오른쪽 홉만 쓰므로 헤더 위조로 잠금을 피할 수 없습니다(`CLAREDEX_TRUSTED_PROXIES`·`CLAREDEX_TRUSTED_PROXY_HOPS` 로 조정).
- `/api/admin/*` 와 `/api/naver-drafts` 는 모두 세션을 검사해 미로그인 시 `401` 을 돌려주고, 상태를 바꾸는 POST 는 같은 출처(Origin)만 허용합니다.

### 관리자 콘솔 구성

| 탭 | 내용 |
|---|---|
| 대시보드 | 총 회원수 · 오늘/7일 신규 · 총 속보·공시 · 블로그 초안 · **오늘 순방문자(봇 제외)** · 수집기 상태 KPI, 14일 가입 추이 차트, 카테고리·출처 분포, 최근 가입·최근 글 |
| 방문자 · 유입경로 | **사람 방문만**(자동 봇·크롤러 제외) 오늘 순방문자·페이지뷰·봇 차단·가입 전환율, **🩺 자동 병목 진단 · 보완 처방**(가장 약한 구간+바로 할 일), 가입 화면 세부 이탈(화면→번호 입력→인증번호 발송→완료) · 체류/UTM 점검, 14일 일별 순방문자/페이지뷰 차트, 유입 경로(인스타·쓰레드·텔레그램·네이버·구글·직접)·UTM·레퍼러 분포, 화면 도달 6단계 누적 퍼널(이탈률), 최근 30세션 여정(누가·어디서·어디로·어느 화면까지 + 체류 시간·UTM 배지) |
| 회원 관리 | SQLite `users` 검색(이메일·이름·관심자산)·가입경로/상태 필터·페이지네이션·CSV 내보내기 |
| 콘텐츠 관리 | 카테고리·출처·상태 필터, 공개↔숨김 전환(숨긴 글은 메인·공개 API에서 제외), 삭제, 본문 미리보기·원문 링크 |
| 댓글 관리 | 속보에 달린 댓글을 본문·닉네임·글 제목으로 검색, 글 제목·답글 수 확인, `삭제`(대댓글 포함 · `DELETE /api/admin/comments/<id>`), `글 보기`(사이트의 `#post-<id>` 공유 주소) |
| 수집기 · 시스템 | 마지막 실행·소요 시간·소스별 결과(Fed/SEC/DART/ECOS/시장), **지금 수집 실행**(`collector.py` → `naver_drafts.py`), 실행 로그, 시스템 정보 |
| 네이버 블로그 초안 | 기존 SEO 초안 목록·미리보기·HTML/텍스트·1클릭 복사 도구 |
| 보안 · 설정 | 비밀번호 변경(강도 표시), 해시 저장 방식·세션·잠금 정책, 최근 감사 로그 |

- 콘솔 화면은 공개 사이트와 완전히 분리된 레이아웃(사이드바 + 상단바 + KPI/테이블)이며 `noindex, nofollow`·`Cache-Control: no-store` 로 제공됩니다.
- 수집 실행은 백그라운드 스레드에서 처리되고 상태를 `data/collector_state.json` 에 남깁니다. 동시 실행과 30초 내 재실행은 거부합니다.

## 수집 소스와 처리 원칙

| 소스 | 용도 | 비고 |
|---|---|---|
| 미 연준 보도자료 RSS | 경제 속보 | `federalreserve.gov/feeds/press_all.xml`, 최신 5건. 시장과 무관한 행사·수상 소식은 제외 |
| SEC EDGAR submissions | 8-K·10-Q·10-K 공시 | `User-Agent: ClareDEX claredex.com@gmail.com` 필수, 종목 10개(애플·엔비디아·테슬라·마이크로소프트·아마존·알파벳·메타·AMD·코인베이스·마이크로스트래티지) 각 최신 2건. CIK 는 `company_tickers.json`·`submissions/CIK*.json` 으로 확인한 값 |
| 한국은행 보도자료 RSS | 국내 경제 속보 | `bok.or.kr/portal/bbs/B0000552/news.rss`, 최신 5건. 채용·입찰·경제교육 항목은 제외 |
| 미 BEA RSS | 미국 성장·물가 | `apps.bea.gov/rss/rss.xml`, 최신 5건. GDP·개인소득·PCE·무역수지 중심, 여가·문화·해외직접투자 통계는 제외 |
| 미 노동부 RSS | 미국 고용·물가·실업수당 | `dol.gov/rss/releases.xml`, 최신 2건. 주간 실업수당·CPI·PPI·고용상황 등 지표만 받고 개별 사업장 단속 보도자료는 제외 |
| 미 SEC 보도자료 RSS | 규제·단속 | `sec.gov/news/pressreleases.rss`, 최신 3건. 자문위원회·회의 공지 제외 |
| 시장 급변 속보 | BTC·ETH ±3%, 김프 +3.0%/-0.5%, 공포탐욕 15/75 | `collect_market()` 관측값이 기준선을 넘으면 그 자리에서 속보 글 생성. 같은 날 같은 조건은 `source_hash`(일자·조건 키)로 1건만. **공포탐욕은 하루 1번(UTC 00:00 = KST 09:00) 갱신되는 지표라 키를 '실행일'이 아니라 '지수가 가리키는 KST 날짜'로 만들고, 오늘 지수가 아니면 발행하지 않는다**(자정 직후 전날 지수가 15시간 빠른 시각으로 중복 발행되던 문제) |
| 업비트 시세 API | BTC/ETH 원화 시세 | 김치프리미엄 계산의 원화 가격 |
| Binance → Binance.US → Coinbase | BTC/USD | 이 환경에서는 Binance가 HTTP 451(지역 제한)로 막혀 **Binance.US로 자동 전환**되며, 응답의 `source`에 실제 사용한 소스가 표기됩니다 |
| OKX 롱/숏 계정 비율 | BTC 롱숏 | Binance Futures가 차단되어 OKX로 대체. 계산식은 응답 `note`에 명시 |
| Alternative.me | 공포탐욕지수 | 일별 지수 |
| exchangerate-api (open.er-api.com) | USD/KRW | 일별 고시 환율. 김치프리미엄 계산에 사용 |
| OpenDART / 한국은행 ECOS | 국내 공시·기준금리 | OpenDART 키(`DART_API_KEY`)가 있을 때 API 로, `ECOS_API_KEY` 가 있을 때 기준금리를 수집 |
| 금감원 DART '오늘의 공시' RSS | 국내주식 공시 (`kr-stock` · `kr-filing`) | `dart.fss.or.kr/api/todayRSS.xml` (키 불필요). 상장폐지·관리종목·감사의견은 S, 자기주식·유상증자·전환사채·단일판매·공급계약·잠정실적·영업양수도는 A. 본문은 공시 뷰어(`main.do → report/viewer.do`)에서 실제 표·수치를 읽고, 못 읽으면 초안 보류. 주요 대기업(삼성전자·SK하이닉스·현대차·LG에너지솔루션·NAVER·카카오·셀트리온·기아 등)은 태그 부여 |
| 업비트 공지 (`api-manager.upbit.com/api/v1/announcements`) | 상장·상폐·입출금·점검 (`coin` · `exchange-notice`) | 카테고리 `trade`·`wallet`·`maintenance` 최신 20건 중 **신규 거래지원·거래지원 종료·유의 종목·입출금 중단/재개·네트워크 업그레이드·점검**만 발행. 이벤트·에어드랍·`(완료)` 공지는 제외. 이 엔드포인트는 해외 데이터센터 IP 를 Cloudflare 로 막으므로(국내 회선에서는 200) 막히면 `source_status['upbit']` 에 사유를 남기고 나머지 거래소 수집은 계속한다 |
| 빗썸 공지 (`api.bithumb.com/v1/notices`) | 상장·입출금 (`coin` · `exchange-notice`) | 최신 5건 JSON(공지 시각 KST). 카테고리 `이벤트` 는 제외 |
| 바이낸스 공지 (`bapi/composite ... catalog/list`) | 신규 상장(48)·상장폐지(161)·점검·네트워크(157) | 제목에서 종류를 고르고, 시장 영향이 큰 공지만 본문 API(`article/detail`)로 실제 날짜·수치를 확인 |

**사실성 원칙**
- 수치·인용은 원문 응답에서 받은 값만 사용하며, 생성한 문장에 숫자를 새로 만들지 않습니다.
- 모든 글은 `source_url`(정확한 원문 링크)과 KST `verified_at`(확인 시각)을 저장합니다.
- `source_hash = sha256(source_url)` + `UNIQUE` 로 중복 발행을 차단합니다.
- 해석 문구는 "영향을 줄 수 있습니다" 수준의 조건문이며 매수·매도 권유·목표가·수익 보장 표현을 쓰지 않습니다.
- 연준 제목을 한국어로 확신할 수 없으면 원문 제목을 그대로 병기합니다.

## DB 스키마 (`data/claredex.db`)

- **posts** — id, title, category, source_name, source_grade, source_url, `source_hash UNIQUE`, verified_at, summary_lines(JSON, 3줄), market_impact, tags(JSON), image_path, is_member_early, created_at, **published_at**(원문 발표 시각, 추가), **topic**(초안 생성용 주제 키, 추가), **status**(`published` / `hidden` — 운영자 공개·숨김)
- **users** — id, **email UNIQUE(NULL 허용 — 휴대폰 단독 가입)**, name, provider(`email`/`phone`/`kakao`/`google`/`naver`), watchlist(JSON), created_at, **status**(`active` / `paused`), **phone**(휴대폰, 정규화 `010-1234-5678`, 인덱스), **email_verified**, **phone_verified**, **marketing_agreed**, **marketing_agreed_at**(최초 동의 시각). 예전 DB(email NOT NULL)는 기동 시 자동으로 NULL 허용 테이블로 옮겨지고 값·id·가입일은 그대로 보존됩니다.
- **naver_drafts** — id, post_id UNIQUE, seo_title, keywords(JSON 5~8), body_html, body_text, telegram_cta, web_cta, image_path, created_at
- **auth_otp** — 본인인증 인증번호(채널 `email`/`sms`, 대상, 코드 **해시**, 발송 시각, 만료, 시도 횟수, 소비 시각). 코드 평문은 저장하지 않습니다.
- **signup_verification** — 이메일별 인증 통과 상태(휴대폰, 이메일 인증 시각, 휴대폰 인증 시각). 인증 후 30분 안에만 가입 가능.
- **phone_auth_state** — 휴대폰 번호별 인증 통과 상태(인증 시각, 갱신 시각). 이메일 없이 가입하는 1단계 퍼널의 기준이며 인증 후 30분 안에만 가입 가능.
- **naver_publish** — 네이버 발행 이력(draft_id, post_id, status, url, message, attempted_at, published_at)
- **post_reactions** — 글별 반응 집계(post_id, kind=`like`/`star`/`bull`/`caution`, count, updated_at). `(post_id, kind)` 기본키 하나로 모읍니다.
- **post_comments** — 댓글·대댓글(post_id, parent_id(대댓글일 때), **user_id(휴대폰 인증 회원이 남긴 댓글만 · 활동 배지 근거)**, author_name, body, created_at). 대댓글의 대댓글은 2단계를 넘지 않도록 최상위 댓글 밑으로 모읍니다.
- **post_votes** — **v74 1초 관점 투표**(post_id, choice=`positive`/`watch`/`volatile`, voter_key(토큰+IP의 sha256 앞 40자), created_at). `(post_id, voter_key)` UNIQUE 로 1인 1표.
- **plaza_posts** — **v74 종목별 한줄 광장**(symbol, user_id, body, created_at). 읽기는 공개, 쓰기는 휴대폰 인증 회원만.
- **visitor_sessions** — 사람 방문 1건(30분 무활동이면 새 세션). `visitor_id`(익명 난수) · `date_kst` · `started_at`/`last_seen_at` · `source_channel`(인스타그램/쓰레드/텔레그램/네이버/구글/직접 접속/기타) · `referrer_url`·`referrer_host` · `utm_source/medium/campaign` · `landing_path` · `device_type`(모바일/데스크톱) · `max_stage`·`max_stage_label`(1 메인 → 6 가입 완료) · `last_path`·`last_detail_title` · `pageviews` · `journey_json`(화면 이동 순서) · `is_member`. 봇은 이 표에 들어오지 않습니다.
- **visitor_events** — 화면 이벤트 원장(session_id, visitor_id, date_kst, stage, stage_rank, path, detail_title, created_at, dwell_ms). 일별 집계와 퍼널은 이 표에서 계산합니다.
- **bot_hits_daily** — 봇 차단 일별 카운터(date_kst, hits, last_user_agent, last_path, updated_at). 봇 필터가 실제로 작동하는지 운영자가 숫자로 확인합니다.
- **users.password_hash / password_updated_at** — 재방문 로그인용 비밀번호 해시(PBKDF2-HMAC-SHA256 + salt). 예전 DB는 기동 시 `ALTER TABLE` 로 컬럼만 추가하며 기존 회원은 `password_hash` 가 비어 있어, 로그인 시 `password_not_set` 으로 안내하고 문자 1회 재설정으로 넘깁니다.

`published_at`·`topic` 은 brief 의 필수 컬럼에 더해 사실 보존과 초안 품질을 위해 추가한 컬럼입니다.

## HTTP API

| Method | Path | 설명 |
|---|---|---|
| GET | `/` | 메인 (티커·히어로·오늘의 한 장·카운트다운·속보 타임라인·컴플라이언스 푸터) |
| GET | `/signup.html`, `/signup` | 가치 먼저 · 휴대폰 1단계 가입 퍼널 (관심자산 → 3초 브리핑 → 휴대폰 OTP) |
| GET | `/terms.html`, `/terms` | **v78** 이용약관 — 운영사 주식회사 웨일파트너스 · 서비스 내용 · 투자 정보 고지(투자자문·투자일임·종목 추천·수익 보장 아님) · 금지행위 · 지식재산권 · 면책 · 준거법 · 사업자 정보/문의 |
| GET | `/privacy.html`, `/privacy` | **v78** 개인정보처리방침 — 수집 항목(휴대폰 번호·인증 기록·IP·쿠키/세션·UTM·푸시 구독·문의) · 이용 목적 · 보유 기간 · 제3자 제공/처리위탁(솔라피·호스팅·푸시·광고 측정) · 이용자 권리 · 쿠키 거부 · 보호책임자 |
| GET | `/admin` | **302 → `/admin/`** (상대경로 자산이 `/admin.css` 로 풀려 빈 화면이 되지 않도록 슬래시로 넘김) |
| GET | `/admin/` | 운영자 전용 관리자 콘솔 (미로그인 시 로그인 게이트, `noindex`·`no-store`) |
| GET | `/admin/admin.css`, `/admin/app.js` | 콘솔 전용 자산 |
| GET | `/api/ticker` | BTC KRW/USD, 김치프리미엄, 공포탐욕, 롱숏, **펀딩비·미결제약정(PR #42 · 바이낸스 USDⓈ-M → OKX 폴백, 실패 시 값 없음)**, USD/KRW, ETH. 실패 시 `data/market_cache.json` 폴백(`stale: true`) |
| GET | `/api/posts?category=&tag=&q=&importance=&topic=&limit=` | 속보 목록 (importance=S/A/B 필터 · **PR #42**: `topic=exchange-notice` 로 거래소 공지 레이더) + 글마다 `flow`(4단계 네온 순서도) · `reaction_count` · `comment_count` |
| GET | `/api/posts/<id>/engagement` | 상세 모달·글 페이지용 반응 집계 + **1초 관점 투표**(`vote.options/count/pct/total/my_choice/question/official`, `?token=` 로 내 선택 표시) + 댓글·대댓글 트리(`replies`, 회원 댓글은 `display_name`·`badges`) + `comment_count` |
| POST | `/api/posts/<id>/votes` | **v74** `{choice: positive\|watch\|volatile, token}` → 201 첫 표 · 같은 사람(토큰+IP)은 200 `created:false`(1인 1표) + `vote.total/options[].pct`. 잘못된 선택 400 `invalid_choice` · IP 60초 30회 초과 → 429 |
| GET | `/api/plaza?symbol=BTC` | **v74 종목별 한줄 광장** — 종목 칩 6종(`symbols[].count`) + 최근 한 줄(`items[]`, `display_name`·`badges`) + `can_write`(휴대폰 인증 회원 여부) |
| POST | `/api/plaza` | **v74** `{symbol, body}` → 회원만 201(120자·2자 이상). 비회원 401 `member_required` + `signup` 링크 · IP 60초 3건 초과 → 429 |
| POST | `/api/me/nickname` | **v74** `{nickname}` → 2~16자·사칭/연락처/링크 금지 검증 후 저장. 비회원 401 `login_required` · 잘못된 값 400 `invalid_nickname` |
| POST | `/api/posts/<id>/reactions` | `{kind: like\|star\|bull\|caution, delta: ±1}` → 갱신된 반응 카운트(0 미만 불가). **IP 기준 60초 30회 초과 → 429** `rate_limited` |
| POST | `/api/posts/<id>/comments` | `{author_name?, body, parent_id?}` → 댓글·대댓글 저장(익명 허용 · 500자 제한) + 갱신된 engagement. **IP 기준 60초 5건 초과 → 429** `rate_limited` + `Retry-After` |
| POST | `/api/track` | **공개 화면 계측(익명)** — `{visitor_id, session_id, stage, path?, detail_title?, referrer?, utm_source?, utm_medium?, utm_campaign?, screen_w?, webdriver?}`. 사람이면 세션·여정을 기록하고 200, 봇(빈 UA·크롤러·`navigator.webdriver`)이면 기록하지 않고 `bot_hits_daily` 만 올린 뒤 200 `{recorded:false, reason:"bot"}`. 모르는 단계 400 `invalid_stage` · IP 60초 180건 초과 시 조용히 버림 |
| POST | `/api/login` | `{phone, password}` → 200 + `Set-Cookie: claredex_member_session=…`(30일). **문자 발송 없음**. 틀린 비밀번호 401 `bad_password` · 없는 번호 404 `not_member` · 비밀번호 미설정 기존 계정 409 `password_not_set` |
| POST | `/api/logout` | 회원 세션 쿠키 만료(`Max-Age=0`) |
| POST | `/api/password-reset` | `{phone, code, new_password}` → 문자 인증 1회 확인 후 비밀번호 재설정 + 자동 로그인 |
| GET | `/api/me` | 세션 쿠키가 있으면 로그인 회원 정보, 없으면 `{member, signed_in:false}` |
| GET | `/api/me/preferences` | **내 알림 설정** — `{watchlist, sms_enabled, alert_threshold(S_only\|S_and_A), nickname}` + 선택 가능한 목록(`allowed_assets`, `allowed_thresholds`). **쿠키 없으면 401 `login_required`** |
| PATCH | `/api/me/preferences` | 보낸 항목만 저장 `{watchlist?, sms_enabled?, alert_threshold?, nickname?}` → 갱신된 설정 · `changed`. 검증 실패 400(`invalid_threshold`·`invalid_watchlist`·`invalid_sms_enabled`·`nickname_too_long`) · 다른 출처 403 `cross_origin`. PATCH 가 막힌 환경을 위해 `POST /api/me/preferences` 도 같은 동작 |
| GET | `/api/me/alerts` | **내 최근 알림 이력** — 로그인 회원 번호로 나간 비상벨·S/A등급 속보 `alert_logs` 최신 10건(`kind`·`metric_label`·`value_display`·`status_label`·`message`·`created_at`, 속보는 `importance`·`post_id`·`post_url`) + `limit`·`empty_text`. **쿠키 없으면 401 `login_required`** |
| GET | `/api/admin/posts/duplicates` | **중복 글 정리** — 제목에서 날짜·숫자만 다른 공개 글을 묶어 `{groups:[{key,title,count,hidden,keep_id,hide_ids,items}], duplicate_count}` 반환. 자동으로 숨기지 않고 운영자가 1클릭으로 오래된 것만 숨긴다(`POST /api/admin/posts/status`) · 미로그인 401 |
| GET | `/api/naver-drafts` | 초안 목록 (본문 HTML 포함) — **운영자 로그인 필요, 미로그인 401** |
| GET | `/api/calendar` | KST 공식 일정 (중요도 S/A/B·기관·공식 원문 링크·발표 전 확인할 3가지 포함) |
| GET | `/api/calendar.ics` | **PR #42** 공식 일정을 캘린더 앱 구독용 `text/calendar`(RFC 5545 · UTC DTSTART · `TRIGGER:-PT10M` VALARM)로 내려준다 |
| GET | `/api/event-reminders` | **PR #42** 로그인 회원의 일정 알림 예약 목록(쿠키 없으면 401 `login_required`) |
| POST | `/api/event-reminders` | `{event_id}` → 발표 10분 전 알림 예약 저장(회원·일정 단위 1건 · 지난 일정 400 `event_passed` · 최대 20개) |
| DELETE | `/api/event-reminders/<event_id>` | 예약 취소 |
| GET | `/briefing` | **PR #44** 아침 브리핑 화면 — 오늘 확인할 항목 · 오늘 확인 3가지 · 밤사이 공시 · 지표 3칸 · 내 관심자산 · 주간 리포트 · 과거 반응 · 복기 · 알림 방식 |
| GET | `/api/briefing` | **PR #44** 모든 회원에게 같은 형식의 정보 요약(`format_title="오늘 확인할 항목"`) — 밤사이 공식 공시 · 오늘 일정 D-day · 김프/공포탐욕/펀딩비 · 내 관심자산(로그인 시) · 확인 3가지 체크/연속 일수. 개별 조언·매매 제안 없음 · 고지 문구는 화면에서 분리(2026-12-02 제거) |
| POST | `/api/briefing/checkin` | `{item: schedule\|filings\|indicators, checked?}` → 오늘 확인 3가지 기록 + `streak`·`streak_badge`(배지만, 혜택 없음) · 쿠키 없으면 401 |
| POST | `/api/briefing/subscribe` | `{subscribed}` → 아침 브리핑 신청/해제(텔레그램 연결 시 매일 07:30 KST 발송) · 쿠키 없으면 401 |
| GET | `/api/weekly-report` | **PR #44** 주간 리포트 — 이번 주 확인된 공식 원문 건수·분류·일정 상태 · 다음 주 일정. **수익률은 표시하지 않는다** |
| GET | `/api/calendar/reaction-stats?kind=cpi\|fomc\|employment` | **PR #44** 공식 발표 이력 + 공개 캔들(바이낸스 미러 → OKX → 업비트)로 발표 뒤 BTC 1시간·24시간 변동의 중앙값·범위·상승/하락 횟수. 표본 수·기간·산식·`"과거 사례이며 미래를 예측하지 않습니다"` 고지 · 주식 지수는 라이선스로 제외 · 실패한 발표는 `미집계` |
| GET | `/api/recap` | **PR #44** 발표 후 복기 카드 — S등급 발표의 T+0·10분·1시간·24시간 BTC·ETH·원달러·김프 변화(기록·공개 캔들로 계산한 실제 값만) + 원문 핵심 수치. 기록을 놓치면 `미기록`(값을 지어내지 않음) · `"같은 시간대에 이렇게 움직였다"`까지만 |
| POST | `/api/me/telegram-link` | **PR #44** 단방향 텔레그램 봇 1회용 연결 링크 `t.me/<bot>?start=<token>`(30분·1회용) · 쿠키 없으면 401 · 봇 미설정 503 `telegram_unconfigured` |
| GET | `/api/me/telegram` | 텔레그램 연결 상태(로그인 필요) |
| POST | `/api/telegram/webhook/<secret>` | 봇 웹훅 — `/start <token>`이면 `telegram_chat_id` 연결, 그 밖의 메시지는 `고객지원은 https://t.me/claredex_kr 입니다. 개별 투자 상담은 불가합니다.` 한 줄만 응답 |
| GET | `/api/admin/alerts-ops?hours=24` | **PR #44** 알림 발송 운영 — 채널·상태·종류별 건수, 아침 묶음 대기, 회원 발송 방식 분포, 텔레그램 연결·브리핑 신청 수, 최근 발송 이력(운영자 전용) |
| GET | `/api/stats` | 오늘(KST 자정 기준)·최근 확인 건수, 전체 글 수 |
| GET | `/api/auth/channels` | 본인인증 발송 채널 상태(SMTP/Resend·SMS 설정 여부, 샌드박스 여부) |
| POST | `/api/auth/send-email-otp` | `{email}` → 6자리 인증번호 발송(5분 유효, 30초 재발송 대기) |
| POST | `/api/auth/verify-email-otp` | `{email, code}` → 이메일 인증 통과 |
| POST | `/api/auth/send-sms-otp` | `{phone, email?}` → 휴대폰 인증번호 발송 (**이메일 없이도 가능**, 이메일 인증 선행 없음) |
| POST | `/api/auth/verify-sms-otp` | `{phone, code, email?}` → 휴대폰 인증 통과(번호 기준 `phone_auth_state` 기록) |
| GET | `/api/admin/session` | 현재 운영자 세션 상태 `{authenticated, password_source}` |
| GET | `/api/admin/overview` | KPI · 14일 가입 추이 · 카테고리/출처 분포 · 최근 가입/글 · 수집기 상태 (오늘 순방문자·페이지뷰·봇 차단 포함) |
| GET | `/api/admin/analytics?days=14` | **방문자 · 유입경로** — 봇을 뺀 요약(오늘/7일/14일 순방문자·페이지뷰·가입 전환율·봇 차단) · 일별 시리즈 · 유입 채널/UTM/레퍼러 분포 · 화면 도달 6단계 누적 퍼널 · 가입 세부 단계(`signup_steps`) · 게이트 전환(`gate`) · UTM 태그 비중(`utm`) · 체류(`dwell`) · 자동 진단(`diagnostics`) · 최근 30세션 여정. `days` 1~90 · 미로그인 401 |
| GET | `/api/admin/users?q=&provider=&status=&limit=&offset=` | 회원 목록 + 전체 건수 |
| GET | `/api/admin/posts?category=&source=&status=&q=&limit=&offset=` | 글 목록(상태 포함) + 필터 옵션 + 통계 |
| GET | `/api/admin/collector` | 수집기 실행 상태 · 최근 결과 · 로그 |
| GET | `/api/admin/security` | 비밀번호 저장 방식 · 보안 정책 · 감사 로그 |
| GET | `/api/admin/sns-studio?date=` | 오늘의 쓰레드 글(요일별 7종 중 1개) + 7일 포맷 로테이션 미리보기 + 인스타 릴스 기획(후킹·3컷·데이터 펀치라인·캡션) |
| GET | `/api/admin/sns-autopilot` | 오늘 발행 횟수/상한·쿨다운·이슈 키·쓰레드/텔레그램/인스타 자격증명 준비 상태 |
| GET | `/api/admin/comments?q=&limit=&offset=` | 최근 댓글(본문·닉네임·글 제목 검색) + 글 제목·대댓글 수 + 전체 건수 |
| GET | `/api/admin/discussion-question?post_id=` | **v74 오늘의 토론 질문** — 띄운 질문 목록(`items[].post_id/title/question/at`) + 1클릭 프리셋 5종 + 글자 한도 |
| POST | `/api/admin/discussion-question` | **v74** `{post_id, question}` → 등록/수정(120자), 빈 문자열이면 내리기. 글 상단·댓글 최상단 `CLAREDEX 공식 질문` 배지로 고정 · 잘못된 글 404 · 길이 초과 400 |
| DELETE | `/api/admin/comments/<id>` | 댓글 삭제(대댓글 포함) — 운영자 세션 필요 · 없으면 404 |
| POST | `/api/admin/posts/status` | `{id, status}` 공개↔숨김 |
| POST | `/api/admin/posts/delete` | `{id}` 글 삭제(연결 초안 포함) |
| POST | `/api/admin/collect` | 수집기 + 초안 생성 백그라운드 실행 (`202`, 실행 중 `409`) |
| POST | `/api/admin/change-password` | `{current_password, new_password, confirm_password}` → `data/admin_auth.json` 해시 갱신 |
| POST | `/api/admin/totp/setup` | `{restart?}` → 2FA 시크릿 발급(`otpauth_uri` · `manual_key` 32자). 아직 켜지지 않음 · 이미 켜져 있으면 409 |
| POST | `/api/admin/totp/activate` | `{code}` 6자리 확인 → 2FA 켜기(틀리면 400 + 감사 로그) |
| POST | `/api/admin/totp/cancel` | 발급만 한 시크릿 폐기(활성화 전 취소) |
| POST | `/api/admin/totp/disable` | `{password, code}` → 2FA 끄기(시크릿 삭제). 비밀번호/코드 틀리면 400 |
| POST | `/api/signup` | `{phone, watchlist, password?, email?, name?, marketing_agreed?, provider?, alert_rule?}` → **휴대폰 인증 필수 · 이메일은 인증번호 없이 형식만 확인해 저장 · 성함/닉네임 선택**. users 저장(name·password_hash 포함) + 관심자산 즉시 저장 + **30일 세션 쿠키** (201). `alert_rule`(`{metric, operator, threshold, label?}`)을 보내면 지표 알림 조건도 함께 저장. 휴대폰 번호 없음 400 `phone_required` · 번호는 있으나 인증 전 403 `verification_required` · 잘못된 이메일 형식 400 · 잘못된 alert_rule 400 `invalid_alert_rule` · 이미 다른 회원이 쓰는 이메일/휴대폰 409 `email_in_use` |
| GET | `/api/alerts?phone=` | 내 지표 알림 조건 조회(활성 규칙 + 최근 이력). 가입되지 않은 번호 404 `not_member` |
| POST | `/api/alerts` | `{phone, alert_rule:{metric, operator, threshold, label?}}` → 조건 저장·교체(활성 1개) · `{phone, active:false}` → 끄기 |
| POST | `/api/watchlist` | `{email\|phone, watchlist}` → 관심자산 갱신 (이메일 없는 휴대폰 단독 회원은 `phone`) |
| POST | `/api/admin/login` | `{password, totp_code?}` → 200 + `Set-Cookie: claredex_admin=…` (틀리면 401). 2FA 가 켜져 있으면 코드 없이는 401 `totp_required`, 같은 코드 재사용은 401 `replayed_code` |
| POST | `/api/admin/logout` | 세션 폐기 + 쿠키 만료 (`Max-Age=0`) |

## SNS 스튜디오 (`sns_studio.py`)

쓰레드(`@claredex_kr`)와 인스타그램 릴스(`@claredex_kr/reels/`)용 소재를 만든다.

### 쓰레드 — 요일별 7종 포맷 로테이터

`generate_threads_post(date, market_data)` 가 요일에 따라 다른 폼으로 글을 만든다.

| 요일 | 포맷 | 내용 |
|---|---|---|
| 월 | 팩트체크 1줄 반전 | 흔한 말("김프 끝났다") 하나를 오늘 숫자로 뒤집기 |
| 화 | 3초 숫자 카드 | 김프·공포탐욕·롱숏 숫자 3개 |
| 수 | 코인러 POV 공감 | 1인칭 상황극 + 짤방 감성 |
| 목 | 속보 3줄 + D-day | 오늘 속보 2줄 + 지표 1줄, 다가오는 공식 일정 |
| 금 | 찬반 논쟁 1문장 | 갈리는 한 문장 + 롱숏 포지션 반박 |
| 토 | 과거 데이터 비교 | 최근 며칠 공포탐욕·비트 가격 추이 |
| 일 | 다음 주 체크리스트 | 다음 8일 공식 일정 3개 체크박스 |

- `BANNED_PHRASES` 가 `재료로는`, `재료에 확인되는`, `확인 항목입니다`, `도움 됐다면`, `정보 제공 목적`, `투자 권유` 등 기존 AI 상투어를 막는다 (`verify.py`·테스트가 7일치 전부 확인).
- 지표는 `/api/market`·`/api/ticker`·`data/market_cache.json` 어느 모양이든 `normalize_market()` 이 받는다 (`kimchi_premium`/`kimp`/`kimp_pct`, `fear_greed`/`fng`, `long_pct`/`long_short`).

```bash
python3 sns_studio.py threads --date 2026-11-30 --market live
python3 sns_studio.py week --market cache          # 7일치 한 번에
```

### 인스타 릴스 — 1080×1920 MP4 생성기 (움직이는 밈 + 9초)

사용자가 지적한 세 가지(같은 날 똑같은 영상 3개 · 인스타 헤더에 상단 자막 잘림 · 🔇 무음)와
"유행하는 밈을 접목해 계속 뽑아라 / giphy 밈 영상을 활용해라"를 그대로 옮긴 렌더러다.

1. **템플릿 15종 로테이션** — `REELS_TEMPLATES`. 요일 하나로 고정하지 않고
   시장 상태(공포탐욕·김프·급변) + 최근 사용 이력(`recent_reel_templates`)으로 고른다.
   → 같은 날 두 번 돌려도 후킹·씬·템플릿이 겹치지 않는다.
2. **움직이는 밈 2컷 + 실제 지표 패널 1컷 (각 3.0초)** — `giphy_clips.py` · `sns_studio.render_indicator_panel`
   - `assets/memes/giphy_cache/<GIPHY ID>.mp4` 에 캐시. `recent_giphy_ids` 로 연속 재사용 금지.
   - GIPHY 공식 API 키(`GIPHY_API_KEY`)가 있으면 API, 없으면 giphy.com 검색 페이지에서
     클립 ID 를 뽑아 `i.giphy.com/<id>.mp4` 로 내려받는다 — 키 없이도 동작.
   - 클립은 ffmpeg 로 1080×1080 프레임(15fps)으로 미리 구워 `data/sns_assets/giphy_frames/` 에 캐시.
   - **밈 반복 방지 (2026-12-09 사용자 지시: "밈 영상도 계속 다른 것으로 써주고")** — 최근 사용
     이력을 60개(릴스 20편)까지 기억하고, 검색은 후보를 16~24개 받아 최근 것(`exclude`)을 걷어낸
     뒤 남은 것 중에서만 내려받는다. 같은 태그라도 회차(날짜·템플릿·시드)마다 검색어가 달라지고
     (`QUERY_VARIANTS`), 제목 키워드(비트코인·이더리움·급등·급락·공포·etf·금리·청산)는 가운데 컷의
     밈 검색어로 매핑된다(`SIGNAL_QUERIES`). `pick_clip` 은 후보 목록 전체를 해시에 넣어
     새 클립이 쌓이면 선택도 같이 달라진다.
   - **가운데 컷은 정적 요약 카드가 아니라 실제 지표 패널**이다 (2026-12-04 사용자 지적:
     "정적 요약 카드를 그대로 인용하지 말고 실제 지표를 줌인해라"). 업비트 30분봉 12시간
     가격 차트 + 현재가·변동률 + 공포탐욕·김프·롱숏 타일을 실수치로 그리고, 컷이 흐르는 동안
     핵심 숫자(변동률) 쪽으로 천천히 줌인하면서 **빨간 밑줄·빨간 강조선**을 긋는다
     (`_draw_emphasis` · 줌 1.0→1.12 · 0.25초부터 0.45초 동안 자라남).
   - GIPHY 가 막히면 `assets/memes/*.jpg`(정지 밈 24종) → Gemini/AI 이미지 → 자체 생성 밈 카드 순으로 폴백.
3. **씬 위 POV 라벨** — `나` · `내 친구` · `내 계좌` 같은 흰 라운드 박스 라벨을 밈 위에 얹는다
   (히트 릴스 51.5만/41.1만/25.4만 회 형식). 캡션 바와 겹치지 않는 위치에만 놓는다.
4. **상단 후킹 세이프존** — 첫 프레임부터 100% 불투명(페이드 없음). 후킹은
   `y ≥ 0.135h`(인스타 상단 프로필·오디오 바 아래)에서 시작해 `top_h − 0.015h` 안에서 끝난다.
   길어지면 폰트를 자동으로 줄여 절대 헤더에 걸리지 않는다.
5. **하단 펀치라인 세이프존** — `공포탐욕 12 · 롱 73% · 김프 +1.02%` + 한 문장을
   `y ≤ h − 0.10h`(인스타 하단 UI 바 위)에 맞춘다. 자리가 모자라면 폰트 → 브랜드 순으로 줄인다.
6. **오디오 — 실제 BGM 5종 로테이션** (2026-12-09 사용자 지시: "음악이 항상 똑같아.
   다른 음악도 진행해서 만들어 줘") — `assets/bgm/*.mp3` 5종(트랩·다크 펑크·로파이·신스웨이브·
   테크 하우스, 각 ~1분)을 시나리오 mood(프리셋)와 분위기 태그에 맞춰 고르고,
   `recent_bgm_tracks` 로 **직전에 쓴 트랙을 피해** 돌려 쓴다(5종을 한 바퀴 돈 뒤에는 가장 오래된 것부터).
   고른 트랙은 임의 시작 지점부터 `duration` 만큼 잘라 페이드인/아웃 + `loudnorm`(−15 LUFS)으로
   `beat.wav` 를 만든다. `assets/bgm/` 이 없거나 ffmpeg 변환이 실패할 때만 예전 합성 비트
   (`_synthesize_beat`, 120BPM 다크 신스)로 폴백한다 → AAC 160k.
   `ELEVENLABS_API_KEY` 가 있으면 후킹·펀치라인을 나레이션으로 읽어 비트 위에 낮게 믹스한다
   (`ELEVENLABS_VOICE_ID` 기본 `21m00Tcm4TlvDq8ikWAM`, `ELEVENLABS_MODEL_ID` 기본
   `eleven_multilingual_v2`, 나레이션을 끄려면 `SNS_REELS_VOICE=0`). 키가 없거나 호출이 실패하면
   조용히 비트만 쓰고 `info["voice"]` 에 이유를 남긴다.
   `audio_levels`(`max_db`/`mean_db`)로 실제 음량을 재서 무음 릴스(🔇)를 막는다.
7. **알고리즘 길이** — 9.0초 · 3컷 × 3.0초 · 30fps · `+faststart` (완주율·반복재생 목표).

- 한글은 `NotoSansCJKkr`(없으면 시스템 한글 폰트)로만 그린다. 폰트를 못 찾으면 렌더를 중단한다.
- ffmpeg 는 `SNS_FFMPEG` → `imageio_ffmpeg` 바이너리 → `PATH` 순으로 찾는다.
- 렌더 결과의 `scene_sources` 가 씬별로 `giphy` | `indicator` | `meme` | `cli` | `gemini_api` | `fallback` 을 알려준다.
- 밈 자산 갱신: `python3 tools/fetch_memes.py` (없는 것만) — `assets/memes/` 에 파일을 직접 넣어도 된다.

```bash
python3 sns_studio.py reels --date 2026-12-01 --market live \
  --out ../downloads/claredex_reels_20261201.mp4
```

## SNS 발행 게이트 (`sns_schedule.py`) — **급속보 전용**

사용자 지시(2026-12-04 17:48): "개 의미가 없어 / **완전 급속보일때만 올리는것이고**
계속 클레어덱스 홈페이지 주소 같이 올리면서 이런 프레젠테이션 화면같은거 올리지 말라니까?"

일반 글·랜덤 슬롯 발행은 **없다**. 급속보일 때만 텔레그램+쓰레드+인스타 릴스로 나간다.

| 규칙 | 값 |
|---|---|
| 나가는 때 | BTC/ETH 24시간 **±5%**(`SNS_BREAKING_MOVE_PCT`) · 김프 +5%/-2% · 긴급 키워드 S급 속보 |
| 나가는 곳 | 텔레그램 + 쓰레드 + 인스타 릴스 (세 채널 동시) |
| 지표 중복 | 같은 키(btc_move·eth_move·kimp·macro)는 **하루 한 번** — 더 움직여도 반복하지 않는다 |
| 최소 간격 | 급속보끼리 `SNS_BREAKING_MIN_GAP_MIN` (기본 **30분**) |
| 주소 표기 | **넣지 않는다** — 본문에 `claredex.com`·UTM·해시태그·브랜드 홍보 0건 |
| 온체인 인사이트 | SNS 발행 **중지** — `insights_collector.check_and_publish` 는 `disabled` 로 끝난다 |

`collector.py` 는 매 수집 주기마다 `sns_schedule.run_cycle()` 하나만 부른다. 게이트가 급속보라고
판정하면 `sns_autopilot.run(breaking=True)` 이 세 채널로 한 번 올리고, 아니면 아무것도 하지 않는다.

```bash
python3 sns_schedule.py status        # 오늘 발행 기록·판정
python3 sns_schedule.py check         # 지금 급속보인지
```

## 급속보 본문·그래픽 (`sns_breaking.py`)

- **본문** — 사실 3~4줄(`build_copy`): ① 무슨 일 ② 24시간 전 가격 → 지금 가격 ③ 24시간 저점/고점
  ④ 같이 볼 숫자(김프·공포탐욕). 링크·해시태그·브랜드 없음(`check_copy` 로 발행 전 검사).
- **그래픽** — 고정 틀에 숫자만 바꾸는 카드가 아니다(`render_visual`). 업비트 KRW 30분봉 48개를
  받아와 캔들·움직임 구간·저점·현재가·24시간 전 기준선을 그 속보 숫자로 매번 새로 그린다
  (1080×1350, 쓰레드·텔레그램 사진). `GEMINI_API_KEY`/`GOOGLE_API_KEY` 가 있으면 속보 맥락
  배경을 만들어 아주 옅게 깔고, 없으면 같은 차트를 그대로 쓴다.

```bash
python3 sns_breaking.py check                 # 지금 급속보인지
python3 sns_breaking.py sample --out /tmp/x   # 샘플 본문·이미지 생성(발행 없음)
```

## SNS 오토파일럿 (`sns_autopilot.py`) — 급속보 3채널 발행

| 항목 | 값 |
|---|---|
| 발행 조건 | 게이트가 급속보라고 판정했을 때만 (`breaking=True`) |
| 이슈 키(dedupe) | `breaking:{지표}:{날짜}` · `breaking:post:{hash}` — 같은 사건은 다시 올리지 않음 |
| 기록 | `last_post_at` · `posted_keys` · `history`(최근 30건) |
| 실패 | 채널이 모두 실패하면 상태를 소모하지 않고 다음 실행에서 재시도 |

### 발행 채널 (없는 채널은 건너뛴다)

| 채널 | 환경변수 | 동작 |
|---|---|---|
| 쓰레드 | `THREADS_ACCESS_TOKEN` (+ 선택 `THREADS_USER_ID`) | `graph.threads.net/v1.0` 컨테이너 생성 → `threads_publish` (본문 480자 이내) |
| 텔레그램 | `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHANNEL_ID` | `sendMessage` (속보 헤드라인 + 오늘 포맷 본문 + 전문 링크) |
| 인스타 릴스 | `INSTAGRAM_ACCESS_TOKEN` + `IG_USER_ID` | `sns_studio.generate_reels_video` 로 MP4 생성 → Graph API 컨테이너 → 상태 폴링 → `media_publish` |
| 텔레그램 글로벌(영어) | `TELEGRAM_GLOBAL_BOT_TOKEN` (+ `TELEGRAM_GLOBAL_CHAT_ID` 기본 `@claredex_global` · `TELEGRAM_GLOBAL_THREAD_ID` 예 `4`) | **2026-12-24 지시 — 한국 채널(`TELEGRAM_CHANNEL_ID`, `@Clare_PerpDEX`)에 올라오는 모든 글을 실시간 미러링**(`telegram_global_relay.py` daemon, 서버 시작 시 자동) + `sns_autopilot.publish_telegram` 직접 발송 경로 둘 다. 이미지·영상·문서는 원본 `file_id` 그대로(`sendPhoto`/`sendVideo`/`sendAnimation`/`sendDocument`), 본문·캡션은 가독성 있게 영어로 번역(기본 모델 `gemini-3.5-flash-lite` · 폴백 `gemini-2.5-flash`, `thinkingBudget 0`, temperature 0.1, 512 토큰). 캡션 1024자 초과 시 미디어 캡션 + 전체 번역 `sendMessage` 분리 전송. 중복 `message_id`·`sns_autopilot` 이 이미 보낸 글(`mark_mirrored`, 10분)·24시간 넘은 백로그는 건너뛰고 `data/telegram_global_relay.lock` 을 잡은 단일 폴러만 `getUpdates(long-poll 25s, allowed_updates=["channel_post"])` 를 돈다. **구 2026-12-10 규칙(한글 이미지 차단·김치프리미엄 글 차단)은 이 지시로 폐지** — 김치프리미엄도 `Kimchi premium` 으로 번역해 그대로 올린다. 번역기 키(`GEMINI_API_KEY`/`OPENAI_API_KEY`)가 없거나 번역이 실패하면 그 글은 올리지 않고 한국어 발송은 그대로다 |

- 인스타 릴스 MP4 는 `public/media/reels/reels_{YYYYMMDD}_{HHMM}.mp4` 로 저장되고 `https://www.claredex.com/media/reels/{파일}.mp4` 로 공개된다 (Meta 가 `video_url` 로 직접 내려받는다). `server.py` 가 이 경로에 **Range(206) · `video/mp4`** 로 응답한다.- `CLAREDEX_PUBLIC_BASE_URL` 기본값은 `https://www.claredex.com` 이다. localhost 면 Meta 가 영상을 받을 수 없으므로 업로드하지 않고 `not_public_base_url` 로 알린다.
- 토큰이 없으면 크래시하지 않고 dry-run 결과(빠진 환경변수·다음에 할 일)만 돌려준다.
- **글로벌 텔레그램 미러 (PR #91 · 2026-12-24 실시간 relay)** — 한국인용 채널 `@Clare_PerpDEX` 의 글을 `telegram_global_relay.py` 가 `@ClareDEXGlobal_bot` 의 `getUpdates(channel_post)` 로 실시간 감시해 영어로 번역된 사본을 `@claredex_global` 토픽 `4` 에 올린다(이미지 그대로 · 모든 글 번역 · 김치프리미엄 포함). `sns_autopilot.publish_telegram` 이 직접 발송하는 기존 경로도 같은 규칙으로 미러하며, 성공 시 `mark_mirrored(text)` 해시를 남겨 relay 가 10분 안에 같은 글을 두 번 올리지 않는다. 한국어 발송이 실패했거나 `TELEGRAM_GLOBAL_BOT_TOKEN` 이 비면 아무 것도 하지 않고, 미러 실패는 한국어 발송 결과(`ok`·`status`)를 바꾸지 않는다. 회원 1:1 봇 알림·아침 브리핑 DM 은 **미러하지 않는다**(개인 대화 보호). 사전 조건: `@ClareDEXGlobal_bot` 을 `@Clare_PerpDEX` 관리자에 추가. 확인: `python3 telegram_global.py check` · `python3 telegram_global_relay.py check` · `python3 sns_autopilot.py status`(글로벌 줄) · `python3 telegram_global.py translate "본문"`(전송 없이 번역만).
- Graph API 호스트는 토큰 접두어로 자동 선택된다 (`ig_reels_publish.graph_base`).
  - `IGAAO…` 처럼 **IG 로 시작하는 토큰**(Meta 의 `Instagram 로그인이 포함된 API 설정`에서 발급) → `https://graph.instagram.com/v21.0`
  - `EAA…` (Facebook 로그인 방식) → `https://graph.facebook.com/v21.0`
  - `IG_GRAPH_BASE` 를 설정하면 둘 다 무시하고 그 주소를 쓴다 (버전까지 포함, 끝 `/` 는 제거). 예) `IG_GRAPH_BASE=https://graph.instagram.com/v21.0`
  - IG 토큰을 `graph.facebook.com` 으로 보내면 `code 190 · Invalid OAuth access token - Cannot parse access token` 이 난다.
- MP4 생성은 인스타 자격증명이 있을 때만 한다 (`SNS_AUTOPILOT_VIDEO=always` 면 채널과 무관하게 생성).
  **긴급속보(BTC/ETH ±5% 등)는 자격증명과 무관하게 항상 렌더**해 두고, 인스타 토큰이 있으면 바로 올린다.

```bash
python3 sns_autopilot.py status                 # 오늘 횟수·쿨다운·채널 준비 상태
python3 sns_autopilot.py run --dry-run          # 네트워크·상태 변경 없이 쓰레드/릴스 미리보기
python3 sns_autopilot.py run --force            # 새 이슈가 없어도 1건 (상한·쿨다운 유지)
python3 sns_autopilot.py run --force --ignore-cooldown   # 수동 테스트
python3 ig_reels_publish.py --check             # 인스타 토큰·공개 주소 설정 확인
```

운영자 콘솔에서는 `GET /api/admin/sns-autopilot` 로 같은 상태를 본다. `collector` 훅은
`SNS_AUTOPILOT_ENABLED=0` 으로 끌 수 있다.

## 온체인 인사이트 (`insights_collector.py`) — 수집·요약만, **SNS 발행은 중지**

사용자 지시(2026-12-04 17:48): "완전 급속보일때만 올리는것이고 … 이미 툴에 있는거 숫자만 바꿔서 하지 말록"

- **SNS 발행 중지** — `check_and_publish()` 는 `status=disabled` 로 즉시 끝난다(네트워크·상태 변경 없음).
  `SNS_PUBLISH_ENABLED=False` 이며 환경변수로 되살릴 수 없다. 급속보만 `sns_breaking` 이 내보낸다.
- **정적 카드 제거** — `CLARADEX ON-CHAIN BRIEF` 틀에 숫자만 바꿔 끼우던 1080×1080 카드 생성·첨부
  (`render_insight_chart`·`insight_chart_spec`·`chart_path`)를 **완전히 삭제**했다.
- **수집·요약은 남긴다** — 두 소스에서 글을 읽어 한국어 요약을 만드는 기능(`fetch_all`·`summarize`·
  `score_insight`)은 사이트 콘텐츠 재료로 쓸 수 있게 그대로 둔다. 원문 차트는 여전히 내려받지 않는다.
- 출처 표기 금지·중복 ID·신선도 규칙도 그대로다.

```bash
python3 insights_collector.py fetch --json    # 두 소스에서 지금 보이는 글
python3 insights_collector.py check            # 수집·요약만 (SNS 발행 없음)
python3 insights_collector.py status
```

## 인스타 릴스 (`sns_studio.py`) — 벤치마크 3편 형식

사용자가 클레어덱스(@claredex_kr)의 실제 바이럴 릴스 3편을 기준으로 지정했다
("우리는 억단위 투자자" · "코인러 하나도 안 부러워" · "코인 단타를 시작한 나 :").

| 요소 | 규칙 |
|---|---|
| 화면 | 9:16 검은 캔버스. 위쪽에 **크고 굵은 흰색 제목 1~2줄**(노란 요약 도배 없음) |
| 가운데 | **GIPHY 밈 영상 클립 3컷** — 지표 패널·정적 카드 없음. 원본 비율 유지(자르지 않음) |
| 배지 | 둥근 알약: 검은 배지+흰 글씨 `[나] [내 친구]`, 흰 배지+검은 글씨 `[내 계좌]`, 숫자는 색 글씨(`+7%`) |
| 자막 | 밈 아래 경계 안쪽 **굵은 흰 글씨 + 검은 외곽선** 한 줄 (`"장투해야지 ㅇㅈ?"`) |
| BGM | `slowed_phonk`(66BPM 묵직한 808·카우벨) · `trap`(140BPM 롤링 햇) · `lofi`(82BPM 바이닐) 합성 |
| 캡션 | 속보 본문 그대로 — 주소·해시태그 없음 |

`build_reels_script()` 가 시나리오(제목·3컷·배지·자막·무드)를 만들고, `generate_reels_video()` 가
GIPHY 클립을 받아 `_render_frame()` 으로 프레임을 그린다. 급속보 릴스는 실제 숫자를 제목과 배지에
얹는다(`비트코인 -7.60%` / `-7.60%`). ElevenLabs 키가 있으면 짧은 나레이션을 비트 위에 낮게 믹스한다.

```bash
python3 sns_studio.py reels --date 2026-12-04 --market live --out /tmp/reel.mp4
```

### Meta 토큰 준비 (인스타 릴스)

1. 인스타그램 계정을 **비즈니스/크리에이터**로 전환하고 Facebook 페이지와 연결한다.
2. Meta 개발자 콘솔 → 앱 → 제품 **Instagram Graph API** 추가 → `instagram_basic` · `instagram_content_publish` · `pages_show_list` 권한으로 액세스 토큰 발급.
3. `IG_USER_ID` 는 인스타 비즈니스 계정 ID (Graph `me/accounts` → 페이지 → `instagram_business_account.id`).
4. VPS `/root/claredex-v2/.env` 에 두 값을 넣고 `docker compose up -d`.

## G2 + P2-A (PR #42) — 모바일 첫 화면 · 파생지표 센터 · 거래소 공지 레이더 · 공식 일정 허브

- **모바일 우선 히어로 (G2)** — 390×844 첫 화면에서 **가입 CTA 와 오늘 확인된 속보 1건이 스크롤 없이** 보입니다(헤더 58 + 티커 34 + 히어로 ≈ 450px). 카피는 「내 종목 공시·일정, 발표 전 체크리스트부터 발표 후 3초 결론까지」 / 「공식 원문과 확인 시각(KST)만. 찌라시 없이 내 관심자산에 걸린 것만 받습니다.」, CTA 3종은 ① 내 종목 알림 켜기(signup) ② 텔레그램 실시간 속보 ③ 다음 일정 알림 예약(#calendar), 보조로 고객지원(투자 상담 불가)·Pro 대기 신청을 둡니다. CTA 아래 **오늘 실제 속보 증거 카드**는 오늘(KST) 확인된 글의 제목·3초 결론·출처·확인 시각을 그대로 보여 주고, 오늘 글이 없으면 빨간 **[예시]** 배지를 달아 예시임을 명시합니다(없는 속보를 만들지 않음).
- **크립토 파생지표 센터 (P2-A ①)** — `/api/market` 에 **바이낸스 USDⓈ-M 무기한 BTCUSDT 펀딩비(`premiumIndex`)·미결제약정(`openInterest`)** 을 추가하고, 지역 제한(HTTP 451)·장애 시 **OKX BTC-USDT 무기한 스왑**으로 넘어가 실제 응답한 소스를 표기합니다. 둘 다 실패하면 **값을 만들지 않고** `errors` 에만 남깁니다(추측 금지). 메인 패널은 공포탐욕 게이지·롱/숏 비율과 함께 **김치프리미엄 · 펀딩비(8시간 정산·다음 정산 시각) · 미결제약정(BTC 수량·USD 환산)** 을 한 화면에 보여 주고, 각 타일에서 회원은 내 알림 설정의 **지표 조건 알림**으로, 비회원은 가입 화면(`?alert=kimp_high|funding_high`)으로 이어집니다. 회원은 내 알림 설정에서 **김프·공포탐욕·롱비율·펀딩비**의 지표·조건(≥/≤)·임계값을 직접 정해 저장·끄기 할 수 있고, `config.ALERT_METRICS` 에 `funding_pct`(단위 %, 4자리)를 추가해 기존 문자 비상벨 엔진이 그대로 판정합니다. 표기: **「사용자가 설정한 임계값 기준 알림이며 매수·매도 권유가 아닙니다」**.
- **거래소 공지 레이더 (P2-A ②)** — 피드 필터에 **거래소 공지** 버튼(`data-topic="exchange-notice"`)을 넣어 업비트·빗썸·바이낸스의 입출금 중단·유의종목·상장 공지(`posts.topic='exchange-notice'`)만 모아 봅니다. 버튼에 현재 목록의 공지 건수가 붙고, 카드 라벨에는 초록 **거래소 공지** 배지가 붙습니다. API 는 `GET /api/posts?topic=exchange-notice` 로 같은 필터를 제공하며 해석·호재 단정 문구는 쓰지 않습니다.
- **공식 일정 허브 (P2-A ③)** — `GET /api/calendar.ics` 가 일정을 **RFC 5545 ICS**(UTC DTSTART·`TRIGGER:-PT10M` VALARM·원문 링크·확인 3가지)로 내려 주어 구글·애플 캘린더에 그대로 구독할 수 있습니다(정적 호스팅 폴백 `public/data/calendar.ics`). 각 일정 카드에는 **발표 전 확인할 3가지**(기관 발표문에 담기는 항목 — 예: 비농업 고용자 수·실업률·시간당 임금)와 **발표 10분 전 알림 예약** 버튼이 붙습니다. 예약은 로그인 회원의 `event_reminders`(회원·일정 1건, 최대 20개)에 저장되고, **서버 프로세스가 45초마다**(`start_event_reminder_loop`, `CLAREDEX_EVENT_REMINDERS=0` 으로 끔) 그리고 `collector.py --alerts-only` cron 이 돌 때 예약을 확인해 발표 10분 전에 **웹 푸시**로 보냅니다(문자 비용 없음). `claim_due_event_reminders` 선점 기록으로 두 경로가 겹쳐도 한 번만 갑니다. 비로그인은 가입 화면으로 연결됩니다.
- **계측** — `track.js` 에 `derivatives_panel_view · exchange_notice_view · calendar_subscribe_ics · event_reminder_set · watch_add · watch_remove · alert_rule_create · alert_rule_delete` 8종을 등록하고 `db.MICRO_STAGE_*`·여정에 같은 이름을 넣어 어드민 방문자 화면에서 그대로 집계됩니다.
- **검증** — `tests/test_g2_p2a_derivatives_radar_ics.py` 28개 + `verify.py` 633/633. 스크린샷 `browser/g2-mobile-hero-v42.png`(390×844 첫 화면) · `browser/p2a-derivatives-v42.png`(파생지표 센터).

## P2-B (PR #44) — 아침 브리핑 · 주간 리포트 · 오늘 확인 3가지 · 과거 반응 · 복기 · 조용한 알림 · 단방향 봇

- **아침 브리핑 (`/briefing`)** — 모든 회원에게 **같은 형식**의 「오늘 확인할 항목」을 보여줍니다: 밤사이(최근 18시간) 확인된 공식 공시 건수·목록(0건이면 0건이라고 그대로) · 오늘 일정 D-day(발표 전 확인할 3가지·원문 링크) · 지표 3칸(김프·공포탐욕·펀딩비, 지금 값·출처·확인 시각) · 내 관심자산(로그인 시, 오늘 확인된 원문 건수와 업비트 현재가). **개별 조언·매매 제안은 넣지 않습니다.** (고지 박스는 2026-12-02 요청으로 제거 — `notices` 는 빈 목록)
- **오늘 확인 3가지** — 오늘의 일정 · 내 종목 공시 · 지표 3칸을 체크하면 `briefing_checks` 에 회원·날짜별로 남고, **연속 확인 일수**를 배지로만 보여 줍니다(포인트·혜택·거래 유도 없음). 로그인하지 않으면 화면에서만 표시됩니다.
- **주간 리포트 (`GET /api/weekly-report`)** — 이번 주 확인된 공식 원문 건수·분류·상위 글, 이번 주 일정 상태(발표 예정/지남/복기 기록 있음), 다음 주 일정. **수익률·성과 수치는 계산하지도 표시하지도 않습니다.**
- **과거 반응 통계 (`GET /api/calendar/reaction-stats`)** — `release_history.json` 에 담은 **BLS 보도자료 아카이브·연준 FOMC 일정의 실제 발표일**(CPI·고용보고서·FOMC, 2024~2026) + **공개 캔들**(바이낸스 공개 데이터 미러 → OKX → 업비트 폴백)로 발표 뒤 BTC 1시간·24시간 변동의 **중앙값·범위·상승/하락 횟수**를 계산합니다. 응답에는 **표본 수·기간·산식**과 「과거 사례이며 미래를 예측하지 않습니다」가 항상 함께 나가고, 방향 예측 문구는 쓰지 않습니다. **주식 지수(나스닥·S&P 500)는 데이터 라이선스 문제로 제외**했고, 캔들을 못 받은 발표는 값을 지어내지 않고 `미집계`로 셉니다. 계산 결과는 `data/reaction_stats_cache.json` 에 발표 단위로 캐시됩니다(`CLAREDEX_STATS_FETCH=0` 이면 캐시만 사용).
- **발표 후 복기 (`GET /api/recap`)** — S등급 발표(일정 + CPI·고용·FOMC)의 **T+0·10분·1시간·24시간** BTC·ETH·원달러·김프를 기록해 카드로 보여 줍니다. 과거 발표는 **공개 1분/1시간 캔들로 실제 값을 다시 계산**하고(원달러·김프는 당시 실시간 값이 없어 비움), 앞으로의 발표는 서버 루프가 발표 시각에 맞춰 **지금 시세로 기록**합니다. 기록 시점을 놓치면 `미기록`으로 남기고 값을 지어내지 않으며, 문구는 **「같은 시간대에 이렇게 움직였다」까지만** — 발표를 원인으로 단정하지 않습니다. 원문 글의 핵심 수치가 있으면 함께 붙입니다.
- **조용한 알림** — 회원 설정에 `delivery_mode`(**instant 실시간 / daily_digest 하루 한 번 아침 08:00 요약**)와 **회원별 조용 시간**(기본 22:00–07:00 KST, 시작·끝 직접 지정)을 추가했습니다. `daily_digest` 회원의 비상벨·속보는 버리지 않고 `alert_deliveries` 에 `digest_queued` 로 쌓아 두었다가 아침 한 통으로 보내고, 조용 시간에는 보내지 않고 사유를 남깁니다. 문자·푸시·텔레그램 발송은 모두 `alert_deliveries` 에 남고 **`/admin` 알림 발송 운영** 탭에서 채널·상태·종류별 건수, 아침 묶음 대기, 회원 발송 방식 분포, 최근 이력을 봅니다.
- **단방향 텔레그램 봇** — 가입 완료 화면과 내 알림 설정에서 `POST /api/me/telegram-link` 로 **30분·1회용 딥링크**(`t.me/<bot>?start=<token>`)를 받아 봇을 열면 `telegram_chat_id` 가 회원에게 연결됩니다. 이후 사용자가 봇에 무슨 말을 보내든 **「고객지원은 https://t.me/claredex_kr 입니다. 개별 투자 상담은 불가합니다.」 한 줄만** 고정 응답합니다(양방향 상담 없음). 웹훅(`POST /api/telegram/webhook/<secret>`)과 5분 폴링을 모두 지원하고, 연결된 회원에게는 S/A 속보·비상벨을 텔레그램으로도 보내며 아침 브리핑 신청자는 매일 07:30 KST 에 브리핑을 받습니다. 봇 토큰이 없으면 링크를 만들지 않고 「설정 필요」를 그대로 알립니다.
- **계측** — `track.js` 에 `briefing_subscribe · briefing_open · weekly_report_open · event_reaction_stats_view · recap_open · telegram_connect_start · telegram_connect_complete · alert_opt_out` 8종 등록 + `db.MICRO_STAGE_*`·여정 반영.
- **검증** — `tests/test_p2b_briefing_stats_recap_bot.py` 30개 + 전체 `pytest` 512개 + `verify.py` 649/649. 스크린샷 `browser/p2b-briefing-stats-v44.png`(전체) · `browser/p2b-stats-v44.png`(과거 반응) · `browser/p2b-recap-v44.png`(복기) · `browser/p2b-briefing-mobile-v44.png`(390×844).

## 화면

- **메인 (TUPL 톤 · 오프화이트 `#FAF8F4` · 720px 단일 컬럼)** — 시장 지표 티커(항목별 출처 표기) → 히어로 → **오늘의 한 장**(다크 카드 1장, 최근 72시간 S등급 우선 · `내 종목 야간 S등급 비상벨 켜기 →` 는 글 태그에 따라 `signup.html?watch=BTC|NVDA|AAPL|연준·금리` 로 연결) → 주요 속보 캐러셀 → 최신 속보(관심자산 1초 미리보기 BTC·NVDA·AAPL·연준·금리, S/A/B·카테고리 필터, 3줄 요약·시장 영향 한 줄) → 공식 일정(KST 카운트다운·D-day·S/A/B 배지·`이 일정 발표 알림 받기 →`) → 무료/Pro 안내 → 컴플라이언스 푸터.
- **회원가입 (540px 단일 컬럼 카드 · 가치 먼저, 휴대폰 1개만 마지막에)** — **1단계** 관심자산 칩 10종(BTC·NVDA·AAPL·연준·금리·삼성전자·SK하이닉스·ETH·TSLA·나스닥·코스피)을 고르면 `/api/posts`·`/api/calendar` 에서 그 자산의 최근 공식 공시 1~2건과 다가오는 S등급 일정을 즉시 보여줍니다(가입 전 미리 보는 3초 브리핑). **2단계**는 「잠든 사이 내 종목 S등급 기습 공시, 3초 결론으로 깨워드립니다 · 커뮤니티·뉴스가 돌기 전, 내가 정한 기준선만 조용히 짚어드립니다」 아래 **내 폰에 도착할 비상벨 예시**(1단계 관심자산과 지표 조건에 따라 실시간으로 바뀌는 문자 말풍선) → **비상벨 받을 번호**와 「번호 확인」 버튼 + 인증번호 6자리(`/api/auth/send-sms-otp`·`verify-sms-otp`), 그리고 **이메일(선택)** 과 **성함 또는 닉네임(선택)** 입력란이 접힘 없이 바로 노출됩니다. 이메일은 **인증번호 발송·확인 없이 형식만 실시간으로 확인**해 저장하고(비워 두면 휴대폰만), 성함/닉네임은 `/api/signup` 의 `name` 으로 전달돼 `users.name` 과 `/admin` 회원 목록에 그대로 보입니다. 카카오·구글(준비 중) 버튼은 없습니다. 「마케팅 활용 동의」는 체크박스 + `[보기]` 모달(수집·이용 항목, 목적, 제3자 제공, 보유 기간, 거부 권리·불이익, 전송 방법·수신 거부)이며 선택 사항입니다. 완료 화면에는 방금 예약된 관심자산과 **12월 S등급 일정(고용보고서 12/4 · FOMC 12/10 · CPI 12/10)** 카드가 뜹니다. `?watch=FOMC` 처럼 일정에서 넘어오면 `config.EVENT_WATCH_ALIASES` 규칙으로 해당 관심자산을 자동 선택하고 화면 위에 1줄로 안내합니다. 2단계에는 **김프·공포탐욕·롱숏 지표 조건 알림** 패널이 있습니다 — `/api/market` 의 현재 수치(김프·공포탐욕·롱 비율)와 5가지 원클릭 프리셋(🔥 김프 +3.0% 이상 · ❄️ 역프 -0.5% 이하 · 😱 공포탐욕 15 이하 · 🤑 공포탐욕 75 이상 · ⚖️ 롱 비율 65% 돌파), 그리고 직접 숫자 입력. `signup.html?alert=kimp_high` 처럼 들어오면 해당 프리셋이 자동 선택되고, 완료 화면에 설정된 지표 조건이 표시됩니다. 메인 상단에는 「⚡ 김프·공포탐욕·롱숏 1초 비상벨 설정 →」(→ `signup.html?alert=kimp_high`) 바가 있습니다.
- **속보 상세 모달 (사이트 안에서 끝난다)** — 카드 제목이나 호버 시 나타나는 유리질 **`더 보기`** 바를 누르면 `claredex.com` 안의 다크 글래스 모달이 열립니다. 헤더(카테고리·등급 배지·확인 시각·출처 이름) → 제목 → **3초 핵심 요약**(최대 3줄) → **시장 영향** → **네온 'Aha!' 알고리즘 순서도**(`공시·발표 발생 → 핵심 포인트 → 시장·수급 파급 → 지금 확인할 지표` 4단계, 네온 그라데이션 테두리 + `box-shadow` 글로우) → 반응/댓글 → 원문 유형·확인 시각. 순서도는 `content.build_flowchart()` 가 글의 원문·요약·시장 영향에서 계산하므로 **이미 저장된 글과 새로 수집되는 글 모두** 내용에 맞는 4단계가 나옵니다(SEC 8-K 항목 코드·FOMC·한국은행·DART·김프/공포탐욕/시세 급변 등). 외부 사이트로 나가는 `공식 원문 ↗` 링크는 없앴고, 카드 제목도 외부로 이동하지 않습니다. 글에 원문이 제공한 실제 이미지(`og_image`·외부 `image_url`)가 있으면 모달 안에 정리해 보여 주고, 없거나 깨지면 이미지를 감춥니다(클레어덱스가 제목을 다시 그려 만든 OG 카드 PNG 는 제목 중복을 피하려고 모달에서 뺍니다).
- **반응 · 댓글 · 대댓글 (모달 안)** — `👍 좋아요 · ⭐ 별표 · 🔥 호재 · ⚠️ 주의` 버튼은 누른 상태가 브라우저(localStorage)에 남아 다시 누르면 취소됩니다. 댓글은 `닉네임(선택) + 의견 + 등록`, `답글` 을 누르면 인라인 입력이 열려 대댓글이 들여쓰기로 붙습니다. 모두 `post_reactions`·`post_comments` 에 SQLite 로 저장되고(새로고침·다른 기기에서도 유지), 본문은 `textContent` 로만 그려 스크립트가 실행되지 않습니다.
- **S등급 가입 게이트** — `importance === 'S'` 글은 비회원에게 제목 + 한 줄 티저만 보여 주고 순서도·결론을 블러 처리한 뒤 **`무료 가입하고 전체 보기 →`**(`signup.html`)와 **`이미 가입하셨나요? 로그인`** 을 함께 둡니다. 가입·로그인으로 `localStorage.claredex_member === '1'` 이 되면 그 자리에서 잠금이 풀립니다.
- **헤더 로그인 (번호 + 비밀번호 · 문자 0원)** — 로그아웃 상태에서는 `로그인` + `무료 가입`, 로그인 상태에서는 `{닉네임} 님` + `🔔 내 알림 설정` + `로그아웃` 이 보입니다. 로그인 창은 휴대폰 번호 + 비밀번호 한 단계이고, 성공하면 헤더가 바뀌고 S등급이 즉시 열리며 30일 세션 쿠키가 유지됩니다. `비밀번호를 잊으셨나요?` → 문자 인증 1회로 재설정합니다.
- **내 알림 설정 모달 (PR #21 · 다크 글라스)** — 헤더 닉네임 옆 `🔔 내 알림 설정`(모바일에서는 종 아이콘만)을 누르면 회원 전용 모달이 열립니다. **관심종목 칩 10종**(가입 화면과 같은 목록, 선택 상태는 골드 테두리 · 화면 상한 6개) · **알림 등급 `S등급만` / `S+A등급`**(2분할 토글) · **야간 SMS 수신 토글**(22:00–07:00 KST) · **닉네임**(헤더 표시, 비우면 이름으로 복귀) → `저장` 은 `PATCH /api/me/preferences` 로 계정에 저장되므로 기기와 상관없이 유지되고, 저장 즉시 토스트 + 모달 안 안내가 뜨며 헤더 닉네임이 바뀝니다. 쿠키가 없으면 모달 대신 로그인 창이 열리고, 다른 출처의 PATCH 는 403 으로 막습니다. 끈 야간 문자는 비상벨 엔진이 그 시간대에 발송하지 않고 `alert_logs.status='quiet_hours'` 로 남기며, 쿨다운을 걸지 않아 07:00 이후 다시 판정합니다.
- **★ 내 관심종목 카드 배지 (PR #23)** — 이 기기에서 ☆로 담은 종목(`localStorage.claredex_watchlist`) **또는 로그인 계정의 관심종목**(`users.watchlist` → `/api/me` `member_info.assets`)에 맞는 속보 카드는 라벨 줄에 샴페인 골드 알약 **`★ 내 관심종목`**(호버 시 종목명, `data-fav-key` 노출)이 붙습니다. 내 알림 설정의 10가지 관심종목(ETH·TSLA·나스닥·코스피 포함)을 태그로 매칭하며, 모달에서 저장하면 이 기기 '내 종목' 칩에도 함께 반영됩니다.
- **최근 알림 이력 (PR #23 · 내 알림 설정 모달의 저장 버튼 위)** — `GET /api/me/alerts` 로 이 번호에 실제로 나간 비상벨 기록 10건을 최신순으로 보여 줍니다. 한 줄에 지표 라벨·관측값(`+3.42%`, `공포탐욕 12`)·상태 배지(`발송 완료`·`테스트 발송`·`야간 보류`·`발송 실패`)·시각(`11.30 21:10`)이 오고 그 아래 문자 본문이 2줄까지 붙습니다. 기록이 없으면 **`아직 발송된 알림이 없습니다 — 조건이 감지되면 3초 안에 도착합니다`** 를 보여 주며, 모달 본문 스크롤과 별도로 늘 보입니다. **S/A등급 속보(PR #24)** 는 같은 목록에 **`S긴급 속보`/`A주요 속보`** 라벨로 붙고, 문자 본문이 그 글의 `#post-<id>` 바로가기 링크가 됩니다(눌러서 모달로 이동).
- **S/A등급 속보 문자 자동 발송 (PR #24 · collector)** — 새 글이 발행되면 `collector.dispatch_breaking_news_alerts()` 가 회원 설정에 맞춰 문자를 보냅니다. 대상은 `importance` 가 **S/A 이고 `status='published'`** 인 글만(숨김·초안·B등급 제외). 회원별로 **알림 등급**(`S_only` 는 S만, `S_and_A` 는 S·A 모두) · **관심종목**(글 제목·태그·종목명을 가입 화면과 같은 10종 태그 규칙으로 매칭 — BTC·비트코인, ETH·이더리움, NVDA·엔비디아, AAPL·애플, TSLA·테슬라, 삼성전자·005930, SK하이닉스·하이닉스·000660, 나스닥·NASDAQ·NDX, 코스피·KOSPI·KRX, 연준·금리·FOMC·CPI·PCE) · **야간 SMS**(22:00–07:00 KST 에 끈 회원은 보내지 않고 `alert_logs.status='quiet_hours'` 로 남김)를 확인합니다. 문자는 **한 통(SMS 90바이트)** 으로 `[ClareDEX S긴급] 제목 · 결론 claredex.com/#post-<id>` 형태이고(EUC-KR 로 못 적는 기호는 가까운 글자로 바꿈), 같은 사람에게 같은 글은 **`alert_logs` 의 `(phone, post_id)`** 로 다시 보내지 않습니다. 발송 결과는 `sent`/`test_mode`/`quiet_hours`/`failed` 로 남아 `GET /api/me/alerts` 에 그대로 보이며, SMS 자격증명이 없으면 실제 발송 없이 `test_mode` 로 기록됩니다. 발송 중 예외는 수집을 멈추지 않습니다(`source_status['breaking']` 요약).
- **공유 미리보기 카드 (PR #23 · OpenGraph + Twitter)** — 메인·가입 화면 모두 `og:title/description/type/url/site_name/locale` + `og:image`(`https://www.claredex.com/images/og-claredex.png` · **1200×630 PNG 실파일**, `thumbnail.py --og` 로 생성) + `og:image:width/height/type/alt` + `twitter:card=summary_large_image` + `twitter:title/description/image` 를 갖춰 카카오톡·텔레그램·쓰레드·X 에서 남색·금색 럭셔리 카드가 뜹니다.
- **60초 자동 갱신 (탭이 보일 때만)** — `document.hidden` 이면 요청도 렌더도 하지 않고, 보이면 60초마다 `/api/market` 과 `/api/posts` 를 폴링합니다. 시세 리본·공포탐욕 게이지·롱숏 비율은 조용히 다시 칠하고, **새 글은 읽던 피드를 밀지 않고** 필터 아래에 샴페인 골드 알약 `✨ 새 공식 속보 N건 도착 · 지금 보기`(`position: sticky` 로 스크롤 중에도 보임)를 띄웁니다. 누르면 그때 피드·오늘의 한 장·캐러셀·건수가 갱신되고 새로 들어온 카드만 금색 테두리로 2.6초 강조됩니다. 탭으로 돌아오면 60초가 지난 경우 즉시 한 번 맞춥니다.
- **캐시 갱신** — `style.css`·`app.js`·`admin.css` 를 `?v=20261201v24` 로 올려 배포 직후 브라우저가 PR #17–#24 화면을 바로 받도록 했습니다.
- **인터랙티브 마이크로 시각화** — 화면 맨 위 **2px 샴페인 골드 읽기 진행률**(`assets/app.js`, 스크롤 비율) · 비상벨 바 아래 **공포탐욕 SVG 반원 게이지**(`/api/market`의 `fng`, 바늘은 `requestAnimationFrame`으로 부드럽게 회전 · 값에 따라 극단적 공포~극단적 탐욕 색) · **롱/숏 2색 비율 바**(emerald 롱 vs coral 숏, OKX 계정 비율·관측 시각 표기) · 최신 속보 카드의 **스태거 리빌**(`opacity`+`translateY`, `prefers-reduced-motion` 에서는 즉시 표시) · 필터 위 **즉시 검색**(`종목·키워드 검색`, 제목·요약·태그·출처를 90ms 디바운스로 걸러내고 맞는 글자를 골드 형광펜 `<mark>` 로 표시, `/` 키로 포커스, 결과 건수 표시) · 상세 모달의 **`공유 링크 복사`**(`#post-<id>` 주소를 클립보드에 복사 · `링크가 복사되었습니다` 토스트 · 그 주소로 들어오면 해당 글 모달이 바로 열림).
- **운영자 페이지(/admin)** — 비밀번호 로그인 게이트 → **콘텐츠 관리의 `상태 전체 / 공개 / 숨김` 필터 + 행별 `숨김·공개` 1클릭 토글**, 그리고 **`중복 글 정리` 패널**(PR #23: 제목에서 날짜·숫자만 다른 공개 글을 묶어 `오래된 것 N건 숨기기` 한 번으로 최신 1건만 남김 · 숨긴 글은 표에서 언제든 복원) → 초안 목록, 제목/서식 유지 본문/HTML/태그/이미지 링크 복사, 미리보기·HTML·텍스트 탭, 로그아웃. 정적 프리뷰에서는 초안 대신 비공개 안내를 표시합니다.

### 상세 모달·글 페이지 커뮤니티 (v74)

- **1초 관점 투표** — 본문·잠금 보상 아래(모달은 반응 버튼 위)에 `이 이슈, 시장에 어떤 영향일까요?` 와 **`긍정 요인` / `신중·관망` / `단기 변동`** 세 칸이 있습니다. 비회원도 클릭 한 번으로 참여하고 즉시 비율(%)을 보며, 브라우저 토큰+IP 로 **1인 1표**(다시 눌러도 표가 늘지 않음). 운영자가 그 글에 `오늘의 토론 질문`을 띄우면 투표 질문이 그 질문으로 바뀌고 `공식 질문` 배지가 붙습니다. 저장은 `post_votes`, 결과 비율은 화면에서 계산합니다.
- **글 페이지 댓글·대댓글** — `/p/<id>` 에도 댓글 창을 전면에 두었습니다. 읽기는 누구나, **비회원이 쓰려 하면 `10초 휴대폰 인증으로 의견 남기기 →`**(`/signup.html?from=comment&next=/p/<id>`)로 가입으로 이어집니다. 회원 댓글은 서버가 정한 표시 이름(닉네임 → 이름 → `투자자·0000`)으로 저장되고, 본문 옆에 **실제 DB 활동 배지**(`첫 의견` · `토론 참여(3건+)` · `종목 광장(3건+)` · `연속 출석 N일`)가 최대 2개 붙습니다. 댓글 자리에서 **닉네임 변경**(`POST /api/me/nickname`)도 바로 됩니다.
- **종목별 한줄 광장** — 메인 `최신 속보` 아래 **`BTC · ETH · 삼성전자 · SK하이닉스 · NVDA · 연준·금리`** 칩을 누르면 그 종목의 한 줄 의견이 전환됩니다(칩에 실제 건수 표시). 읽기는 누구나, 한 줄 남기기는 휴대폰 인증 회원(120자)이며 작성 즉시 목록에 반영됩니다.
- **피드 카드 참여 표시** — 실제 `투표 N명 · 댓글 N개` 가 1건 이상일 때만 카드 하단에 작게 표시합니다(0건이면 칸 자체가 없음).
- **어드민 `오늘의 토론 질문`** — `/admin/#comments` 상단 패널에서 글을 고르고 **프리셋 5종을 한 번 누르면** 바로 등록됩니다(직접 입력·내리기도 가능). 등록된 질문은 글 상단과 댓글 최상단에 `CLAREDEX 공식 질문` 배지로 고정되고, 글 페이지 투표의 질문이 되며, `/admin/#posts` 의 각 글 `질문` 버튼으로도 그 자리로 갈 수 있습니다.

## 공식 일정(카운트다운) 데이터

`calendar.json`(저장소 루트)에 기관 공식 일정 페이지에서 확인한 7건을 넣었습니다. 화면·API·정적 스냅샷은 `config.load_calendar()` 가 정규화한 결과(중요도 S/A/B·라벨·기관·발표 시각·공식 원문 링크)를 그대로 씁니다.
예전 배포본이 쓰던 `data/calendar.json` 은 읽기 폴백으로만 남겨 두었습니다(볼륨 보존).

## 네이버 블로그 자동화 범위

네이버는 2020년 글쓰기 API를 종료해 자동 발행은 **Playwright + 저장된 로그인 세션(storage state)** 으로 처리합니다(`naver_publish.py`).
호스트 cron 이 10분마다 `collect.sh` 를 실행하면 `collector.py --max-new 5` 가 새 공식 발표·공시·급변 속보를 5건까지 사이트에 올립니다. 네이버 블로그는 고정 시각이 아니라 `naver_schedule.py` 가 날짜마다 정하는 랜덤 2슬롯(오전 05:00~09:59 · 오후 15:00~20:59 KST, 간격 6시간 이상)에만 `naver_drafts.py` → `naver_publish.py --limit 1` 이 돌아 하루 최대 2건이 올라갑니다.
아침 공시 요약은 `digest.py` 가 같은 실행에서 처리합니다. 06:00~11:59 KST 슬롯에 하루 한 번, 직전 영업일 DART 접수분(국내주식)을 유형별로 묶어 `topic='daily-digest'` 글 1건을 올립니다(접수 8건 미만이면 만들지 않음). 웹 푸시·SNS 로는 내보내지 않고, `/api/briefing` 의 `digest` 칸과 피드에서 진입합니다. 결과는 `/admin` 수집기 탭의 `digest` 줄에 남습니다.
세션 파일(`data/naver_state.json`)이 없으면 발행을 시도하지 않고 `status="no_session"` 으로 기록하며, `/admin` 수집기 탭에 그대로 표시됩니다. 세션 만드는 방법은 `naver_publish.py` 상단 주석 참고 (`python naver_publish.py --login` → `data/naver_state.json` 을 서버로 복사).
초안에는
- SEO 제목(50자 이내)과 키워드 5~8개,
- 3줄 요약 + 시장 영향 해석 + 원문 출처/확인 시각,
- `https://t.me/Clare_PerpDEX` 로 연결되는 클릭 이미지,
- 주제별 텔레그램·웹 CTA(최근 10개 초안과 `difflib.SequenceMatcher` 로 비교해 가장 덜 겹치는 조합 선택),
- 하단 투자 유의 고지(디스클레이머) — 신고 상태를 단정하는 문구는 넣지 않음
가 들어갑니다.

> 초안 본문 이미지 URL은 `CLAREDEX_PUBLIC_BASE_URL`(기본 `https://www.claredex.com`) 기준입니다. `public/images/posts/*.png` 를 실제 도메인에 배포해야 네이버에서 이미지가 보입니다.

## 방문자 분석 — 봇을 뺀 사람 방문과 화면 여정

"누가 · 어디서 · 어디로 · 어느 화면까지 봤나"를 운영자 화면(`/admin/#visitors`)에서 바로 본다.

### 봇 제외

| 구분 | 처리 |
|---|---|
| 사람 | `public/assets/track.js` 가 첫 화면에서 `POST /api/track` (UA 가 정상 브라우저) |
| 크롤러·스크립트 | UA 표식(`bot`·`crawler`·`googlebot`·`GPTBot`·`ClaudeBot`·`curl/`·`python-requests`…), 빈 UA, prefetch 헤더 → 기록하지 않고 `bot_hits_daily` +1 |
| 자동화 브라우저 | `navigator.webdriver === true` 를 보내면 봇으로 처리 |
| 운영자·모니터링 | `/api/health`·`/admin/*` 요청은 방문자·봇 카운터 어디에도 안 들어간다 |

봇 필터는 카운터로 검증한다 — "오늘 봇 차단 N건"이 0에서 늘지 않으면 필터가 돌지 않는 것이다.

### 6단계 화면 도달

| 단계 | 보내는 시점 |
|---|---|
| 1 메인 도착 | 메인 페이지 로드 (레퍼러·UTM 을 sessionStorage 에 고정) |
| 2 피드 탐색 | 40% 이상 스크롤, 필터·검색·관심종목·‘내 종목만’ 클릭 |
| 3 상세 모달 | `더 보기` 상세 모달 열기 (`detail_title` 로 글 제목 함께) |
| 4 비상벨·일정 | 3초 비상벨 시뮬레이터·공식 일정 알림·내 알림 설정 |
| 5 가입 화면 | `signup.html` 로드 |
| 6 가입 완료 | 가입 성공 (`afterSignup`) |

`landing`·`signup_view` 만 페이지뷰로 세고(스크롤·클릭은 페이지뷰가 아니다), 퍼널은 **그 화면 이상까지 간 세션(누적)** 을 센다 — 카드를 스크롤 없이 바로 눌러 상세로 가도 앞 단계가 0으로 찍혀 이탈률이 뒤집히지 않는다. 화면에는 누적(`reached`)과 그 화면에서 직접 머문 수(`exact`)를 함께 보여 준다.

### 세부 단계(어디서 손을 떼는지)

| 단계 | 보내는 시점 |
|---|---|
| `s_gate_hit` | S등급 잠금 카드·무료 가입 게이트 버튼 클릭 (상단 ‘내 폰으로 받기’·잠금 CTA·전환 바) |
| `signup_phone_start` | 가입 화면 전화번호 입력란 포커스·입력 (1회) |
| `signup_otp_sent` | 인증번호 발송 성공 (1회) |
| `dwell` | 페이지 이탈(`pagehide`/`visibilitychange`) 시 체류 시간(ms)만 — 개인정보 없음 |

가입 화면은 `가입 화면 → 전화번호 입력 → 인증번호 발송 → 가입 완료` 4단계로 따로 세고, 어드민 첫 화면의 **🩺 자동 병목 진단 · 보완 처방** 카드가 가장 약한 구간 1순위와 바로 할 일을 심각도(주의/보통/양호)와 함께 보여 준다(세션이 5건 미만이면 비율로 단정하지 않고 ‘표본’이라고 밝힌다).

### UTM 자동 부착

텔레그램·쓰레드·인스타그램·네이버 블로그로 나가는 클레어덱스 링크에는 `utm.py` 가 `?utm_source=telegram|threads|instagram|naver_blog&utm_medium=social` 을 붙인다(우리 사이트 주소만, 이미 `utm_source` 가 있으면 그대로).

### 유지 범위

- `visitor_id` 는 이 기기의 `localStorage` 에 남는 익명 난수, `session_id` 는 탭의 `sessionStorage`(30분 무활동이면 새 세션) → 메인 → 가입 화면으로 이어져도 같은 여정으로 남는다.
- 첫 유입 경로는 탭 저장소에 처음 한 번만 고정한다(가입 화면에서도 원래 인스타·쓰레드 유입이 유지된다). 같은 사이트 안 이동은 새 유입으로 치지 않는다.
- 이름·번호·이메일·IP 는 보내지도 저장하지도 않는다. 관리자 화면에는 `익명 · 7F3A` 같은 태그만 보인다.

## 글 품질 엔진 · 운영 보드 (PR #37)

수집한 글을 제목만으로 요약하지 않습니다. **원문 본문을 읽어 확인한 사실로만** 쓰고, 확인이 안 되면 자동 발행하지 않습니다.

- **글 구조**: 제목 · 3초 결론 1문장(`conclusion`) · 핵심 수치(`key_numbers`) · 영향 자산(`affected_assets`) · 원문 링크 · 확인 시각(KST)
- **원문 본문 읽기**: `collector.fetch_article_text()` 가 연준·한국은행·SEC(8-K/10-Q)·BEA 등 원문 페이지에서 본문만 추출합니다. `CLAREDEX_FETCH_ARTICLE=0` 으로 끌 수 있습니다.
- **초안 보류(draft)**: 본문을 못 읽었거나(`source_unreadable`) 수치를 못 찾으면(`no_numbers`) `posts.status='draft'` 로만 저장합니다. 초안은 공개 API·첫 화면·문자·푸시·SNS 어디에도 나가지 않고, 운영자가 콘텐츠 관리에서 확인합니다.
- **품질 점수**: `content.evaluate_quality(post)` → 0~100점 + 경고 사유(`quality_flags`: 템플릿 상용구 · 원문 수치 없음 · 사건 미확인 · 원문 미확보 · 발표 시각 미확인 · 문장 반복). 옛 글은 `db.init_db()` 가 저장된 문장만으로 다시 계산합니다(네트워크 없음).
- **상용구 금지**: `content.TEMPLATE_BOILERPLATE_PATTERNS` 에 걸리는 문장은 요약에서 빼고, 남아 있으면 감점·초안 보류합니다.

어드민(`/admin/`) 새 화면:

| 화면 | 내용 | API |
|---|---|---|
| 대시보드 · 콘텐츠 상단 | 품질·운영 경고 배지 5종(템플릿 반복 · 초안 보류 · 국내주식 0건 · 수집 지연 · 첫 화면 프리로드), 손볼 글 목록 | `GET /api/admin/quality` |
| 방문자 · 유입경로 | **CTA 성과 보드** — `cta_id` 별 클릭 → 가입 시작 → 인증 완료 → 푸시 허용 → 문의 클릭(같은 세션 기준) | `GET /api/admin/analytics` 의 `cta_funnel` |
| 문의 · Pro 리드 | 채널·유입·보고 있던 글·연락처·상태·운영자 메모, 상태/메모 저장 | `GET /api/admin/leads`, `PATCH /api/admin/leads/<id>` |
| 카피 · 오늘의 한 장 | 히어로 메인/서브 카피와 오늘의 한 장(제목·3초 결론·출처·확인 시각·영향 자산)을 저장하면 `/` 첫 HTML(SSR)에 즉시 반영. `site_settings` 테이블 사용 | `GET/PATCH /api/admin/editorial` |
| 네이버 블로그 초안 | 초안마다 문맥 경고: 본문 이미지의 텔레그램 링크 · 중간/하단 텔레그램 안내 · 클레어덱스 인사이트 안내 · 이전 초안과 같은 문장 | `GET /api/naver-drafts` 의 `context_issues` |

```bash
python3 naver_drafts.py --check   # 초안 문맥 검사만(생성 없이)
```

- 새 환경변수 `CLAREDEX_DB_PATH` — 검증·도구가 다른 DB 파일을 가리킬 때만 씁니다(운영 기본값은 그대로 `data/claredex.db`).

## 검증 결과 (요약)

`python3 verify.py` → **902/902 통과** · `python3 -m pytest` → **1088 passed**
- 신규 가입 텔레그램 알림(v78): 새 회원·번호 최초 등록에서만 한 통(데몬 스레드, 타임아웃 5초), 재로그인·설정 저장 0건, 본문에 번호·마케팅 동의·유입 출처(`utm_*`, 없으면 직접 유입)·시각(KST)·어드민 링크, 연결 우선순위 `site_settings`→`ADMIN_ALERT_TELEGRAM_*`→`ADMIN_TELEGRAM_*`→`TELEGRAM_BOT_TOKEN/CHAT_ID`, 어드민에서 토큰 마스킹·테스트 발송·`getUpdates` 채팅 ID 찾기 — `tests/test_admin_alert_telegram.py` 15개
- 글 품질 엔진(PR #37): 템플릿 상용구 없는 3초 결론·핵심 수치·영향 자산 구조, 원문 수치 미확인 → `draft` 보류(문자·푸시·SNS 제외), 품질 점수 감점(상용구·수치 부재·사건 미확인·문장 반복), CTA 성과 보드(버튼별 클릭→가입→인증), 리드 상태/메모 PATCH, 히어로·오늘의 한 장 편집기 → 첫 HTML 반영, 네이버 초안 문맥 경고 — `tests/test_quality_editorial_leads.py` 20개
- 급속보 전용 발행(2026-12-04): 일반·랜덤 슬롯 제거, `insights_collector` SNS 발행 `disabled`, 같은 지표 하루 1회·최소 30분 간격, BTC/ETH ±5%·김프 급변·S급 긴급 속보만 텔레그램+쓰레드+릴스 — `tests/test_sns_schedule.py` 15개
- 방문자 · 유입경로(봇 제외): 봇 판별(빈 UA·크롤러 18종·`navigator.webdriver`·prefetch, CUBOT 기기명 오탐 없음), 레퍼러/UTM 분류(`l.instagram.com`·`threads.net`·`t.me`·`m.search.naver.com`·`google.com`·직접·기타), 세션 여정 진행(최고 단계 유지·중복 breadcrumb 방지·페이지뷰 정의·가입 완료 회원 표시), 분석 페이로드(요약·일별 14일·유입/UTM/레퍼러·6단계 퍼널·최근 여정·빈 DB 0), `POST /api/track` 사람 200/봇 미기록/잘못된 단계 400, `GET /api/admin/analytics` 401, 봇 페이지 GET 카운터 증가·`/api/health`·`/admin/` 제외, 계측 스크립트·관리자 탭 존재 — `tests/test_visitor_analytics.py` 38개
- 급속보 본문·그래픽: 링크·해시태그·브랜드 0건(3~4줄), 고정 카드 대신 업비트 30분봉 캔들·저점·현재가를 매번 새로 그리는 `sns_breaking.render_visual`(1080×1350 PNG), 정적 `ON-CHAIN BRIEF` 카드 코드 삭제 — `tests/test_sns_autopilot.py` · `tests/test_insights_collector.py`
- 온체인 LLM 프롬프트: `LLM_PROMPT.format()` 이 JSON 예시 중괄호(`{{"title": …}}`) 때문에 `KeyError: '"title"'` 로 죽던 문제 수정, `GEMINI_API_KEY` 를 넣은 `_llm_summary()` 호출(프롬프트 치환·응답 파싱·`llm:gemini` 엔진)·본문의 중괄호 안전·키 없음/네트워크 실패 시 템플릿 폴백 — `tests/test_insights_collector.py` `LlmPromptTest` 4개
- S/A등급 속보 문자(PR #24): `S_only`/`S_and_A` 필터, 관심종목 10종 매칭, 야간(23:30 KST) 야간 문자를 끈 회원 미발송 + `quiet_hours` 기록, 같은 회원·같은 글 중복 차단, 숨김·초안·B등급 제외, 실패·테스트 모드 기록, 문자 1통(90바이트)·`#post-<id>` 링크, `GET /api/me/alerts` 의 `S긴급 속보`/`A주요 속보` 라벨·`post_url` — `tests/test_breaking_alerts.py` 17개
- 개인화·공유·중복 정리(PR #23): `GET /api/me/alerts` 401(쿠키 없음)·200(최신순·10건 상한·상태 라벨·빈 상태 문구), `GET /api/admin/posts/duplicates` 401·200(최신 1건 유지 · 숨길 후보), `db.post_title_key`/`duplicate_post_groups`, OG·Twitter 메타태그와 실재하는 1200×630 `og:image`, 배지·최근 알림 마크업 — `tests/test_personalization_og.py` 15개
- ★ 내 관심종목 배지 · 최근 알림 이력 · 중복 글 정리 1클릭 숨김 — Playwright 1440×900 / 390×844 실측(NVDA 카드 2장 배지, 모달 알림 3건, 운영자 숨김 후 0→1건, 콘솔 에러 0, 가로 넘침 0)
- 내 알림 설정(PR #21): `GET`/`PATCH /api/me/preferences` 401(쿠키 없음)·200(조회/수정)·저장 유지·닉네임 비우기, 잘못된 등급/관심종목/불리언/20자 초과 닉네임 400, 다른 출처 PATCH 403 `cross_origin`, `users.nickname·sms_enabled·alert_threshold` 컬럼(기본 `sms_enabled=1`) — `tests/test_member_preferences.py` 14개
- 야간 문자 게이트: 야간(22:00–07:00 KST)에 끈 회원은 미발송 + `quiet_hours` 기록 + 쿨다운 없음, 기본값·비회원 번호는 지금처럼 발송 — `tests/test_member_preferences.py`
- 60초 자동 갱신: `document.hidden` 가드 · 새 글 알약(스크롤 중 sticky) · 누르면 피드 반영·새 카드 강조 — Playwright 1440×900 / 390×844 실측(콘솔 에러 0, 가로 넘침 0)
- 상세 모달: 카드에서 `공식 원문 ↗` 제거·제목이 모달을 여는지, 네온 순서도 4단계(글마다 `flow` 계산), S등급 잠금·블러·가입/로그인 게이트, 반응 토글(0 미만 불가)·댓글·대댓글 트리·빈 댓글/500자 초과/없는 부모 400, 없는 글 404
- 재방문 로그인: 가입 시 PBKDF2 해시 저장(평문 없음)·30일 세션 쿠키(`Max-Age=2592000`), `POST /api/login` 번호+비밀번호 200/401/404, `GET /api/me` 세션 조회, 비밀번호 미설정 기존 계정 409 `password_not_set`, 문자 1회 재설정 후 자동 로그인·이전 비밀번호 거부
- 운영자 가입 알림: 설정이 없으면 발송 안 함(공개 채널 오발송 방지), 설정 시 데몬 스레드로 1통(성함·번호·관심자산·비상벨)
- SNS 스튜디오: 미로그인 `/api/admin/sns-studio` 401, 7일 로테이션 포맷 중복 없음·금지 상투어 0건, 릴스 후킹·3컷·데이터 펀치라인 응답, 잘못된 `date` 400 — `tests/test_sns_studio.py` 35개(로테이션·금지어·지표 정규화·템플릿 15종·연속 중복 금지·세이프존·밈 서재·GIPHY 클립·H.264/AAC 렌더·무음 방지)
- SNS 오토파일럿: 미로그인 `/api/admin/sns-autopilot` 401, 일일 2건 상한·4시간 쿨다운·이슈 키 중복 방지·`--force`·dry-run/`no_credentials` 안전 종료, 인스타 토큰 미설정 dry-run, `tests/test_sns_autopilot.py` 48개
- 인스타 릴스 공개 미디어: `/media/reels/*.mp4` 200 `video/mp4`·`Accept-Ranges`, `Range` 206/416, 없는 파일 404, 상위 경로 403
- 지표 조건 알림: `alert_rules`·`alert_logs` 필수 컴럼, `POST /api/signup` + `alert_rule` 201·SQLite 저장(지표·연산자·임계치·6시간 쿨다운·회원 연결), 잘못된 지표·범위 밖 임계값 400 `invalid_alert_rule`, `GET /api/market` 지표, `GET`/`POST /api/alerts` 조회·변경·끄기(활성 1개 정책), 관리자 회원 목록의 지표 알림 요약
- 비상벨 엔진: 임계치 도달 시 `[클레어덱스 비상벨]` 1줄 발송 · 6시간 쿨다운 내 중복 차단 · 미도달/지표 없음 미발송 · 공포탐욕 조건 · 발송 실패는 실패 기록 후 재시도 가능 · SMS 미설정 시 `test_mode` 안전 반환
- 3개 테이블·필수 컬럼(중요도 `posts.importance` 포함), `sha256(source_url)` 일치·중복 없음, 3줄 요약·태그·KST · 금지 표현 없음, 9개 썸네일 1200×630 PNG
- 중요도: 모든 글 S/A/B 유효값 + 라벨, `content.fed_post` 생성 시 등급 계산, `posts.importance` 저장·재조회, `/api/posts?importance=S` 필터
- 공식 일정: `calendar.json` 정규화(중요도·라벨·기관·원문 링크), watch→관심자산 매핑, 발표 시각 오름차순, `/api/calendar` 응답
- 가입 화면: 관심자산 목록 = `config.WATCHLIST_ASSETS`, 일정→관심자산 매핑 = `config.EVENT_WATCH_ALIASES`, `?watch=` 자동 선택, 실제 OTP·가입 API 연동, 카카오·구글(준비 중)·성함 필수 입력 제거, 3초 브리핑·비상벨 카피·12월 S등급 일정 카드, 540px 단일 컬럼
- 메인 CTA: `내 종목 야간 S등급 비상벨 켜기 →` · `고른 자산 S등급 급변 시 문자로 바로 받기 (광고 전화 0건) →` · `30초 만에 무료 비상벨 켜기 →`
- 메인: `오늘의 한 장` CTA 의 `watchKeyForPost` 연결, 관심자산 칩 4종, 화면 순서(티커→히어로→오늘의 한 장→최신 속보)
- 글 1건당 초안 1건, 키워드 5~8, 텔레그램/웹 링크·고지·이미지 링크 포함, CTA 최대 유사도 0.40
- HTTP: `/`, `/signup.html`, `/signup`, `/admin`(**302 → `/admin/`** · `no-store`·`noindex`), `/admin/`(관리자 콘솔 200), `/admin/admin.css`·`/admin/app.js`, `/assets/style.css`·`/assets/app.js`, `/images/posts/1.png`, `/api/ticker`, `/api/posts`(+category·q·importance), `/api/stats`, `/api/calendar` 200 / `/admin-blog.html`·`/admin-blog` 404
- 스팸 방지: 댓글 5건/60초 초과 → 429 `rate_limited` + `잠시 후 다시 시도해 주세요` + `Retry-After`, 반응 30회/60초 초과 → 429 (형식 오류 400 은 세지 않음)
- 운영자 댓글 관리: `GET /api/admin/comments` 목록·건수, 미로그인 `DELETE /api/admin/comments/<id>` 401 → 세션 있으면 200·DB에서 사라짐 → 재삭제 404
- 공포탐욕 일일 글: 지수 날짜(KST) 추출, 자정 직후 실행도 전날 지수 키(=1건), `published_at` 이 관측 시각 `+09:00`(15시간 앞당김 없음), 오늘 지수가 아니면 `filter_shock_signals` 가 건너뜀, 같은 날 같은 지수는 DB 1건
- 관리자 API 보호: 미로그인 `/api/admin/*`·`/api/naver-drafts` 전부 401 → 틀린 비밀번호 401 → `login` 200·`HttpOnly; SameSite=Lax` 쿠키
- 대시보드: KPI 6종·14일 가입 추이(빈 날 0 포함)·분포·최근 목록 / 회원 목록 / 글 목록(상태)
- 콘텐츠: 숨김 전환 시 공개 `/api/posts` 에서 제외 → 재공개, 임시 글 삭제 후 DB에서 사라짐
- 비밀번호 변경: 현재 비밀번호 오류 401 · 10자 미만/확인 불일치 400 · 성공 200 → `admin_auth.json` 에 평문 없이 PBKDF2+salt(0600) → 이전 비밀번호 401 · 새 비밀번호 200 → 파일 재로딩 시에도 새 비밀번호만 통과
- 어드민 2FA(TOTP): RFC 6238 공식 시험값 6건 일치 → 꺼짐 상태 로그인은 기존과 동일 → 발급(`otpauth://` URI + 32자 키) → 확인 전에는 2FA 요구 없음 → 틀린 코드 활성화 400 → 맞는 코드 활성화 200 → 코드 없는 로그인 401 `totp_required` → 틀린/재사용 코드 401(`replayed_code`) + 감사 로그 → 맞는 코드 200 + 쿠키 → 비밀번호+코드로 끄기 200 → 다시 비밀번호만으로 로그인
- 수집 작업: 스텁 단계로 시작→완료 상태 파일 기록, 30초 내 재실행 거부
- 정적 프리뷰: `export_static.py` 가 `public/data/naver-drafts.json` 을 만들지 않음, `posts.json`·`calendar.json` 에 중요도 포함, `stats.json` 생성, 숨김 글 미포함, `public/admin` 에 비밀번호·DB 파일 없음
- POST `/api/signup` 201 → `/api/watchlist` 200 → SQLite 저장 확인, 같은 이메일 재가입 시 관심자산 보존, 잘못된 이메일 400, 미지원 자산 4xx, 없는 경로 404, 상위 경로 403, 테스트 서버 정상 종료
- 휴대폰 1단계: 이메일 없이 `send-sms-otp` → `verify-sms-otp` → `POST /api/signup` 201(이메일 NULL·provider=phone·관심자산 저장), 휴대폰 기준 `/api/watchlist` 200, 관리자 회원 목록에서 이메일 없는 회원 검색·표시(UNIQUE·목록 안 깨짐)

## GitHub Pages 정적 프리뷰

서버 없이 화면만 그대로 확인할 수 있도록 정적 스냅샷 배포를 넣었습니다.

```bash
python3 export_static.py   # data/*.json + DB → public/data/{posts,ticker,calendar,stats}.json
./sync_docs.sh             # 내보내기 + public/ → docs/ 복사
./deploy_pages.sh          # 위 둘 + 커밋 + push + 라이브 200 확인 (평소엔 이것만 실행)
```

- **라이브 URL**: https://kylesung0901-ops.github.io/ClareDEX/ (공개)
  - 회원가입: https://kylesung0901-ops.github.io/ClareDEX/signup.html
  - 운영자 페이지: https://kylesung0901-ops.github.io/ClareDEX/admin/ (정적 프리뷰에서는 초안을 비공개로 두고 안내만 표시)
- 저장소: `kylesung0901-ops/ClareDEX` (public)
  - 사이트 서빙: **`gh-pages` 브랜치 루트** — GitHub Pages 소스. push 하면 자동 재빌드.
  - 소스 보관: **`claredex-v2-preview` 브랜치** — 이 프로젝트 전체 + `docs/` 사본.
  - `ClareDEX` 의 `main` 브랜치(기존 클레어덱스 사이트)는 건드리지 않습니다.
- 화면은 API(`/api/...`)를 먼저 호출하고, 정적 호스팅에서 404/비-JSON 응답이 오면 `data/*.json` 스냅샷으로 자동 대체합니다(`index.html`).
- **운영자 초안은 정적 호스팅에 내보내지 않습니다.** `/api/naver-drafts` 는 로그인 없이는 401 이고, `export_static.py` 는 `naver-drafts.json` 을 만들지 않으며(이전 배포본 파일도 삭제), `/admin` 은 서버가 없으면 “정적 프리뷰에서는 보안을 위해 내부 초안 데이터를 비공개로 둡니다. 실제 서버(claredex.com/admin)에서 로그인 후 이용하세요.” 안내를 표시합니다.
- 모든 자산·링크 경로는 저장소 하위 경로(`/ClareDEX/`)에서도 동작하도록 상대 경로입니다(`assets/style.css`, `images/posts/N.png`, `signup.html`).
- `/signup.html` 은 API 가 없으면 가입 정보를 브라우저 `localStorage` 에만 저장하고 **"정적 미리보기 모드"** 안내를 표시합니다(서버 전송 없음).
- 티커는 마지막 수집 스냅샷이므로 `지연 표시` 로 표기됩니다.
- 블로그 초안의 **미리보기**는 본문 이미지를 상대 경로로 보여주고, **복사용 HTML** 은 네이버 발행 기준(운영 도메인)을 그대로 유지합니다.

## 남은 작업(배포·운영 단계)

1. `.env` 에 실제 발송 자격증명 등록 — 이메일(SMTP_HOST·SMTP_PORT·SMTP_USER·SMTP_PASS·SMTP_FROM 또는 RESEND_API_KEY), 문자(SMS_PROVIDER·SMS_API_KEY·SMS_API_SECRET·SMS_SENDER). 없으면 인증번호는 테스트 모드(화면 표시)로 동작합니다.
2. 네이버 로그인 세션(`data/naver_state.json`) 1회 준비 → 이후 자동 발행.
3. 카카오·구글 OAuth 키 발급 후 소셜 로그인 실연동(현재 버튼은 안내만).
4. 텔레그램 봇 토큰으로 채널 자동 전송.
5. OpenDART·ECOS 키 등록으로 국내 공시·기준금리 확장.
