"""클레어덱스 인스타그램 릴스 Graph API 업로더.

흐름 (Meta Graph API v21.0, Instagram Business/Creator 계정)

    1) POST /{IG_USER_ID}/media      media_type=REELS · video_url · caption · share_to_feed
    2) GET  /{creation_id}?fields=status_code   → FINISHED 가 될 때까지 폴링
    3) POST /{IG_USER_ID}/media_publish         creation_id → media_id

Base URL 은 토큰 종류로 자동 선택한다(graph_base()):

    · `IGAAO…` / `IgaA…` 처럼 IG 로 시작하는 토큰(Instagram 로그인이 포함된 API 설정)
      → https://graph.instagram.com/v21.0
      graph.facebook.com 은 이 토큰을 code 190 `Cannot parse access token` 으로 거부한다.
    · `EAA…` Facebook 로그인 방식 토큰 → https://graph.facebook.com/v21.0
    · IG_GRAPH_BASE 를 넣으면 둘 다 무시하고 그 주소(끝 `/` 제거)를 쓴다.

video_url 은 Meta 서버가 인터넷에서 직접 내려받는 주소라서, MP4 는 반드시
`public/media/reels/` 아래에 두고 `https://www.claredex.com/media/reels/{파일}` 로 열려야 한다.
(server.py 가 이 경로를 Range 요청까지 처리한다)

토큰이 없으면 크래시하지 않고 dry-run 결과(무엇이 빠졌는지·다음에 할 일)를 돌려준다.

CLI 예)
    python3 ig_reels_publish.py --check
    python3 ig_reels_publish.py --video public/media/reels/reels_20261130_1015.mp4 --caption "..."
"""
from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

import config

GRAPH_VERSION = "v21.0"
FACEBOOK_GRAPH_HOST = "https://graph.facebook.com"
INSTAGRAM_GRAPH_HOST = "https://graph.instagram.com"
# 하위 호환: 예전 코드·테스트가 GRAPH_BASE 를 직접 import 한다. 실제 호출은 graph_base() 를 쓴다.
GRAPH_BASE = f"{FACEBOOK_GRAPH_HOST}/{GRAPH_VERSION}"

CAPTION_MAX = 2200          # 인스타 캡션 상한
HASHTAG_MAX = 30            # 캡션 해시태그 상한
POLL_INTERVAL = 5.0         # 컨테이너 상태 확인 간격(초)
POLL_MAX_WAIT = 600.0       # 컨테이너 인코딩 최대 대기(초)

TOKEN_ENV = "INSTAGRAM_ACCESS_TOKEN"
USER_ENV = "IG_USER_ID"
BASE_ENV = "IG_GRAPH_BASE"    # 설정하면 토큰 종류와 무관하게 이 base 를 쓴다(끝 / 제거)

Opener = Callable[[str, str, dict], dict]


class GraphError(RuntimeError):
    """Graph API 가 돌려준 오류(메시지·코드·HTTP 상태)."""

    def __init__(self, message: str, *, code: Any = None, status: int | None = None,
                 payload: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.status = status
        self.payload = payload or {}

    def as_dict(self) -> dict:
        return {"error": str(self), "code": self.code, "http_status": self.status}


def default_opener(method: str, url: str, params: dict | None = None,
                   timeout: int | None = None) -> dict:
    """표준 라이브러리만으로 Graph API 를 호출한다. 테스트는 이 함수를 대체한다."""
    method = method.upper()
    query = {k: v for k, v in (params or {}).items() if v is not None}
    data = None
    if method == "POST":
        data = urllib.parse.urlencode(query, doseq=True).encode("utf-8")
    elif query:
        url = f"{url}{'&' if '?' in url else '?'}{urllib.parse.urlencode(query, doseq=True)}"
    request = urllib.request.Request(url, data=data, method=method,
                                     headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout or config.HTTP_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        payload: dict = {}
        try:
            parsed = json.loads(raw) if raw else {}
            payload = parsed if isinstance(parsed, dict) else {"raw": raw[:400]}
        except json.JSONDecodeError:
            payload = {"raw": raw[:400]}
        error = payload.get("error") if isinstance(payload.get("error"), dict) else {}
        raise GraphError(str(error.get("message") or f"HTTP {exc.code}"),
                         code=error.get("code"), status=exc.code, payload=payload) from None
    except urllib.error.URLError as exc:
        raise GraphError(f"Graph API 접속 실패: {exc.reason}") from None
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        raise GraphError("Graph API 응답을 JSON 으로 해석하지 못했습니다",
                         payload={"raw": raw[:400]}) from None
    return parsed if isinstance(parsed, dict) else {"result": parsed}


# --------------------------------------------------------------------- 자격증명
def _access_token(token: str | None = None) -> str:
    """넘긴 토큰이 있으면 그것, 없으면 환경변수(INSTAGRAM_ACCESS_TOKEN)를 공백 제거해 돌려준다."""
    return (token if token is not None else os.environ.get(TOKEN_ENV, "")).strip()


def graph_base(token: str | None = None) -> str:
    """토큰 종류에 맞는 Graph API base URL 을 고른다.

    · IG_GRAPH_BASE 가 있으면 그대로(끝 `/` 제거) — 버전까지 포함해 지정한다.
      예) IG_GRAPH_BASE=https://graph.instagram.com/v21.0
    · `IG...` 토큰(Instagram 로그인이 포함된 API 에서 발급한 IGAAO… / IGAAB…)은
      graph.instagram.com 만 받는다. graph.facebook.com 은 code 190(Cannot parse access token).
    · 그 밖의 토큰(EAA… Facebook 로그인 방식)은 graph.facebook.com.

    버전은 IG_GRAPH_BASE 로 덮어쓰지 않는 한 GRAPH_VERSION 을 쓴다.
    """
    override = (os.environ.get(BASE_ENV) or "").strip()
    if override:
        return override.rstrip("/")
    host = INSTAGRAM_GRAPH_HOST if _access_token(token).startswith("IG") else FACEBOOK_GRAPH_HOST
    return f"{host}/{GRAPH_VERSION}"


def credentials(token: str | None = None, ig_user_id: str | None = None) -> tuple[str, str]:
    token = _access_token(token)
    ig_user_id = (ig_user_id if ig_user_id is not None else os.environ.get(USER_ENV, "")).strip()
    return token, ig_user_id


def missing_credentials(token: str | None = None, ig_user_id: str | None = None) -> list[str]:
    token, ig_user_id = credentials(token, ig_user_id)
    missing: list[str] = []
    if not token:
        missing.append(TOKEN_ENV)
    if not ig_user_id:
        missing.append(USER_ENV)
    return missing


def public_base_url(base_url: str | None = None) -> str:
    value = (base_url or os.environ.get("CLAREDEX_PUBLIC_BASE_URL") or config.PUBLIC_BASE_URL)
    return str(value).rstrip("/")


def public_video_url(video: str | Path, base_url: str | None = None) -> str:
    """Meta 가 내려받을 공개 주소. 파일 이름만 인코딩해 /media/reels/ 아래로 붙인다."""
    name = urllib.parse.quote(Path(video).name)
    return f"{public_base_url(base_url)}/media/reels/{name}"


def is_public_base_url(base_url: str | None = None) -> bool:
    host = urllib.parse.urlparse(public_base_url(base_url)).hostname or ""
    return bool(host) and host not in ("localhost", "127.0.0.1", "0.0.0.0", "::1") \
        and not host.endswith(".local")


def media_dir(dest_dir: str | Path | None = None) -> Path:
    """공개 릴스 디렉터리 경로. 인자는 테스트·CLI 용 임시 경로 대체."""
    return Path(dest_dir) if dest_dir else config.REELS_MEDIA_DIR


def ensure_media_dir(dest_dir: str | Path | None = None) -> Path:
    """public/media/reels 를 만든다(이미 있으면 그대로).

    VPS 처럼 /app/public 을 volume/bind mount 해서 첫 배포 때 디렉터리가 비어 있는
    경우에도 업로드·검사 전에 한 번 만들어 둔다. 쓰기 권한이 없으면 OSError 가 올라간다.
    """
    path = media_dir(dest_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def stage_video(video: str | Path, dest_dir: str | Path | None = None) -> Path:
    """MP4 를 공개 정적 디렉터리(public/media/reels)로 옮긴다. 이미 있으면 그대로."""
    src = Path(video)
    dest_dir = ensure_media_dir(dest_dir)
    if src.parent.resolve() == dest_dir.resolve():
        return src
    dest = dest_dir / src.name
    if not dest.exists() or dest.stat().st_size != src.stat().st_size:
        dest.write_bytes(src.read_bytes())
    return dest


# ------------------------------------------------------------------------- 검사
def check_setup() -> dict:
    """토큰 설정 상태와 공개 주소 준비 상태를 사람이 읽기 좋게 정리한다."""
    token, ig_user_id = credentials()
    missing = missing_credentials()
    url = public_video_url("sample.mp4")
    media_error = ""
    try:  # bind mount 직후처럼 디렉터리가 비어 있어도 여기서 만든다.
        ensure_media_dir()
    except OSError as exc:
        media_error = str(exc)
    info = {
        "ok": not missing,
        "missing": missing,
        "graph_base": graph_base(),
        "graph_version": GRAPH_VERSION,
        "public_base_url": public_base_url(),
        "media_dir": str(config.REELS_MEDIA_DIR),
        "media_dir_exists": config.REELS_MEDIA_DIR.is_dir(),
        "media_dir_writable": os.access(config.REELS_MEDIA_DIR, os.W_OK),
        "media_dir_error": media_error,
        "public_base_url_is_public": is_public_base_url(),
        "example_video_url": url,
        "hint": ("Meta 개발자 콘솔 → 앱 → Instagram Graph API → 액세스 토큰 발급 후 "
                 f"{TOKEN_ENV}·{USER_ENV} 를 .env 에 넣으면 자동 업로드가 켜집니다. "
                 "토큰이 IG… 로 시작하면 graph.instagram.com, EAA… 면 graph.facebook.com 으로 "
                 f"자동 선택됩니다({BASE_ENV} 로 직접 지정 가능)."
                 if missing else "자격증명 설정됨 — 업로드 가능"),
        "token_prefix": (token[:6] + "…") if token else "",
    }
    return info


def check_config() -> dict:
    """이전 이름 호환 — 설정 상태 요약(check_setup 과 동일)."""
    return check_setup()


def check_public_url(url: str, timeout: int = 8) -> dict:
    """공개 주소가 실제로 200 으로 열리는지(HEAD) 확인. 실패해도 예외를 올리지 않는다."""
    request = urllib.request.Request(url, method="HEAD",
                                     headers={"User-Agent": config.HTTP_USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:
            return {"ok": 200 <= resp.status < 300, "status": resp.status,
                    "content_type": resp.headers.get("Content-Type", ""),
                    "content_length": resp.headers.get("Content-Length", "")}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": exc.code, "error": f"HTTP {exc.code}"}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": None, "error": str(exc)}


def sanitize_caption(caption: str) -> str:
    """캡션 상한(2200자)·해시태그 상한(30개)을 지킨다."""
    text = (caption or "").strip()
    if len(text) > CAPTION_MAX:
        text = text[:CAPTION_MAX - 1].rstrip() + "…"
    words = text.split()
    seen: list[str] = []
    dropped = 0
    for word in words:
        if word.startswith("#"):
            if word in seen:
                dropped += 1
                continue
            if len(seen) >= HASHTAG_MAX:
                dropped += 1
                continue
            seen.append(word)
    if dropped:
        kept = [w for w in words if not w.startswith("#")]
        text = " ".join(kept + seen)
    return text


# ----------------------------------------------------------------------- 업로드
def _empty_result(video: Path, caption: str) -> dict:
    return {
        "ok": False,
        "status": "skipped",
        "dry_run": False,
        "reason": "",
        "video_path": str(video),
        "video_url": "",
        "caption": caption,
        "creation_id": None,
        "media_id": None,
        "permalink": None,
        "status_code": None,
        "attempts": 0,
        "elapsed_s": 0.0,
        "missing": [],
        "hint": "",
        "error": None,
    }


def publish_reels_to_instagram(mp4_path: str | Path, caption: str,
                               share_to_feed: bool = True, *,
                               token: str | None = None,
                               ig_user_id: str | None = None,
                               base_url: str | None = None,
                               poll_interval: float = POLL_INTERVAL,
                               max_wait: float = POLL_MAX_WAIT,
                               opener: Opener | None = None,
                               sleep: Callable[[float], None] = time.sleep,
                               clock: Callable[[], float] = time.monotonic) -> dict:
    """릴스 1편을 인스타그램에 올린다. 어떤 실패에서도 예외 대신 dict 를 돌려준다.

    반환: {ok, status: published|skipped|error, reason, video_url, creation_id, media_id, ...}
    """
    video = Path(mp4_path)
    caption = sanitize_caption(caption)
    result = _empty_result(video, caption)
    token, ig_user_id = credentials(token, ig_user_id)

    missing = missing_credentials(token, ig_user_id)
    if missing:
        result.update({
            "dry_run": True,
            "reason": "missing_credentials",
            "missing": missing,
            "video_url": public_video_url(video, base_url),
            "hint": (f"{', '.join(missing)} 가 없어 실제 업로드는 하지 않았습니다. "
                     "Meta 개발자 콘솔에서 Instagram Graph API 액세스 토큰을 발급해 .env 에 넣으면 "
                     "다음 실행부터 자동 업로드됩니다."),
        })
        return result

    if not video.is_file():
        result.update({"status": "error", "reason": "missing_video",
                       "error": f"MP4 파일이 없습니다: {video}"})
        return result
    if video.stat().st_size < 1_000:
        result.update({"status": "error", "reason": "empty_video",
                       "error": f"MP4 파일이 너무 작습니다: {video.stat().st_size} bytes"})
        return result

    url = public_video_url(video, base_url)
    result["video_url"] = url
    if not is_public_base_url(base_url):
        result.update({
            "status": "error",
            "reason": "not_public_base_url",
            "error": (f"CLAREDEX_PUBLIC_BASE_URL 이 공개 주소가 아닙니다({public_base_url(base_url)}). "
                      "Meta 가 영상을 내려받을 수 없습니다."),
        })
        return result

    opener = opener or default_opener
    base = graph_base(token)
    result["graph_base"] = base
    started = clock()

    # 1) 미디어 컨테이너 생성
    try:
        container = opener("POST", f"{base}/{ig_user_id}/media", {
            "media_type": "REELS",
            "video_url": url,
            "caption": caption,
            "share_to_feed": "true" if share_to_feed else "false",
            "access_token": token,
        })
    except GraphError as exc:
        result.update({"status": "error", "reason": "container_failed", **exc.as_dict()})
        return result
    except Exception as exc:  # noqa: BLE001
        result.update({"status": "error", "reason": "container_failed", "error": str(exc)})
        return result

    creation_id = str(container.get("id") or "")
    if not creation_id:
        result.update({"status": "error", "reason": "container_failed",
                       "error": "creation_id 를 받지 못했습니다", "response": container})
        return result
    result["creation_id"] = creation_id

    # 2) 인코딩 상태 폴링 (FINISHED → 게시)
    status_code = ""
    attempts = 0
    deadline = started + max_wait
    while True:
        attempts += 1
        try:
            info = opener("GET", f"{base}/{creation_id}", {
                "fields": "status_code,status",
                "access_token": token,
            })
        except GraphError as exc:
            result.update({"status": "error", "reason": "status_check_failed",
                           "attempts": attempts, **exc.as_dict()})
            return result
        except Exception as exc:  # noqa: BLE001
            result.update({"status": "error", "reason": "status_check_failed",
                           "attempts": attempts, "error": str(exc)})
            return result
        status_code = str(info.get("status_code") or info.get("status") or "").upper()
        result["status_code"] = status_code
        if status_code == "FINISHED":
            break
        if status_code in ("ERROR", "EXPIRED", "PUBLISHED"):
            result.update({"status": "error", "reason": f"container_{status_code.lower()}",
                           "attempts": attempts,
                           "error": info.get("status") or status_code})
            return result
        if clock() >= deadline:
            result.update({"status": "error", "reason": "container_timeout", "attempts": attempts,
                           "error": f"{int(max_wait)}초 안에 인코딩이 끝나지 않았습니다"})
            return result
        sleep(max(0.0, poll_interval))

    # 3) 게시
    try:
        published = opener("POST", f"{base}/{ig_user_id}/media_publish", {
            "creation_id": creation_id,
            "access_token": token,
        })
    except GraphError as exc:
        result.update({"status": "error", "reason": "publish_failed",
                       "attempts": attempts, **exc.as_dict()})
        return result
    except Exception as exc:  # noqa: BLE001
        result.update({"status": "error", "reason": "publish_failed",
                       "attempts": attempts, "error": str(exc)})
        return result

    media_id = str(published.get("id") or "")
    result.update({
        "ok": bool(media_id),
        "status": "published" if media_id else "error",
        "reason": "" if media_id else "publish_failed",
        "media_id": media_id or None,
        "attempts": attempts,
        "elapsed_s": round(clock() - started, 1),
    })
    if media_id:
        try:  # 게시물 링크는 부가 정보 — 실패해도 업로드 성공은 유지
            info = opener("GET", f"{base}/{media_id}",
                          {"fields": "permalink", "access_token": token})
            result["permalink"] = info.get("permalink")
        except Exception:  # noqa: BLE001
            pass
    return result


def publish_file(mp4_path: str | Path, caption: str, **kwargs) -> dict:
    """CLI·자동화 공용 — 공개 디렉터리로 복사한 뒤 업로드한다."""
    staged = stage_video(mp4_path)
    return publish_reels_to_instagram(staged, caption, **kwargs)


# ------------------------------------------------------------------ 인사이트 조회
# 2026-12-14 — 조회수 학습 루프(ig_reels_learn)가 읽는 값. 메타 Graph API v21.0 기준.
INSIGHT_METRICS = ("views", "reach", "likes", "comments", "shares", "saved")
INSIGHT_METRICS_WITH_PLAYS = ("plays", "reach", "likes", "comments", "shares", "saved")
MEDIA_FIELDS = ("id,caption,media_type,media_product_type,timestamp,permalink,like_count,comments_count")


def _metric_values(payload: dict) -> dict:
    """Graph 인사이트 응답 → {views: 123, likes: 4, ...}.

    응답은 `data: [{name, values: [{value}]}]` 또는 `{name, total_value: {value}}` 두 모양이
    섞여 온다. 둘 다 읽고, 못 읽은 값은 넣지 않는다(0 으로 채우지 않는다).
    """
    out: dict[str, float] = {}
    for item in payload.get("data") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        value: Any = None
        total = item.get("total_value")
        if isinstance(total, dict) and total.get("value") is not None:
            value = total.get("value")
        elif isinstance(total, (int, float)):
            value = total
        if value is None:
            values = item.get("values") or []
            if values and isinstance(values[0], dict):
                value = values[0].get("value")
        if value is None:
            continue
        try:
            out[name] = float(value)
        except (TypeError, ValueError):
            continue
    return out


def fetch_reels_insights(media_id: str, *, token: str | None = None,
                         ig_user_id: str | None = None,
                         metrics: tuple[str, ...] | None = None,
                         opener: Opener | None = None) -> dict:
    """특정 릴스(media_id)의 인사이트 — 조회·도달·좋아요·댓글·공유·저장.

    토큰이 없으면 크래시 없이 skipped dict 를 돌려준다. `opener` 는 테스트 주입용.
    반환: {ok, status, media_id, metrics: {...}, raw: {...}}
    """
    media_id = str(media_id or "").strip()
    if not media_id:
        return {"ok": False, "status": "skipped", "reason": "missing_media_id",
                "media_id": "", "metrics": {}}
    wanted = tuple(metrics or INSIGHT_METRICS)
    token = _access_token(token)
    missing = missing_credentials(token, ig_user_id)
    if missing:
        return {"ok": False, "status": "skipped", "reason": "missing_credentials",
                "missing": missing, "media_id": media_id, "metrics": {}}

    opener = opener or default_opener
    base = graph_base(token)
    attempts: list[tuple[str, ...]] = [wanted]
    if "views" in wanted:            # 옛 미디어는 plays 만 지원한다
        attempts.append(tuple("plays" if name == "views" else name for name in wanted))
    errors: list[str] = []
    for names in attempts:
        try:
            payload = opener("GET", f"{base}/{media_id}/insights",
                             {"metric": ",".join(names), "access_token": token})
        except GraphError as exc:
            errors.append(f"{exc.code or ''}: {exc}".strip())
            continue
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))
            continue
        values = _metric_values(payload if isinstance(payload, dict) else {})
        if not values:
            errors.append("empty_insights")
            continue
        if "views" not in values and "plays" in values:
            values["views"] = values["plays"]     # 학습은 views 한 이름으로 읽는다
        return {"ok": True, "status": "ok", "media_id": media_id, "metrics": values,
                "raw": payload, "errors": errors}
    return {"ok": False, "status": "error", "reason": "insights_failed", "media_id": media_id,
            "metrics": {}, "error": "; ".join(errors)[:300]}


def list_recent_media(limit: int = 25, *, token: str | None = None,
                      ig_user_id: str | None = None,
                      fields: str = MEDIA_FIELDS,
                      opener: Opener | None = None) -> dict:
    """최근 게시물 목록 — 어떤 릴스가 올라가 있는지(media_id·시각·캡션·링크).

    토큰이 없으면 크래시 없이 skipped dict. `opener` 는 테스트 주입용.
    """
    token = _access_token(token)
    missing = missing_credentials(token, ig_user_id)
    if missing:
        return {"ok": False, "status": "skipped", "reason": "missing_credentials",
                "missing": missing, "items": []}
    opener = opener or default_opener
    base = graph_base(token)
    _, user = credentials(token, ig_user_id)
    try:
        payload = opener("GET", f"{base}/{user}/media",
                         {"fields": fields, "limit": max(1, int(limit)),
                          "access_token": token})
    except GraphError as exc:
        return {"ok": False, "status": "error", "reason": "media_list_failed",
                "error": str(exc), "code": exc.code, "items": []}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": "error", "reason": "media_list_failed",
                "error": str(exc), "items": []}
    items = [dict(item) for item in (payload.get("data") or []) if isinstance(item, dict)]
    return {"ok": True, "status": "ok", "items": items,
            "reels": [item for item in items
                      if str(item.get("media_product_type") or "").upper() == "REELS"]}


# -------------------------------------------------------------------------- CLI
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ClareDEX 인스타그램 릴스 업로더")
    parser.add_argument("--check", action="store_true", help="토큰·공개 주소 설정 상태만 확인")
    parser.add_argument("--video", help="업로드할 MP4 경로")
    parser.add_argument("--caption", default="", help="릴스 캡션")
    parser.add_argument("--no-feed", action="store_true", help="share_to_feed=false")
    parser.add_argument("--verify-url", action="store_true", help="공개 주소 HEAD 확인")
    parser.add_argument("--insights", metavar="MEDIA_ID", help="그 릴스의 인사이트만 조회")
    parser.add_argument("--media-list", action="store_true", help="최근 게시물 목록만 조회")
    args = parser.parse_args(argv)

    if args.insights:
        print(json.dumps(fetch_reels_insights(args.insights), ensure_ascii=False, indent=2))
        return 0
    if args.media_list:
        print(json.dumps(list_recent_media(), ensure_ascii=False, indent=2))
        return 0

    if args.check or not args.video:
        print(json.dumps(check_setup() if args.check else
                         {"ok": False, "hint": "--check 또는 --video <mp4> 가 필요합니다."},
                         ensure_ascii=False, indent=2))
        return 0 if args.check and check_setup()["ok"] else (1 if args.check else 2)

    if args.verify_url:
        check = check_public_url(public_video_url(args.video))
        print(json.dumps({"public_url_check": check}, ensure_ascii=False, indent=2))
        if not check.get("ok"):
            return 3

    result = publish_file(args.video, args.caption, share_to_feed=not args.no_feed)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") or result.get("dry_run") else 1


if __name__ == "__main__":
    raise SystemExit(main())
