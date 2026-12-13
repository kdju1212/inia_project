import React from "react";
import { AbsoluteFill, spring, useCurrentFrame, useVideoConfig } from "remotion";

type Props = {
  text: string;
};

// 세로(숏폼) 영상 첫 2초 동안 크게 뜨는 훅 문구.
export const HookTitle: React.FC<Props> = ({ text }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const scale = spring({
    frame,
    fps,
    config: { damping: 12, stiffness: 160, mass: 0.6 },
  });

  return (
    <AbsoluteFill
      style={{
        justifyContent: "center",
        alignItems: "center",
        padding: "0 9%",
      }}
    >
      <div
        style={{
          transform: `scale(${scale})`,
          color: "white",
          fontSize: 62,
          fontWeight: 800,
          textAlign: "center",
          lineHeight: 1.25,
          textShadow: "0 4px 14px rgba(0,0,0,0.65)",
          fontFamily: "sans-serif",
        }}
      >
        {text}
      </div>
    </AbsoluteFill>
  );
};
