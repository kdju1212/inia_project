# 배경음악

모두 CC0(퍼블릭 도메인)라 출처 표시 없이 상업적으로도 쓸 수 있다. 그래도 고마움을 담아 출처를 적어 둔다.

| 파일 | 곡 | 만든 사람 | 출처 | 라이선스 |
|---|---|---|---|---|
| happy_clappy.mp3 (기본) | Happy Clappy Loop | owlishmedia | https://opengameart.org/content/happy-clappy-loop | CC0 |
| happy_vibes.mp3 | Happy Vibes | Ruskerdax | https://opengameart.org/content/happy-vibes | CC0 |

곡은 모두 `ffmpeg -af loudnorm=I=-16:TP=-1.5`로 크기를 맞춰 둔다 (그래야 `bgm_volume` 하나로 크기가 같다).

plan.json의 `bgm`에 파일 이름(확장자 빼고)을 쓰면 그 곡이 영상 내내 반복된다. `null`이면 배경음 없음.
