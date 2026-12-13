import React from "react";
import { spring, useCurrentFrame, useVideoConfig } from "remotion";

type Props = {
  text: string;
};

export const EmphasisPop: React.FC<Props> = ({ text }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const scale = spring({
    frame,
    fps,
    config: { damping: 10, stiffness: 140, mass: 0.6 },
  });

  return (
    <div
      style={{
        position: "absolute",
        top: "9%",
        left: 0,
        right: 0,
        display: "flex",
        justifyContent: "center",
      }}
    >
      <div
        style={{
          transform: `scale(${scale})`,
          background: "#FFD60A",
          color: "#111111",
          fontWeight: 800,
          fontSize: 54,
          padding: "12px 34px",
          borderRadius: 18,
          boxShadow: "0 8px 20px rgba(0,0,0,0.35)",
          fontFamily: "sans-serif",
        }}
      >
        {text}
      </div>
    </div>
  );
};
