import React from "react";
import { AbsoluteFill, Audio, Sequence, staticFile, useVideoConfig } from "remotion";
import { EpisodeVideoProps } from "./types";
import { KenBurnsImage } from "./components/KenBurnsImage";
import { Subtitle } from "./components/Subtitle";
import { EmphasisPop } from "./components/EmphasisPop";
import { Watermark } from "./components/Watermark";
import { bgmVolumeAtFrame, narrationFrameRanges, FrameRange } from "./audio";

export const Landscape: React.FC<EpisodeVideoProps> = (props) => {
  const { fps } = useVideoConfig();
  const { sentences, audioTracks, bgmPath, watermarkPath } = props;

  const sentenceRanges: FrameRange[] = sentences.map((s) => [
    Math.round(s.start * fps),
    Math.round(s.end * fps),
  ]);
  const narrationRanges = narrationFrameRanges(sentenceRanges, null);

  return (
    <AbsoluteFill style={{ backgroundColor: "black" }}>
      {sentences.map((sentence) => {
        const from = Math.round(sentence.start * fps);
        const durationInFrames = Math.max(1, Math.round((sentence.end - sentence.start) * fps));
        return (
          <Sequence key={sentence.id} from={from} durationInFrames={durationInFrames} layout="none">
            <KenBurnsImage
              src={staticFile(sentence.imagePath)}
              seed={sentence.id}
              durationInFrames={durationInFrames}
            />
            <Subtitle text={sentence.text} position="bottom" />
            {sentence.emphasis ? <EmphasisPop text={sentence.emphasis} /> : null}
          </Sequence>
        );
      })}


      {audioTracks.map((track, index) => (
        <Sequence key={index} from={Math.round(track.offset * fps)} layout="none">
          <Audio src={staticFile(track.path)} />
        </Sequence>
      ))}

      {bgmPath ? (
        <Audio
          src={staticFile(bgmPath)}
          volume={(frame) => bgmVolumeAtFrame(frame, narrationRanges)}
        />
      ) : null}

      <Watermark src={watermarkPath ? staticFile(watermarkPath) : null} />
    </AbsoluteFill>
  );
};
