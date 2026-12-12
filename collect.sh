#!/usr/bin/env bash
# ClareDEX v2 정기 자동화 (호스트 cron 이 10~15분 주기로 호출)
#  1) collector.py   → 1차 공식 소스 수집 + 새 글 최대 5건 발행 (CLAREDEX_MAX_NEW_PER_RUN, 기본 5)
#  2) naver_drafts.py → 새 글의 네이버 SEO 초안 생성
#  3) naver_publish.py → 초안 1건을 blog.naver.com/cryptobrothers 로 발행
#  ※ 네이버 발행은 날짜마다 다른 랜덤 2슬롯(오전·오후, naver_schedule.py)에만 한다.
#    cron 은 10분 주기로 collect.sh 를 부르고, 2)·3)은 슬롯이 열린 실행에서만 돈다.
#    (CLAREDEX_NAVER_PER_RUN 기본 1 · CLAREDEX_NAVER_SCHEDULE=0 이면 슬롯 무시)
#  ※ 네이버 로그인 세션(data/naver_state.json)이 없으면 3)은 발행하지 않고 상태만 기록한다.
#  ※ 실행 결과는 data/collector_state.json 에 기록되어 /admin 수집기 탭에 그대로 보인다.
set -u
LOG_TAG="[$(date -u '+%Y-%m-%dT%H:%M:%SZ')]"
MAX_NEW="${CLAREDEX_MAX_NEW_PER_RUN:-5}"
NAVER_LIMIT="${CLAREDEX_NAVER_PER_RUN:-1}"
NAVER_ENABLED="${CLAREDEX_NAVER_ENABLED:-1}"
case "$MAX_NEW" in ''|*[!0-9]*) MAX_NEW=5;; esac
case "$NAVER_LIMIT" in ''|*[!0-9]*) NAVER_LIMIT=1;; esac
APP_DIR="/root/claredex-v2"
STATE_FILE="$APP_DIR/data/collector_state.json"
JOB_FILE="$APP_DIR/data/collector_job.json"

if ! docker inspect -f '{{.State.Running}}' claredex-v2 2>/dev/null | grep -q true; then
  echo "$LOG_TAG SKIP: claredex-v2 컨테이너가 실행 중이 아닙니다."
  exit 0
fi

TMP="$(mktemp -d)"
STARTED_AT="$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
STARTED_EPOCH="$(date +%s)"
# v89: 자동 수집이 도는 동안에도 어드민(#system)이 '실행 중'을 보도록 시작 표시를 남긴다.
printf '{"running": true, "started_at": "%s", "started_ts": %s, "trigger": "cron", "source": "cron"}\n' \
  "$STARTED_AT" "$STARTED_EPOCH" > "$JOB_FILE" 2>/dev/null || true
cleanup_job() { rm -f "$JOB_FILE"; }
trap cleanup_job EXIT

echo "$LOG_TAG START collect (max_new=$MAX_NEW)"
docker exec claredex-v2 python -c "import json, collector; print('__RESULT__' + json.dumps(collector.run(fed_limit=5, sec_limit=2, rss_limit=5, max_new=$MAX_NEW), ensure_ascii=False, default=str))" > "$TMP/1.out" 2>&1
rc1=$?
echo "$LOG_TAG collector exit=$rc1"
if [ "$NAVER_ENABLED" = "0" ]; then
  echo "$LOG_TAG SKIP naver_drafts · naver_publish (CLAREDEX_NAVER_ENABLED=0)"
  echo '__RESULT__{"created": 0, "skipped": true, "reason": "CLAREDEX_NAVER_ENABLED=0"}' > "$TMP/2.out"
  echo '__RESULT__{"status": "skipped", "reason": "CLAREDEX_NAVER_ENABLED=0"}' > "$TMP/3.out"
  rc2=0
  rc3=0
else
  # 오늘의 랜덤 슬롯이 열렸는지 먼저 확인한다(슬롯이 아니면 초안만 늘리지 않는다).
  NAVER_SCHEDULE_MODE="${CLAREDEX_NAVER_SCHEDULE:-1}"
  DUE="1"
  if [ "$NAVER_SCHEDULE_MODE" != "0" ]; then
    DUE=$(docker exec claredex-v2 python -c "import naver_schedule; print('1' if naver_schedule.due_slot() else '0')" 2>/dev/null | tail -1)
  fi
  if [ "$DUE" != "1" ]; then
    SLOTS=$(docker exec claredex-v2 python -c "import naver_schedule,json; s=naver_schedule.status(); print(f\"{s['slots'][0]['at']}·{s['slots'][1]['at']}\")" 2>/dev/null | tail -1)
    echo "$LOG_TAG SKIP naver_drafts · naver_publish (슬롯 대기 — 오늘 $SLOTS KST)"
    echo '__RESULT__{"created": 0, "skipped": true, "reason": "naver_schedule_wait"}' > "$TMP/2.out"
    echo '__RESULT__{"status": "schedule_wait", "message": "오늘 발행 슬롯 대기", "slots": "'"$SLOTS"'"}' > "$TMP/3.out"
    rc2=0
    rc3=0
  else
    docker exec claredex-v2 python -c "import json, naver_drafts; print('__RESULT__' + json.dumps(naver_drafts.run(), ensure_ascii=False, default=str))" > "$TMP/2.out" 2>&1
    rc2=$?
    echo "$LOG_TAG naver_drafts exit=$rc2"
    docker exec claredex-v2 python naver_publish.py --limit "$NAVER_LIMIT" > "$TMP/3.out" 2>&1
    rc3=$?
    echo "$LOG_TAG naver_publish exit=$rc3"
  fi
fi

# 실행 로그를 그대로 남긴다 (__RESULT__ 줄은 사람이 읽기 쉽게 걸러서)
for f in "$TMP"/1.out "$TMP"/2.out "$TMP"/3.out; do
  grep -v '^__RESULT__' "$f" 2>/dev/null | sed 's/^/[step] /'
done

python3 - "$TMP" "$rc1" "$rc2" "$rc3" "$MAX_NEW" "$NAVER_LIMIT" "$STARTED_AT" "$STATE_FILE" "$STARTED_EPOCH" <<'PY'
import json, sys, time
from datetime import datetime, timezone, timedelta

tmp, rc1, rc2, rc3, max_new, naver_limit, started_at, state_file, started_epoch = sys.argv[1:10]
KST = timezone(timedelta(hours=9))

names = [("collector.py", f"{tmp}/1.out", int(rc1)),
         ("naver_drafts.py", f"{tmp}/2.out", int(rc2)),
         ("naver_publish.py", f"{tmp}/3.out", int(rc3))]
steps, log_lines, results = [], [], {}
for name, path, rc in names:
    parsed = None
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith("__RESULT__"):
                    try:
                        parsed = json.loads(line[len("__RESULT__"):])
                    except Exception:
                        parsed = None
                elif line.strip():
                    log_lines.append(f"[{name}] {line.rstrip()}")
    except FileNotFoundError:
        pass
    steps.append({"name": name, "ok": rc == 0, "exit_code": rc,
                  "result": parsed})
    if parsed:
        results[name] = parsed

collector_result = results.get("collector.py") or {}
drafts = results.get("naver_drafts.py") or {}
naver = results.get("naver_publish.py") or None
state = {
    "last_run_at": datetime.now(tz=KST).replace(microsecond=0).isoformat(),
    "started_at": started_at,
    "trigger": "cron",
    "ok": all(rc == 0 for _, _, rc in names),
    # v89: 크론 실행도 소요 시간을 남긴다 — 지금까지 null 이라 어드민이 늘 '기록 없음'이었다.
    "duration_s": round(max(0.0, time.time() - float(started_epoch or 0)), 1)
    if str(started_epoch or "").strip().isdigit() else None,
    "steps": steps,
    "source_status": collector_result.get("source_status") or {},
    "new_posts": collector_result.get("new"),
    "total_posts": collector_result.get("total"),
    "deferred_posts": collector_result.get("deferred"),
    "drafts_created": drafts.get("created"),
    "drafts_total": drafts.get("total"),
    "naver": naver,
    "max_new": max_new,
    "naver_limit": naver_limit,
    "log": log_lines[-80:],
}
with open(state_file, "w", encoding="utf-8") as fh:
    json.dump(state, fh, ensure_ascii=False, indent=2)
    fh.write("\n")
print(f"[state] {state_file} 기록 · 신규 {state['new_posts']} · 네이버 {((naver or {}).get('status'))}")
PY

rm -rf "$TMP"
cleanup_job
exit $(( rc1 != 0 || rc2 != 0 || rc3 != 0 ))
