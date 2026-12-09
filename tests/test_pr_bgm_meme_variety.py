"""PR — 클레어덱스 릴스 "음악이 항상 똑같다 · 밈이 반복된다" 수정 (2026-12-09).

사용자 지시: "밈 영상도 계속 다른 것으로 써주고, 음악이 항상 똑같아.
다른 음악도 진행해서 만들어 줘"

이 파일이 지키는 계약
  1) assets/bgm/*.mp3 5종이 실제 파일로 있고(.gitignore 에 막히지 않음), 렌더는 프리셋
     (trap·slowed_phonk·lofi)에 맞는 트랙을 **최근 사용을 피해** 고른다 — 같은 트랙 연속 금지.
  2) 고른 트랙은 임의 시작 지점부터 duration 만큼 잘라 페이드인/아웃 + loudnorm 으로
     beat.wav 를 만든다(무음 릴스 금지). 폴더가 없거나 ffmpeg 실패면 _synthesize_beat() 폴백.
  3) 렌더 결과(info)에 bgm 트랙 이름이 남고, sns_autopilot 상태(recent_bgm_tracks)에 기록되어
     다음 릴스가 같은 트랙을 다시 쓰지 않는다.
  4) GIPHY: search_ids 는 16~24개를 받고, fetch_for_query 는 exclude(최근 사용)를 걸러낸
     후보만 내려받는다. pick_clip 은 후보가 늘면 선택도 달라지고, 같은 seed 면 같은 선택이다.
  5) 반복 방지 이력은 최근 60개(릴스 20편) — 예전 24개에서 늘렸다.
  6) 뉴스 키워드(btc·eth·급등·급락·공포·etf·청산·금리)가 서로 다른 밈 검색어로 매핑되고,
     같은 대본이라도 회차(날짜·시드)마다 검색어가 달라진다(기본 응답은 그대로).

실행:
    python3 -m pytest tests/test_pr_bgm_meme_variety.py -q
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config  # noqa: E402
import giphy_clips  # noqa: E402
import sns_autopilot as sa  # noqa: E402
import sns_studio  # noqa: E402

MARKET = {"fng": 20, "btc_delta_pct": -5.1, "kimp_pct": 3.2}
DAY = date(2026, 12, 9)
NOW = datetime(2026, 12, 9, 17, 52, tzinfo=config.KST)


class BgmLibraryTest(unittest.TestCase):
    def test_five_tracks_are_real_mp3_files(self):
        tracks = sns_studio.available_bgm_tracks()
        self.assertGreaterEqual(len(tracks), 5, "assets/bgm/*.mp3 5종이 있어야 한다")
        for track in tracks:
            path = Path(track["path"])
            self.assertTrue(path.is_file(), path)
            self.assertGreater(path.stat().st_size, 20_000, path)
            head = path.read_bytes()[:3]
            self.assertTrue(head.startswith(b"ID3") or head[:1] == b"\xff", f"{path.name} 는 mp3 가 아니다")

    def test_tracks_are_not_gitignored(self):
        """.gitignore 에 막히면 VPS 에서 바로 못 쓴다 — 추적 가능한지 확인."""
        import subprocess

        root = Path(__file__).resolve().parent.parent
        out = subprocess.run(["git", "check-ignore", "-v", "assets/bgm/bgm_trap_hype.mp3"],
                             cwd=root, capture_output=True, text=True)
        self.assertNotEqual(out.returncode, 0, f"assets/bgm 이 .gitignore 에 막혀 있다: {out.stdout}")

    def test_choose_avoids_the_track_just_used(self):
        first = sns_studio.choose_bgm_track("trap", recent=[], seed="s0")
        self.assertIsNotNone(first)
        nxt = sns_studio.choose_bgm_track("trap", recent=[first["name"]], seed="s0")
        self.assertNotEqual(first["name"], nxt["name"], "직전 트랙을 다시 골랐다")

    def test_rotation_never_repeats_consecutively(self):
        for preset in ("trap", "slowed_phonk", "lofi"):
            recent: list[str] = []
            picked: list[str] = []
            for i in range(12):
                track = sns_studio.choose_bgm_track(preset, recent=recent, seed=f"{DAY}|{i}")
                self.assertIsNotNone(track, preset)
                picked.append(track["name"])
                recent.append(track["name"])
                recent = recent[-sa.REEL_BGM_KEEP:]
            self.assertGreaterEqual(len(set(picked)), 2, f"{preset}: 트랙이 하나뿐")
            for before, after in zip(picked, picked[1:]):
                self.assertNotEqual(before, after, f"{preset}: 같은 트랙 연속 — {picked}")

    def test_preset_and_mood_matching(self):
        for preset in ("trap", "slowed_phonk", "lofi"):
            track = sns_studio.choose_bgm_track(preset, recent=[], seed="x")
            self.assertIn(preset, track["presets"], track)
        dark = sns_studio.choose_bgm_track("slowed_phonk", recent=[], seed="x", tags=["급락", "panic"])
        self.assertEqual(dark["name"], "bgm_phonk_dark")

    def test_missing_folder_returns_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(sns_studio.bgm_available(tmp))
            self.assertIsNone(sns_studio.choose_bgm_track("trap", directory=tmp))

    def test_extract_trims_fades_and_normalizes(self):
        track = sns_studio.available_bgm_tracks()[0]
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "beat.wav"
            got = sns_studio.extract_bgm_track(track, out, 2.0, seed="abc")
            self.assertIsNotNone(got, "ffmpeg BGM 변환 실패")
            self.assertEqual(got["track"], track["name"])
            self.assertTrue(out.is_file())
            self.assertAlmostEqual(got["duration"], 2.0, delta=0.35)
            self.assertGreaterEqual(got["start"], 0.0)
            level = sns_studio.audio_levels(out)
            self.assertTrue(level.get("ok"), level)
            self.assertGreater(level.get("max_db", -99), -8.0, level)

    def test_build_reel_audio_uses_bgm_and_falls_back_to_synth(self):
        with tempfile.TemporaryDirectory() as tmp:
            wav, info = sns_studio.build_reel_audio(tmp, 2.0, preset="trap", seed="s")
            self.assertEqual(info["source"], "bgm", info)
            self.assertTrue(Path(wav).is_file())
            wav2, info2 = sns_studio.build_reel_audio(tmp, 2.0, preset="trap", bgm=False)
            self.assertEqual(info2["source"], "synth", info2)
            self.assertTrue(Path(wav2).is_file())
            empty = Path(tmp) / "no-bgm"
            empty.mkdir()
            with mock.patch.object(sns_studio, "BGM_DIR", empty):
                _, info3 = sns_studio.build_reel_audio(tmp, 2.0, preset="trap")
            self.assertEqual(info3["source"], "synth", info3)
            self.assertEqual(info3["reason"], "no_bgm_files")


class ReelBgmRenderTest(unittest.TestCase):
    def _render(self, out: Path, **kwargs) -> dict:
        return sns_studio.generate_reels_video(
            out, market_data=MARKET, date=DAY, size=(270, 480), fps=10, duration=1.6,
            giphy=False, generate_images=False, thumbnail_path=out.with_name("t.png"),
            **kwargs)

    def test_render_reports_actual_bgm_track_and_keeps_audio_alive(self):
        with tempfile.TemporaryDirectory() as tmp:
            info = self._render(Path(tmp) / "a.mp4")
            self.assertTrue(info["ok"], info)
            self.assertEqual(info["audio_codec"], "aac")
            self.assertTrue(info["audio_ok"], info.get("audio_levels"))
            self.assertTrue(info["bgm_track"], info.get("bgm"))
            names = {t["name"] for t in sns_studio.available_bgm_tracks()}
            self.assertIn(info["bgm_track"], names)

    def test_next_reel_avoids_the_track_just_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = self._render(Path(tmp) / "a.mp4")
            second = self._render(Path(tmp) / "b.mp4", recent_bgm=[first["bgm_track"]])
            self.assertTrue(second["bgm_track"])
            self.assertNotEqual(first["bgm_track"], second["bgm_track"])


def clip(gid: str, query: str = "panic") -> giphy_clips.Clip:
    return giphy_clips.Clip(id=gid, path=Path("/tmp") / f"{gid}.mp4", query=query,
                            duration=1.0, width=480, height=480)


class GiphyDiversityTest(unittest.TestCase):
    def test_search_ids_requests_many_candidates(self):
        html = "".join(f'https://media.giphy.com/media/id{i:04d}/giphy.mp4' for i in range(30))
        with mock.patch.object(giphy_clips, "api_key", return_value=""), \
                mock.patch.object(giphy_clips, "_get", return_value=html.encode()):
            self.assertEqual(len(giphy_clips.search_ids("panic")), 16)
            self.assertEqual(len(giphy_clips.search_ids("panic", limit=24)), 24)

    def test_fetch_for_query_skips_recent_ids(self):
        seen: list[str] = []

        def fake_download(gid: str, query: str = "") -> giphy_clips.Clip:
            seen.append(gid)
            return clip(gid, query)

        with mock.patch.object(giphy_clips, "cached_clips", return_value=[]), \
                mock.patch.object(giphy_clips, "search_ids",
                                  return_value=[f"id{i:04d}" for i in range(18)] + ["keep0001"]), \
                mock.patch.object(giphy_clips, "download_clip", side_effect=fake_download):
            recent = {f"id{i:04d}" for i in range(10)}
            got = giphy_clips.fetch_for_query("panic", limit=6, exclude=recent)
        self.assertEqual(len(got), 6)
        self.assertFalse(recent & {c.id for c in got}, "최근 사용한 클립이 다시 후보에 들어왔다")
        self.assertGreaterEqual(len(seen), 6)

    def test_ensure_for_queries_caps_queries_and_passes_exclude(self):
        calls: list[tuple[str, set]] = []

        def fake_fetch(query: str, limit: int = 6, *, exclude=(), timeout: float = 12.0):
            calls.append((query, {str(x) for x in exclude}))
            return [clip(f"{query}-1", query)]

        with mock.patch.object(giphy_clips, "fetch_for_query", side_effect=fake_fetch):
            got = giphy_clips.ensure_for_queries(["panic", "crash", "bitcoin", "stonks"],
                                                 limit=6, exclude={"old1"}, max_queries=3)
        self.assertEqual(len(calls), 3, calls)
        self.assertEqual(len(got), 3)
        for _, passed in calls:
            self.assertIn("old1", passed)

    def test_pick_clip_spreads_and_is_deterministic(self):
        pool = [clip(f"id{i:04d}") for i in range(8)]
        picks = [giphy_clips.pick_clip(pool, prefer_query="panic", seed=f"s{i}") for i in range(12)]
        self.assertGreaterEqual(len({c.id for c in picks}), 3, "후보 8개인데 2개만 돌려쓴다")
        again = [giphy_clips.pick_clip(pool, prefer_query="panic", seed=f"s{i}") for i in range(12)]
        self.assertEqual([c.id for c in picks], [c.id for c in again], "같은 seed 인데 선택이 달라졌다")

    def test_pick_clip_respects_exclude(self):
        pool = [clip(f"id{i:04d}") for i in range(4)]
        for seed in ("a", "b", "c", "d"):
            picked = giphy_clips.pick_clip(pool, prefer_query="panic", seed=seed,
                                           exclude={"id0000", "id0001"})
            self.assertIn(picked.id, {"id0002", "id0003"})

    def test_query_variants_keep_default_and_vary_with_seed(self):
        self.assertEqual(giphy_clips.query_for_tags(["panic"]), "panic")
        self.assertEqual(giphy_clips.query_for_tags(["nope"]), giphy_clips.DEFAULT_QUERY)
        self.assertEqual(giphy_clips.vary_query("panic"), "panic")
        pairs = [clip("x", giphy_clips.vary_query("panic", f"seed-{i}")) for i in range(10)]
        self.assertGreaterEqual(len({c.query for c in pairs}), 2, "시드가 달라도 검색어가 같다")

    def test_signal_keywords_map_to_crypto_and_macro_queries(self):
        self.assertEqual(giphy_clips.query_for_text("비트코인 -8.53% 급락"), "bitcoin")
        self.assertEqual(giphy_clips.query_for_text("이더리움 +6%"), "ethereum")
        self.assertEqual(giphy_clips.query_for_text("FOMC 금리 발표"), "wall street")
        self.assertEqual(giphy_clips.query_for_text("청산 12억 달러"), "crash")
        self.assertEqual(giphy_clips.query_for_text("공포탐욕 12"), "scared")
        self.assertEqual(giphy_clips.query_for_text("그냥 잡담"), "")
        self.assertEqual(giphy_clips.query_for_tags(["급락"]), "crash")
        self.assertEqual(giphy_clips.query_for_tags(["etf"]), "wall street")

    def test_scene_queries_vary_by_round(self):
        scripts = [sns_studio.build_reels_script(DAY, MARKET, template_id="red_day",
                                                 seed=f"2026-12-09{i:02d}")
                   for i in range(6)]
        combos = {tuple(s["giphy_query"] for s in script["scenes"]) for script in scripts}
        self.assertGreaterEqual(len(combos), 2, "회차가 달라도 밈 검색어가 똑같다")

    def test_signal_query_drives_the_middle_scene(self):
        script = sns_studio.build_reels_script(DAY, MARKET, template_id="red_day",
                                               context=["급락"], seed="2026-12-0917")
        self.assertEqual(script["scenes"][1]["giphy_query"], "crash")
        self.assertEqual(len(script["scenes"]), 3)


class AutopilotVarietyStateTest(unittest.TestCase):
    def test_history_is_long_enough(self):
        self.assertGreaterEqual(sa.REEL_MEME_KEEP, 40, "최근 이력이 짧아 같은 밈이 금방 반복된다")
        self.assertGreaterEqual(sa.REEL_BGM_KEEP, 5, "BGM 5종을 한 바퀴는 기억해야 한다")

    def test_remember_reel_records_bgm(self):
        state = sa.empty_state()
        names = [t["name"] for t in sns_studio.available_bgm_tracks()]
        for name in names + names:
            sa._remember_reel(state, {"bgm_track": name, "giphy_ids": [f"g-{name}-{len(state['recent_giphy_ids'])}"],
                                      "template_id": "red_day"})
        self.assertEqual(state["recent_bgm_tracks"][-1], names[-1])
        self.assertLessEqual(len(state["recent_bgm_tracks"]), sa.REEL_BGM_KEEP)
        self.assertEqual(len(set(state["recent_bgm_tracks"])), len(state["recent_bgm_tracks"]))

    def test_remember_reel_caps_meme_history(self):
        state = sa.empty_state()
        for i in range(sa.REEL_MEME_KEEP + 15):
            sa._remember_reel(state, {"giphy_ids": [f"g{i}"], "meme_ids": [f"m{i}"]})
        self.assertEqual(len(state["recent_giphy_ids"]), sa.REEL_MEME_KEEP)
        self.assertEqual(len(state["recent_meme_assets"]), sa.REEL_MEME_KEEP)
        self.assertEqual(state["recent_giphy_ids"][-1], f"g{sa.REEL_MEME_KEEP + 14}")

    def test_load_state_normalizes_recent_bgm(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "state.json"
            path.write_text(json.dumps({"version": 2, "recent_bgm_tracks": "broken"}), encoding="utf-8")
            state = sa.load_state(path)
            self.assertEqual(state["recent_bgm_tracks"], [])
        state = sa.empty_state()
        self.assertIn("recent_bgm_tracks", state)

    def test_reel_step_passes_recent_bgm_and_seed_to_renderer(self):
        captured: dict = {}

        def fake_render(issue, market, day, **kwargs) -> dict:
            captured.update(kwargs)
            return {"ok": True, "status": "rendered", "path": "/tmp/x.mp4",
                    "bgm_track": "bgm_lofi_chill", "giphy_ids": ["g1"],
                    "template_id": "red_day"}

        state = sa.empty_state()
        state["recent_bgm_tracks"] = ["bgm_trap_hype"]
        state["recent_giphy_ids"] = ["g0"]
        with tempfile.TemporaryDirectory() as tmp:
            results, meta = sa._reel_step(
                issue={"kind": "price", "headline": "비트코인 -8.53% 급락", "observed": -8.53},
                bundle=MARKET, day=DAY, now=NOW, state=state, ready={}, publishers={},
                video_dir=tmp, render_video=fake_render, copy={}, want_video=True)
        self.assertEqual(captured.get("recent_bgm"), ["bgm_trap_hype"])
        self.assertEqual(captured.get("seed"), NOW.strftime("%Y%m%d%H%M"))
        self.assertEqual(captured.get("recent_giphy"), ["g0"])
        self.assertEqual(meta["bgm_track"], "bgm_lofi_chill")
        self.assertEqual(results["instagram"]["reason"], "missing_credentials")


if __name__ == "__main__":
    unittest.main(verbosity=2)
