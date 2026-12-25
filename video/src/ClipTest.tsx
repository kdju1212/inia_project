import React from "react";
import { AbsoluteFill, Audio, OffthreadVideo, Sequence, staticFile, useVideoConfig } from "remotion";
import { CalculateMetadataFunction } from "remotion";
import { Subtitle } from "./components/Subtitle";

// AI 영상 클립 시험용 (scripts/ai_clip_test.py). 클립을 차례로 이어 붙이고 자막과 효과음을 얹는다.
export type ClipTestClip = {
  videoPath: string; // public-dir 기준 상대경로
  seconds: number; // 이 컷을 보여 줄 길이 (클립이 더 길면 앞부분만 쓴다)
  subtitle: string;
  sfxPath: string | null;
  sfxAt: number; // 컷 시작부터 효과음까지 초
};

export type ClipTestProps = {
  clips: ClipTestClip[];
  voicePath?: string | null;
  subtitleMaxChars?: number;
  fps: number;
};

export const calculateClipTestMetadata: CalculateMetadataFunction<ClipTestProps> = ({ props }) => {
  const fps = props.fps || 30;
  const total = props.clips.reduce((sum, c) => sum + Math.max(1, Math.round(c.seconds * fps)), 0);
  return { durationInFrames: Math.max(1, total), fps };
};

export const ClipTest: React.FC<ClipTestProps> = ({ clips, voicePath, subtitleMaxChars }) => {
  const { fps } = useVideoConfig();
  let from = 0;
  return (
    <AbsoluteFill style={{ backgroundColor: "black" }}>
      {clips.map((clip, i) => {
        const frames = Math.max(1, Math.round(clip.seconds * fps));
        const start = from;
        from += frames;
        return (
          <Sequence key={i} from={start} durationInFrames={frames} layout="none">
            <AbsoluteFill>
              <OffthreadVideo
                src={staticFile(clip.videoPath)}
                muted
                style={{ width: "100%", height: "100%", objectFit: "cover" }}
              />
            </AbsoluteFill>
            <Subtitle text={clip.subtitle} position="lowerCenter" durationInFrames={frames}
                      maxChars={subtitleMaxChars || 16} />
            {clip.sfxPath ? (
              <Sequence from={Math.round(clip.sfxAt * fps)} layout="none">
                <Audio src={staticFile(clip.sfxPath)} volume={0.8} />
              </Sequence>
            ) : null}
          </Sequence>
        );
      })}
      {voicePath ? <Audio src={staticFile(voicePath)} /> : null}
    </AbsoluteFill>
  );
};
