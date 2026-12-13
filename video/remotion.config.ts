import { Config } from "@remotion/cli/config";

// public-dir는 렌더마다 달라지는 에피소드 경로를 가리켜야 하므로 여기서 고정하지 않고,
// pipeline/stages/render_helpers.py가 `npx remotion render ... --public-dir=<repo_root>`
// CLI 플래그로 매번 지정한다. (자세한 이유는 src/types.ts 상단 주석 참고)

Config.setVideoImageFormat("jpeg");
Config.setOverwriteOutput(true);
