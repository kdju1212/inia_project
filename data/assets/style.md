# 장면 이미지 공통 스타일 프롬프트 (초안)

모든 장면 이미지 생성 요청에 아래 스타일 설명을 공통으로 포함한다.
캐릭터 기준 이미지(`character_ref.png`)를 함께 레퍼런스로 전달해 동일 캐릭터를 유지한다.

```
Style: flat 2D or soft 3D explainer-video illustration style, clean and
friendly, warm and approachable color palette, soft lighting, simple
uncluttered backgrounds.

Character: a single consistent friendly mascot character (generic,
non-human or stylized human, not based on any real person), appears in
every scene performing the described action.

Constraints:
- no on-image text, captions, or typography of any kind
- no real company logos, trademarks, or brand marks
- no real, identifiable people or celebrity likenesses
- no violent, graphic, or unsafe imagery
- aspect ratio 16:9, single clear focal subject, readable at small size
```

## 참고
- 썸네일(`s08_thumbnail`)은 이 스타일 대신 고품질 이미지 모델로 별도 배경을 생성하고,
  문구는 Pillow로 합성한다 (이미지 생성 모델이 텍스트를 직접 그리지 않는다).
- 세로(숏폼) 영상은 이 가로 16:9 이미지를 Remotion에서 크롭 + 블러 확대 배경으로 재사용한다.
