import React from "react";
import { useCurrentFrame } from "remotion";
import { splitSubtitle, timeChunks } from "../subtitleChunks";

type Props = {
  text: string;
  // 롱폼은 화면 하단, 숏폼(세로)은 화면 중앙보다 살짝 아래에 둔다 (SPEC 10번).
  position?: "bottom" | "lowerCenter";
  // 이 문장이 화면에 머무는 프레임 수. 긴 문장은 한 줄 조각으로 나눠 이 시간 안에서 차례로 보여준다.
  durationInFrames: number;
  maxChars: number;
  // 글자 크기(px). 기본 40
  fontSize?: number;
};

export const Subtitle: React.FC<Props> = ({ text, position = "bottom", durationInFrames, maxChars, fontSize = 40 }) => {
  const frame = useCurrentFrame();
  const chunks = timeChunks(splitSubtitle(text, maxChars), durationInFrames);
  const current = chunks.find((c) => frame >= c.from && frame < c.to) ?? chunks[chunks.length - 1];
  if (!current) return null;

  const top = position === "bottom" ? undefined : "58%";
  const bottom = position === "bottom" ? "9%" : undefined;

  return (
    <div
      style={{
        position: "absolute",
        top,
        bottom,
        left: 0,
        right: 0,
        display: "flex",
        justifyContent: "center",
        padding: "0 6%",
      }}
    >
      <div
        style={{
          background: "rgba(0,0,0,0.68)",
          color: "white",
          padding: "18px 30px",
          borderRadius: 14,
          fontSize,
          fontWeight: 600,
          textAlign: "center",
          lineHeight: 1.35,
          maxWidth: "92%",
          fontFamily: "sans-serif",
          whiteSpace: "nowrap",
        }}
      >
        {current.text}
      </div>
    </div>
  );
};
