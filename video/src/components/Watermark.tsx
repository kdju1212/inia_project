import React from "react";
import { Img } from "remotion";

type Props = {
  src: string | null;
};

export const Watermark: React.FC<Props> = ({ src }) => {
  if (!src) {
    return null;
  }

  return (
    <Img
      src={src}
      style={{
        position: "absolute",
        bottom: 28,
        right: 28,
        width: 110,
        opacity: 0.85,
      }}
    />
  );
};
