import React from "react";

type Props = {
  text: string;
  // 롱폼은 화면 하단, 숏폼(세로)은 화면 중앙보다 살짝 아래에 둔다 (SPEC 10번).
  position?: "bottom" | "lowerCenter";
};

export const Subtitle: React.FC<Props> = ({ text, position = "bottom" }) => {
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
          fontSize: 40,
          fontWeight: 600,
          textAlign: "center",
          lineHeight: 1.35,
          maxWidth: "92%",
          fontFamily: "sans-serif",
        }}
      >
        {text}
      </div>
    </div>
  );
};
