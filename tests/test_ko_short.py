"""한국어 숏츠 형식 (사용자가 적은 주제, 세로 영상 한 편, 롱폼/썸네일/업로드 없음)."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from pipeline.clients.mock.llm import MockLLMClient, split_profile
from pipeline.core.media import probe_duration
from pipeline.core.script_rules import has_first_person, has_specific_info, script_violations, spoken_chars
from pipeline.core.settings import deep_merge, prompt_name
from pipeline.flow import run_episode_stages
from pipeline.run import EXIT_OK, execute
from pipeline.schemas.episode import Episode
from pipeline.schemas.llm_outputs import ResearchOutput, ScriptOutput
from pipeline.stages import s01_topic
from pipeline.stages.base import HoldError
from pipeline.stages.s02_research import check_gate_short
from scripts.build_site import build, topic_form_section
from scripts.release_episode import prepare
from tests.conftest import FIXTURES_DIR, ScriptedLLM

KO_DIR = FIXTURES_DIR / "ko-short"
TOPIC = "편의점 알바 첫 출근"


def _ko_script() -> ScriptOutput:
    return ScriptOutput.model_validate(json.loads((KO_DIR / "script.json").read_text(encoding="utf-8")))


def _ko_facts():
    return ResearchOutput.model_validate(json.loads((KO_DIR / "facts.json").read_text(encoding="utf-8"))).facts


# ---------- 설정 프로필 ----------


def test_deep_merge_overrides_nested_values_without_touching_base():
    base = {"tts": {"providers": ["google"], "google_voice": "en"}, "budget": {"daily_usd": 12}}
    merged = deep_merge(base, {"tts": {"google_voice": "ko"}})
    assert merged == {"tts": {"providers": ["google"], "google_voice": "ko"}, "budget": {"daily_usd": 12}}
    assert base["tts"]["google_voice"] == "en"


def test_with_profile_uses_korean_voice_and_short_script(mock_settings):
    ko = mock_settings.with_profile("ko_short")
    assert ko.config["tts"]["google_voice"] == "ko-KR-Chirp3-HD-Charon"
    assert ko.config["tts"]["google_language"] == "ko-KR"
    assert ko.config["script"]["max_chars"] > ko.config["script"]["min_chars"]
    assert ko.config["budget"] == mock_settings.config["budget"]  # 덮어쓰지 않은 값은 그대로
    assert mock_settings.with_profile(None) is mock_settings
    with pytest.raises(ValueError, match="profiles.fr_short"):
        mock_settings.with_profile("fr_short")


def test_prompt_name_and_mock_split():
    assert prompt_name("script", None) == "script"
    assert prompt_name("script", "ko_short") == "script_ko_short"
    assert split_profile("research_from_results_ko_short") == ("research_from_results", "ko_short")
    assert split_profile("script") == ("script", None)


def test_episode_profile():
    common = dict(id="x", topic_slug="x", job_title="x", company=None,
                  created_at="2026-12-20T00:00:00+00:00", config_version="1", stages={})
    assert Episode(**common).profile is None
    ko = Episode(**common, language="ko", video_format="short")
    assert ko.profile == "ko_short" and ko.is_short


# ---------- 대본 규칙 (한국어) ----------


@pytest.mark.parametrize("text, expected", [
    ("한 시간 일찍 도착하세요.", True),
    ("시급은 매장마다 다릅니다.", True),
    ("오후 3시에 교대합니다.", True),
    ("두 달 정도 걸립니다.", True),
    ("두 가지만 기억하세요.", False),
    ("한 번 더 확인하세요.", False),
    ("직원 휴게실 위치를 물어보세요.", False),
])
def test_korean_specific_info(text, expected):
    assert has_specific_info(text) is expected


@pytest.mark.parametrize("text, expected", [
    ("저는 첫날 많이 떨렸어요.", True),
    ("제가 해 보니 괜찮았어요.", True),
    ("제 경험으로는 쉬웠어요.", True),
    ("매장 내 휴게실을 쓰세요.", False),
    ("문제가 생기면 바로 물어보세요.", False),
    ("제출 서류를 챙기세요.", False),
])
def test_korean_first_person(text, expected):
    assert has_first_person(text) is expected


def test_short_script_rules_use_section_and_char_ranges():
    script, facts = _ko_script(), _ko_facts()
    assert script_violations(script.chapters, facts, section_range=(3, 6), char_range=(170, 320)) == []
    # 롱폼 규칙(9개 고정)으로는 걸린다
    assert any("정확히 9개" in v for v in script_violations(script.chapters, facts))
    too_short = script_violations(script.chapters, facts, section_range=(3, 6), char_range=(500, 800))
    assert any(f"{spoken_chars(script.chapters)}자" in v for v in too_short)
    too_few = script_violations(script.chapters[:2], facts, section_range=(3, 6))
    assert any("3~6개" in v for v in too_few)


def test_gate_short_counts_usable_facts():
    facts = _ko_facts()
    check_gate_short(facts, 3)
    with pytest.raises(HoldError, match="최소 9개"):
        check_gate_short(facts, 9)


# ---------- 주제 입력 ----------


def test_run_custom_creates_korean_short_episode(mock_settings):
    episode_dir = s01_topic.run_custom(mock_settings, f"  {TOPIC}\n ", today=date(2026, 12, 20))
    episode = Episode.model_validate_json((episode_dir / "episode.json").read_text(encoding="utf-8"))
    assert episode.job_title == TOPIC
    assert (episode.language, episode.video_format) == ("ko", "short")
    assert episode.topic_slug.startswith("ko-short-") and episode.topic_slug.isascii()
    assert episode_dir.name == f"20261220_{episode.topic_slug}"
    assert episode.stages["s01_topic"].status == "done"
    # topics.csv는 건드리지 않는다
    assert (mock_settings.repo_root / "data" / "topics.csv").read_text() == \
        (Path(__file__).parent.parent / "data" / "topics.csv").read_text()


@pytest.mark.parametrize("text", ["", "   ", "가" * 101])
def test_run_custom_rejects_empty_or_long_topic(mock_settings, text):
    with pytest.raises(ValueError):
        s01_topic.run_custom(mock_settings, text)


# ---------- 전체 흐름 ----------


def test_korean_short_flow_renders_one_vertical_video(mock_settings, fake_render):
    llm = ScriptedLLM(MockLLMClient(FIXTURES_DIR))
    episode_dir = s01_topic.run_custom(mock_settings, TOPIC, today=date(2026, 12, 20))
    episode = run_episode_stages(episode_dir, mock_settings, stop="s09_upload", clients={"llm": llm})

    assert all(episode.stages[name].status == "done" for name in
               ("s02_research", "s03_script", "s04_factcheck", "s05_tts", "s06_images", "s07_render",
                "s08_thumbnail", "s09_upload"))
    # 한국어 프롬프트를 쓰고, 대본 길이 변수가 숏츠 설정에서 온다
    assert set(llm.calls) >= {"research_ko_short", "script_ko_short", "factcheck_ko_short"}
    assert "script" not in llm.calls and "shorts" not in llm.calls and "title_thumb" not in llm.calls
    assert llm.variables["script_ko_short"][0]["max_chars"] == mock_settings.with_profile("ko_short").config["script"]["max_chars"]

    # 세로 영상 하나(+ 직접 편집용 깨끗한 영상), 훅 없음, 한국어 자막 폭
    assert [c["composition"] for c in fake_render] == ["Vertical", "Vertical"]
    props = fake_render[0]["props"]
    clean_props = fake_render[1]["props"]
    assert clean_props["hideText"] is True and clean_props["audioTracks"] == []
    extras = episode.shorts[0].extras
    assert set(extras) == {"clean", "voice", "subtitles"}
    for rel in extras.values():
        assert (episode_dir / rel).exists() and not Path(rel).name.startswith("short_")
    assert probe_duration(episode_dir / extras["voice"]) == pytest.approx(episode.total_duration(), abs=0.3)
    srt = (episode_dir / extras["subtitles"]).read_text(encoding="utf-8")
    assert srt.startswith("1\n00:00:00,000 --> ") and "신분증 확인" in srt
    assert props["hook"] is None and props["subtitleMaxChars"] == 16
    assert len(props["sentences"]) == len(episode.all_sentences())
    assert not (episode_dir / "renders" / "long.mp4").exists()
    assert [s.id for s in episode.shorts] == ["short_1"]
    short_mp4 = episode_dir / episode.shorts[0].render_path
    assert probe_duration(short_mp4) == pytest.approx(episode.total_duration(), abs=0.5)

    # 썸네일 없이 제목만, 업로드는 건너뜀
    assert episode.title == episode.title_candidates[0]
    assert episode.thumbnail_path is None
    assert episode.uploads == {}


def test_korean_short_images_are_vertical(mock_settings, fake_render):
    seen: list[str] = []

    class RecordingImages:
        def generate(self, prompt, out_path, model, aspect, reference_images):  # noqa: ANN001
            from pipeline.clients.mock.images import MockImageClient

            seen.append(aspect)
            return MockImageClient().generate(prompt, out_path, model, aspect, reference_images)

        def generate_batch(self, requests):  # noqa: ANN001
            for r in requests:
                self.generate(r.prompt, r.out_path, r.model, r.aspect, r.reference_images)

    episode_dir = s01_topic.run_custom(mock_settings, TOPIC, today=date(2026, 12, 20))
    run_episode_stages(episode_dir, mock_settings, stop="s06_images", clients={"images": RecordingImages()})
    assert seen and set(seen) == {"9:16"}


def test_execute_with_custom_topic_runs_to_the_end(mock_settings, fake_render):
    result = execute(mock_settings, custom_topic=TOPIC, no_upload=True, today=date(2026, 12, 20))
    assert result.exit_code == EXIT_OK and result.episode_dir is not None
    assert (result.episode_dir / "renders" / "short_1.mp4").exists()


def test_execute_rejects_topic_and_custom_topic_together(mock_settings):
    with pytest.raises(ValueError):
        execute(mock_settings, topic="amazon-fc-associate", custom_topic=TOPIC)


# ---------- 보관과 웹 페이지 ----------


def _short_episode(root: Path) -> Path:
    ep = root / "episodes" / "20261220_ko-short-abcd1234"
    (ep / "renders").mkdir(parents=True)
    (ep / "renders" / "short_1.mp4").write_bytes(b"short")
    script = _ko_script()
    (ep / "episode.json").write_text(json.dumps({
        "title": "편의점 알바 첫날, 이것만 알고 가세요", "job_title": TOPIC, "company": None,
        "language": "ko", "video_format": "short", "description": "설명",
        "chapters": [c.model_dump() | {"sentences": [s.model_dump() | {"end": 40.0} for s in c.sentences]}
                     for c in script.chapters],
        "facts": [f.model_dump() for f in _ko_facts()],
    }, ensure_ascii=False), encoding="utf-8")
    return ep


def test_prepare_archives_short_only_episode(tmp_path: Path):
    ep = _short_episode(tmp_path)
    out = tmp_path / "_release"
    assert prepare(ep, out, run_number=5) is True
    assert sorted(p.name for p in (out / "files").iterdir()) == ["short_1.mp4"]
    assert (out / "title.txt").read_text() == "[숏츠] 2026-12-20 편의점 알바 첫날, 이것만 알고 가세요"
    notes = (out / "notes.md").read_text()
    assert TOPIC in notes and "숏츠 길이: 40초" in notes


def test_build_site_shows_korean_short_without_translation(tmp_path: Path):
    _short_episode(tmp_path)

    class FailingLLM:
        def complete_json(self, *args, **kwargs):  # noqa: ANN002, ANN003
            raise AssertionError("한국어 영상은 번역하지 않는다")

    index = build(tmp_path / "_site", tmp_path / "episodes", llm=FailingLLM(),
                  form_html=topic_form_section("owner/repo"))
    page = (index.parent / "ko.html").read_text(encoding="utf-8")
    assert "아직 만들어진 영상이 없습니다" in index.read_text(encoding="utf-8")  # 미국 채널 페이지
    assert "<h2>숏츠</h2>" in page and "renders/short_1.mp4" in page
    assert "<h2>대본</h2>" in page and "한국어 번역" not in page and "원제" not in page
    assert "신분증 확인 규칙" in page
    assert "한국어 숏츠 만들기" in page and "https://github.com/owner/repo/issues/new" in page
    assert page.index("한국어 숏츠 만들기") < page.index("<h2>숏츠</h2>")


@pytest.mark.parametrize("repo", [None, "", "not a repo", "a/b/c", 'x/y"><script>'])
def test_topic_form_needs_valid_repo(repo):
    assert topic_form_section(repo) == ""


def test_topic_form_prefix_matches_workflow():
    workflow = (Path(__file__).parent.parent / ".github" / "workflows" / "make-video.yml").read_text(encoding="utf-8")
    assert "startsWith(github.event.issue.title, '[숏츠]')" in workflow
    assert '"[숏츠] "' in topic_form_section("owner/repo")


def test_topic_form_dispatches_workflow_directly():
    import yaml

    form = topic_form_section("owner/repo")
    assert '"https://api.github.com/repos/owner/repo/actions/workflows/make-video.yml/dispatches"' in form
    assert "localStorage" in form and "github_pat_" not in form.replace('placeholder="github_pat_..."', "")
    # 페이지가 보내는 입력 이름이 워크플로 입력과 같아야 한다 (모르는 입력이면 GitHub가 422로 거절)
    workflow = yaml.safe_load((Path(__file__).parent.parent / ".github" / "workflows" / "make-video.yml")
                              .read_text(encoding="utf-8"))
    declared = set(workflow[True]["workflow_dispatch"]["inputs"])  # YAML 1.1에서 on: 키는 True
    sent = {"mock", "quick", "placeholder_images", "publish_web", "topic", "ko_topic", "minutes"}
    assert sent <= declared
    for name in sent:
        assert f"{name}:" in form
    assert 'mock: "false"' in form and 'publish_web: "true"' in form


# ---------- 따로 받기 (음성, 깨끗한 영상, 자막) ----------


def test_split_subtitle_matches_screen_rules():
    from pipeline.core.subtitles import split_subtitle

    assert split_subtitle("편의점 알바 첫날, 이것만 알고 가면 훨씬 덜 떨립니다.", 16) == [
        "편의점 알바 첫날,", "이것만 알고 가면 훨씬 덜", "떨립니다."]
    assert all(len(c) <= 16 for c in split_subtitle("가나다 " * 20, 16))
    assert split_subtitle("   ", 16) == []


def test_subtitle_cues_cover_each_sentence_in_order():
    from pipeline.core.subtitles import subtitle_cues, to_srt
    from pipeline.schemas.episode import Sentence

    sentences = [Sentence(id="a", text="첫 문장입니다.", fact_ids=[], image_prompt="x", emphasis=None,
                          short_candidate=None, start=0.0, end=2.0),
                 Sentence(id="b", text="두 번째 문장은 조금 더 길어서 두 줄로 나뉩니다.", fact_ids=[], image_prompt="x",
                          emphasis=None, short_candidate=None, start=2.0, end=6.0)]
    cues = subtitle_cues(sentences, 16)
    assert cues[0].start == 0 and cues[0].end == 2.0
    assert len(cues) >= 3 and cues[-1].end == 6.0
    assert all(a.end <= b.start + 1e-9 for a, b in zip(cues, cues[1:]))
    assert "00:00:02,000 --> " in to_srt(cues)


def test_prepare_and_archive_include_separate_files(tmp_path: Path):
    from scripts.release_episode import load_archive

    ep = _short_episode(tmp_path)
    (ep / "renders" / "extras").mkdir()
    for name in ("clean_short_1.mp4", "voice_short_1.mp3", "subtitles_short_1.srt", "clean_short_1.props.json"):
        (ep / "renders" / "extras" / name).write_bytes(b"x")
    out = tmp_path / "_release"
    prepare(ep, out, run_number=6)
    assert sorted(p.name for p in (out / "files").iterdir()) == [
        "clean_short_1.mp4", "short_1.mp4", "subtitles_short_1.srt", "voice_short_1.mp3"]
    assert "직접 편집용" in (out / "notes.md").read_text()

    line = json.dumps({"tag_name": "ep-20261220_ko-short-abcd1234-r6", "name": "t", "published_at": "2026-12-20",
                       "assets": [{"name": n, "browser_download_url": f"https://dl/{n}"}
                                  for n in sorted(p.name for p in (out / "files").iterdir())]})
    (tmp_path / "a.jsonl").write_text(line, encoding="utf-8")
    entry = load_archive(tmp_path / "a.jsonl")[0]
    assert entry.short_urls == ["https://dl/short_1.mp4"]
    assert [label for label, _ in entry.extras] == ["자막·음성 없는 영상", "자막 파일 (srt)", "음성만 (mp3)"]

    # 웹 페이지: 이번 영상(자세히)과 보관된 최신 영상 모두 내려받기 링크
    build(tmp_path / "_site", tmp_path / "episodes")
    page = (tmp_path / "_site" / "ko.html").read_text(encoding="utf-8")
    assert "따로 받기 (직접 편집용)" in page and 'href="renders/extras/voice_short_1.mp3" download' in page
    assert (tmp_path / "_site" / "renders" / "extras" / "subtitles_short_1.srt").exists()
    assert "props.json" not in page
    build(tmp_path / "_site2", tmp_path / "none", archive=[entry])
    assert 'href="https://dl/voice_short_1.mp3" download' in (tmp_path / "_site2" / "ko.html").read_text(encoding="utf-8")
