"""town 엔진 중 블렌더 없이 확인할 수 있는 부분 (plan 검사, 시간 계산, 자막, 목 음성)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from pydantic import ValidationError

from town.engine import tts
from town.engine.plan import Plan
from town.engine.render import caption_chunks, line_timings, write_ass

TOWN = Path(__file__).resolve().parent.parent


def test_demo_plan_is_valid() -> None:
    plan = Plan.model_validate_json((TOWN / "examples" / "demo" / "plan.json").read_text(encoding="utf-8"))
    assert plan.lines and set(plan.characters) == {"minsu", "boss", "nari"}


def test_unknown_actor_is_rejected() -> None:
    with pytest.raises(ValidationError, match="없는 캐릭터"):
        Plan.model_validate({"title": "t", "characters": {"a": {}}, "lines": [{"text": "x", "actors": {"b": {}}}]})


def test_walk_needs_target() -> None:
    with pytest.raises(ValidationError, match="to가 필요"):
        Plan.model_validate({"title": "t", "characters": {"a": {}}, "lines": [{"text": "x", "actors": {"a": {"do": "walk"}}}]})


def test_line_timings_add_gaps() -> None:
    timings, total = line_timings([2.0, 1.0])
    assert timings[0] == {"start": 0.3, "end": 2.3}
    assert timings[1]["start"] == pytest.approx(2.9)
    assert total == pytest.approx(2.9 + 1.0 + 0.8)


def test_caption_chunks_cover_the_line() -> None:
    chunks = caption_chunks("이 마을에서는 하품을 하면 몸이 떠오른다", 1.0, 3.0)
    assert [c[2] for c in chunks] == ["이 마을에서는", "하품을 하면", "몸이 떠오른다"]
    assert chunks[0][0] == 1.0 and chunks[-1][1] == pytest.approx(3.0)


def test_write_ass_has_one_event_per_chunk(tmp_path: Path) -> None:
    path = tmp_path / "c.ass"
    write_ass([(0.0, 1.0, "안녕 {하세요}"), (1.0, 2.0, "반가워")], path, 1080, 1920)
    text = path.read_text(encoding="utf-8")
    assert text.count("Dialogue:") == 2 and "{하세요}" not in text and "PlayResY: 1920" in text


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg 필요")
def test_mock_tts_makes_silent_audio_of_estimated_length(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TOWN_MOCK", "1")
    seconds = tts.synthesize("민수야 빨리 내려와", tmp_path / "a.mp3", "ko-KR-SunHiNeural")
    assert seconds == pytest.approx(tts.estimate_seconds("민수야 빨리 내려와"), abs=0.1)


def test_examples_are_valid_json() -> None:
    for path in (TOWN / "examples").glob("*/plan.json"):
        json.loads(path.read_text(encoding="utf-8"))


def test_plan_accepts_new_actions_faces_and_emotes() -> None:
    import json
    from pathlib import Path

    from town.engine.plan import Plan

    plan = Plan.model_validate(json.loads(Path("town/examples/demo/plan.json").read_text(encoding="utf-8")))
    used = {a.do for line in plan.lines for a in line.actors.values()}
    assert {"run", "point", "laugh", "cry", "spin", "dance", "nod"} <= used
    assert any(a.emote for line in plan.lines for a in line.actors.values())


def test_plan_rejects_run_without_target_and_unknown_look_at() -> None:
    import pytest
    from pydantic import ValidationError

    from town.engine.plan import Plan

    base = {"title": "t", "characters": {"a": {}, "b": {}}}
    with pytest.raises(ValidationError):
        Plan.model_validate({**base, "lines": [{"text": "x", "actors": {"a": {"do": "run"}}}]})
    with pytest.raises(ValidationError):
        Plan.model_validate({**base, "lines": [{"text": "x", "actors": {"a": {"do": "point", "at": "zz"}}}]})
    with pytest.raises(ValidationError):
        Plan.model_validate({**base, "lines": [{"text": "x", "actors": {"a": {"emote": "@@"}}}]})


def test_greeting_plan_has_costumed_lead() -> None:
    import json
    from pathlib import Path

    from town.engine.plan import Plan

    plan = Plan.model_validate(json.loads(Path("town/examples/greeting/plan.json").read_text(encoding="utf-8")))
    lead = plan.characters["beochi"].look
    assert lead.hair_style == "bob" and lead.tail and lead.ears and lead.apron


def test_plan_style_defaults_to_avatar() -> None:
    from town.engine.plan import Plan

    plan = Plan.model_validate({"title": "t", "characters": {"a": {}}, "lines": [{"text": "x"}]})
    assert plan.style == "avatar"
    assert plan.characters["a"].look.cheek is None


def test_part_ranges_cover_every_frame_once() -> None:
    from town.engine.render import part_ranges

    ranges = part_ranges(1386, 4)
    assert ranges[0][0] == 0 and ranges[-1][1] == 1386
    assert all(ranges[k][1] + 1 == ranges[k + 1][0] for k in range(3))
    assert max(b - a for a, b in ranges) - min(b - a for a, b in ranges) <= 1
    assert part_ranges(2, 8) == [(0, 0), (1, 1), (2, 2)]


def test_captions_default_on_and_can_be_turned_off() -> None:
    base = {"title": "t", "characters": {"a": {}}, "lines": [{"text": "안녕"}]}
    assert Plan.model_validate(base).captions is True
    assert Plan.model_validate({**base, "captions": False}).captions is False


def test_story_pages_split_into_two_rows() -> None:
    from town.engine.render import story_pages

    pages = story_pages("하루에 백 번씩 챙김 받은 사람들, 결국 이장님 피해서 숨어 버림.", 0.0, 4.0)
    assert len(pages) == 2 and pages[0][0] == 0.0 and abs(pages[-1][1] - 4.0) < 1e-9
    assert all("\\N" in t for _, _, t in pages)
    assert all(len(t.replace("\\N", " ")) <= 22 for _, _, t in pages)


def test_eye_set_has_every_expression(tmp_path: Path) -> None:
    from town.engine.faces import EXPRESSIONS, write_eye_set

    for style in ("anime", "bead"):
        paths = write_eye_set(tmp_path / style, "#6b6a1e", style, cheek="#ffaaaa")
        assert [p.stem for p in paths] == list(EXPRESSIONS)
        assert (tmp_path / style / "blush.png").exists()


def test_cardigan_outfit_images(tmp_path):
    from town.engine.faces import write_outfit

    for kind in ("cardigan", "blazer", "apron"):
        write_outfit(tmp_path / kind, kind, "#9fb894", "#ffffff", "#ffffff", "#4b4d47")
        assert (tmp_path / kind / "outfit_front.png").exists()


def test_phrase_pages_stay_within_limit_and_keep_words():
    from town.engine.render import phrase_pages

    text = "하루에 백 번씩 챙김 받은 쩨비들, 결국 이런 선택을 해 버림. 이장님을 피해서 숨어 버림."
    pages = phrase_pages(text, 0.0, 6.0)
    assert all(len(p) <= 15 for _, _, p in pages)
    assert " ".join(p for _, _, p in pages).replace(",", "").replace(".", "").split() == \
        text.replace(",", "").replace(".", "").split()
    assert abs(pages[-1][1] - 6.0) < 1e-6


def test_mayor_sub_captions_fit():
    import json

    from town.engine.plan import Plan

    plan = Plan.model_validate(json.loads(Path("town/examples/mayor_sub/plan.json").read_text(encoding="utf-8")))
    for line in plan.lines:
        assert line.caption and all(len(p) <= 15 for p in line.caption)


def test_bgm_is_mixed_under_voice(tmp_path):
    import subprocess

    from town.engine.render import MUSIC_DIR, mix_audio

    voice = tmp_path / "v.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=f=300:d=1", str(voice)], check=True)
    out = mix_audio([voice], [{"start": 0.3, "end": 1.3}], [], 3.0, tmp_path, MUSIC_DIR / "happy_vibes.mp3", 0.16)
    from town.engine.tts import audio_seconds

    assert abs(audio_seconds(out) - 3.0) < 0.1


def test_tighten_voice_cuts_silence(tmp_path):
    import subprocess

    from town.engine.render import tighten_voice
    from town.engine.tts import audio_seconds

    src = tmp_path / "line.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "anullsrc=r=44100:cl=mono:d=0.6[a];sine=f=400:d=1[b];anullsrc=r=44100:cl=mono:d=1.2[c];"
                    "sine=f=500:d=1[d];anullsrc=r=44100:cl=mono:d=0.7[e];[a][b][c][d][e]concat=n=5:v=0:a=1",
                    str(src)], check=True)
    out, dur = tighten_voice(src)
    assert 2.5 < dur < 2.9  # 1 + 1초 소리 + 줄인 쉼, 앞뒤 빈 소리는 거의 없음


def test_shadow_village_cast_plans_validate() -> None:
    import json
    from pathlib import Path

    from town.engine.plan import Plan

    for f in ("cast", "cast_night"):
        plan = Plan.model_validate(json.loads(Path(f"town/examples/shadow_village/{f}.json").read_text(encoding="utf-8")))
        assert plan.characters["boy"].look.scarf
    night = Plan.model_validate(json.loads(Path("town/examples/shadow_village/cast_night.json").read_text(encoding="utf-8")))
    assert night.time == "night"
    assert night.characters["gate"].look.body == "shadow"


def test_shadow_village_plan_switches_day_night_and_hides() -> None:
    import json
    from pathlib import Path

    from town.engine.plan import Plan

    plan = Plan.model_validate(json.loads(Path("town/examples/shadow_village/plan.json").read_text(encoding="utf-8")))
    assert {ln.time for ln in plan.lines if ln.time} == {"day", "night"}
    assert plan.characters["gate"].hidden and plan.characters["boy"].look.no_shadow
    assert all(len(c) <= 15 for ln in plan.lines for c in (ln.caption or []))
