// 에피소드의 실제 산출물 파일(이미지/오디오)은 episodes/<id>/... 아래에,
// 공용 에셋(BGM, 워터마크)은 data/assets/... 아래에 있어 두 종류가 서로 다른
// 디렉터리에 흩어져 있다. Remotion은 staticFile()로 참조하는 모든 파일이 하나의
// "public dir" 안에 있어야 하므로, 파일을 복사해 모으는 대신 Remotion이 공식으로
// 지원하는 `--public-dir` CLI 플래그(/ Config.setPublicDir())를 레포 루트로 지정해서
// 렌더한다. 그래서 아래 모든 경로(imagePath, audioPath, bgmPath, watermarkPath)는
// "episodes/20261213_xxx/images/c01_s01.png", "data/assets/bgm/track1.mp3"처럼
// **레포 루트 기준 상대경로**로 채워져야 하고, 컴포넌트에서는 반드시
// `staticFile(path)`로 감싸서 사용한다. (복사 없이 그대로 서빙되므로 중복 저장이 없다.)

export type SentenceProps = {
  id: string;
  text: string;
  start: number; // 초, 영상 본편(훅 제외) 타임라인 기준
  end: number;
  imagePath: string; // public-dir(레포 루트) 기준 상대경로
  emphasis: string | null;
};

export type ChapterMarker = {
  id: string;
  title: string;
  start: number; // 초, 영상 본편(훅 제외) 타임라인 기준
};

export type AudioTrack = {
  path: string; // public-dir(레포 루트) 기준 상대경로, 챕터 하나당 mp3 1개
  offset: number; // 초, 영상 본편(훅 제외) 타임라인 기준
};

export type HookProps = {
  text: string;
  audioPath: string; // public-dir(레포 루트) 기준 상대경로
  duration: number; // 초
};

export type EpisodeVideoProps = {
  sentences: SentenceProps[];
  chapters: ChapterMarker[];
  audioTracks: AudioTrack[];
  bgmPath: string | null; // public-dir 기준 상대경로
  watermarkPath: string | null; // public-dir 기준 상대경로
  hook: HookProps | null; // 숏폼(Vertical)에만 존재, 롱폼(Landscape)은 항상 null
  fps: number;
  subtitleMaxChars?: number | null; // 자막 한 줄 최대 글자 수 (없으면 화면별 기본값). 한국어는 더 작게
  hideText?: boolean | null; // true면 자막과 강조 문구를 그리지 않는다 (사용자가 직접 편집할 깨끗한 영상)

};
