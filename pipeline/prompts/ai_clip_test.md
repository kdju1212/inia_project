# AI 영상 클립 시험 (scripts/ai_clip_test.py)

한국어 숏츠를 "장면 이미지 → AI 영상 클립 → 이어 붙이기" 방식으로 바꾸기 전에 그림체와 움직임을 보는 10초 시험.
2인칭 "만약에" 상황극. 참고 채널의 캐릭터, 그림, 대사는 쓰지 않고 새로 만든다.
캐릭터 설명(`character`)은 모든 컷의 이미지 프롬프트 앞에 똑같이 붙여서 컷마다 같은 캐릭터가 나오게 한다.
이미지 프롬프트에는 글자, 간판, 로고, 실존 인물을 넣지 않는다.

```yaml
character: >-
  The same original cartoon mascot in every image: a simple flat 2D cutout-style character with a
  perfectly round plain white head, two big round black dot eyes with a small white shine, a tiny
  curved mouth, no hair, no nose, no ears, thin clean black outline, wearing a plain mustard-yellow
  hoodie with no print and dark gray pants, small white sneakers. The character is drawn flat and
  simple, clearly contrasting with the detailed background.
style: >-
  Detailed, colorful, softly lit painted background with depth, cinematic composition, vertical 9:16
  frame, the character fills about one third of the frame height in the lower middle. No text, no
  letters, no signage, no logos, no brand names, no real people.
scenes:
  - image: >-
      Late at night inside a small Korean convenience store, the character stands alone behind the
      checkout counter looking nervous, shelves of colorful snacks and drinks behind, fluorescent
      lights, a glass door showing a dark street.
    motion: >-
      The cartoon character blinks and nervously looks left and right, small fidget of the hands,
      slow camera push-in, background stays still, flat 2D animation style.
    subtitle: "첫 알바 첫날, 혼자 계산대를 지키는데…"
    sfx: whoosh
    sfx_at: 0.0
    seconds: 3.5
  - image: >-
      Close-up at the convenience store counter, a handheld barcode scanner on the counter glows with
      a bright cyan light, the character leans back in shock with wide eyes, small sweat drops.
    motion: >-
      The barcode scanner flashes brightly and the cartoon character jumps back in surprise, quick
      comedic reaction, slight camera shake, flat 2D animation style.
    subtitle: "갑자기 바코드 스캐너가 말을 걸었다?!"
    sfx: pop
    sfx_at: 0.4
    seconds: 3.5
  - image: >-
      The character stands confidently behind the convenience store counter, smiling, giving a thumbs
      up, the barcode scanner glowing softly beside, warm cozy light, a few sparkles in the air.
    motion: >-
      The cartoon character smiles and gives a bouncy thumbs up, small happy hop, sparkles twinkle,
      gentle camera pull-back, flat 2D animation style.
    subtitle: "\"걱정 마, 오늘은 내가 다 알려줄게.\""
    sfx: ding
    sfx_at: 0.3
    seconds: 3.0
```
