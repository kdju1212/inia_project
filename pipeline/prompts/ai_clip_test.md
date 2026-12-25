# AI 영상 클립 시험 (scripts/ai_clip_test.py)

한국어 숏츠를 "장면 이미지 → AI 영상 클립 → 이어 붙이기" 방식으로 바꾸기 전에 그림체와 움직임을 보는 10초 시험.
2인칭 "만약에" 상황극. 참고 채널의 캐릭터, 그림, 대사는 쓰지 않고 새로 만든다.

순서
1. `character_sheet`로 캐릭터 기준 그림 1장을 만든다 (흰 배경, 전신).
2. 컷마다 기준 그림을 넣고 `scene_template`에 장면(`image`)을 채워, 같은 캐릭터가 나오는 장면 이미지를 만든다.
3. 장면 이미지를 첫 화면으로 `motion` 설명대로 영상 클립을 만든다. 핵심 동작은 클립 처음 2초 안에 나오게 쓴다
   (컷은 클립 앞부분 3~3.5초만 쓰기 때문).

이미지에는 글자, 간판 글씨, 로고, 실존 인물을 넣지 않는다. 한국 느낌은 글자 대신 물건과 구조로 낸다
(삼각김밥 진열대, 컵라면 온수기, 바나나우유 같은 단지 모양 우유 등).

```yaml
character_sheet: >-
  Full-body character design of an original cartoon mascot standing in a neutral pose on a plain
  pure white background, front view: a simple flat 2D cutout-style character with a perfectly round
  plain white head, two big round black dot eyes with a small white shine, a tiny curved mouth, small
  pink cheeks, no hair, no nose, no ears, thin clean black outline, wearing a plain mustard-yellow
  pullover hoodie with the hood down and no print, dark gray pants, small white sneakers. Flat colors,
  no text, no shadow except a small ground shadow.
scene_template: >-
  Place this exact same character, keeping its design identical (round plain white head, dot eyes,
  mustard-yellow hoodie, dark gray pants, white sneakers, flat 2D cutout style with black outline),
  into this scene: {scene} The background is detailed, colorful and softly lit with depth, in a
  semi-realistic painted style that contrasts with the flat simple character. Vertical 9:16
  composition, the character fills about one third of the frame height in the lower middle. Every
  sign, label, price tag and screen is completely blank with no letters, numbers or symbols. No
  logos, no brand names, no real people.
scenes:
  - image: >-
      Late at night inside a small South Korean convenience store, the character stands alone behind
      the checkout counter looking nervous, behind it a shelf of triangle rice balls wrapped in
      plastic, a cup ramen hot water dispenser, rows of small rounded milk bottles in a glass fridge,
      cold fluorescent lights, a glass door showing a dark empty street.
    motion: >-
      Right from the first second the cartoon character looks left and right nervously and fidgets
      with its hands, then gulps, slow camera push-in, background stays still, flat 2D animation.
    subtitle: "첫 알바 첫날, 혼자 계산대를 지키는데…"
    sfx: whoosh
    sfx_at: 0.0
    seconds: 3.5
  - image: >-
      Medium shot at the same convenience store counter, a handheld barcode scanner lies on the
      counter next to the character's hand and glows with a bright cyan light.
    motion: >-
      Immediately in the first second the barcode scanner flashes brightly and the cartoon character
      jumps back in shock with wide eyes and an open mouth, quick comedic reaction, slight camera shake,
      flat 2D animation.
    subtitle: "갑자기 바코드 스캐너가 말을 걸었다?!"
    sfx: pop
    sfx_at: 0.3
    seconds: 3.5
  - image: >-
      The character stands confidently behind the convenience store counter smiling, the barcode
      scanner glowing softly beside it, warm cozy light, a few sparkles in the air.
    motion: >-
      Right away the cartoon character smiles widely and gives a bouncy thumbs up with a small happy
      hop, sparkles twinkle, gentle camera pull-back, flat 2D animation.
    subtitle: "\"걱정 마, 오늘은 내가 다 알려줄게.\""
    sfx: ding
    sfx_at: 0.3
    seconds: 3.0
```
