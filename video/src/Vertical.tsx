import React from "react";
import { AbsoluteFill, Audio, Sequence, staticFile, useVideoConfig } from "remotion";
import { EpisodeVideoProps } from "./types";
import { KenBurnsImage } from "./components/KenBurnsImage";
import { Subtitle } from "./components/Subtitle";
import { EmphasisPop } from "./components/EmphasisPop";
import { ChapterCard } from "./components/ChapterCard";
import { Watermark } from "./components/Watermark";
import { BlurBackground } from "./components/BlurBackground";
import { HookTitle } from "./components/HookTitle";
import { bgmVolumeAtFrame, narrationFrameRanges, FrameRange } from "./audio";

const CHAPTER_CARD_SECONDS = 2;

export const Vertical: React.FC<EpisodeVideoProps> = (props) => {
  const { fps } = useVideoConfig();
  const { sentences, chapters, audioTracks, bgmPath, watermarkPath, hook } = props;

  const hookFrames = hook ? Math.round(hook.duration * fps) : 0;

  const sentenceRanges: FrameRange[] = sentences.map((s) => [
    hookFrames + Math.round(s.start * fps),
    hookFrames + Math.round(s.end * fps),
  ]);
  const hookRange: FrameRange | null = hook ? [0, hookFrames] : null;
  const narrationRanges = narrationFrameRanges(sentenceRanges, hookRange);

  return (
    <AbsoluteFill style={{ backgroundColor: "black" }}>
      {hook ? (
        <Sequence from={0} durationInFrames={hookFrames} layout="none">
          {sentences[0] ? (
            <>
              <BlurBackground src={staticFile(sentences[0].imagePath)} />
              <KenBurnsImage
                src={staticFile(sentences[0].imagePath)}
                seed="hook"
                durationInFrames={hookFrames}
                fit="contain"
              />
            </>
          ) : null}
          <Audio src={staticFile(hook.audioPath)} />
          <HookTitle text={hook.text} />
        </Sequence>
      ) : null}

      {sentences.map((sentence) => {
        const from = hookFrames + Math.round(sentence.start * fps);
        const durationInFrames = Math.max(1, Math.round((sentence.end - sentence.start) * fps));
        return (
          <Sequence key={sentence.id} from={from} durationInFrames={durationInFrames} layout="none">
            <BlurBackground src={staticFile(sentence.imagePath)} />
            <KenBurnsImage
              src={staticFile(sentence.imagePath)}
              seed={sentence.id}
              durationInFrames={durationInFrames}
              fit="contain"
            />
            <Subtitle text={sentence.text} position="lowerCenter" />
            {sentence.emphasis ? <EmphasisPop text={sentence.emphasis} /> : null}
          </Sequence>
        );
      })}

      {chapters.map((chapter) => {
        const from = hookFrames + Math.round(chapter.start * fps);
        const durationInFrames = Math.round(CHAPTER_CARD_SECONDS * fps);
        return (
          <Sequence key={chapter.id} from={from} durationInFrames={durationInFrames} layout="none">
            <ChapterCard title={chapter.title} />
          </Sequence>
        );
      })}

      {audioTracks.map((track, index) => (
        <Sequence key={index} from={hookFrames + Math.round(track.offset * fps)} layout="none">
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
