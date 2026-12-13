from datetime import datetime, timezone

from pipeline.schemas.episode import Chapter, Episode, Fact, Sentence


def make_episode() -> Episode:
    sentence1 = Sentence(
        id="c01_s01",
        text="Arrive 15 minutes before your shift starts.",
        fact_ids=["f01"],
        image_prompt="A worker walking into a warehouse entrance",
        emphasis="15 min early",
        short_candidate=None,
        start=0.0,
        end=2.5,
    )
    sentence2 = Sentence(
        id="c01_s02",
        text="Bring your ID badge with you.",
        fact_ids=["f02"],
        image_prompt="A worker holding an ID badge",
        emphasis=None,
        short_candidate="tip",
        start=2.5,
        end=5.0,
    )
    chapter = Chapter(id="c01", title="Arrival", sentences=[sentence1, sentence2])
    fact1 = Fact(
        id="f01",
        claim="Arrive 15 minutes before your shift starts.",
        category="arrival",
        sources=["SAMPLE - not verified"],
        source_count=1,
        confidence="medium",
        varies_by_location=False,
    )
    return Episode(
        id="20261213_amazon-fc-associate",
        topic_slug="amazon-fc-associate",
        job_title="Amazon Warehouse Associate",
        company="Amazon",
        created_at=datetime.now(timezone.utc),
        config_version="abcd1234",
        facts=[fact1],
        chapters=[chapter],
        stages={},
    )


def test_all_sentences_flattens_chapters_in_order():
    episode = make_episode()
    assert [s.id for s in episode.all_sentences()] == ["c01_s01", "c01_s02"]


def test_sentence_by_id_returns_match():
    episode = make_episode()
    assert episode.sentence_by_id("c01_s02").text == "Bring your ID badge with you."


def test_sentence_by_id_raises_for_missing_id():
    episode = make_episode()
    try:
        episode.sentence_by_id("does-not-exist")
    except KeyError:
        pass
    else:
        raise AssertionError("missing sentence id가 KeyError를 내야 한다")


def test_total_duration_uses_last_sentence_end():
    episode = make_episode()
    assert episode.total_duration() == 5.0


def test_total_duration_is_zero_before_tts():
    episode = make_episode()
    for chapter in episode.chapters:
        for sentence in chapter.sentences:
            sentence.start = None
            sentence.end = None
    assert episode.total_duration() == 0.0


def test_set_stage_running_then_done_clears_error_and_sets_timestamps():
    episode = make_episode()
    episode.set_stage("s01_topic", "running")
    stage = episode.stages["s01_topic"]
    assert stage.status == "running"
    assert stage.started_at is not None
    assert stage.finished_at is None
    assert stage.error is None

    episode.set_stage("s01_topic", "done")
    stage = episode.stages["s01_topic"]
    assert stage.status == "done"
    assert stage.finished_at is not None
    assert stage.error is None


def test_set_stage_failed_records_error_message():
    episode = make_episode()
    episode.set_stage("s02_research", "running")
    episode.set_stage("s02_research", "failed", error="boom")
    stage = episode.stages["s02_research"]
    assert stage.status == "failed"
    assert stage.error == "boom"
    assert stage.finished_at is not None


def test_set_stage_held_records_reason_as_error():
    episode = make_episode()
    episode.set_stage("s02_research", "running")
    episode.set_stage("s02_research", "held", error="필수 카테고리 부족")
    stage = episode.stages["s02_research"]
    assert stage.status == "held"
    assert stage.error == "필수 카테고리 부족"
