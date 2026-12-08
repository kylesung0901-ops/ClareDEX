# ClareDEX v2 — 호스팅어 VPS 운영 런북 (72.62.72.12 / srv1748563)

> 배포일: 2026-11-24 (KST) · 담당: Pickle (클레어덱스님 작업 대행)

## 1. 무엇이 떠 있나

| 항목 | 값 |
|---|---|
| 서버 | `root@72.62.72.12` (`srv1748563.hstgr.cloud`), Ubuntu 24.04 |
| 앱 경로 | `/root/claredex-v2` (compose 프로젝트명 `claredex-v2`) |
| 컨테이너 | `claredex-v2` (python:3.12-slim, 내부 8000포트, 외부 포트 미개방) |
| 리버스 프록시 | 기존 Traefik(`traefik-beug-traefik-1`)의 `proxy` 네트워크에 합류 |
| 검증용 주소 | https://claredex-v2.72.62.72.12.sslip.io (Let's Encrypt 정상 발급) |
| 운영 도메인 | `claredex.com`, `www.claredex.com` 라우터 등록 완료 (DNS 전환 대기) |
| DB | `/root/claredex-v2/data/claredex.db` (호스트 볼륨, 컨테이너 재생성에도 유지) |
| 썸네일 | `/root/claredex-v2/public/images/posts/*.png` (호스트 볼륨) |
| 운영자 비밀번호 | `/root/claredex-v2/.env` 의 `ADMIN_PASSWORD` (권한 600) |

## 2. 자주 쓰는 명령

```bash
cd /root/claredex-v2
docker compose ps
docker compose logs -f --tail=100
curl -s localhost:8000/api/health            # 컨테이너 내부 헬스 (호스트에서는 docker exec 사용)
docker exec claredex-v2 python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8000/api/health').read().decode())"
```

코드 갱신(로컬에서 수정 후):

```bash
# 로컬 PC(=Pickle 작업공간)에서
tar -czf /tmp/claredex-v2.tgz -C claredex-v2-deploy .
# VPS 로 업로드 후
cd /root/claredex-v2 && tar -xzf ~/claredex-v2.tgz && docker compose build && docker compose up -d
```

### 2-1. git 으로 갱신 (브랜치 `live-prod-snapshot`)

VPS 의 `/root/claredex-v2` 가 git 저장소라면 아래 순서로 반영합니다.
`data/`(SQLite·시장 캐시·네이버 세션)와 `.env` 는 .gitignore 대상이라 pull 로 덮어써지지 않습니다.

```bash
cd /root/claredex-v2
git remote -v                       # origin = GitHub 클레어덱스 저장소인지 확인
git stash list                      # 로컬 수정이 있으면 먼저 정리
git fetch origin
git checkout live-prod-snapshot     # 현재 다른 브랜치에 있으면 전환
git pull --ff-only origin live-prod-snapshot
git log --oneline -3

docker compose build                # 코드·public·calendar.json 은 이미지에 포함 → 재빌드 필요
docker compose up -d
docker compose ps
docker exec claredex-v2 python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8000/api/health').read().decode())"
docker exec claredex-v2 python verify.py     # 자체 검증 (아래 기대값 참고)
```

git 저장소가 아니라 tar 배포본이라면, 같은 브랜치를 새 경로에 clone 하고 운영 데이터만 복사해 올리는 방식이 안전합니다
(컨테이너 이름은 그대로라 기존 컨테이너를 대체합니다. 기존 디렉터리는 백업으로 남겨 둡니다).

```bash
cd /root
git clone --branch live-prod-snapshot --depth 1 <저장소 URL> claredex-v2-git
cd /root/claredex-v2-git
rm -rf data public/images/posts
cp -a /root/claredex-v2/data ./data
mkdir -p public/images/posts && cp -a /root/claredex-v2/public/images/posts/. public/images/posts/
cp /root/claredex-v2/.env ./.env
chmod 600 .env

docker compose build && docker compose up -d
docker exec claredex-v2 python verify.py
```

이후 갱신은 `/root/claredex-v2-git` 에서 `git pull --ff-only origin live-prod-snapshot` → `docker compose build && docker compose up -d` 로 하면 됩니다.
기존 `/root/claredex-v2` 디렉터리는 문제가 없으면 나중에 `claredex-v2-backup-<날짜>` 로 이름을 바꿔 보관합니다.

> `calendar.json` 은 저장소 루트에 있고 Dockerfile 의 `COPY calendar.json` 으로 이미지에 들어갑니다.
> 예전 배포본이 쓰던 `data/calendar.json` 은 읽기 폴백으로만 남겨 두었습니다(볼륨 보존).
> 일정만 고칠 때도 `docker compose build` 가 필요합니다.

## 3. 정기 작업 (호스트 cron, KST)

| 시각 | 파일 | 내용 |
|---|---|---|
| **매 10분** | `/etc/cron.d/claredex-v2-collect` → `/usr/local/bin/claredex-collect.sh` | `collector.py --max-new 5` — 공식 RSS(연준·한국은행·BEA·노동부·SEC)·SEC 공시·시장 급변 속보를 그때그때 발행. 네이버 초안·발행은 **그날의 랜덤 슬롯이 열린 실행에서만** 돈다(`naver_schedule.py`) |
| 슬롯 2회/일 | 같은 스크립트 | 날짜별 결정적 랜덤 2슬롯(오전 05:00~09:59 · 오후 15:00~20:59 KST, 간격 6시간 이상) → `naver_drafts.py` → `naver_publish.py --limit 1` |
| 03:30 | `/etc/cron.d/claredex-v2-backup` → `/usr/local/bin/claredex-backup.sh` | SQLite 백업 → `/root/claredex-v2/backups/` (14일 보관, gzip) |

`/etc/cron.d/claredex-v2-collect` 예시(서버 시간이 KST 일 때):

```cron
# 10분 주기 — 새 공시·속보를 밀리지 않고 바로 올린다.
# 네이버 초안·발행은 collect.sh 가 그날의 랜덤 슬롯(naver_schedule.py)을 확인해 스스로 거른다.
*/10 * * * * root CLAREDEX_MAX_NEW_PER_RUN=5 /usr/local/bin/claredex-collect.sh >> /var/log/claredex-v2-collect.log 2>&1
```

> **서버 시간대 확인**: 2026-12-05까지 서버 시계가 UTC여서 07:10·19:10(UTC) 고정 실행이
> 실제로 KST 16:10·04:10에 발행됐다. 슬롯은 KST로 계산하므로 cron 주기(`*/10`)와 무관하게
> 안전하지만, 로그 시각을 읽기 쉽게 서버를 KST로 두거나 cron 파일 맨 위에 `CRON_TZ=Asia/Seoul`
> 을 넣는 편이 좋다.

- 변수는 `collect.sh` 가 읽는 환경변수다. `CLAREDEX_MAX_NEW_PER_RUN`(기본 5) · `CLAREDEX_NAVER_PER_RUN`(기본 1) · `CLAREDEX_NAVER_ENABLED`(기본 1, 0이면 네이버 단계 생략) · `CLAREDEX_NAVER_SCHEDULE`(기본 1, 0이면 슬롯 무시).
- 오늘의 슬롯은 `docker exec claredex-v2 python naver_publish.py --schedule-status` 로 확인한다(예: `{"slots": [{"at": "06:41"}, {"at": "18:07"}]}`).
- 실행이 겹치면 `source_hash` 중복 검사로 같은 글은 한 번만 들어간다.
- 공포탐욕지수 일일 속보는 지표가 KST 09:00(UTC 00:00)에 갱신되므로, 그 전 실행(자정 직후)에서는 전날 지수를 발행하지 않고 건너뛴다. 09:00 이후 첫 실행에서 그날 지수 1건만 올라간다.
- 유닛을 바꾼 뒤에는 `crontab`/`cron.d` 를 다시 읽히고(`systemctl reload cron`), 한 번 수동 실행해 `/admin` 수집기 탭의 `source_status` 에 `rss_bok`·`rss_bea`·`rss_dol`·`rss_sec_press`·`shock` 이 찍히는지 본다.

로그: `/var/log/claredex-v2-collect.log` (logrotate 주간 8개 보관)

> `collect.sh` 를 고쳤을 때는 cron 이 부르는 호스트 람퍼도 함께 맞춘다.
> `/usr/local/bin/claredex-collect.sh` 가 **사본**이면 `cp /root/claredex-v2/collect.sh /usr/local/bin/claredex-collect.sh && chmod 755 /usr/local/bin/claredex-collect.sh`,
> **심볼릭 링크**면 그대로 둔다(`ls -l /usr/local/bin/claredex-collect.sh` 로 확인).
> 사본·링크가 아니고 `collect.sh` 를 직접 호출하는 cron 이라면 손릴 것이 없다.
> 바꾼 뒤 `systemctl reload cron` → 수동 1회 실행으로 `/admin` 수집기 탭에 `rss_*`·`shock` 항목이 보이는지 확인.

### 3-1. 네이버 블로그 자동 발행 (blog.naver.com/cryptobrothers)

- 발행 스크립트: 컨테이너 안 `naver_publish.py` (Playwright + Chromium, 이미지에 포함)
- 로그인 세션: `/root/claredex-v2/data/naver_state.json` (Playwright storage state)
- 세션이 없으면 발행을 시도하지 않고 `status="no_session"` 으로 `data/naver_publish_state.json` 과 `/admin` 수집기 탭에 기록합니다.

세션 만들기(로컬 PC, 화면이 있는 곳):

```bash
pip install playwright && python -m playwright install chromium
python naver_publish.py --login       # 창에서 네이버 로그인 → Enter
scp data/naver_state.json root@72.62.72.12:/root/claredex-v2/data/
```

확인:

```bash
docker exec claredex-v2 python naver_publish.py --check
docker exec claredex-v2 python naver_publish.py --dry-run --limit 2
```

### 3-1b. 신규 가입 알림 — 운영자 개인 봇(@kylesungplan_bot) (v78)

고객이 **가입(=전화번호 등록)을 마치는 순간** 운영자 개인 텔레그램으로 한 통이 옵니다.
번호 · 마케팅 동의 · 유입 출처(`utm_*`, 없으면 직접 유입) · 시각(KST) · `/admin/#members` 링크가 담기고,
같은 회원의 재로그인·설정 저장에는 다시 오지 않습니다. 발송은 데몬 스레드(타임아웃 5초)라 가입 응답을 막지 않습니다.

**가장 쉬운 길 — `.env` 도 재빌드도 필요 없다.**
1. BotFather 에서 받은 `@kylesungplan_bot` 토큰을 `/admin/#security` → **신규 가입 알림 (텔레그램)** 의 토큰 칸에 붙여넣기
2. 텔레그램에서 `@kylesungplan_bot` 에게 `/start` 한 번
3. **내 채팅 ID 가져오기** → **봇 연결 저장** → **테스트 알림 보내기**
   (저장값은 `data/claredex.db` 의 `site_settings` 에 남아 재배포 후에도 유지됩니다)

`.env` 로 넣고 싶다면(우선순위: 어드민 저장값 → 아래 ① → ② → ③):

```env
# ① 신규 이름
ADMIN_ALERT_TELEGRAM_BOT_TOKEN=123456789:AA...
ADMIN_ALERT_TELEGRAM_CHAT_ID=123456789
# ② 예전 이름 (① 이 없을 때만)
# ADMIN_TELEGRAM_BOT_TOKEN=
# ADMIN_TELEGRAM_CHAT_ID=
# ③ 마지막 fallback — 공개 발행 봇을 그대로 쓰는 경우에만 (chat id 는 개인 값을 넣어야 한다)
# TELEGRAM_BOT_TOKEN=
# TELEGRAM_CHAT_ID=
```

- 봇 토큰과 chat id 가 **둘 다** 있어야 보냅니다. 공개 채널용 `TELEGRAM_CHANNEL_ID` 는 개인 알림에 쓰지 않습니다.
- 토큰은 어드민 화면·API·감사 로그에 원문으로 나오지 않습니다(`123456789:••••••••Dsaw`).
- 확인: `/admin/#security` 의 배지가 **연결됨** · **테스트 알림 보내기** 성공 · 텔레그램 폰 알림 수신.
- API: `GET/POST /api/admin/telegram` · `POST /api/admin/telegram/test` · `POST /api/admin/telegram/discover` (운영자 세션, 비로그인 401).

### 3-2. 단방향 텔레그램 알림 봇 · 아침 브리핑 · 알림 운영 루프 (PR #44)

`.env` 에 아래를 넣고 컨테이너를 재시작하면 회원이 웹에서 봇을 연결해 S/A 속보·아침 브리핑을 받습니다.
**사용자 메시지에는 상담하지 않고 고정 안내 한 줄만 답합니다.**

```env
# BotFather 에서 만든 '알림 전용' 봇 (운영자 알림 봇과 별도 권장)
CLAREDEX_TELEGRAM_ALERT_BOT_USERNAME=claredex_alert_bot
CLAREDEX_TELEGRAM_ALERT_BOT_TOKEN=123456:AA...
# 웹훅 경로 비밀값 — 비우면 웹훅을 받지 않고 5분 폴링만 한다
CLAREDEX_TELEGRAM_WEBHOOK_SECRET=<임의의 긴 문자열>
```

- 웹훅 등록(HTTPS 가 준비된 뒤 한 번):
  ```bash
  curl -s "https://api.telegram.org/bot$CLAREDEX_TELEGRAM_ALERT_BOT_TOKEN/setWebhook" \
       -d "url=https://www.claredex.com/api/telegram/webhook/$CLAREDEX_TELEGRAM_WEBHOOK_SECRET"
  ```
  웹훅을 등록하지 않아도 서버가 5분마다 `getUpdates` 로 밀린 `/start` 를 처리합니다.
- 봇 사용자명·토큰이 없으면 `/api/me/telegram-link` 는 **503 `telegram_unconfigured`** 를 돌려주고 화면은 「설정 필요」를 그대로 보여 줍니다(가짜 링크를 만들지 않음).
- 서버 프로세스의 **알림 운영 루프**(60초, `CLAREDEX_ALERT_OPS=0` 으로 끔)가 ① 하루 한 번 요약(08:00 KST) 발송 ② 발표 후 복기 스냅샷 기록 ③ 07:30 KST 아침 브리핑(텔레그램) ④ 5분마다 봇 업데이트 확인을 합니다. cron 과 무관하게 돌기 때문에 별도 등록은 필요 없습니다.
- 발송 이력은 `/admin` 의 **알림 발송 운영** 탭(`GET /api/admin/alerts-ops`)에서 봅니다. 남은 아침 묶음·실패·조용 시간 보류를 한 표에서 확인합니다.
- 과거 반응 통계는 외부 캔들 API(바이낸스 공개 데이터 미러 → OKX → 업비트)를 씁니다. 서버가 오프라인이거나 외부 호출을 막으려면 `CLAREDEX_STATS_FETCH=0` 으로 캐시(`data/reaction_stats_cache.json`)만 쓰게 합니다.

### 3-3. 글로벌(영어) 텔레그램 미러 — 같은 이미지 + 영어 글 (PR #91)

한국인용 텔레그램 채널(@Clare_PerpDEX)로 급속보 이미지+글이 **나간 뒤**, 같은 글을 영어로 번역해
같은 이미지와 함께 해외용 그룹(`t.me/claredex_global`, 봇 `@ClareDEXGlobal_bot`)에 한 번 더 올립니다.
한국어 발송이 실패했거나 아래 값이 비어 있으면 글로벌 쪽은 아무 것도 하지 않습니다(한국어 발송 무영향).

```env
# 글로벌(영어) 텔레그램 미러 — 봇 토큰이 없으면 미러 전체가 꺼진다
TELEGRAM_GLOBAL_BOT_TOKEN=<@ClareDEXGlobal_bot 토큰>
TELEGRAM_GLOBAL_CHAT_ID=@claredex_global
# 그룹 포럼 토픽 — t.me/claredex_global/4 → 4 (비우면 그룹 기본 토픽)
TELEGRAM_GLOBAL_THREAD_ID=4
```

- 번역기는 이미지 생성에 쓰는 `GEMINI_API_KEY`(또는 `GOOGLE_API_KEY`)를 쓰고, 없으면 `OPENAI_API_KEY`,
  둘 다 없으면 번역을 건너뜁니다 — **번역에 실패하면 한국어를 글로벌에 올리지 않고** 사유만 남깁니다.
- 이미지는 한국어 발송과 **같은 공개 URL**을 `sendPhoto` 로 넘기고, 그 URL 로 실패하면 같은 PNG 파일을
  직접 업로드(multipart)해 한 번 더 시도합니다. 캡션은 1024자에서 단어 경계로 자릅니다.
- 회원 1:1 봇 알림·아침 브리핑 DM 은 미러하지 않습니다(개인 대화를 공개 그룹에 올리지 않음).

확인(배포 뒤):

```bash
docker exec claredex-v2 python telegram_global.py check
#   → 활성/미설정 · 채널 · 토픽 · 번역기 (토큰 값은 표시하지 않음)
docker exec claredex-v2 python sns_autopilot.py status
#   → 글로벌  활성 @claredex_global · 토픽 4 · gemini  ← 한 줄이 붙는다
docker exec claredex-v2 python telegram_global.py translate "🔴 비트코인 -8.53% 급락"
#   → 영어 번역문만 출력 (전송하지 않음 — 문장 톤 확인용)
```

실제 확인은 다음 급속보 때: 같은 차트 이미지가 글로벌 그룹 토픽 4 에 영어 캡션으로 한 장 더 올라오면 반영 완료입니다.

## 3-4. Vercel 프리뷰 (선택 · 검토용)

`live-prod-snapshot` 브랜치는 GitHub 연동으로 Vercel 프리뷰도 함께 만든다. 이 앱은 Python 서버라
Vercel에서 빌드할 것이 없으므로, 저장소 루트의 `vercel.json`이 **빌드 단계를 건너뛰고 `public/`을 그대로 서빙**한다
(`framework: other`, no-op `buildCommand`, `outputDirectory: public`, `cleanUrls: true`).

- 이 파일이 없으면 Vercel 프로젝트의 옛 프리셋(open9 시절 `vite build` / `dist`)이 그대로 돌아
  `vite build exited with 127`(명령 없음)로 배포가 실패한다.
- 프리뷰는 정적 파일만 서빙하므로 `/api/*` 호출과 실시간 수집 데이터는 동작하지 않는다. 실서비스는 VPS(`claredex.com`)다.

## 4. DNS 전환 (가비아)

가비아 DNS 관리에서 아래처럼 바꾸면 이 서버로 트래픽이 온다.

- `@` A 레코드: `216.198.79.1`(Vercel) → **`72.62.72.12`**
- `www` CNAME(또는 A): `www.claredex.com`(Vercel) → **`claredex.com`** (또는 A `72.62.72.12`)

전환 후 Traefik 이 Let's Encrypt 인증서를 자동 발급한다(HTTP-01, 보통 1~2분).
전환 전에는 Traefik 로그에 `Unable to obtain ACME certificate ... invalid authorization` 이 반복되는데, **DNS 가 Vercel 을 가리켜서 생기는 정상적인 상태**이고 서비스에는 영향이 없다. 전환 후 자동으로 사라진다.

전환 직후 확인:

```bash
curl -sI https://claredex.com/ | head -1          # 200
curl -s  https://claredex.com/api/health          # {"ok": true, ...}
curl -sI https://www.claredex.com/ | head -1
```

## 4-1. 본인인증 발송 채널 (이메일·문자)

`.env` 에 자격증명이 없으면 가입 화면은 **테스트 모드**로 동작합니다(실제 발송 없음, 인증번호를 화면에 표시).
실서비스 전환은 `/root/claredex-v2/.env` 에 아래를 채우고 `docker compose up -d` 로 재시작합니다.

```
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=you@gmail.com
SMTP_PASS=앱 비밀번호
SMTP_FROM=you@gmail.com
# 또는 RESEND_API_KEY=...

SMS_PROVIDER=solapi        # solapi | coolsms | aligo
SMS_API_KEY=...
SMS_API_SECRET=...
SMS_SENDER=01012345678
```

상태 확인: `curl -s https://www.claredex.com/api/auth/channels`

## 5. 되돌리기 / 장애 대응

- 컨테이너만 재시작: `docker compose restart`
- 이전 이미지로: `docker compose down` 후 `image: claredex-v2:<이전태그>` 로 바꿔 `up -d`
- DB 복구: `gunzip -c backups/claredex-<stamp>.db.gz > data/claredex.db && docker compose restart`
- 코드 롤백: `/root/claredex-v2-backup-<stamp>.tgz` 를 풀고 `docker compose build && docker compose up -d`
- 자체 검증: `docker exec claredex-v2 python verify.py` (2026-11-26 기준 171/171)
- **주의**: 이 서버에는 `Cryptomining`(peterpan3.com), `kylesung-schedule-ui`, `claredex-live/claredex-beta/claredex-web`,
  `ett-naver-publisher` 등 다른 서비스가 함께 돈다. `docker compose down -v`, `docker system prune -a`,
  `proxy` 네트워크 삭제는 절대 금지. `claredex-v2` 디렉터리 밖은 건드리지 않는다.
- `preview.claredex.com` 은 기존 `claredex-private-preview-express-1`(Basic Auth)이 계속 서비스한다. 변경 없음.
- `claredex-web` 컨테이너에 `claredex.com` 라우터 라벨이 남아 있지만 `traefik.enable=false` 라 비활성 상태다.
  나중에 그 컨테이너를 켜면 라우터가 충돌하므로, 켤 일이 있으면 그 라벨을 먼저 지운다.
