import React from "react";
import { Composition } from "remotion";
import { Landscape } from "./Landscape";
import { Vertical } from "./Vertical";
import { EpisodeVideoProps } from "./types";
import { calculateVideoMetadata } from "./calculateMetadata";
import { ClipTest, ClipTestProps, calculateClipTestMetadata } from "./ClipTest";

const defaultProps: EpisodeVideoProps = {
  sentences: [],
  chapters: [],
  audioTracks: [],
  bgmPath: null,
  watermarkPath: null,
  hook: null,
  fps: 30,
};

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="Landscape"
        component={Landscape}
        width={1920}
        height={1080}
        fps={30}
        durationInFrames={30}
        defaultProps={defaultProps}
        calculateMetadata={calculateVideoMetadata}
      />
      <Composition
        id="Vertical"
        component={Vertical}
        width={1080}
        height={1920}
        fps={30}
        durationInFrames={30}
        defaultProps={defaultProps}
        calculateMetadata={calculateVideoMetadata}
      />
      <Composition
        id="ClipTest"
        component={ClipTest}
        width={1080}
        height={1920}
        fps={30}
        durationInFrames={30}
        defaultProps={{ clips: [], fps: 30 } as ClipTestProps}
        calculateMetadata={calculateClipTestMetadata}
      />
    </>
  );
};
