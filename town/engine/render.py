"""plan.json → 3D 블록 캐릭터 숏츠 (1080x1920 mp4).

    python -m town.engine.render town/examples/demo/plan.json --out /tmp/town_demo
    python -m town.engine.render town/examples/demo/plan.json --out /tmp/town_demo --preview   # 절반 크기, 빠르게

순서: 줄마다 음성(edge-tts) → 줄 시작/끝 시간 → 블렌더로 무음 영상 → 내레이션·효과음 섞기 → 자막 입히기 → 음량 맞춤.
TOWN_MOCK=1 이면 음성은 무음(길이만 어림)으로 만든다. 비용은 0원 (유료 API를 쓰지 않는다).
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import subprocess
import time
from pathlib import Path

from town.engine import tts
from town.engine.plan import Plan

logger = logging.getLogger("town.render")

TOWN_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = TOWN_DIR.parent
BLENDER_SCRIPT = Path(__file__).resolve().parent / "blender_scene.py"
LEAD_IN = 0.3  # 첫 줄 전 여유
GAP = 0.25  # 줄 사이 쉼
TAIL = 0.8  # 끝 여유
FPS = 30
CAPTION_WORDS = 2  # 자막 한 번에 보여 줄 어절 수
CAPTION_FONT = "Noto Sans CJK KR"

SFX_FILTERS = {
    "whoosh": "anoisesrc=d=0.7:c=pink:a=0.5,bandpass=f=900:w=1400,afade=t=in:d=0.3,afade=t=out:st=0.35:d=0.35",
    "pop": "sine=f=520:d=0.18,asetrate=44100*1.6,aresample=44100,afade=t=out:st=0.05:d=0.13,volume=1.4",
    "ding": "sine=f=1318:d=0.9,afade=t=out:st=0.1:d=0.8,volume=0.9",
    "boing": "sine=f=220:d=0.45,vibrato=f=12:d=0.6,afade=t=out:st=0.15:d=0.3,volume=1.2",
}


def run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, **kw)  # type: ignore[call-overload]


def line_timings(durations: list[float]) -> tuple[list[dict], float]:
    """줄마다 {"start", "end"}(초)와 전체 길이."""
    t = LEAD_IN
    out = []
    for d in durations:
        out.append({"start": round(t, 3), "end": round(t + d, 3)})
        t += d + GAP
    return out, round(t - GAP + TAIL, 3)


def caption_chunks(text: str, start: float, end: float, words: int = CAPTION_WORDS) -> list[tuple[float, float, str]]:
    """한 줄을 어절 몇 개씩 나눠, 글자 수 비율로 시간을 나눈다."""
    tokens = text.split()
    pieces = [" ".join(tokens[i:i + words]) for i in range(0, len(tokens), words)] or [text]
    weights = [max(1, len(p.replace(" ", ""))) for p in pieces]
    total = sum(weights)
    out, t = [], start
    for piece, w in zip(pieces, weights):
        d = (end - start) * w / total
        out.append((t, t + d, piece))
        t += d
    return out


def _ass_time(sec: float) -> str:
    cs = int(round(sec * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def write_ass(chunks: list[tuple[float, float, str]], path: Path, width: int, height: int) -> None:
    size = int(height * 0.062)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{CAPTION_FONT},{size},&H0000F0FF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,{max(4, size // 9)},3,5,40,40,{int(height * 0.16)},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    for s, e, text in chunks:
        safe = text.replace("{", "(").replace("}", ")")
        # 톡 튀어나오는 효과
        events.append(f"Dialogue: 0,{_ass_time(s)},{_ass_time(e)},Cap,,0,0,0,,"
                      f"{{\\an5\\pos({width // 2},{int(height * 0.7)})\\fscx70\\fscy70\\t(0,90,\\fscx108\\fscy108)\\t(90,160,\\fscx100\\fscy100)}}{safe}")
    path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")


def mix_audio(voice_files: list[Path], timings: list[dict], sfx: list[tuple[float, str]], total: float,
              work: Path) -> Path:
    inputs: list[str] = []
    parts: list[str] = []
    labels: list[str] = []
    for i, (vf, tm) in enumerate(zip(voice_files, timings)):
        inputs += ["-i", str(vf)]
        ms = int(tm["start"] * 1000)
        parts.append(f"[{i}:a]aresample=44100,aformat=channel_layouts=stereo,adelay={ms}|{ms}[v{i}]")
        labels.append(f"[v{i}]")
    n = len(voice_files)
    for j, (at, name) in enumerate(sfx):
        path = work / f"sfx_{j}_{name}.wav"
        run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", SFX_FILTERS[name], "-ac", "2", "-ar", "44100",
             str(path)])
        inputs += ["-i", str(path)]
        ms = int(at * 1000)
        parts.append(f"[{n + j}:a]adelay={ms}|{ms},volume=0.7[s{j}]")
        labels.append(f"[s{j}]")
    out = work / "audio.wav"
    graph = ";".join(parts) + f";{''.join(labels)}amix=inputs={len(labels)}:normalize=0,apad,atrim=0:{total}[out]"
    run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", graph, "-map", "[out]", str(out)])
    return out


def find_blender() -> str:
    path = os.environ.get("BLENDER") or shutil.which("blender")
    if not path:
        raise SystemExit("블렌더를 찾지 못했습니다 (apt install blender 또는 BLENDER=경로)")
    return path


def render(plan_path: Path, out_dir: Path, preview: bool = False, engine: str = "EEVEE",
           samples: int | None = None) -> Path:
    plan = Plan.model_validate_json(plan_path.read_text(encoding="utf-8"))
    out_dir = out_dir.resolve()
    if REPO_ROOT in out_dir.parents or out_dir == REPO_ROOT:
        if TOWN_DIR / "output" not in [out_dir, *out_dir.parents]:
            raise SystemExit("--out 은 저장소 밖이나 town/output/ 아래여야 합니다")
    work = out_dir / "work"
    work.mkdir(parents=True, exist_ok=True)
    started = time.time()

    # 1) 음성
    voice_files, durations = [], []
    for i, line in enumerate(plan.lines, start=1):
        path = work / f"line{i:02d}.mp3"
        durations.append(tts.synthesize(line.text, path, plan.voice, plan.rate))
        voice_files.append(path)
    timings, total = line_timings(durations)
    logger.info("음성 %d줄, 전체 %.1f초 (%s)", len(timings), total, "목" if tts.is_mock() else "edge-tts")

    # 2) 블렌더
    # 그래픽카드 없는 서버에서 빠르게: 720x1280으로 그리고 마지막에 1080x1920으로 키운다
    width, height = (540, 960) if preview else (720, 1280)
    final_w, final_h = (540, 960) if preview else (1080, 1920)
    job = {"plan": plan.model_dump(mode="json"), "lines": timings, "total": total, "fps": FPS,
           "width": width, "height": height, "engine": engine,
           "samples": samples or (8 if preview else 24), "out": str(work / "video.mp4")}
    job_path = work / "job.json"
    job_path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    log = work / "blender.log"
    with log.open("w", encoding="utf-8") as fh:
        result = subprocess.run([find_blender(), "-b", "--factory-startup", "--python-exit-code", "1",
                                 "-P", str(BLENDER_SCRIPT), "--",
                                 "--job", str(job_path)], stdout=fh, stderr=subprocess.STDOUT)
    if result.returncode != 0 or not (work / "video.mp4").exists():
        tail = [ln for ln in log.read_text(encoding="utf-8", errors="replace").splitlines() if not ln.startswith("Fra:")]
        logger.error("블렌더 로그 끝부분:\n%s", "\n".join(tail[-40:]))
        raise SystemExit(f"블렌더 렌더 실패 (exit {result.returncode}). 로그: {log}")
    logger.info("렌더 완료 %.0f초", time.time() - started)

    # 3) 소리 + 자막
    sfx = [(tm["start"], line.sfx) for line, tm in zip(plan.lines, timings) if line.sfx]
    audio = mix_audio(voice_files, timings, sfx, total, work)
    chunks = [c for line, tm in zip(plan.lines, timings) for c in caption_chunks(line.text, tm["start"], tm["end"])]
    ass = work / "captions.ass"
    write_ass(chunks, ass, final_w, final_h)
    srt = out_dir / "captions.srt"
    srt.write_text("".join(f"{i}\n{_ass_time(s).replace('.', ',')}0 --> {_ass_time(e).replace('.', ',')}0\n{t}\n\n"
                           for i, (s, e, t) in enumerate(chunks, start=1)), encoding="utf-8")
    final = out_dir / "out.mp4"
    ass_arg = str(ass).replace("\\", "/").replace(":", "\\:")
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(work / "video.mp4"), "-i", str(audio),
         "-vf", f"scale={final_w}:{final_h}:flags=lanczos,subtitles='{ass_arg}'", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
         "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "192k", "-shortest", str(final)])
    summary = {"title": plan.title, "seconds": total, "lines": len(plan.lines), "width": final_w, "height": final_h,
               "render_size": f"{width}x{height}",
               "engine": engine, "voice": "mock" if tts.is_mock() else plan.voice,
               "elapsed_seconds": round(time.time() - started), "cost_usd": 0}
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("완성: %s (%.1f초 영상, %d초 걸림)", final, total, summary["elapsed_seconds"])
    return final


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("plan", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--preview", action="store_true", help="절반 크기, 적은 샘플로 빠르게")
    parser.add_argument("--engine", choices=["EEVEE", "CYCLES"], default="EEVEE")
    parser.add_argument("--samples", type=int, default=None)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    render(args.plan, args.out, args.preview, args.engine, args.samples)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
