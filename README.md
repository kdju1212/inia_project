# First Day Guide — 유튜브 자동화 파이프라인

미국 시청자 대상 유튜브 채널 "직업별 첫 출근 가이드"를 자동으로 만드는 파이프라인입니다.
매일 한 번 실행하면 다음을 합니다.

1. 주제 고르기
2. 리서치(웹 검색)
3. 대본과 팩트체크
4. 음성(TTS)과 장면 이미지
5. 롱폼 1편(16:9)과 숏폼 2~3개(9:16) 렌더
6. 썸네일
7. 유튜브 예약 업로드
8. 텔레그램 리포트

일주일에 한 번은 성과를 보고 `config.yaml`을 자동으로 조정합니다.

- 전체 설계: `docs/SPEC.md`
- 작업 규칙: `CLAUDE.md`
- 단계별 구현 지시: `docs/PROMPTS.md`

---

## 1. 필요한 것

| 도구 | 버전 | 확인 명령 |
|---|---|---|
| Python | 3.11 이상 | `python3 --version` |
| Node.js | 20 LTS 이상 (Remotion 렌더용) | `node --version` |
| ffmpeg / ffprobe | 최근 버전 | `ffmpeg -version` |
| Git | 아무 버전 | `git --version` |

설치 예시:

- macOS (Homebrew): `brew install python@3.12 node ffmpeg`
- Ubuntu/Debian: `sudo apt install python3 python3-venv ffmpeg`, Node는 https://nodejs.org 의 LTS 설치 안내를 따릅니다.
- Windows: https://www.python.org, https://nodejs.org 설치 파일로 설치하고, ffmpeg는 `winget install Gyan.FFmpeg`로 설치합니다.

레포 받은 뒤 한 번만:

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e .
cd video && npm ci && cd ..         # Remotion과 렌더용 브라우저 준비
cp .env.example .env                # 키를 채울 파일 (절대 커밋하지 않음)
```

> Remotion은 첫 렌더 때 헤드리스 크롬을 내려받습니다. 회사망처럼 다운로드가 막힌 곳에서는
> 이미 설치된 크롬/크로미움 경로를 `REMOTION_BROWSER_EXECUTABLE` 환경 변수로 지정하면 됩니다.

---

## 2. API 키 발급

모든 키는 `.env`에만 넣습니다. 코드, 로그, 커밋에 키를 남기지 않습니다.
`.env`, `token*.json`, `client_secret*.json`은 `.gitignore`에 들어 있습니다.
키가 비어 있는 서비스는 자동으로 목(mock) 구현을 씁니다. 그래서 키를 하나씩 채워 가며 시험할 수 있습니다.

### 2-1. Anthropic (대본, 리서치, 팩트체크, 검수)

1. https://console.anthropic.com 에 가입하고 결제 수단을 등록합니다.
2. Settings → API Keys → Create Key를 누릅니다.
3. 받은 키를 `.env`의 `ANTHROPIC_API_KEY=`에 붙여 넣습니다.
4. 모델은 `config.yaml`의 `models.llm`(기본 `claude-sonnet-5-5`)과 `models.llm_cheap`(기본 `claude-haiku-5-5`)입니다.
5. 리서치에서 쓰는 웹 검색 도구는 Console의 조직 설정에서 웹 검색이 허용되어 있어야 합니다.

### 2-2. Google AI Studio (Gemini, 장면 이미지와 썸네일 배경)

1. https://aistudio.google.com/apikey 에서 "Create API key"를 누릅니다.
2. 받은 키를 `.env`의 `GEMINI_API_KEY=`에 넣습니다.
3. 이미지 생성은 유료 등급(결제 연결)이 필요할 수 있습니다.
4. `config.yaml`의 `models.image_scene`, `models.image_thumb`는 AI Studio 모델 목록에서 이미지 출력을 지원하는 모델명으로 맞춥니다.
5. `images.use_batch: true`면 배치 API(최대 24시간, 보통 더 빠름, 단가 할인)를 씁니다. 3시간 안에 끝나지 않으면 동기 생성으로 바꿔 채웁니다.

### 2-3. ElevenLabs (내레이션)

1. https://elevenlabs.io 에 가입합니다.
2. Profile → API Keys에서 키를 만듭니다.
3. 키를 `.env`의 `ELEVENLABS_API_KEY=`에 넣습니다.
4. Voice Library에서 쓸 목소리를 고르고 Voice ID를 복사해 `config.yaml`의 `models.tts_voice_id`에 넣습니다.

### 2-4. Google Cloud 콘솔 (YouTube 업로드와 분석)

1. https://console.cloud.google.com 에서 새 프로젝트를 만듭니다.
2. "API 및 서비스 → 라이브러리"에서 아래 두 개를 사용 설정합니다.
   - **YouTube Data API v3**
   - **YouTube Analytics API**
3. "OAuth 동의 화면"을 설정합니다.
   - 사용자 유형: 외부(External)
   - 앱 이름과 지원 이메일을 입력합니다.
   - 범위(scope)는 비워 두어도 됩니다. 코드가 필요한 범위만 요청합니다: `youtube.upload`, `youtube.readonly`, `yt-analytics.readonly`.
   - **테스트 사용자**에 채널 주인의 구글 계정을 추가합니다.
4. "사용자 인증 정보 → 사용자 인증 정보 만들기 → OAuth 클라이언트 ID → 애플리케이션 유형: 데스크톱 앱"으로 만듭니다.
5. JSON을 내려받아 레포 루트에 `client_secret.json`으로 저장합니다. 다른 위치에 두면 `.env`의 `YOUTUBE_CLIENT_SECRET_PATH`를 그 경로로 바꿉니다.
6. **최초 OAuth 인증 (한 번만)**: 브라우저가 있는 컴퓨터에서 아래를 실행합니다.
   ```bash
   python -m pipeline.clients.youtube --selftest
   ```
   - 브라우저가 열리면 채널 계정으로 로그인하고 허용합니다.
   - "확인되지 않은 앱" 경고가 나오면 "고급 → 이동"을 누릅니다. 본인 앱이므로 괜찮습니다.
   - 토큰은 `token.json`(`YOUTUBE_TOKEN_PATH`)에 저장되고, 그 뒤로는 자동으로 갱신됩니다.
   - 서버에서 돌릴 경우 이 `token.json`을 서버의 같은 경로로 복사합니다.

> ⚠️ OAuth 동의 화면이 **테스트(Testing)** 상태이면 Google이 refresh token을 7일 뒤에 만료시킵니다.
> 매주 다시 인증하기 싫다면 동의 화면에서 **앱 게시(In production)**로 바꿉니다.
> 검증을 받지 않아도 본인 계정에서는 경고 화면을 거쳐 쓸 수 있습니다.

### 2-5. 텔레그램 봇 (리포트 받기)

1. 텔레그램에서 @BotFather에게 `/newbot`을 보냅니다.
2. 이름을 정하면 봇 토큰을 줍니다. `.env`의 `TELEGRAM_BOT_TOKEN=`에 넣습니다.
3. 만든 봇에게 아무 메시지나 한 번 보냅니다. 봇은 먼저 말을 걸어 준 사람에게만 보낼 수 있습니다.
4. @userinfobot에게 메시지를 보내 내 채팅 ID(숫자)를 확인하고 `TELEGRAM_CHAT_ID=`에 넣습니다.

### 2-6. Cloudflare R2 (인스타그램 릴스용 공개 영상 주소)

인스타그램 API는 영상을 파일로 받지 않고 공개 URL로 가져갑니다. 그래서 잠시 올려 둘 저장소가 필요합니다.
올린 파일은 7일 뒤 자동으로 지웁니다.

1. https://dash.cloudflare.com → R2 → 버킷을 만듭니다(예: `first-day-guide`). 버킷 이름을 `STORAGE_BUCKET=`에 넣습니다.
2. 버킷 설정 → Public access에서 r2.dev 공개 주소를 켜거나 커스텀 도메인을 연결합니다. 그 주소(예: `https://pub-xxxx.r2.dev`)를 `STORAGE_PUBLIC_BASE_URL=`에 넣습니다.
3. R2 → "Manage R2 API Tokens" → 토큰을 만듭니다(권한 Object Read & Write, 해당 버킷만).
   - Access Key ID → `STORAGE_ACCESS_KEY=`
   - Secret Access Key → `STORAGE_SECRET_KEY=`
4. S3 API 엔드포인트(`https://<계정ID>.r2.cloudflarestorage.com`)를 `STORAGE_ENDPOINT=`에 넣습니다.

### 2-7. 인스타그램 Graph API (릴스 자동 게시, 선택)

1. 인스타그램 계정을 **비즈니스(또는 크리에이터) 계정**으로 바꾸고, 페이스북 **페이지**에 연결합니다.
2. https://developers.facebook.com/apps 에서 앱을 만들고(유형: 비즈니스), Instagram Graph API 제품을 추가합니다.
3. Graph API Explorer에서 그 앱을 고르고, 아래 권한으로 사용자 토큰을 발급합니다.
   - `instagram_basic`
   - `instagram_content_publish`
   - `pages_show_list`
   - `pages_read_engagement`
4. 토큰을 **장기 토큰(60일)**으로 바꿔 `.env`의 `IG_ACCESS_TOKEN=`에 넣습니다. 60일마다 다시 바꿔야 합니다.
5. Explorer에서 `me/accounts?fields=instagram_business_account`를 조회해 나온 ID를 `IG_USER_ID=`에 넣습니다.
6. 인스타그램 로그인 방식 토큰을 쓴다면 `.env`에 `IG_GRAPH_BASE_URL=https://graph.instagram.com/v24.0`을 넣습니다.

> 인스타그램 게시는 항상 공개 게시입니다. 그래서 유튜브가 공개 업로드 모드일 때만 실행됩니다(아래 7번 참고).

---

## 3. 유튜브 업로드 API 감사(audit)

- 2020년 7월 이후에 만든 **검증되지 않은 API 프로젝트**로 올린 영상은 YouTube가 **비공개로 잠급니다**. 공개나 예약 공개로 올려도 마찬가지입니다.
- 공개 업로드를 하려면 Google의 **"YouTube API Services - Audit and Quota Extension Form"**으로 감사를 신청해 통과해야 합니다.
  - 신청서에는 서비스 설명, 화면 녹화, 개인정보처리방침 등을 적습니다.
  - 통과까지 몇 주 걸릴 수 있습니다.
- 그래서 이 파이프라인은 **기본이 비공개 업로드**입니다(`config.yaml`의 `upload.privacy: "private"`).
  감사를 통과하기 전에는 이 값을 바꾸지 마세요.
- 기본 할당량은 하루 10,000 단위입니다. 영상 업로드는 1건에 약 1,600 단위를 씁니다.
  하루 롱폼 1개와 숏폼 2~3개는 들어가지만 여유가 크지 않습니다.
  테스트로 여러 번 올리면 `quotaExceeded`가 날 수 있습니다.
- 맞춤 썸네일을 올리려면 채널의 **전화번호 인증**(고급 기능)이 되어 있어야 합니다.

---

## 4. 최초 실행 순서

### 4-1. selftest (키마다 최소 비용 1회 호출)

키를 채운 서비스만 하나씩 실행합니다. 실패하면 어떤 키가 비었는지, 어떤 오류인지 알려 줍니다.

```bash
python -m pipeline.clients.llm --selftest        # 짧은 문장 1회 (가장 싼 모델)
python -m pipeline.clients.images --selftest     # 이미지 1장
python -m pipeline.clients.tts --selftest        # 한 문장 음성
python -m pipeline.clients.youtube --selftest    # 채널 정보 조회만 (최초 OAuth 인증 포함)
python -m pipeline.clients.analytics --selftest  # 최근 28일 채널 조회수 조회
python -m pipeline.clients.telegram --selftest   # 테스트 메시지 1건 전송
python -m pipeline.clients.storage --selftest    # 작은 파일 업로드 후 바로 삭제
python -m pipeline.clients.instagram --selftest  # 계정 정보 조회만 (게시 안 함)
python -m pipeline.clients.search --selftest     # (Groq 등을 쓸 때만) 검색 1회
```

### 4-2. 목 모드 전체 실행 (키 없이, 과금 0)

```bash
python -m pipeline.run --mock --topic amazon-fc-associate
pytest -q
```

- 결과는 `episodes/<날짜>_amazon-fc-associate/` 아래에 만들어집니다.
  - `renders/long.mp4`
  - `renders/short_1.mp4`, `renders/short_2.mp4`
  - `thumbs/thumbnail.jpg`
- 목 모드에서도 Remotion 렌더는 실제로 합니다. 컴퓨터 성능에 따라 10~20분 걸립니다.

### 4-3. 실제 1편 (비공개)

```bash
python -m pipeline.run --topic amazon-fc-associate
```

- `upload.privacy: "private"`이므로 유튜브에는 **비공개**로 올라갑니다.
- 스튜디오에서 영상, 자막 싱크, 썸네일을 직접 확인합니다.
- 비용은 텔레그램 리포트와 `data/app.db`의 `costs` 테이블에 단계별로 기록됩니다.
  - 단가는 `data/pricing.yaml`에 있습니다. 공식 가격 페이지를 보고 사람이 갱신합니다.

자주 쓰는 명령:

```bash
python -m pipeline.run                                           # 오늘 분 (주제 자동 선택)
python -m pipeline.run --episode episodes/<id> --from s06_images # 특정 단계부터 재실행
python -m pipeline.run --episode episodes/<id> --only s08_thumbnail --force
python -m pipeline.run --no-upload                               # 업로드 직전까지만
python -m pipeline.stages.s05_tts --episode episodes/<id>        # 단계 하나만 단독 실행
python -m pipeline.analytics.collect                             # 성과 수집
python -m pipeline.improve.weekly --dry-run                      # 주간 개선안 미리보기 (반영 안 함)
python -m pipeline.improve.rollback --dry-run                    # 2주 전 변경 평가 미리보기
```

`pipeline.run`의 종료 코드:

| 코드 | 뜻 |
|---|---|
| 0 | 완료 |
| 1 | 실패 |
| 2 | 보류 (품질 게이트) |
| 3 | 예산 초과 |
| 4 | 다른 실행이 진행 중 (잠금) |

---

## 5. 캐릭터 기준 이미지, BGM, 폰트

| 파일/폴더 | 용도 | 없으면 |
|---|---|---|
| `data/assets/character_ref.png` | 모든 장면에 같은 캐릭터가 나오도록 이미지 생성 때 레퍼런스로 함께 보냄 | 경고만 하고 진행 (캐릭터가 장면마다 달라질 수 있음) |
| `data/assets/style.md` | 장면 이미지 공통 스타일 문구 | 기본 문구 사용 |
| `data/assets/bgm/*.mp3` (`.wav`, `.m4a`) | 배경 음악. 렌더마다 하나를 골라 내레이션 구간에서 자동으로 볼륨을 낮춤 | BGM 없이 렌더 |
| `data/assets/watermark.png` | 화면 구석 채널 워터마크 (투명 PNG) | 워터마크 없음 |
| `data/assets/fonts/*.ttf` | 썸네일 문구 폰트 (이름순 첫 파일) | 시스템 굵은 폰트 |

**캐릭터 기준 이미지 만드는 법**

1. AI Studio에서 `models.image_thumb` 모델로 캐릭터를 만듭니다.
   - `data/assets/style.md`의 스타일 문구를 붙여 넣습니다.
   - 실존 인물을 닮지 않은 단순한 마스코트, 정면 전신, 흰 배경으로 요청합니다.
2. 마음에 드는 1장을 1024px 이상 PNG로 `data/assets/character_ref.png`에 저장합니다.
3. 회사 로고, 유니폼의 상표, 실존 인물의 얼굴이 들어가면 안 됩니다.
   - 이미지 검수(`image_qc`)에서 걸러지지만, 기준 이미지부터 깨끗해야 합니다.

**라이선스 주의**

- BGM은 상업적 이용과 유튜브 수익화가 허용된 음원만 씁니다.
  - 예: YouTube 오디오 보관함에서 "저작자 표시 필요 없음"인 곡.
  - 출처와 라이선스를 `data/assets/bgm/LICENSES.md`에 적어 둡니다.
- 폰트는 SIL Open Font License 같은 상업 이용 가능 폰트만 씁니다. 자세한 내용은 `data/assets/fonts/README.md`를 봅니다.

---

## 6. 스케줄 등록

| 작업 | 시각 (한국 시간) | 명령 |
|---|---|---|
| 일일 제작/업로드 | 매일 03:00 | `python -m pipeline.run` |
| 성과 수집 | 매일 12:00 | `python -m pipeline.analytics.collect` |
| 주간 개선 | 일요일 09:00 | `python -m pipeline.improve.weekly` |

### macOS / Linux (cron)

`crontab -e`로 열어 추가합니다. 경로는 레포 위치에 맞게 바꿉니다.
컴퓨터 시간대가 한국(KST)이라고 가정한 예시입니다.
서버가 UTC라면 각각 전날 18:00, 03:00, 토요일 00:00(UTC)으로 바꿉니다.
리눅스 cronie를 쓰면 맨 위에 `CRON_TZ=Asia/Seoul`을 넣어도 됩니다.

```cron
# m  h  dom mon dow  command
0  3  *   *   *    cd /path/to/inia_project && .venv/bin/python -m pipeline.run >> data/cron.log 2>&1
0  12 *   *   *    cd /path/to/inia_project && .venv/bin/python -m pipeline.analytics.collect >> data/cron.log 2>&1
0  9  *   *   0    cd /path/to/inia_project && .venv/bin/python -m pipeline.improve.weekly >> data/cron.log 2>&1
```

- macOS에서는 시스템 설정 → 개인정보 보호 및 보안 → 전체 디스크 접근 권한에 `/usr/sbin/cron`을 추가해야 할 수 있습니다.
- cron 환경에는 `node`, `ffmpeg`가 PATH에 없을 수 있습니다. 그럴 때는 crontab 맨 위에 `PATH=/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin`을 넣습니다.

### Windows (작업 스케줄러)

PowerShell에서 실행합니다(경로는 바꿔서). Windows 시간대가 한국이라고 가정합니다.

```powershell
$repo = "C:\inia_project"
$py   = "$repo\.venv\Scripts\python.exe"
schtasks /Create /TN "FirstDayGuide-Run"     /SC DAILY  /ST 03:00 /TR "cmd /c cd /d $repo && $py -m pipeline.run >> data\cron.log 2>&1"
schtasks /Create /TN "FirstDayGuide-Collect" /SC DAILY  /ST 12:00 /TR "cmd /c cd /d $repo && $py -m pipeline.analytics.collect >> data\cron.log 2>&1"
schtasks /Create /TN "FirstDayGuide-Weekly"  /SC WEEKLY /D SUN /ST 09:00 /TR "cmd /c cd /d $repo && $py -m pipeline.improve.weekly >> data\cron.log 2>&1"
```

컴퓨터가 꺼져 있으면 실행되지 않습니다. 작업 속성에서 "예약된 시작 시간을 놓친 경우 가능한 대로 빨리 작업 시작"을 켜 두면 좋습니다.

---

## 7. 운영

### 텔레그램 리포트 읽는 법

- **일일 리포트**에는 다음이 들어갑니다.
  - 제목
  - 업로드 예약 시각 (미국 동부 ET와 한국 KST를 함께 표시)
  - 단계별 비용과 합계
  - 보류/실패 단계
  - 최근 7일 롱폼 조회수
  - 이번 달 누적 비용
- 노출수와 노출 클릭률은 API로 받을 수 없습니다. "스튜디오에서 수동 확인"이라고 표시되므로 YouTube 스튜디오에서 직접 봅니다.
- **실패 리포트**에는 어느 단계에서 왜 실패했는지와 그 단계부터 다시 돌리는 명령이 그대로 들어 있습니다.
  - 예: `python -m pipeline.run --episode episodes/<id> --from s05_tts`
- **주간 리포트**에는 다음이 들어갑니다.
  - 반영한 변경 (이유와 근거)
  - 버린 변경안 (거부 사유)
  - 2주 전 변경의 평가 결과 (유지/롤백)

### 보류(hold)된 주제 처리

품질 게이트에 걸리면 그 에피소드는 보류되고, 같은 날 다른 주제로 다시 시도합니다(`rules.yaml`의 `max_topic_attempts_per_day`).
품질 게이트는 다음 셋입니다.

- 리서치 근거 부족
- 대본 규칙 위반 반복
- 팩트체크에서 문장이 너무 많이 삭제됨

보류된 주제는 `data/topics.csv`에서 `in_progress` 상태로 남습니다. 처리 방법:

- 다시 시도: `status`를 `todo`로 바꾸면 다음 실행 때 후보가 됩니다.
- 이어서 진행: 원인을 고친 뒤 `python -m pipeline.run --episode episodes/<id> --from <보류된 단계>`
- 포기: `status`를 `skip`으로 바꿉니다.

### 비용 한도 조정

- 하루 한도는 `config.yaml`의 `budget.daily_usd`입니다. 넘으면 다음 단계 전에 멈추고 텔레그램으로 알립니다(종료 코드 3).
- 이 값은 자동 개선 에이전트가 바꿀 수 없습니다. 사람이 직접 고칩니다.
- 단가는 `data/pricing.yaml`에 있습니다. 값이 0이면 그 항목은 비용 0으로 계산됩니다. 공식 가격 페이지를 보고 채웁니다.

### 공개 업로드로 바꾸기

아래 세 조건이 모두 맞아야 공개(또는 예약 공개)로 올라갑니다. 하나라도 아니면 비공개로 올라갑니다.

1. YouTube API 감사를 통과했다 (3번 참고).
2. `config.yaml`의 `upload.privacy: "public"`
3. `rules.yaml`의 `allow_public_upload: true`

공개 모드에서는 다음과 같이 올라갑니다.

- 롱폼: `upload.long_publish_time_et`(기본 18:00 ET)에 예약 공개
- 숏폼: 다음 날부터 하루 하나씩 예약 공개
- 인스타그램 릴스: 키가 있으면 함께 게시

### 자동 개선이 바꾸는 것

- `improve.weekly`는 `config.yaml`만 바꿉니다. 주석과 키 순서를 유지하고, 바꿀 때마다 `version`을 1 올립니다.
- 바꿀 수 있는 키:
  - `topics.category_weights.*`
  - `script.target_minutes` (8~18)
  - `script.hook_seconds` (8~30)
  - `shorts.count` (1~3)
  - `shorts.type_weights.*`
  - `title.patterns_weight.*`
  - `thumbnail.text_style` (정해진 목록 중)
- 숫자는 한 번에 ±30% 이내로, 일주일에 최대 3건까지 바꿉니다. 근거로 쓰는 값은 에피소드가 3개 이상인 값만입니다.
- 2주 뒤 성과가 25% 이상 떨어지면 그 키만 되돌립니다.
- 변경 이력은 `data/app.db`의 `config_history` 테이블에 남습니다.

---

## 8. 문제 해결

| 증상 | 원인 / 해결 |
|---|---|
| `잠금 파일 ... 다른 실행이 진행 중` (종료 코드 4) | 이전 실행이 아직 돌고 있습니다. 비정상 종료로 남은 잠금은 다음 실행이 PID를 보고 자동으로 치웁니다. 그래도 안 되면 프로세스가 없는지 확인한 뒤 `data/run.lock`을 지웁니다. |
| Remotion 렌더 실패: 브라우저 다운로드/실행 오류 | `cd video && npx remotion browser ensure`를 실행합니다. 그래도 안 되면 설치된 크롬 경로를 `REMOTION_BROWSER_EXECUTABLE`로 지정합니다. 렌더 로그는 `episodes/<id>/logs/`에 있습니다. |
| `ffmpeg`/`ffprobe`를 찾을 수 없음 | ffmpeg를 설치하고 PATH에 넣습니다(cron이면 crontab의 PATH도). |
| 유튜브 `invalid_grant` / 토큰 만료 | OAuth 동의 화면이 테스트 상태면 7일마다 만료됩니다. `token.json`을 지우고 `python -m pipeline.clients.youtube --selftest`로 다시 인증합니다. 앱을 "게시" 상태로 바꾸면 반복되지 않습니다. |
| 유튜브 `quotaExceeded` | 하루 할당량(10,000)을 다 썼습니다. 미국 태평양 시간 자정에 초기화됩니다. 테스트 업로드를 줄이거나 할당량 증설을 신청합니다. |
| 썸네일 설정 403 | 채널 전화번호 인증이 안 되어 맞춤 썸네일을 쓸 수 없습니다. YouTube 스튜디오에서 인증합니다. |
| 올린 영상이 계속 비공개 | API 감사 전에는 정상입니다(3번 참고). |
| `HTTP 401` (TTS, 텔레그램 등) | 키가 틀렸거나 만료되었습니다. `.env` 값을 확인하고 해당 `--selftest`를 다시 돌립니다. 인증 오류는 재시도하지 않습니다. |
| 인스타그램 컨테이너 `ERROR` | 영상 URL이 공개로 열리는지 브라우저에서 확인합니다(R2 Public access). 릴스 규격은 9:16, 90초 이하입니다. |
| 이미지 생성 응답에 이미지 없음 | 안전 필터에 걸렸을 수 있습니다. `episodes/<id>/logs/image_qc.json`을 보고 해당 문장의 `image_prompt`를 확인합니다. |
| 예산 초과로 멈춤 (종료 코드 3) | `budget.daily_usd`를 올리거나 다음 날 `--episode ... --from <멈춘 단계>`로 이어서 돌립니다. |
| 대본/리서치 단계가 계속 보류 | `episodes/<id>/episode.json`의 `hold_reason`과 `logs/`를 확인합니다. 정보가 적은 직무는 `topics.csv`에서 `skip` 처리합니다. |
| `pytest`가 느림 | 테스트는 Remotion 대신 가짜 렌더를 씁니다. 실제 렌더 확인은 목 모드 전체 실행으로 합니다. |

## 9. GitHub Actions 로 영상만 만들기 (수동 실행)

PC에 아무것도 설치하지 않고 GitHub 에서 영상 1편을 만들어 내려받는 방법입니다. 업로드는 하지 않습니다.

1. 저장소 Settings > Secrets and variables > Actions 에 `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `ELEVENLABS_API_KEY` 를 등록합니다.
2. `.github/workflows/make-video.yml` 이 기본 브랜치(main)에 있어야 Actions 탭에 실행 버튼이 나타납니다.
3. Actions 탭 > make-video > Run workflow 에서 실행합니다.
   - `mock` 을 켜 두면 키 없이 목 모드로 돌아갑니다. 처음에는 이것으로 워크플로가 도는지만 확인합니다.
   - 실제로 만들 때는 `mock` 을 끄고 주제를 적습니다(비우면 자동 선택).
4. 끝나면 실행 화면 아래 Artifacts 의 `episode-<번호>` 를 내려받습니다. 안에 `renders/long.mp4`, `short_*.mp4`, `thumbs/thumbnail.jpg` 와 리포트가 있습니다. 14일 뒤 삭제됩니다.

비용은 `config.yaml` 의 `budget.daily_usd` 한도를 넘으면 중단됩니다. 실행마다 환경이 새로 만들어지므로 하루 한도는 실행 사이에 합산되지 않습니다. 매일 자동 실행으로 넘어갈 때는 DB 보존 설정을 추가해야 합니다.

## 10. 무료/저가 LLM(Groq 등)으로 대본 쓰기

Anthropic 키 없이 OpenAI 호환 서비스로 리서치, 대본, 팩트체크를 돌릴 수 있습니다.

1. 서비스 키를 발급하고 `.env`(Actions에서는 Secrets)에 `GROQ_API_KEY`로 넣습니다.
2. `config.yaml`의 `llm_provider.name`을 `openai_compat`으로 바꿉니다. `base_url`, `model`, `model_cheap`은 쓰는 서비스에 맞게 고칩니다. 다른 서비스(OpenRouter 등)를 쓸 때는 `api_key_env` 이름도 함께 바꿉니다.
3. `python -m pipeline.clients.llm --selftest`로 연결을 확인합니다.

### 웹 검색 (Tavily)

Groq 같은 서비스에는 웹 검색 도구가 없어서, 리서치 단계가 Tavily 검색 API로 먼저 검색한 뒤 그 결과만 근거로 사실을 정리하게 합니다.

1. https://app.tavily.com 에서 키를 발급해 `.env`(Actions에서는 Secrets)에 `TAVILY_API_KEY`로 넣습니다.
2. `python -m pipeline.clients.search --selftest`로 연결을 확인합니다.
3. 검색어는 `config.yaml`의 `research.search_queries`에서 바꿉니다. `{job}`, `{company}`는 주제에 맞게 채워집니다. 검색 횟수는 `research.max_searches`를 넘지 않습니다.

동작 방식:
- 검색 결과는 `episodes/<id>/research/search_results.json`에 저장됩니다.
- 모델이 검색 결과에 없는 URL을 출처로 적으면 그 출처는 지우고, 남은 출처가 없는 사실은 버립니다.
- 검색 결과가 하나도 없으면 그 에피소드는 보류(hold)됩니다.
- `TAVILY_API_KEY`가 없으면 검색 없이 모델 지식으로만 리서치하고 경고를 남깁니다. 이때는 틀린 숫자나 출처가 섞일 수 있으니 `facts.json`을 직접 확인하세요.
- Anthropic(기본 설정)을 쓸 때는 Claude가 직접 웹 검색을 하므로 Tavily 키가 필요 없습니다.

주의할 점:
- 이미지 검수(`model_cheap`)는 이미지 입력을 받는 모델이어야 합니다.
- 무료 요금제는 분당 호출·토큰 한도가 낮아서 429 오류가 날 수 있습니다. 자동으로 3번 재시도하고, 그래도 실패하면 그 단계부터 다시 실행합니다.
- 이미지(Gemini)와 음성(ElevenLabs)은 이 설정과 별개입니다. 각각 키가 필요합니다.
- 이 서비스는 비용을 $0으로 기록합니다(`pricing.yaml`에 단가가 없으므로).

### 요청 나눠 보내기 (`llm_provider.split_requests`)

Groq 무료 요금제는 요청 1번에 8000토큰까지만 받습니다. 롱폼 대본은 한 번에 쓰면 이 한도를 넘으므로 `split_requests: true`(기본)일 때 요청을 잘게 나눕니다.

- 리서치: 검색 결과를 `research.results_per_request`(기본 8)개씩 묶어 정리한 뒤 합칩니다. 같은 내용의 사실은 하나만 남기고 번호를 다시 매깁니다. 그다음 모든 사실을 각 묶음의 검색 결과와 다시 대조해(교차 확인), 같은 내용을 적은 다른 결과의 URL을 출처에 더합니다. 서로 다른 사이트 2곳 이상이 뒷받침하면 high, 1곳이면 medium입니다.
- 리서치 기준(G1): 필수 카테고리마다 실제 검색 결과로 확인한 사실(medium 이상)이 있어야 하고, 없는 카테고리가 2개 이상이면 보류합니다. high 사실이 없는 카테고리는 경고로만 남깁니다(무료 검색 결과로는 사이트 2곳이 같은 내용을 쓰는 경우가 드물어서).
- 대본: 9개 챕터를 하나씩 씁니다. 각 요청에는 앞 챕터의 마지막 두 문장을 넣어 흐름을 잇습니다. 챕터 하나가 규칙을 어기면 그 챕터만 한 번 다시 쓰고, 그래도 어기면 보류합니다. 마지막에 제목 후보, 설명, 태그를 따로 요청합니다.
- 팩트체크: 문장을 `rules.yaml`의 `factcheck.sentences_per_request`(기본 25)개씩 나누고, 그 문장이 인용한 사실만 함께 보냅니다.
- 요청 수가 늘어 분당 한도(429)에 자주 걸리지만, 기다렸다가 자동으로 이어 갑니다. 하루 한도(20만 토큰)는 롱폼 1편에 충분합니다.
- 한도가 넉넉한 서비스(Anthropic 등)에서는 `false`로 두면 예전처럼 한 번에 보냅니다.

Actions에서 만들 때 `minutes` 칸에 숫자를 적으면 그 실행에서만 롱폼 길이(분)를 바꿉니다. ElevenLabs 무료 글자 수가 모자랄 때 줄이는 데 씁니다(1분에 약 850자).

## 11. 이미지 서비스 고르기 (Replicate 기본)

`config.yaml`의 `images.provider`로 고릅니다.

| 값 | 비용 | 필요한 키 |
|---|---|---|
| `replicate` (기본) | FLUX.1 schnell 장당 약 0.3센트 (Replicate 모델 페이지에서 확인) | `REPLICATE_API_TOKEN` |
| `cloudflare` | 하루 무료 사용량 안에서 0 | `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` |
| `gemini` | 유료 (무료 한도 0) | `GEMINI_API_KEY` |
| `placeholder` | 0 (단색 임시 이미지, 테스트용) | 없음 |

Replicate 토큰은 https://replicate.com/account/api-tokens 에서 만들고, `python -m pipeline.clients.images_replicate --selftest`로 확인합니다. 비용은 `data/pricing.yaml`의 단가로 기록되고 하루 예산 한도에 포함됩니다. Replicate와 Cloudflare는 캐릭터 기준 이미지를 지원하지 않습니다.

### Cloudflare Workers AI

Gemini 이미지 생성은 무료 한도가 0이라 결제가 필요합니다. 기본 설정(`images.provider: cloudflare`)은 Cloudflare Workers AI의 FLUX.1 schnell 모델을 하루 무료 사용량 안에서 씁니다.

1. https://dash.cloudflare.com 에 가입하고 로그인합니다. 대시보드 오른쪽(또는 Workers AI 화면)에 보이는 **Account ID**를 복사합니다.
2. https://dash.cloudflare.com/profile/api-tokens 에서 **Create Token** → **Workers AI** 템플릿 → 토큰을 만들고 복사합니다.
3. `.env`(Actions에서는 Secrets)에 `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`으로 넣습니다.
4. `python -m pipeline.clients.images_cloudflare --selftest`로 확인합니다.

주의할 점:
- 정사각형으로 생성한 뒤 16:9 / 9:16으로 가운데를 잘라 씁니다.
- 캐릭터 기준 이미지(`character_ref.png`)는 지원하지 않아 장면마다 인물 모습이 달라질 수 있습니다.
- 하루 무료 사용량을 넘으면 그날은 실패합니다. 8분 영상은 이미지가 수십 장이라 한도에 걸릴 수 있습니다.
- Gemini로 돌아가려면 `images.provider: gemini`로 바꿉니다.

## 12. 웹에서 보기 (GitHub Pages)

`make-video` 실행이 성공하면 결과가 https://kdju1212.github.io/inia_project/ 에 올라갑니다 (`publish_web` 입력, 기본 켜짐).

- 롱폼·숏폼 영상, 썸네일과 함께 제목, 설명, 대본, 리서치 사실을 한국어로 번역해 보여 줍니다. 영상 자체는 영어입니다.
- 위쪽 메뉴로 **미국 채널**(index.html)과 **한국어 숏츠**(ko.html) 페이지를 오갑니다. 이번 실행에서 만든 영상은
  그 채널 페이지에 자세히 싣고, 다른 채널 페이지에는 Releases에 보관된 최신 영상과 지난 영상 목록을 싣습니다.
- 번역은 설정된 LLM(Groq 등)으로 하고, 실패하면 영어 원문을 그대로 보여 줍니다.
- 처음 한 번 저장소 Settings > Pages > Source를 **GitHub Actions**로 바꿔야 합니다.
- 공개 저장소라 주소를 아는 사람은 누구나 볼 수 있습니다 (검색엔진에는 노출하지 않음).

## 13. 음성 서비스 (구글 클라우드 1순위, ElevenLabs 2순위)

`config.yaml`의 `tts.providers`에 적은 순서대로 쓴다. 키가 등록된 서비스만 쓰고, 1순위가 실패하면
(무료 한도 초과, 오류 등) 그 영상의 음성 전체를 2순위로 다시 만든다. 한 영상 안에서 목소리가 섞이지 않게 하려는 것이다.

```yaml
tts:
  providers: [google, elevenlabs]
  google_voice: "en-US-Chirp3-HD-Charon"
  google_language: "en-US"
```

구글 클라우드 키 만들기:
1. https://console.cloud.google.com 에서 프로젝트를 만들고 결제(카드)를 연결한다. 매달 무료 글자 수 안에서는 청구되지 않는다
   (Chirp 3 HD 월 100만 자, WaveNet/Standard 월 400만 자). 걱정되면 결제 > 예산 및 알림에서 $1 알림을 걸어 둔다.
2. https://console.cloud.google.com/apis/library/texttospeech.googleapis.com 에서 "사용"을 누른다.
3. https://console.cloud.google.com/apis/credentials 에서 "사용자 인증 정보 만들기 > API 키"를 만들고,
   "API 제한사항"에서 Cloud Text-to-Speech API만 고른다.
4. 키를 GitHub Secrets(또는 `.env`)의 `GOOGLE_TTS_API_KEY`에 넣는다.

구글은 글자별 시간을 주지 않아서 문장마다 따로 합성해 길이를 잰다. 문장 경계 시간(자막, 이미지 전환)은 정확하다.
목소리 이름은 https://cloud.google.com/text-to-speech/docs/chirp3-hd 에서 고른다.
연결 확인: `python -m pipeline.clients.tts_google`

## 14. 웹 페이지의 사용량 (남은 무료 사용량 + 이번 영상 사용량)

웹 페이지 맨 아래에 서비스별 남은 무료 사용량과 이번 영상에서 쓴 양을 보여 준다.

- 실제 키로 실행할 때마다 워크플로가 비용 기록을 `usage-log` 브랜치의 `costs.jsonl`에 덧붙인다
  (Actions는 실행이 끝나면 DB가 사라지므로). main 브랜치는 건드리지 않는다.
- 남은 양은 두 가지 방법으로 낸다.
  - **조회**: 서비스가 직접 알려 주는 값. ElevenLabs(키에 User 읽기 권한 필요), Tavily.
  - **추정**: `data/pricing.yaml`의 `free_tiers` 한도에서 이 파이프라인이 쓴 양을 뺀 값. 구글 음성, Groq(하루), Replicate(충전 크레딧).
    같은 키를 다른 곳에서도 쓰면 실제로 남은 양은 더 적다.
- Replicate를 더 충전하면 `free_tiers.replicate.limit`을 늘린다.
- 저장소가 공개라면 `usage-log` 브랜치의 사용량 기록(글자 수, 금액)도 공개된다. 키는 들어가지 않는다.

## 15. 지난 영상 보관 (GitHub Releases)

웹 페이지는 실행할 때마다 최신 영상으로 덮어쓴다. 그래서 실제 키로 만든 영상은 실행마다 GitHub Releases에
`ep-<에피소드>-r<실행 번호>` 태그로 올려 계속 남기고, 웹 페이지 아래쪽 "지난 영상" 목록에 보여 준다.

- 짧은 테스트(quick)로 만든 영상은 제목 앞에 `[테스트]`가 붙는다.
- 필요 없는 영상은 저장소의 Releases 화면(https://github.com/<사용자>/<저장소>/releases)에서 릴리스를 지우면 된다.
  다음 실행 때 웹 목록에서도 빠진다.
- 공개 저장소라면 Releases의 영상도 누구나 볼 수 있다.

## 16. 한국어 숏츠 (내가 정한 주제)

영어 채널은 그대로 두고, 주제를 직접 적으면 한국어 숏츠(세로, 30~60초) 한 편을 만든다.

- **웹 페이지에서 바로**: 맨 위 "한국어 숏츠 만들기" 칸에 주제를 적고 "만들기"를 누르면 그 자리에서 제작이 시작된다.
  페이지가 GitHub API로 make-video 워크플로를 실행하므로, 처음 한 번은 그 브라우저에 GitHub 열쇠를 저장해야 한다:
  1. https://github.com/settings/personal-access-tokens/new 에서 Fine-grained token을 만든다.
  2. Repository access: Only select repositories → 이 저장소 하나. Permissions: Repository permissions의 **Actions만 Read and write**.
  3. 페이지의 열쇠 칸에 붙여 넣고 저장한다. 열쇠는 그 브라우저(localStorage)에만 남고 저장소·웹페이지에는 올라가지 않는다.
     다른 기기에서는 다시 한 번 저장한다. 열쇠를 잃어버렸거나 의심되면 GitHub에서 그 열쇠를 지우면(Revoke) 바로 막힌다.
- **웹 페이지에서 이슈로 (열쇠 없는 기기)**: 입력칸 아래 "GitHub 이슈로 만들기"를 누르면 이슈 작성 화면이 열린다.
  제목이 `[숏츠] 주제`인 이슈를 **저장소 주인 계정으로** 등록했을 때만 실행된다
  (다른 사람이 이슈를 열어도 크레딧을 쓰지 않는다). 시작과 끝에 그 이슈에 댓글이 달리고, 성공하면 이슈가 닫힌다.
- **Actions 화면에서**: make-video를 Run workflow로 실행할 때 `ko_topic`에 주제 문장을 적는다.
- **명령으로**: `python -m pipeline.run --custom-topic "편의점 알바 첫 출근" --language ko --format short`
- 숏츠 전용 설정은 `config.yaml`의 `profiles.ko_short`에 있다 (한국어 남성 목소리 `ko-KR-Chirp3-HD-Charon`,
  검색어, 대본 글자 수 170~320자(공백 제외), 이미지 9:16). 에피소드의 `language`/`video_format`이 `ko`/`short`면
  모든 단계가 이 값을 기본 설정 위에 덮어써서 쓴다.
- 프롬프트는 `pipeline/prompts/*_ko_short.md`(리서치, 대본, 팩트체크). 이미지 설명만 영어로 쓴다.
- 그림 스타일은 `data/assets/style_ko_short.md`(흑백 애니메이션풍, 같은 주인공, 한국 장소). 미국 채널은 `style.md`.
- 롱폼, 썸네일, 업로드는 하지 않는다 (연결된 유튜브 채널이 영어 채널 하나뿐). 결과는 웹 페이지와 Releases(`[숏츠]` 제목)에 남는다.
- 음성은 구글 키(`GOOGLE_TTS_API_KEY`)가 있어야 한국어 남성 목소리가 된다. 없으면 ElevenLabs 목소리가 한국어를 읽는다.
- **따로 받기 (직접 편집용)**: 완성본 말고도 자막·음성 없는 영상(`clean_short_1.mp4`), 음성만(`voice_short_1.mp3`),
  자막 파일(`subtitles_short_1.srt`)을 만든다 (`profiles.ko_short.render.separate_files`). 웹 페이지의 "따로 받기"와
  Releases에서 내려받는다. 자막 파일은 메모장이나 캡컷 같은 편집 앱에서 고친 뒤, 깨끗한 영상에 음성과 함께 얹으면 된다.
