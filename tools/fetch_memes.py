#!/usr/bin/env python3
"""밈 템플릿 내려받기 — `assets/memes/` 를 채운다.

릴스 한 편은 '유행하는 밈 + 한국어 POV 자막'으로 만든다. 이 스크립트는 공개 밈 템플릿
(Imgflip 공개 템플릿 API)을 내려받아 **진짜 이미지인지 검증**한 뒤 저장하고,
`assets/memes/index.json` 에 태그·출처·사용법을 적는다.

    python3 tools/fetch_memes.py            # 없는 것만 받는다
    python3 tools/fetch_memes.py --force    # 전부 다시 받는다

네트워크가 막히면 아무것도 지우지 않고 실패 목록만 출력한다. 밈이 하나도 없어도
릴스 렌더러는 자체 생성(제미나이/추상 배경)으로 내려가므로 렌더는 계속된다.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
MEMES_DIR = BASE_DIR / "assets" / "memes"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")

# id, 이름, Imgflip 템플릿 URL, 태그, 화면 맞춤(fit), 밈 안에 이미 글자가 있는지(labels)
CATALOG: tuple[dict, ...] = (
    {"id": "this_is_fine", "name": "This Is Fine", "url": "https://i.imgflip.com/wxica.jpg",
     "tags": "fire chaos deadpan office", "fit": "contain"},
    {"id": "distracted_boyfriend", "name": "Distracted Boyfriend", "url": "https://i.imgflip.com/1ur9b0.jpg",
     "tags": "temptation alt greed street phone", "fit": "cover"},
    {"id": "drake", "name": "Drake Hotline Bling", "url": "https://i.imgflip.com/30b1gx.jpg",
     "tags": "choice no yes clean panel", "fit": "contain"},
    {"id": "two_buttons", "name": "Two Buttons", "url": "https://i.imgflip.com/1g8my4.jpg",
     "tags": "choice panic sell hold", "fit": "contain"},
    {"id": "uno_draw25", "name": "UNO Draw 25", "url": "https://i.imgflip.com/3lmzyx.jpg",
     "tags": "refuse stubborn hold", "fit": "contain"},
    {"id": "panik_kalm", "name": "Panik Kalm Panik", "url": "https://i.imgflip.com/3qqcim.png",
     "tags": "panic relief panic chart", "fit": "contain"},
    {"id": "sad_pablo", "name": "Sad Pablo Escobar", "url": "https://i.imgflip.com/1c1uej.jpg",
     "tags": "sad alone night wait", "fit": "cover"},
    {"id": "woman_yelling_cat", "name": "Woman Yelling At Cat", "url": "https://i.imgflip.com/345v97.jpg",
     "tags": "fight argue account cat", "fit": "cover"},
    {"id": "monkey_puppet", "name": "Monkey Puppet", "url": "https://i.imgflip.com/2gnnjh.jpg",
     "tags": "awkward sideeye nervous", "fit": "cover"},
    {"id": "harold", "name": "Hide the Pain Harold", "url": "https://i.imgflip.com/gk5el.jpg",
     "tags": "smile pain fake office", "fit": "cover"},
    {"id": "expanding_brain", "name": "Expanding Brain", "url": "https://i.imgflip.com/1jwhww.jpg",
     "tags": "smart genius galaxy logic", "fit": "contain"},
    {"id": "surprised_pikachu", "name": "Surprised Pikachu", "url": "https://i.imgflip.com/2kbn1e.jpg",
     "tags": "shock surprise obvious", "fit": "cover"},
    {"id": "roll_safe", "name": "Roll Safe", "url": "https://i.imgflip.com/1h7in3.jpg",
     "tags": "smart tap head logic", "fit": "cover"},
    {"id": "epic_handshake", "name": "Epic Handshake", "url": "https://i.imgflip.com/28j0te.jpg",
     "tags": "same meet agree two", "fit": "cover"},
    {"id": "boardroom", "name": "Boardroom Meeting", "url": "https://i.imgflip.com/m78d.jpg",
     "tags": "office meeting work idea", "fit": "contain"},
    {"id": "left_exit", "name": "Left Exit 12", "url": "https://i.imgflip.com/22bdq6.jpg",
     "tags": "switch exit alt temptation", "fit": "cover"},
    {"id": "waiting_skeleton", "name": "Waiting Skeleton", "url": "https://i.imgflip.com/2fm6x.jpg",
     "tags": "wait forever patience", "fit": "cover"},
    {"id": "absolute_cinema", "name": "Absolute Cinema", "url": "https://i.imgflip.com/8d317n.png",
     "tags": "beautiful praise gold candle", "fit": "cover"},
    {"id": "marked_safe", "name": "Marked Safe From", "url": "https://i.imgflip.com/2odckz.jpg",
     "tags": "survive safe lucky", "fit": "cover"},
    {"id": "two_guys_bus", "name": "Two Guys On A Bus", "url": "https://i.imgflip.com/5v6gwj.jpg",
     "tags": "two friends long short talk", "fit": "cover"},
    {"id": "change_my_mind", "name": "Change My Mind", "url": "https://i.imgflip.com/24y43o.jpg",
     "tags": "opinion debate sign table", "fit": "cover"},
    {"id": "cmon_do_something", "name": "C'mon Do Something", "url": "https://i.imgflip.com/bwu6w.jpg",
     "tags": "boring flat wait chart", "fit": "cover"},
    {"id": "spiderman_pointing", "name": "Spider-Man Pointing", "url": "https://i.imgflip.com/1tkjq9.jpg",
     "tags": "same copy duplicate two", "fit": "cover"},
    {"id": "scooby_mask", "name": "Scooby Doo Mask Reveal", "url": "https://i.imgflip.com/2eeunw.jpg",
     "tags": "reveal truth villain surprise", "fit": "contain"},
)


def _download(url: str, timeout: float = 20.0) -> tuple[bytes, str]:
    request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "image/*,*/*;q=0.8"})
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - 공개 템플릿 URL
        return response.read(), response.headers.get("Content-Type", "")


def _verify(raw: bytes) -> tuple[bool, str]:
    """진짜 이미지인지 확인한다 — HTML 오류 페이지/403 본문을 걸러낸다."""
    if len(raw) < 8_000:
        return False, f"too small ({len(raw)} bytes)"
    try:
        from io import BytesIO

        from PIL import Image

        with Image.open(BytesIO(raw)) as img:
            img.verify()
        with Image.open(BytesIO(raw)) as img:
            width, height = img.size
            fmt = (img.format or "").upper()
    except Exception as exc:  # noqa: BLE001
        return False, f"not an image: {exc}"
    if width < 280 or height < 180:
        return False, f"too small image ({width}x{height})"
    return True, f"{fmt} {width}x{height} {len(raw) // 1024}KB"


def fetch(force: bool = False) -> dict:
    MEMES_DIR.mkdir(parents=True, exist_ok=True)
    index_path = MEMES_DIR / "index.json"
    try:
        index: dict = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        index = {"version": 1, "source": "https://api.imgflip.com/get_memes", "memes": {}}
    memes: dict = dict(index.get("memes") or {})
    report = {"ok": [], "skipped": [], "failed": []}
    for item in CATALOG:
        ext = Path(item["url"]).suffix.lower() or ".jpg"
        path = MEMES_DIR / f"{item['id']}{ext}"
        if path.exists() and not force and path.stat().st_size > 8_000:
            report["skipped"].append(item["id"])
            memes.setdefault(item["id"], {})
            memes[item["id"]].update({
                "file": path.name, "name": item["name"], "tags": item["tags"].split(),
                "fit": item["fit"], "source": item["url"],
            })
            continue
        try:
            raw, ctype = _download(item["url"])
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            report["failed"].append(f"{item['id']}: {exc}")
            continue
        ok, detail = _verify(raw)
        if not ok:
            report["failed"].append(f"{item['id']}: {detail} ({ctype})")
            continue
        path.write_bytes(raw)
        memes[item["id"]] = {
            "file": path.name, "name": item["name"], "tags": item["tags"].split(),
            "fit": item["fit"], "source": item["url"], "detail": detail,
        }
        report["ok"].append(f"{item['id']} ({detail})")
    index["version"] = 1
    index["source"] = "https://api.imgflip.com/get_memes"
    index["note"] = ("공개 밈 템플릿. 파일을 직접 넣어도 된다(파일명이 id, index.json 없으면 "
                     "파일명에서 태그를 추론). 상업적 사용 전 원저작권을 확인할 것.")
    index["memes"] = memes
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="밈 템플릿 내려받기")
    parser.add_argument("--force", action="store_true", help="이미 있어도 다시 받는다")
    args = parser.parse_args(argv)
    report = fetch(force=args.force)
    print(f"내려받음 {len(report['ok'])} · 그대로 {len(report['skipped'])} · 실패 {len(report['failed'])}")
    for line in report["ok"]:
        print("  + " + line)
    for line in report["failed"]:
        print("  ! " + line)
    print(f"저장 위치: {MEMES_DIR}")
    return 0 if (report["ok"] or report["skipped"]) else 1


if __name__ == "__main__":
    sys.exit(main())
