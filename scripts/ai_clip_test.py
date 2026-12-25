"""AI 영상 클립 시험: 캐릭터 기준 그림 → 컷마다 장면 이미지 → AI 영상 클립 → Remotion으로 이어 붙이기 + 자막 + 효과음.

파이프라인 단계는 건드리지 않는 시험용 스크립트다. 장면 설명은 pipeline/prompts/ai_clip_test.md.
산출물은 --out 폴더(저장소 밖)에만 쓴다. 실제 호출 전 예상 비용이 --max-usd를 넘으면 시작하지 않는다.

    python scripts/ai_clip_test.py --out /tmp/clip_test            # 키가 없거나 MOCK=1이면 목 모드
    python scripts/ai_clip_test.py --out /tmp/clip_test --resolution 768P --duration 6
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from pipeline.clients import get_client  # noqa: E402
from pipeline.clients.images import image_cost_key  # noqa: E402
from pipeline.clients.images_replicate import ReplicateImageClient, supports_reference  # noqa: E402
from pipeline.clients.video_replicate import ReplicateVideoClient  # noqa: E402
from pipeline.core.costs import _compute_usd, _load_pricing, check_budget, log_cost  # noqa: E402
from pipeline.core.db import init_db  # noqa: E402
from pipeline.core.settings import load_settings  # noqa: E402
from pipeline.stages.render_helpers import BROWSER_EXECUTABLE_ENV  # noqa: E402

logger = logging.getLogger("ai_clip_test")
EPISODE_ID = "ai-clip-test"
FPS = 30
SUBMIT_GAP_SECONDS = 12.0  # Replicate: 크레딧 $5 미만이면 1분에 6번, 한 번에 1개

# 효과음: 외부 파일 없이 ffmpeg로 합성한다 (저작권 걱정 없음)
SFX_FILTERS = {
    "whoosh": "anoisesrc=d=0.6:c=pink:a=0.5,bandpass=f=900:w=1400,afade=t=in:d=0.25,afade=t=out:st=0.3:d=0.3",
    "pop": "sine=f=520:d=0.18,asetrate=44100*1.6,aresample=44100,afade=t=out:st=0.05:d=0.13,volume=1.4",
    "ding": "sine=f=1318:d=0.9,afade=t=out:st=0.1:d=0.8,volume=0.9",
}


def load_scenes() -> dict:
    text = (REPO_ROOT / "pipeline" / "prompts" / "ai_clip_test.md").read_text(encoding="utf-8")
    match = re.search(r"```yaml\n(.*?)```", text, re.S)
    if not match:
        raise SystemExit("pipeline/prompts/ai_clip_test.md 에 yaml 블록이 없습니다")
    return yaml.safe_load(match.group(1))


def make_sfx(name: str, out: Path) -> Path:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", SFX_FILTERS[name],
                    "-ac", "2", "-ar", "44100", str(out)], check=True)
    return out


def normalize_loudness(src: Path, dst: Path) -> None:
    """유튜브 기준(-14 LUFS)에 맞춰 전체 소리 크기를 맞춘다. 영상은 다시 인코딩하지 않는다."""
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(src), "-c:v", "copy",
                    "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "192k", str(dst)], check=True)


def render(out_dir: Path, props: dict, out_mp4: Path) -> None:
    props_path = out_dir / "props.json"
    props_path.write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")
    cmd = ["npx", "remotion", "render", "src/index.ts", "ClipTest", str(out_mp4),
           f"--props={props_path}", f"--public-dir={out_dir}"]
    if os.environ.get(BROWSER_EXECUTABLE_ENV):
        cmd.append(f"--browser-executable={os.environ[BROWSER_EXECUTABLE_ENV]}")
    result = subprocess.run(cmd, cwd=REPO_ROOT / "video", capture_output=True, text=True)
    (out_dir / "render.log").write_text(result.stdout + "\n" + result.stderr, encoding="utf-8")
    if result.returncode != 0:
        raise SystemExit(f"remotion render 실패:\n{result.stderr[-2000:]}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True, help="산출물 폴더 (저장소 밖)")
    parser.add_argument("--resolution", default="768P", choices=["480P", "768P", "1080P"])
    parser.add_argument("--duration", type=int, default=6, help="클립 한 개를 만드는 길이(초). 앞부분만 쓴다")
    parser.add_argument("--max-usd", type=float, default=1.0, help="예상 비용이 이걸 넘으면 시작하지 않는다")
    parser.add_argument("--scene-model", default="black-forest-labs/flux-kontext-pro",
                        help="캐릭터 기준 그림을 받아 장면을 그리는 이미지 모델 (Replicate)")
    parser.add_argument("--clip-volume", type=float, default=0.7, help="AI 클립에 들어 있는 소리 크기 (0이면 끔)")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    out_dir = args.out.resolve()
    if REPO_ROOT in out_dir.parents or out_dir == REPO_ROOT:
        raise SystemExit("--out 은 저장소 밖 폴더여야 합니다")
    out_dir.mkdir(parents=True, exist_ok=True)

    settings = load_settings(REPO_ROOT)
    images = get_client("images", settings)
    video = get_client("video", settings)
    images_mock, video_mock = settings.is_mock("images"), settings.is_mock("video")
    sheet_model = image_cost_key(settings.config, "")[1] if not images_mock else "mock"
    scene_model = args.scene_model if not images_mock else "mock"
    scene_images = images
    if not images_mock:
        if not isinstance(images, ReplicateImageClient):
            raise SystemExit("이 시험은 images.provider: replicate 일 때만 실제로 돌릴 수 있습니다")
        if not supports_reference(scene_model):
            raise SystemExit(f"{scene_model} 은 기준 그림을 받지 않는 모델입니다")
        token = os.environ["REPLICATE_API_TOKEN"]
        # 돈을 쓰기 전에 모델 입력 형식부터 확인한다 (모델 주소가 틀리면 여기서 멈춘다)
        scene_inputs = ReplicateVideoClient(token, model=scene_model).properties()
        if "input_image" not in scene_inputs:
            raise SystemExit(f"{scene_model} 에 input_image 입력이 없습니다: {sorted(scene_inputs)}")
        scene_images = ReplicateImageClient(token, model=scene_model)
    logger.info("기준 그림: %s, 장면: %s (%s), 영상: %s (%s)", sheet_model, scene_model,
                "목" if images_mock else "실제", video.model, "목" if video_mock else "실제")

    spec = load_scenes()
    scenes = spec["scenes"]
    for scene in scenes:
        if scene["seconds"] + float(scene.get("start_at", 0)) > args.duration:
            raise SystemExit(f"컷 길이 {scene['seconds']}초가 클립 길이 {args.duration}초보다 깁니다")

    # 예상 비용 (정가 기준). 영상은 만든 길이(duration) 전체가 과금된다
    pricing = _load_pricing(settings.pricing_path)
    unit = f"video_seconds_{args.resolution.lower()}"
    est = 0.0
    if not images_mock:
        est += _compute_usd(pricing, "replicate", sheet_model, "images", 1)
        per_scene = _compute_usd(pricing, "replicate", scene_model, "images", 1)
        if per_scene <= 0:
            raise SystemExit(f"data/pricing.yaml 에 {scene_model} 단가가 없습니다")
        est += per_scene * len(scenes)
    if not video_mock:
        logger.info("영상 모델 입력 항목: %s", sorted(video.properties()))
        per_clip = _compute_usd(pricing, "replicate", video.model, unit, args.duration)
        if per_clip <= 0:
            raise SystemExit(f"data/pricing.yaml 에 {video.model} {args.resolution} 단가가 없습니다")
        est += per_clip * len(scenes)
    logger.info("예상 비용: $%.3f (한도 $%.2f)", est, args.max_usd)
    if est > args.max_usd:
        raise SystemExit(f"예상 비용 ${est:.3f} 가 한도 ${args.max_usd:.2f} 를 넘어 시작하지 않습니다")

    conn = init_db(settings.db_path)
    daily = float((settings.config.get("budget") or {}).get("daily_usd", 0) or 0)
    spent = 0.0

    def record(model: str, unit_name: str, quantity: float) -> None:
        nonlocal spent
        spent += log_cost(conn, settings.pricing_path, EPISODE_ID, "ai_clip_test", "replicate",
                          model, unit_name, quantity)

    # 1) 캐릭터 기준 그림
    if daily:
        check_budget(conn, daily)
    sheet = images.generate(spec["character_sheet"], out_dir / "character.png", sheet_model, aspect="9:16")
    if not images_mock:
        record(sheet_model, "images", 1)
    logger.info("기준 그림: %s", sheet)

    # 2) 장면 이미지 (기준 그림을 같이 넣어 같은 캐릭터로)
    scene_paths = []
    for i, scene in enumerate(scenes, start=1):
        if daily:
            check_budget(conn, daily)
        prompt = spec["scene_template"].format(scene=scene["image"].strip())
        path = scene_images.generate(prompt, out_dir / f"scene{i}.png", scene_model, aspect="9:16",
                                     reference_images=[sheet])
        if not images_mock:
            record(scene_model, "images", 1)
        logger.info("컷 %d 이미지: %s", i, path)
        scene_paths.append(path)

    # 3) 영상 클립 (동시에 만든다. 크레딧이 적으면 요청을 1분에 몇 번만 받아 주므로 시작은 띄엄띄엄)
    if daily:
        check_budget(conn, daily)
    with ThreadPoolExecutor(max_workers=len(scenes)) as pool:
        futures = []
        for i, scene in enumerate(scenes):
            if i and not video_mock:
                time.sleep(SUBMIT_GAP_SECONDS)
            futures.append(pool.submit(video.generate, scene["motion"], scene_paths[i], out_dir / f"clip{i + 1}.mp4",
                                       duration=args.duration, resolution=args.resolution))
        results = []
        for i, future in enumerate(futures, start=1):
            result = future.result()
            if not video_mock:
                record(video.model, unit, result.seconds)
            logger.info("컷 %d 클립: %s (%.0f초, 누적 $%.3f)", i, result.path, result.seconds, spent)
            results.append(result)

    clips = []
    for i, (scene, result) in enumerate(zip(scenes, results), start=1):
        sfx = make_sfx(scene["sfx"], out_dir / f"sfx{i}.wav") if scene.get("sfx") else None
        clips.append({
            "videoPath": result.path.name,
            "seconds": float(scene["seconds"]),
            "startAt": float(scene.get("start_at", 0)),
            "subtitle": scene["subtitle"],
            "sfxPath": sfx.name if sfx else None,
            "sfxAt": float(scene.get("sfx_at", 0)),
        })

    raw = out_dir / "render_raw.mp4"
    final = out_dir / "ai_clip_test.mp4"
    clip_volume = args.clip_volume if not video_mock else 0  # 목 클립은 소리가 없다
    render(out_dir, {"clips": clips, "voicePath": None, "subtitleMaxChars": 13, "subtitleFontSize": 62,
                     "clipVolume": clip_volume, "fps": FPS}, raw)
    normalize_loudness(raw, final)
    raw.unlink()
    summary = {"video": str(final), "spent_usd": round(spent, 4), "estimate_usd": round(est, 4),
               "sheet_model": sheet_model, "scene_model": scene_model, "video_model": video.model,
               "resolution": args.resolution, "clip_seconds": args.duration, "clip_volume": clip_volume,
               "mock": {"images": images_mock, "video": video_mock}}
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("완성: %s / 실제 비용 $%.4f", final, spent)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
