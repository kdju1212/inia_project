import React from "react";
import { Img } from "remotion";

type Props = {
  src: string;
};

// 세로(숏폼) 영상에서 16:9 원본 이미지를 9:16 화면 뒤에 확대+블러로 채우는 배경.
export const BlurBackground: React.FC<Props> = ({ src }) => (
  <Img
    src={src}
    style={{
      position: "absolute",
      inset: 0,
      width: "100%",
      height: "100%",
      objectFit: "cover",
      filter: "blur(50px) brightness(0.55)",
      transform: "scale(1.25)",
    }}
  />
);
