# 이 마을에서는… (3D 블록 캐릭터 숏츠)

"이 마을에서는 하품을 하면 몸이 둥실 떠오른다" 같은 이상한 규칙이 있는 마을 이야기를
네모난 3D 블록 캐릭터로 만드는 세로 숏츠(1080x1920) 엔진입니다. **비용 0원**
(블렌더 무료, 목소리는 무료 Microsoft 음성 edge-tts).

## 웹에서 만들기 (PC 설치 필요 없음)

1. GitHub 저장소 → **Actions** 탭 → 왼쪽 **"마을 이야기 영상 만들기"**
2. **Run workflow** → plan 파일 경로를 고르고(기본: 데모) 실행
3. 끝나면 **Releases**의 `town-<번호>`에 영상(out.mp4)과 자막(captions.srt)이 올라갑니다

그래픽카드 없는 서버에서 그리기 때문에 1분짜리 영상은 30분 안팎 걸립니다.

## 이야기 쓰기: plan.json

`examples/demo/plan.json`을 복사해 고치면 됩니다.

```json
{
  "title": "하품하면 떠오르는 마을",
  "voice": "ko-KR-SunHiNeural",
  "characters": {
    "minsu": {"pos": [0, 0], "look": {"shirt": "#f2b134", "hair": "#2b1d14"}},
    "boss":  {"pos": [-2.6, 0.6], "look": {"shirt": "#4f7fd1", "hair": null, "hat": "#d9574a"}}
  },
  "lines": [
    {"text": "이 마을에서는 하품을 하면 몸이 둥실 떠오른다.", "shot": "wide",
     "actors": {"minsu": {"do": "bounce"}}},
    {"text": "민수가 하늘로 둥실둥실 떠올랐다.", "shot": "medium", "focus": "minsu",
     "actors": {"minsu": {"do": "float", "height": 3.2}, "boss": {"do": "surprised"}}, "sfx": "pop"}
  ]
}
```

- **lines**: 한 줄 = 내레이션 한 문장 = 한 컷. 줄마다 카메라가 바뀝니다.
- **shot**: `wide`(마을 전체), `medium`(인물 한 명), `close`(얼굴)
- **focus**: 카메라가 따라갈 캐릭터 (없으면 가운데)
- **do** (동작): `idle` 숨쉬기·두리번, `bounce` 통통, `jump` 웅크렸다 크게 점프, `wave` 손 흔들기, `shake` 고개 젓기,
  `nod` 끄덕이기, `yawn` 하품, `surprised` 깜짝, `float` 떠오르기(`height`), `land` 쿵 내려오기,
  `walk` 걷기·`run` 달리기(`to: [x, y]`), `talk` 말하기, `spin` 빙글(`turns`), `dance` 춤, `point` 가리키기,
  `laugh` 웃기, `cry` 울기, `fall` 넘어지기, `getup` 일어나기
- **방향**: `look` (`left`/`right`/`back`/`front`) 또는 `at` (다른 캐릭터 이름 쪽을 봄)
- **face** (표정, 비우면 동작에 맞게): `neutral` `happy` `sad` `angry` `surprised` `sleepy`
- **emote** (머리 위 기호): `!` `?` `zzz` `...`
- 맨 위 `style`: `avatar`(기본, 둥근 머리·그려 넣은 얼굴·뾰족한 머리카락·뒤 배경 흐림) 또는 `block`(예전 네모 캐릭터)
- 맨 위 `energy` (0.1~1, 기본 0.5): 움직임 크기. 작을수록 차분하다
- 줄의 `shake: true`는 화면 흔들기 (`pop`, `boing` 효과음이면 자동)
- **sfx** (효과음): `whoosh` 휙, `pop` 뿅, `ding` 띵, `boing` 띠용
- **look** (생김새): `skin` `shirt` `pants` `shoes` `hair`(null이면 대머리) `hat` `cheek` `eye` 색과 `scale`(키),
  `hair_style`(`spiky` 뾰족, `bob` 둥근 단발, `slick` 빗어 넘김, `ponytail` 포니테일, `pigtails` 양갈래), `turtle`(목폴라 깃 색), `inner`(재킷 안 셔츠 색, 있으면 깃·지퍼 달린 재킷), 꾸미기 색: `ears`(곰돌이 귀 헤드폰) `clip`(머리핀) `apron`(앞치마) `tail`(꼬리) `socks`(덧신) `plush`(옆에 매단 인형)
- 목소리: `ko-KR-SunHiNeural`(여), `ko-KR-InJoonNeural`(남), `ko-KR-HyunsuMultilingualNeural`(남)

## 직접 돌리기 (선택)

```bash
sudo apt install blender ffmpeg fonts-noto-cjk libegl1 libgl1-mesa-dri
pip install -r town/requirements.txt
python -m town.engine.render town/examples/demo/plan.json --out town/output/demo            # 완성본
python -m town.engine.render town/examples/demo/plan.json --out town/output/demo --preview  # 절반 크기, 빠르게
TOWN_MOCK=1 python -m town.engine.render ...   # 목소리 없이(인터넷 없이) 시험
```

## 구조

- `engine/plan.py` plan.json 형식 검사
- `engine/tts.py` 목소리 (edge-tts / 목)
- `engine/blender_scene.py` 블렌더 안에서 캐릭터·마을·동작·카메라를 만들고 무음 영상으로 그림
- `engine/render.py` 전체 순서: 목소리 → 시간 계산 → 블렌더 → 소리 섞기 → 자막 → 음량 맞춤
