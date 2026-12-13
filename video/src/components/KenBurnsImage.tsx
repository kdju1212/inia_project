import React from "react";
import { Img, interpolate, random, useCurrentFrame } from "remotion";

type Props = {
  src: string;
  seed: string; // 문장 id. 같은 seed는 항상 같은 줌/패닝 방향을 만든다.
  durationInFrames: number;
  // 롱폼(Landscape)은 화면을 꽉 채우는 "cover", 세로(Vertical)의 전경은 원본
  // 16:9 비율을 유지한 채 가운데 보여주는 "contain"을 쓴다. contain일 때 위아래
  // 생기는 여백으로 뒤에 깔린 BlurBackground가 보인다.
  fit?: "cover" | "contain";
};

export const KenBurnsImage: React.FC<Props> = ({ src, seed, durationInFrames, fit = "cover" }) => {
  const frame = useCurrentFrame();

  const startScale = 1 + random(`${seed}-scale`) * 0.12; // 1.00 ~ 1.12
  const endScale = startScale + 0.1 + random(`${seed}-scale2`) * 0.05; // +0.10~0.15
  const angle = random(`${seed}-angle`) * Math.PI * 2;
  const panAmount = 40 + random(`${seed}-pan`) * 40; // px, 화면 기준 패닝 폭

  const progress = interpolate(frame, [0, Math.max(durationInFrames, 1)], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const scale = startScale + (endScale - startScale) * progress;
  const translateX = Math.cos(angle) * panAmount * progress;
  const translateY = Math.sin(angle) * panAmount * progress;

  return (
    <Img
      src={src}
      style={{
        position: "absolute",
        inset: 0,
        width: "100%",
        height: "100%",
        objectFit: fit,
        transform: `scale(${scale}) translate(${translateX}px, ${translateY}px)`,
      }}
    />
  );
};
