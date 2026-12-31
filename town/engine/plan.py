"""plan.json 스키마 (town 영상의 유일한 입력). pydantic v2."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

Action = Literal["idle", "bounce", "jump", "wave", "shake", "nod", "yawn", "surprised", "float", "land", "walk",
                 "run", "talk", "spin", "dance", "point", "laugh", "cry", "fall", "getup", "give", "hug", "wipe"]
Prop = Literal["cheese", "flower", "gift"]
Face = Literal["neutral", "happy", "sad", "angry", "surprised", "sleepy"]
Emote = Literal["!", "?", "zzz", "..."]
Shot = Literal["wide", "medium", "close"]
Sfx = Literal["whoosh", "pop", "ding", "boing"]


class Look(BaseModel):
    skin: str = "#e8b38c"
    shirt: str = "#f2b134"
    pants: str = "#3a3f4b"
    shoes: str = "#ffffff"
    hair: str | None = "#3b2a1f"
    hat: str | None = None
    cheek: str | None = None  # 볼터치 색 (비우면 없음)
    inner: str | None = None  # 재킷 안에 입은 셔츠 색 (있으면 앞이 열린 재킷 + 지퍼 + 깃)
    eye: str = "#151515"
    eye_style: Literal["anime", "bead", "dot"] | None = None  # 비우면 사람 = anime(그린 큰 눈), 인형 = bead(단추 눈)
    hair_style: Literal["short", "spiky", "bob", "slick", "ponytail", "pigtails", "messy"] = "spiky"  # short = 옆 가르마 짧은 머리 (모델 파일), messy = 헝클어진 머리
    hair2: str | None = None  # 앞머리 한쪽 브릿지(두 가지 색 머리) 색
    scarf: str | None = None  # 목도리 색 (끝이 해진 긴 목도리)
    overalls: str | None = None  # 멜빵바지 색 (가슴판, 멜빵, 바지)
    ears: str | None = None  # 곰돌이 귀 헤드폰 색
    clip: str | None = None  # 앞머리 핀 색
    apron: str | None = None  # 앞치마 색
    tail: str | None = None  # 다람쥐 꼬리 색
    socks: str | None = None  # 덧신(레그워머) 색
    plush: str | None = None  # 옆에 매단 인형 색 (가방끈 포함)
    turtle: str | None = None  # 목폴라 깃 색
    outfit: Literal["cardigan", "blazer", "apron"] | None = None  # 몸통에 그린 옷 + 주름치마: cardigan = 니트 가디건과 리본, blazer = 열린 재킷과 셔츠, 넥타이, apron = 셔츠 위에 프릴 앞치마
    ribbon: str = "#ffffff"  # outfit의 리본/넥타이 색
    skirt: str = "#4b4d47"  # outfit의 치마 색
    body: Literal["person", "plush", "shadow"] = "person"  # plush = 인형 몸 (통통한 몸통, 동물 귀, 큰 꼬리, 리본), shadow = 새까만 그림자 (눈만 빛난다)
    no_shadow: bool = False  # 땅에 그림자가 생기지 않는다 (그림자 없는 소년)
    scale: float = Field(1.0, ge=0.5, le=2.0)


class CharacterSpec(BaseModel):
    pos: tuple[float, float] = (0.0, 0.0)
    look: Look = Look()
    hidden: bool = False  # 처음에 안 보이게 (줄의 hidden: false로 나타난다)


class ActorAction(BaseModel):
    do: Action = "idle"
    height: float | None = Field(None, ge=0, le=10)  # float
    to: tuple[float, float] | None = None  # walk, run (give, hug는 있으면 먼저 다가간다)
    look: Literal["left", "right", "back", "front"] | None = None
    at: str | None = None  # 이 캐릭터 쪽을 본다
    face: Face | None = None  # 비우면 동작에 맞는 표정
    emote: Emote | None = None  # 머리 위에 톡 튀어나오는 기호
    turns: float | None = Field(None, ge=0.5, le=4)  # spin
    hold: Prop | None = None  # 오른손에 드는 소품 (give = 내밀어 건네기)
    hidden: bool | None = None  # True = 이 줄부터 안 보인다, False = 다시 보인다 (다음에 바꿀 때까지 이어진다)


class Line(BaseModel):
    text: str = Field(min_length=1, max_length=120)
    shot: Shot = "medium"
    focus: str | None = None
    actors: dict[str, ActorAction] = {}
    sfx: Sfx | None = None
    shake: bool = False  # 화면 흔들기 (pop, boing은 자동)
    party: bool = False  # 파티 장식 (꽃가루, 깃발 줄, 풍선)
    voice: str | None = None  # 이 줄만 다른 목소리 (대사). 비우면 Plan.voice
    rate: str | None = Field(None, pattern=r"^[+-]\d+%$")  # 이 줄만 다른 말 속도
    pitch: str | None = Field(None, pattern=r"^[+-]\d+Hz$")  # 이 줄만 다른 높낮이
    time: Literal["day", "night"] | None = None  # 이 줄부터 낮/밤 바꾸기 (비우면 앞 줄 그대로, 첫 줄은 Plan.time)
    caption: list[str] | None = None  # 자막을 직접 나눈 화면들 (없으면 자동으로 나눔). 목소리는 text를 읽는다


class Plan(BaseModel):
    title: str
    voice: str = "ko-KR-SunHiNeural"
    rate: str = "+8%"
    pitch: str = Field("+0Hz", pattern=r"^[+-]\d+Hz$")  # 목소리 높낮이 (예: -8Hz = 조금 낮고 차분하게)
    seed: int = 7
    style: Literal["avatar", "block"] = "avatar"  # avatar = 둥근 머리·뾰족 머리카락, block = 예전 네모
    energy: float = Field(0.5, ge=0.1, le=1.0)  # 움직임 크기 (1 = 크게, 0.5 = 기본, 0.3 = 차분하게)
    palette: dict[str, str] = {}
    captions: bool = True  # False면 자막 없이 (목소리·효과음은 그대로)
    time: Literal["day", "night"] = "day"  # night = 달밤 (어두운 하늘, 달, 별, 불 켜진 창문)
    place: Literal["village", "plaza"] = "village"  # 무대: village = 초록 마을, plaza = 현수막 광장(저녁빛)
    banner: str = Field("", max_length=3)  # plaza 현수막에 세로로 쓸 글자 (1~3자)
    bgm: str | None = "happy_clappy"  # 배경음악 (town/assets/music/<이름>.mp3, 반복). None이면 없음
    bgm_volume: float = Field(0.1, ge=0.0, le=1.0)  # 배경음 크기 (곡은 -16 LUFS로 맞춰 둠, 0.1이면 목소리보다 약 16dB 작게 늘 같은 크기)
    caption_style: Literal["pop", "story", "phrase"] = "pop"  # pop = 두 어절씩 톡, story = 한 줄을 두 줄로 (아랫줄 노랑), phrase = 한 줄 15자 이내, 어절 단위
    characters: dict[str, CharacterSpec]
    lines: list[Line] = Field(min_length=1)

    @model_validator(mode="after")
    def _names_exist(self) -> "Plan":
        for i, line in enumerate(self.lines, start=1):
            names = [*line.actors, *([line.focus] if line.focus else []), *(a.at for a in line.actors.values() if a.at)]
            unknown = [n for n in names if n not in self.characters]
            if unknown:
                raise ValueError(f"{i}번째 줄에 없는 캐릭터: {unknown}")
            for name, act in line.actors.items():
                if act.do in ("walk", "run") and act.to is None:
                    raise ValueError(f"{i}번째 줄 {name}: {act.do}에는 to가 필요합니다")
        return self
