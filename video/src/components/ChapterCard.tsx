import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame, useVideoConfig } from "remotion";

type Props = {
  title: string;
};

// 챕터 시작 시 2초간 화면을 덮는 카드. 0.3초 페이드인/아웃.
export const ChapterCard: React.FC<Props> = ({ title }) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();

  const fadeFrames = Math.round(fps * 0.3);
  const opacity = interpolate(
    frame,
    [0, fadeFrames, Math.max(durationInFrames - fadeFrames, fadeFrames + 1), durationInFrames],
    [0, 1, 1, 0],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
  );

  return (
    <AbsoluteFill
      style={{
        backgroundColor: "rgba(12,12,18,0.94)",
        justifyContent: "center",
        alignItems: "center",
        opacity,
      }}
    >
      <div
        style={{
          color: "white",
          fontSize: 70,
          fontWeight: 700,
          textAlign: "center",
          padding: "0 10%",
          fontFamily: "sans-serif",
        }}
      >
        {title}
      </div>
    </AbsoluteFill>
  );
};
