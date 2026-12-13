# PROMPTS — Claude Code에 순서대로 넣을 지시문

## 사용법

1. 빈 폴더에 `CLAUDE.md`를 루트에, `SPEC.md`와 이 파일을 `docs/`에 넣고 git init
2. 아래 Phase를 **순서대로 하나씩** Claude Code에 붙여넣기
3. 각 Phase의 "완료 확인"을 직접 확인하고 커밋한 뒤 다음 Phase로 넘어가기
4. 중간에 막히면 "docs/SPEC.md의 n번 섹션 기준으로 다시 맞춰줘"처럼 섹션을 지목하기
5. 새 세션을 열 때마다 첫 메시지로 "CLAUDE.md와 docs/SPEC.md를 읽고, 지금까지 완료된 Phase를 git log로 확인해줘"

---

## Phase 0 — 프로젝트 뼈대

```
CLAUDE.md와 docs/SPEC.md를 끝까지 읽어줘. 읽은 뒤 바로 코드를 쓰지 말고, 먼저 SPEC 3번 레포 구조대로 빈 폴더와 파일 뼈대만 만들어줘.

할 일:
- pyproject.toml (Python 3.11+, 의존성: pydantic>=2, typer, tenacity, python-dotenv, pyyaml, pillow, anthropic, google-genai, requests, google-api-python-client, google-auth-oauthlib, pytest). 패키지명 pipeline
- .gitignore (.env, token*.json, client_secret*.json, data/app.db, episodes/, video/node_modules, video/out, __pycache__)
- .env.example (ANTHROPIC_API_KEY, GEMINI_API_KEY, ELEVENLABS_API_KEY, YOUTUBE_CLIENT_SECRET_PATH, YOUTUBE_TOKEN_PATH, IG_USER_ID, IG_ACCESS_TOKEN, STORAGE_ENDPOINT, STORAGE_BUCKET, STORAGE_ACCESS_KEY, STORAGE_SECRET_KEY, STORAGE_PUBLIC_BASE_URL, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, MOCK) — 각 줄에 한국어 주석으로 어디서 발급하는지
- config.yaml, rules.yaml (SPEC 7번 그대로)
- data/topics.csv: 미국 직업/회사 첫 출근 주제 40개 시드. 컬럼 slug, job_title, company, category, priority(1~5), status(todo). 카테고리는 warehouse, retail, food_service, healthcare, delivery, trades 고르게. 첫 줄은 amazon-fc-associate
- data/pricing.yaml: 단가 자리만 만들고 값은 0, 주석으로 "사람이 공식 가격 페이지 보고 채울 것"
- data/assets/style.md: 장면 이미지 공통 스타일 프롬프트 초안 (flat 2D or soft 3D explainer style, consistent friendly mascot character, no text, no logos, no real people, 16:9)

아직 로직은 쓰지 마. 끝나면 트리 구조를 보여줘.
```

완료 확인: 폴더 트리가 SPEC 3번과 같은지, `.env`가 gitignore에 있는지

---

## Phase 1 — 스키마와 코어

```
SPEC 4번, 6번, 9번, 11번을 기준으로 코어를 만들어줘.

1. pipeline/schemas/episode.py: SPEC 4번 모델 그대로. Episode에 헬퍼 추가: all_sentences(), sentence_by_id(), total_duration(), set_stage(name, status, error=None)
2. pipeline/core/settings.py: .env + config.yaml + rules.yaml 로드. 각 provider별 키 존재 여부로 mock 여부 결정, MOCK=1이면 전부 mock. config.yaml의 sha256 앞 8자리를 config_version으로 제공
3. pipeline/core/episode_io.py: load/save (원자적 저장: 임시파일에 쓰고 rename), 에피소드 폴더 생성
4. pipeline/core/db.py: SQLite 초기화. 테이블 costs, metrics_daily, metrics_retention, metrics_traffic, config_history, runs
5. pipeline/core/costs.py: log_cost(episode_id, stage, provider, model, unit, quantity) → pricing.yaml로 usd 계산해 저장. today_total(), check_budget()가 한도 초과면 BudgetExceeded 예외
6. pipeline/core/logging.py: 콘솔 + 에피소드 logs/run.log 동시 기록
7. pipeline/stages/base.py: 단계 공통 래퍼. 시작/종료 상태 기록, 예외를 failed로 기록, HoldError는 held로 기록, 단계 비용 합산, 이미 done이면 force 없이 skip

테스트: episode 저장/로드 왕복, 비용 한도 초과 시 예외, 단계 래퍼의 상태 전이(done/failed/held/skip)
```

완료 확인: `pytest -q` 통과

---

## Phase 2 — 목 클라이언트와 정답지 픽스처

```
SPEC 2번, 11번 기준으로 pipeline/clients/ 인터페이스와 목 구현을 만들어줘. 실제 API 구현은 Phase 7에서 할 거니까 지금은 인터페이스(Protocol)와 mock만.

인터페이스:
- llm.py: complete_json(prompt_name, variables, schema, model=None, web_search=False, max_searches=0, images=None) -> dict
  (prompts/<prompt_name>.md를 템플릿으로 읽어 변수 치환. 응답 JSON을 schema로 검증, 실패 시 1회 재요청)
- images.py: generate(prompt, out_path, model, aspect="16:9", reference_images=[]) -> Path
- tts.py: synthesize(text, out_mp3, voice_id, model) -> Alignment(chars, starts, ends, duration)
- youtube.py: upload_video(path, title, description, tags, privacy, publish_at, made_for_kids=False) -> video_id / set_thumbnail(video_id, path)
- analytics.py: video_metrics(video_ids, start, end) / retention(video_id) / traffic(video_id)
- instagram.py: publish_reel(public_url, caption) -> media_id
- storage.py: upload_public(path) -> url
- telegram.py: send(text)
- get_client(name, settings) 팩토리로 mock/real 선택

목 구현은 SPEC 11번대로. TTS 목은 단어 수/2.5 초로 길이 추정해 ffmpeg로 무음 mp3를 만들고 문자 단위 정렬을 균등 분배로 만들어줘.

정답지 픽스처 tests/fixtures/amazon-fc-associate/ 를 만들어줘:
- facts.json: 사실 20~25개. 내용은 일반적이고 보수적으로 쓰고, 각 사실에 "SAMPLE - not verified"를 sources에 넣어. 실제 숫자(시급 등)는 넣지 마
- script.json: SPEC 5번 s03 구조대로 9개 챕터, 약 1,200단어(목 테스트용으로 짧게), 문장마다 image_prompt, 일부 emphasis, short_candidate 최소 6개(유형별 2개)
- factcheck.json: 대부분 supported, soften 2개, unsupported 1개 예시

prompts/ 폴더의 각 .md 파일도 이 단계에서 초안을 써줘 (research, script, factcheck, shorts, title_thumb, image_qc, weekly). 각 프롬프트는 SPEC 5번과 8번의 규칙을 빠짐없이 담고, 출력 JSON 스키마를 명시하고, 사실 목록 밖의 구체 정보 금지 규칙을 포함해야 해.
```

완료 확인: 프롬프트 7개를 직접 읽어보고 규칙이 다 들어갔는지 확인. 이 단계 프롬프트 품질이 영상 품질을 좌우함

---

## Phase 3 — Remotion 영상

```
SPEC 10번 기준으로 video/ 에 Remotion 프로젝트를 만들어줘.

- TypeScript, Landscape(1920x1080)와 Vertical(1080x1920) 두 컴포지션, 30fps
- props 타입 정의 video/src/types.ts: Python의 Episode를 렌더용으로 줄인 구조 (sentences: text, start, end, imagePath, emphasis / chapters: title, start / audio: 챕터별 파일과 오프셋 / bgmPath / watermarkPath / 숏폼이면 hook 텍스트와 hook 오디오)
- duration은 calculateMetadata로 props의 전체 길이에서 계산
- 컴포넌트: KenBurnsImage(랜덤 줌/패닝, seed는 문장 id), Subtitle, EmphasisPop, ChapterCard, Watermark, BlurBackground(세로용), HookTitle(세로용)
- 오디오: 챕터 오디오들을 오프셋대로 배치, BGM은 내레이션 있는 구간에서 볼륨 낮춤
- 로컬 파일은 staticFile 대신 렌더 시 public 폴더로 복사하는 방식 또는 절대경로 허용 방식 중 Remotion 권장 방식으로 처리하고 이유를 주석으로

Python 쪽 pipeline/stages/render_helpers.py:
- episode → props JSON 변환 (롱폼용, 숏폼용)
- npx remotion render 호출, 진행 로그, 실패 시 stderr 저장

테스트용으로 픽스처 기반 목 데이터(플레이스홀더 이미지, 무음 오디오)를 만들어서 Landscape 20초, Vertical 15초짜리를 실제로 렌더해 보고, 프레임 3장씩 캡처해서 보여줘.
```

완료 확인: 캡처 프레임에서 자막, 강조 숫자, 챕터 카드, 세로 블러 배경이 보이는지

---

## Phase 4 — 단계 s01~s04 (기획, 리서치, 대본, 팩트체크)

```
SPEC 5번의 s01_topic, s02_research, s03_script, s04_factcheck를 만들어줘. 모든 단계는 stages/base.py 래퍼를 쓰고 단독 실행 CLI를 가져야 해.

- s01: 가중 랜덤 + 같은 카테고리 3일 연속 금지 + --topic 강제 지정
- s02: llm.complete_json("research", web_search=True, max_searches=config). 결과 검증 후 게이트 G1
- s03: 목표 단어 수 계산, 결과 검증 규칙: 구체 정보 문장의 fact_ids 누락 검사(숫자, 시간, 금액, 기간 표현이 있는 문장은 fact_ids 필수), 존재하지 않는 fact_id 참조 검사, 1인칭 경험담 패턴 검사. 위반 시 위반 목록을 붙여 1회 재요청
- s04: 문장별 판정 반영, 제목 후보 필터(rules의 banned_title_words, title_max_chars, 본문 미포함 약속 제거), 게이트 G2와 s03 1회 재실행 로직

테스트: 목 모드로 s01~s04 연속 실행, G1/G2 보류 케이스(픽스처를 일부러 망가뜨려서), fact_ids 누락 검출
```

---

## Phase 5 — 단계 s05~s06 (음성, 이미지)

```
SPEC 5번의 s05_tts, s06_images를 만들어줘.

- s05: 챕터별 합성 → 문자 정렬을 문장 start/end로 변환 (문장 텍스트를 챕터 텍스트 안에서 위치 매칭, 공백/구두점 차이에 강하게). 챕터 오프셋 누적. 변환 결과가 단조 증가하는지 검증
- s06: min_seconds_per_image 기준으로 짧은 문장은 앞 이미지 공유. style.md + character_ref.png 레퍼런스. 동시 요청 수 제한(config, 기본 4). use_batch면 배치 경로, 아니면 동기 경로
- 이미지 QC: llm.complete_json("image_qc", images=[이미지]) 로 pass/fail+사유. fail이면 재생성 최대 2회, 그래도 fail이면 직전 이미지 재사용하고 로그에 남김. QC 호출은 llm_cheap 모델 사용
- 비용 기록: TTS는 문자 수, 이미지는 장 수, QC는 토큰

테스트: 정렬 변환 단위 테스트(구두점, 따옴표, 숫자 포함 문장), 이미지 공유 규칙, QC 실패 시 재사용 경로
```

---

## Phase 6 — 단계 s07~s08 (렌더, 숏폼, 썸네일)

```
SPEC 5번의 s07_render, s08_thumbnail을 만들어줘.

- s07: 롱폼 렌더 → ffprobe 길이 검증 → 설명문 챕터 타임스탬프 생성(0:00 시작, 챕터 최소 10초, 유튜브 형식 m:ss)
- 숏폼: short_candidate 문장 묶음을 유형별로 모아 shorts.type_weights로 shorts.count개 선택. 묶음 길이가 shorts.max_seconds 넘으면 앞에서부터 자름. hook은 llm.complete_json("shorts")로 새로 작성, hook만 TTS 추가 → Vertical 렌더. 캡션에 롱폼 연결 문구 자리 표시({LONG_URL})
- s08: 고품질 모델로 배경 3장 → Pillow로 문구 합성(문구는 제목에서 3~5단어 추출, 굵은 폰트, 외곽선, 가독성 위해 어두운 그라디언트) → llm.complete_json("title_thumb", images=3장)으로 최종 제목+썸네일 선택 → 1280x720, 2MB 이하 JPEG
- data/assets/fonts/ 에 쓸 오픈 라이선스 폰트 안내를 README용 메모로 남겨줘 (파일은 내가 직접 넣을게)

테스트: 챕터 타임스탬프 규칙, 숏폼 선택과 길이 자르기, 썸네일 용량 제한
```

---

## Phase 7 — 업로드, 리포트, 실행기

```
SPEC 5번 s09_upload, s10_report와 SPEC 6번 실행기를 만들어줘.

- s09: CLAUDE.md 규칙 10 (privacy 결정 로직)을 함수 하나로 분리하고 테스트. 롱폼 예약시각은 미국 동부시간 기준 설정값 → UTC 변환(서머타임 처리, zoneinfo). 쇼츠는 롱폼 다음 날부터 하루 간격. 업로드 후 숏폼 설명/캡션의 {LONG_URL} 치환. 인스타는 설정 없으면 skip. rules의 uploads_per_day_max 검사
- s10: 텔레그램 메시지 포맷(한국어), 실패 시 실패 단계와 재실행 명령 포함
- run.py: typer CLI. 옵션은 SPEC 6번 전부. held 시 새 주제로 재시도(max_topic_attempts_per_day), 매 단계 전 check_budget, 락 파일, runs 테이블에 실행 기록

테스트: 목 모드 전체 실행 E2E, s06에서 강제 예외 → --from s06_images 재개, 예산 한도 0.01로 낮췄을 때 중단+알림 메시지 생성, 서머타임 경계 날짜의 예약시각 변환
```

완료 확인: `python -m pipeline.run --mock --topic amazon-fc-associate` 한 번으로 long.mp4, 숏폼 2개, 썸네일 생성

---

## Phase 8 — 실제 API 구현

```
pipeline/clients/의 실제 구현을 만들어줘. 각 API의 최신 공식 문서를 먼저 확인하고, 문서와 이 지시가 다르면 문서를 따르고 차이를 나한테 알려줘.

- llm.py (anthropic SDK): 웹 검색은 서버 도구(web search tool)의 현재 버전 type 문자열을 문서에서 확인해 사용. max_uses로 검색 횟수 제한. 응답에서 검색 횟수와 토큰 사용량을 읽어 비용 기록. 이미지 입력 지원. 프롬프트 캐싱을 system 프롬프트에 적용
- images.py (google-genai SDK): 레퍼런스 이미지 포함 생성, aspect ratio 지정, 응답 inline 이미지 저장. 배치 경로가 SDK에서 지원되면 구현, 아니면 TODO와 이유
- tts.py (ElevenLabs): with-timestamps 엔드포인트로 audio_base64 + alignment 받아 저장. 요청당 문자 제한 넘으면 문장 경계에서 나눠 호출 후 이어붙이기(오프셋 보정)
- youtube.py: OAuth 설치형 앱 플로우, 최초 1회 브라우저 인증 후 토큰 파일 저장/갱신. 스코프는 업로드, 썸네일, 읽기 최소한으로. resumable 업로드, publishAt 예약
- analytics.py: YouTube Analytics API v2 reports.query. 노출수/노출클릭률을 API로 받을 수 없으면 그 사실을 알려주고 해당 필드 None 처리
- instagram.py: 컨테이너 생성(REELS, video_url) → status_code FINISHED까지 폴링 → media_publish
- storage.py: S3 호환(boto3, R2 엔드포인트 지원) 공개 URL 반환. 업로드 후 7일 지나면 삭제하는 cleanup 함수
- telegram.py: sendMessage, 4096자 넘으면 분할

각 클라이언트에 `python -m pipeline.clients.<name> --selftest` 를 만들어서, 키를 넣은 뒤 최소 비용으로 1회 호출해 연결을 확인할 수 있게 해줘 (LLM 짧은 문장 1회, 이미지 1장, TTS 한 문장, 유튜브는 채널 정보 조회만).
```

완료 확인: 키를 넣고 selftest 하나씩 실행. 유튜브 업로드는 비공개로 짧은 테스트 영상 1개만

---

## Phase 9 — 성과 수집과 주간 개선

```
SPEC 8번을 구현해줘.

- analytics/collect.py: 업로드된 영상 목록을 episodes와 DB에서 모아 지표 수집, 3일 미만 영상은 수집은 하되 판단용 플래그 false
- improve/allowed_keys.py: 허용 키와 범위 정의 (models.*, budget.*, upload.privacy는 변경 불가. topics.category_weights, script.target_minutes(8~18), script.hook_seconds(8~30), shorts.count(1~3), shorts.type_weights, title.patterns_weight, thumbnail.text_style(정해진 목록 중) 만 허용)
- improve/weekly.py: SPEC 8번 1~6 단계 그대로. 집계 시 config_version으로 어떤 설정에서 만든 영상인지 구분. 에피소드 3개 미만인 값은 판단 제외
- improve/rollback.py: 2주 전 변경 평가 후 롤백
- config.yaml 수정 시 주석과 키 순서 보존 (ruamel.yaml 사용)

테스트: 허용되지 않은 키 변경 거부, 변화폭 초과 거부, 주당 변경 수 제한, 롤백 조건, --dry-run 시 파일 미변경
```

---

## Phase 10 — 문서와 스케줄

```
README.md를 한국어로 써줘. 대상은 이 레포를 처음 받은 사람이야.

1. 필요한 것 (Python, Node, ffmpeg 설치)
2. API 키 발급: Anthropic, Google AI Studio(Gemini), ElevenLabs, Google Cloud 콘솔(YouTube Data API, YouTube Analytics API 활성화, OAuth 클라이언트 생성, 테스트 사용자 등록), 텔레그램 봇, Cloudflare R2, 인스타그램 Graph API(비즈니스 계정, 앱, 토큰) — 각각 단계별
3. 유튜브 업로드 API 감사(audit) 신청 안내와, 통과 전에는 비공개 업로드만 된다는 점
4. 최초 실행: selftest 순서 → 목 모드 실행 → 실제 1편 비공개 실행
5. 캐릭터 기준 이미지 만드는 법 (data/assets/character_ref.png), BGM과 폰트 넣는 위치와 라이선스 주의
6. 스케줄 등록: macOS/Linux cron, Windows 작업 스케줄러 예시 (매일 03:00 KST run, 매일 12:00 KST collect, 일요일 09:00 KST weekly)
7. 운영: 텔레그램 리포트 읽는 법, 보류된 주제 처리, 비용 한도 조정, 공개 업로드 전환(rules.yaml allow_public_upload)
8. 문제 해결: 흔한 오류와 해결

마지막으로 SPEC 12번 완료 기준을 하나씩 직접 확인하고 결과를 표로 보여줘.
```

---

## 운영 중 자주 쓸 지시문

- 품질 개선: `최근 에피소드 3개의 script.json과 팩트체크 결과를 보고, prompts/script.md에서 개선할 점을 제안해줘. 바로 고치지 말고 제안만.`
- 새 직업 추가: `data/topics.csv에 미국 [카테고리] 직업 10개를 기존 형식대로 추가해줘. 기존 slug와 중복 금지.`
- 비용 점검: `costs 테이블에서 최근 7일 단계별, provider별 비용을 집계하고 편당 평균을 보여줘. 줄일 수 있는 곳을 제안해줘.`
- 장애 대응: `episodes/<id>/logs/run.log를 읽고 실패 원인을 찾아서 고쳐줘. 고친 뒤 --from <단계>로 재실행해서 확인해줘.`
