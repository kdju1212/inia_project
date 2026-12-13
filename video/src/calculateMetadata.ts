import { CalculateMetadataFunction } from "remotion";
import { EpisodeVideoProps } from "./types";

// 전체 길이는 코드에 하드코딩하지 않고, 매번 props(훅 길이 + 마지막 문장의 end)로부터
// 계산한다. Landscape/Vertical 두 컴포지션이 동일한 로직을 공유한다.
export const calculateVideoMetadata: CalculateMetadataFunction<
  EpisodeVideoProps
> = ({ props }) => {
  const fps = props.fps ?? 30;
  const lastSentenceEnd =
    props.sentences.length > 0
      ? Math.max(...props.sentences.map((s) => s.end))
      : 0;
  const hookDuration = props.hook ? props.hook.duration : 0;
  const totalSeconds = hookDuration + lastSentenceEnd;

  return {
    durationInFrames: Math.max(1, Math.round(totalSeconds * fps)),
    fps,
  };
};
