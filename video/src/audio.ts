// BGM을 내레이션 구간에서 -18dB 수준으로 낮추기 위한 볼륨 계산 로직.
// Landscape/Vertical 둘 다에서 공유한다.

const DUCK_LINEAR_VOLUME = Math.pow(10, -18 / 20); // -18dB를 선형 볼륨(0~1)으로 환산

export type FrameRange = [number, number]; // [from, to) 프레임 범위

export const narrationFrameRanges = (
  sentenceFrameRanges: FrameRange[],
  hookFrameRange: FrameRange | null,
): FrameRange[] => {
  return hookFrameRange
    ? [hookFrameRange, ...sentenceFrameRanges]
    : sentenceFrameRanges;
};

export const bgmVolumeAtFrame = (
  frame: number,
  ranges: FrameRange[],
): number => {
  const isNarrating = ranges.some(([from, to]) => frame >= from && frame < to);
  return isNarrating ? DUCK_LINEAR_VOLUME : 1;
};
