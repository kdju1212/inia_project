# SPEC — First Day Guide 자동화 파이프라인

## 1. 목표

- 미국 시청자 대상 유튜브 채널 "First Day Guide" 운영 자동화
- 포맷: 특정 직업/회사의 **첫 출근 날을 도착부터 퇴근까지 순서대로** 알려주는 정보형 영상
  - 예: Amazon 물류센터, Amazon Flex, UPS 상하차, Walmart, Target, Costco, Starbucks, McDonald's, Chick-fil-A, CNA, 신규 간호사, CDL 교육
- 매일 1회 실행: 롱폼 1편(10~15분, 1920x1080) + 숏폼 2~3개(1080x1920, 길이는 장면에 맞게 자동, 훅 포함 1분 30초 미만)
- 업로드: 유튜브(롱폼, 쇼츠), 인스타그램 릴스(숏폼). 틱톡은 2차 확장 대상
- 한국어 숏츠(선택): 사용자가 적은 주제로 30~60초 세로 영상 1편. `config.yaml`의 `profiles.ko_short`와 `prompts/*_ko_short.md`를 쓰고 롱폼/썸네일/업로드는 하지 않는다 (README 16장)
- 주 1회 YouTube Analytics 데이터를 수집해 `config.yaml`을 자동 조정
- 사람 개입 없이 돌아가되, 품질 게이트에 걸리면 해당 주제를 보류하고 다음 주제로 넘어간다

## 2. 기술 스택

| 영역 | 선택 | 비고 |
|---|---|---|
| 파이프라인 | Python 3.11+ | pydantic v2, typer(CLI), tenacity, python-dotenv, pyyaml |
| LLM | Claude API (anthropic SDK) | 리서치(웹 검색 도구), 대본, 팩트체크, 분석. 모델명은 config로 |
| 이미지 | Gemini API (google-genai SDK) | 나노바나나 계열. 장면은 저가 모델, 썸네일은 고품질 모델. 모델명은 config로 |
| TTS | 구글 클라우드 Text-to-Speech (1순위) + ElevenLabs API (2순위) | `tts.providers` 순서. 1순위가 실패하면 그 영상 음성 전체를 2순위로 다시 만든다 |
| 영상 | Remotion (TypeScript, `video/`) | Landscape, Vertical 두 컴포지션. props로 episode 데이터 주입 |
| 업로드 | YouTube Data API v3, Instagram Graph API | OAuth 토큰은 로컬 파일, gitignore |
| 성과 | YouTube Analytics API v2 | |
| 알림 | Telegram Bot API | 일일 리포트, 오류 알림 |
| 저장 | SQLite (`data/app.db`) + 에피소드 폴더 | 주제 목록, 비용, 성과, config 변경 이력 |
| 스케줄 | OS 스케줄러(cron / 작업 스케줄러) | 매일 03:00 KST 실행, 일요일 09:00 KST 주간 개선 |

모든 모델명, 해상도, 개수, 길이는 코드에 박지 않고 `config.yaml`에서 읽는다.

## 3. 레포 구조

```
.
├── CLAUDE.md
├── docs/SPEC.md, docs/PROMPTS.md
├── .env.example
├── config.yaml              # 자동 개선 대상 (허용 키만)
├── rules.yaml               # 고정 규칙 (자동 수정 금지)
├── data/
│   ├── topics.csv           # 주제 시드
│   ├── app.db               # SQLite
│   └── assets/              # 캐릭터 기준 이미지, BGM, 폰트, 로고 워터마크
├── episodes/<YYYYMMDD>_<topic_slug>/
│   ├── episode.json
│   ├── research/            # 검색 결과 원문 요약, 출처
│   ├── audio/                # 챕터별 mp3 + alignment json
│   ├── images/               # 장면 이미지
│   ├── renders/               # long.mp4, short_1.mp4 ...
│   ├── thumbs/               # 후보 3장 + 최종
│   └── logs/
├── pipeline/
│   ├── run.py               # 전체 실행, 재시작
│   ├── core/                # settings.py, db.py, costs.py, episode_io.py, logging.py
│   ├── schemas/              # episode.py, facts.py, metrics.py
│   ├── clients/              # llm.py, images.py, tts.py, youtube.py, analytics.py, instagram.py, telegram.py, storage.py
│   │   └── mock/             # 각 클라이언트의 목 구현
│   ├── stages/                # s01_topic ~ s10_report
│   ├── prompts/               # research.md, script.md, factcheck.md, shorts.md, title_thumb.md, image_qc.md, weekly.md
│   ├── analytics/collect.py
│   └── improve/                # weekly.py, allowed_keys.py, rollback.py
├── video/                   # Remotion 프로젝트
│   └── src/ (Root.tsx, Landscape.tsx, Vertical.tsx, components/)
└── tests/
    ├── fixtures/amazon-fc-associate/   # 손으로 만든 1편 (정답지)
    └── test_*.py
```

## 4. episode.json 스키마 (pydantic 기준)

```python
class Fact(BaseModel):
    id: str                      # "f01"
    claim: str                   # 한 문장 사실
    category: Literal["prep","arrival","orientation","tasks","breaks","pay","end_of_shift","mistakes","other"]
    sources: list[str]           # URL 목록
    source_count: int
    confidence: Literal["high","medium","low"]   # 출처 2개 이상 일치=high, 1개=medium, 추정=low
    varies_by_location: bool

class Sentence(BaseModel):
    id: str                      # "c03_s07"
    text: str
    fact_ids: list[str]          # 근거 사실. 구체적 정보가 있는 문장은 1개 이상 필수
    image_prompt: str            # 장면 이미지 프롬프트 (영문)
    emphasis: str | None         # 화면에 크게 띄울 숫자/키워드 ("30 min early")
    short_candidate: str | None  # "mistake" | "packing_list" | "tip" | None
    start: float | None = None   # TTS 후 채워짐 (초)
    end: float | None = None
    image_path: str | None = None

class Chapter(BaseModel):
    id: str                      # "c03"
    title: str                   # 유튜브 챕터 제목
    sentences: list[Sentence]
    audio_path: str | None = None

class ShortClip(BaseModel):
    id: str                      # "short_1"
    type: Literal["mistake","packing_list","tip"]
    hook: str                    # 첫 2초 문장 (새로 작성)
    sentence_ids: list[str]      # 롱폼 문장 재사용
    caption: str
    render_path: str | None = None
    publish_at: datetime | None = None

class StageState(BaseModel):
    status: Literal["pending","running","done","failed","held"]
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error: str | None = None
    cost_usd: float = 0.0

class Episode(BaseModel):
    id: str                      # "20261214_amazon-fc-associate"
    topic_slug: str
    job_title: str               # "Amazon Warehouse Associate"
    company: str | None
    created_at: datetime
    config_version: str          # 실행 당시 config.yaml 해시
    facts: list[Fact] = []
    chapters: list[Chapter] = []
    shorts: list[ShortClip] = []
    title_candidates: list[str] = []
    title: str | None = None
    description: str | None = None
    tags: list[str] = []
    thumbnail_path: str | None = None
    uploads: dict[str, dict] = {}  # {"youtube_long": {"video_id":..., "publish_at":...}, ...}
    stages: dict[str, StageState]
    hold_reason: str | None = None
```

## 5. 단계 상세

각 단계는 `run(episode_dir: Path, settings: Settings) -> None` 형태. 시작 시 `running`, 끝나면 `done`, 예외면 `failed` + 에러 기록, 게이트에 걸리면 `held` + `hold_reason`.

### s01_topic — 주제 선택
- 입력: `data/topics.csv` (slug, job_title, company, category, priority, status)
- `status=todo` 중 `config.yaml`의 `topics.category_weights`를 반영해 가중 랜덤 선택. 같은 카테고리 3일 연속 금지
- 에피소드 폴더와 `episode.json` 생성, topics.csv에서 `status=in_progress`
- `--topic <slug>`로 강제 지정 가능

### s02_research — 리서치
- Claude + 웹 검색 도구. 검색 횟수 상한은 `research.max_searches` (기본 25)
- 우선 출처: 회사 공식 채용/온보딩 페이지, 공식 FAQ, 레딧 해당 서브레딧, 직원 후기 사이트, 최근 2년 이내 뉴스
- 출력: `facts` 리스트 (위 스키마). 원문은 요약만 저장하고 긴 인용은 저장하지 않는다
- 필수 카테고리: prep, arrival, orientation, tasks, breaks, end_of_shift, mistakes
- **게이트 G1:** 필수 카테고리 중 근거 있는 사실(`confidence` high 또는 medium, 실제 검색 결과 1곳 이상)이 하나도 없는 카테고리가 2개 이상이면 `held`. high 사실(서로 다른 사이트 2곳)이 없는 카테고리는 경고로 남긴다

### s03_script — 대본
- 입력: facts, `config.yaml`의 `script.*` (목표 길이, 훅 길이, 말투)
- 고정 구조: Hook → Night before (prep) → Arrival → Orientation → First tasks → Breaks & food → End of shift → Top 5 first-day mistakes → Outro
- 목표 단어 수 = `script.target_minutes * 150`
- 규칙:
  - 구체적 정보가 있는 문장은 `fact_ids` 1개 이상 필수
  - `varies_by_location=true` 사실을 쓸 때는 "this can vary by site" 류 표현 포함
  - 1인칭 경험담 금지("When I started..."). 2인칭 안내체("You'll...")
  - 문장마다 `image_prompt`, 필요한 문장만 `emphasis`, 숏폼 후보는 `short_candidate`
- 제목 후보 5개, 설명문(챕터 타임스탬프는 렌더 후 채움), 태그 10~15개도 생성
- 출력은 JSON. 파싱 실패 시 1회 재시도

### s04_factcheck — 팩트체크
- 대본 생성과 **별도 호출**. 입력은 facts + 대본 문장 목록
- 문장별 판정: `supported` / `soften`(표현 완화 필요) / `unsupported`(삭제)
- `soften`은 수정 문장을 받아 교체, `unsupported`는 삭제
- 제목 후보 중 본문에 없는 내용을 약속하는 제목은 제거
- **게이트 G2:** 삭제 비율이 `rules.yaml`의 `factcheck.max_removed_ratio`(기본 0.2) 초과 시 s03부터 1회 재실행, 또 초과하면 `held`

### s05_tts — 내레이션
- 챕터 단위로 음성 합성 → mp3 + 문자 단위 정렬 정보 (ElevenLabs는 with-timestamps, 구글은 문장별로 합성해 길이를 잰다). 쓴 서비스는 `episode.tts_provider`에 남겨 숏폼 훅도 같은 목소리로 만든다
- 문자 정렬을 문장 단위 `start`/`end`로 변환해 episode.json에 기록 (챕터 오프셋 누적)
- 목 모드: 단어 수 기반으로 길이를 추정하고 무음 mp3 생성 (ffmpeg)

### s06_images — 장면 이미지
- 문장마다 1장(연속된 짧은 문장은 같은 이미지 공유 가능: `images.min_seconds_per_image`)
- 고정 스타일 프롬프트(`data/assets/style.md`) + 캐릭터 기준 이미지(`data/assets/character_ref.png`)를 레퍼런스로 함께 전달
- 기본 해상도 1K, 16:9로 생성. 세로 숏폼은 같은 이미지를 Remotion에서 크롭/블러 배경 처리
- **자동 QC:** 생성 이미지를 Claude 비전으로 검사(`prompts/image_qc.md`): 글자 깨짐, 손가락/신체 이상, 로고/실존 인물, 캐릭터 불일치. 불합격이면 최대 2회 재생성, 그래도 실패면 직전 장면 이미지 재사용
- 배치 API 사용 여부는 `images.use_batch`
- 목 모드: Pillow로 단색 배경 + 문장 앞부분 텍스트를 그린 플레이스홀더

### s07_render — 렌더링
- `episode.json`을 Remotion props로 변환 (`video/props/<id>.json`)
- `npx remotion render Landscape` → `renders/long.mp4`
- 숏폼: `shorts`를 고른 뒤(아래) `npx remotion render Vertical`로 각각 렌더
- 숏폼 선택: `short_candidate`가 있는 문장 묶음 중 `config.yaml`의 `shorts.type_weights`로 2~3개. 각 숏폼의 `hook`은 Claude로 새로 작성(`prompts/shorts.md`), hook 음성만 TTS 추가 생성
- 렌더 후 ffprobe로 길이 검증. 롱폼이 `script.target_minutes`의 ±30% 밖이면 경고 로그
- 설명문에 챕터 타임스탬프 삽입 (첫 챕터 0:00 필수, 챕터 최소 10초)

### s08_thumbnail — 썸네일과 제목 확정
- 고품질 이미지 모델로 배경 3장 생성 (캐릭터 + 직업 상황, 텍스트 없이)
- Pillow로 큰 문구 합성 (3~5단어, `config.yaml`의 `thumbnail.text_style`)
- Claude가 제목 후보와 썸네일 3장을 보고 최종 조합 선택 (`prompts/title_thumb.md`)
- 1280x720, 2MB 이하로 저장

### s09_upload — 업로드
- 롱폼: YouTube `videos.insert`(resumable) → `thumbnails.set`
  - privacy는 CLAUDE.md 규칙 10 따름. 공개 예약이면 `status.privacyStatus=private` + `status.publishAt`(UTC, ISO 8601)
  - 기본 공개 시각: `upload.long_publish_time_et` (미국 동부 기준, 예 "18:00")
  - `selfDeclaredMadeForKids=false`, `containsSyntheticMedia`는 설정값 따름
- 쇼츠: 롱폼 다음 날부터 하루 간격으로 예약. 설명란 첫 줄에 롱폼 링크
- 인스타 릴스: Graph API는 공개 URL의 영상만 받으므로 `clients/storage.py`로 영상을 업로드(Cloudflare R2 또는 S3)한 뒤 media 생성 → 처리 완료 폴링 → media_publish. 인스타 설정이 없으면 건너뜀
- 업로드 결과(video_id, publish_at, URL)를 `uploads`에 기록, topics.csv `status=done`
- 유의: 감사(audit)를 받지 않은 API 프로젝트로 올린 영상은 비공개로 고정될 수 있다. 감사 통과 전에는 `rules.yaml`의 `allow_public_upload: false` 유지

### s10_report — 일일 리포트
- 텔레그램으로 전송: 오늘 에피소드 제목, 업로드 예약 시각, 단계별 비용 합계, 보류/실패 내역, 최근 7일 롱폼 조회수 합계, 이번 달 누적 비용
- 실패 시에는 어느 단계에서 무슨 오류인지와 재실행 명령을 같이 보낸다

## 6. 실행기 (pipeline/run.py)

- 순서: s01 → s02 → s03 → s04 → s05 → s06 → s07 → s08 → s09 → s10
- 옵션: `--mock`, `--topic`, `--episode`, `--from <stage>`, `--only <stage>`, `--force`, `--no-upload`
- 단계가 `held`면 해당 에피소드를 멈추고 s01부터 새 주제로 1회 재시도. 하루 최대 시도 수 `rules.yaml`의 `max_topic_attempts_per_day`(기본 3)
- 매 단계 전 예산 확인. 초과면 중단 + 텔레그램 알림
- 실행 락 파일로 중복 실행 방지

## 7. 설정 파일

### config.yaml (자동 개선 대상)

```yaml
version: 1
models:
  llm: "claude-sonnet-5-5"          # 실제 사용 가능한 모델명으로 교체
  llm_cheap: "claude-haiku-5-5"
  image_scene: "gemini-3.1-flash-lite-image"   # 확인 후 교체
  image_thumb: "gemini-3-pro-image"            # 확인 후 교체
  tts_voice_id: ""
  tts_model: "eleven_multilingual_v2"
budget:
  daily_usd: 12
topics:
  category_weights: {warehouse: 1.0, retail: 1.0, food_service: 1.0, healthcare: 1.0, delivery: 1.0, trades: 1.0}
research:
  max_searches: 25
script:
  target_minutes: 12
  hook_seconds: 15
  tone: "friendly, practical, no hype"
images:
  min_seconds_per_image: 6
  use_batch: true
shorts:
  count: 2
  type_weights: {mistake: 1.0, packing_list: 1.0, tip: 1.0}
  max_seconds: 85
title:
  patterns_weight: {question: 1.0, how_to: 1.0, mistakes: 1.0, first_day: 1.0}
thumbnail:
  text_style: "bold_yellow_black_outline"
upload:
  privacy: "private"
  long_publish_time_et: "18:00"
```

### rules.yaml (고정)

```yaml
allow_public_upload: false
max_topic_attempts_per_day: 3
factcheck:
  max_removed_ratio: 0.2
banned_title_words: ["SHOCKING", "INSANE", "YOU WON'T BELIEVE", "SECRET", "EXPOSED"]
title_max_chars: 70
uploads_per_day_max: {long: 1, shorts: 3}
improve:
  max_changes_per_week: 3
  max_relative_change: 0.3      # 숫자 값은 한 번에 ±30% 이내
  rollback_if_drop: 0.25        # 변경 후 2주 성과가 25% 이상 하락하면 롤백
```

## 8. 성과 수집과 주간 개선

### analytics/collect.py (매일)
- YouTube Analytics API로 업로드된 영상별 지표 수집: views, estimatedMinutesWatched, averageViewDuration, averageViewPercentage, subscribersGained, likes, comments
- 시청 지속 곡선: `elapsedVideoTimeRatio` 차원 + `audienceWatchRatio`
- 유입 경로: `insightTrafficSourceType`, 검색어: `insightTrafficSourceDetail`(YT_SEARCH)
- 쇼츠 → 롱폼 유입은 롱폼의 유입 경로(관련 동영상, 쇼츠)로 추정
- 노출수와 노출 클릭률은 API로 제공되지 않을 수 있다. 안 되면 해당 지표 없이 진행하고 리포트에 "스튜디오에서 수동 확인" 표시
- 데이터는 2~3일 지연된다. 업로드 후 3일 이전 데이터는 개선 판단에서 제외
- 저장: `metrics_daily`, `metrics_retention`, `metrics_traffic` 테이블. 영상 ID로 에피소드와 config_version 연결

### improve/weekly.py (주 1회)
1. 최근 4주 에피소드와 지표를 config 값별로 집계 (카테고리, 제목 패턴, 숏폼 유형, 영상 길이, 훅 길이)
2. Claude에 집계표 + 현재 config + rules를 주고 변경안을 JSON으로 받음 (`prompts/weekly.md`): `[{key, old, new, reason, evidence}]`
3. `allowed_keys.py`로 검증: 허용 키인지, 범위 안인지, 변경 개수 ≤ `max_changes_per_week`, 숫자 변화 ≤ `max_relative_change`. 위반 항목은 버림
4. 통과 항목만 `config.yaml`에 반영, `version` 증가, 변경 이력은 `config_history` 테이블에 저장
5. 2주 전 변경분 평가: 변경 이후 에피소드 평균 지표가 이전 대비 `rollback_if_drop` 이상 하락하면 해당 키만 되돌림
6. 텔레그램으로 변경 내역과 근거 전송. `--dry-run`이면 반영하지 않고 출력만

샘플이 너무 적은 값(에피소드 3개 미만)은 판단하지 않는다.

## 9. 비용 기록

- `costs` 테이블: ts, episode_id, stage, provider, model, unit(tokens/images/chars/searches), quantity, usd
- 단가는 `data/pricing.yaml`에 따로 두고 사람이 갱신 (자동 개선 대상 아님)
- 단계 종료 시 `StageState.cost_usd`에 합계 기록

## 10. Remotion 영상 사양

- Landscape 1920x1080 30fps, Vertical 1080x1920 30fps
- 장면: 이미지에 느린 줌인/패닝(Ken Burns) 랜덤, 장면 전환 0.3초 크로스페이드
- 자막: 문장 단위, 긴 문장은 한 줄 조각(가로 52자, 세로 30자 이내)으로 나눠 글자 수 비율로 차례로 표시, 하단 중앙, 흰 글씨 + 검은 반투명 박스. `emphasis`는 화면 상단에 크게 카운트업/팝 애니메이션
- 챕터 카드는 쓰지 않음 (짧은 챕터에서 검은 화면이 길어져 제거)
- BGM: `data/assets/bgm/` 중 랜덤, 내레이션 구간 자동 볼륨 다운(-18dB 수준)
- 하단 구석 작은 채널 워터마크
- Vertical: 이미지는 가운데 크롭 + 뒤에 블러 확대 배경, 자막은 화면 중앙보다 약간 아래, 첫 2초 hook 텍스트 크게
- 렌더 명령은 Python에서 `npx remotion render src/index.ts <Composition> <out> --props=<json>` 로 호출

## 11. 목 모드

- 키가 없는 클라이언트는 자동으로 목 구현 사용. `MOCK=1`이면 전부 목
- LLM 목: `tests/fixtures/<topic>/`의 facts.json, script.json, factcheck.json을 반환. 픽스처가 없는 주제는 amazon-fc-associate 픽스처를 주제명만 바꿔 반환
- 이미지 목: 플레이스홀더 PNG. TTS 목: 추정 길이 무음. 업로드 목: 가짜 video_id와 업로드 메타데이터를 `logs/upload_mock.json`에 기록. Analytics 목: 랜덤이지만 시드 고정된 지표
- 목 모드에서도 Remotion 렌더는 실제로 수행해 영상 파일이 나와야 한다

## 12. 완료 기준

- [ ] `pytest -q` 전부 통과, 실제 과금 0
- [ ] 키 없이 `python -m pipeline.run --mock --topic amazon-fc-associate`가 끝까지 돌고 long.mp4, short_1.mp4, short_2.mp4, 썸네일이 생성됨
- [ ] 중간 단계에서 강제로 예외를 내도 `--from`으로 그 단계부터 재개됨
- [ ] 예산 한도를 낮추면 해당 단계 전에 멈추고 알림 메시지가 생성됨
- [ ] `improve.weekly --dry-run`이 목 지표로 변경안을 내고, 허용되지 않은 키 변경은 버려짐
- [ ] `.env`만 채우면 실제 API로 동작하도록 각 클라이언트에 실제 구현이 있음
- [ ] README에 API 키 발급, OAuth 최초 인증, 스케줄 등록 방법이 단계별로 있음
