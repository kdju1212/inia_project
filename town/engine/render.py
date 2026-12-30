"""plan.json → 3D 블록 캐릭터 숏츠 (1080x1920 mp4).

    python -m town.engine.render town/examples/demo/plan.json --out /tmp/town_demo
    python -m town.engine.render town/examples/demo/plan.json --out /tmp/town_demo --preview   # 절반 크기, 빠르게
    # 여러 컴퓨터가 나눠 그리기: --stage prepare → (조각마다) --stage part --part K --parts N → --stage finish --parts N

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
MUSIC_DIR = Path(__file__).resolve().parents[1] / "assets" / "music"
LEAD_IN = 0.3  # 첫 줄 전 여유
GAP = 0.6  # 줄 사이 쉼 (음성 앞뒤 빈 소리는 잘라 낸 뒤)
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


STORY_PAGE_CHARS = 22  # story 자막 한 화면(두 줄)에 넣을 글자 수


def story_pages(text: str, start: float, end: float, limit: int = STORY_PAGE_CHARS) -> list[tuple[float, float, str]]:
    """한 줄 대사를 화면마다 두 줄짜리로 나눈다. 돌려주는 글자는 '윗줄\\N아랫줄'."""
    words = text.split()
    pages: list[list[str]] = [[]]
    for w in words:
        if pages[-1] and len(" ".join(pages[-1] + [w])) > limit:
            pages.append([])
        pages[-1].append(w)
    total = sum(len(" ".join(p)) for p in pages) or 1
    out, t = [], start
    for p in pages:
        dur = (end - start) * len(" ".join(p)) / total
        cut = 1
        if len(p) > 1:  # 두 줄 길이가 비슷해지는 곳에서 자른다
            cut = min(range(1, len(p)), key=lambda k: abs(len(" ".join(p[:k])) - len(" ".join(p[k:]))))
        top, bottom = " ".join(p[:cut]), " ".join(p[cut:])
        out.append((t, t + dur, f"{top}\\N{bottom}" if bottom else top))
        t += dur
    return out


PHRASE_CHARS = 15  # phrase 자막 한 화면에 넣을 최대 글자 수 (띄어쓰기 포함)
_BREAK_AFTER = (".", ",", "?", "!", "~")


def phrase_pages(text: str, start: float, end: float, limit: int = PHRASE_CHARS) -> list[tuple[float, float, str]]:
    """한 줄 대사를 한 화면 한 줄, limit 글자 이내로 나눈다. 어절 중간에서는 자르지 않는다.

    나누는 자리는 화면마다 길이가 고르고, 문장부호 뒤에서 끊기도록 고른다 (마지막에 한두 어절만 남지 않게).
    화면에 보일 때 끝의 마침표와 쉼표는 뗀다.
    """
    sentences: list[list[str]] = [[]]
    for w in text.split():  # 먼저 문장 끝(. ? !)에서 나눈다: 한 화면에 두 문장이 섞이지 않게
        sentences[-1].append(w)
        if w.endswith((".", "?", "!")):
            sentences.append([])
    pages: list[str] = []
    for s in sentences:
        if s:
            pages += _phrase_split(s, limit)
    if not pages:
        return []
    total = sum(len(p) for p in pages)
    out, t = [], start
    for p in pages:
        dur = (end - start) * len(p) / total
        shown = p.rstrip(".,") or p
        out.append((t, t + dur, shown))
        t += dur
    return out


def timed_pages(pages: list[str], start: float, end: float) -> list[tuple[float, float, str]]:
    """직접 나눈 자막 화면들에 글자 수 비율로 시간을 나눈다."""
    total = sum(max(1, len(p)) for p in pages)
    out, t = [], start
    for p in pages:
        dur = (end - start) * max(1, len(p)) / total
        out.append((t, t + dur, p))
        t += dur
    return out


def _phrase_split(words: list[str], limit: int) -> list[str]:
    """어절 목록을 limit 글자 이내 화면들로: 화면 수가 적고 길이가 고르며 쉼표 뒤에서 끊기게."""
    n = len(words)

    def length(i: int, j: int) -> int:
        return len(" ".join(words[i:j]))

    inf = float("inf")
    best = [inf] * (n + 1)
    back = [0] * (n + 1)
    best[0] = 0.0
    for j in range(1, n + 1):
        for i in range(j - 1, -1, -1):
            ln = length(i, j)
            if ln > limit and j - i > 1:
                break
            cost = (limit - min(ln, limit)) ** 2 + 30  # 화면 수가 적고 길이가 고를수록 좋다
            if j < n and not words[j - 1].endswith(_BREAK_AFTER):
                cost += 60  # 쉼표가 아닌 곳에서 끊으면 손해
            if best[i] + cost < best[j]:
                best[j], back[j] = best[i] + cost, i
    pages: list[str] = []
    j = n
    while j > 0:
        i = back[j]
        pages.append(" ".join(words[i:j]))
        j = i
    return pages[::-1]


def _ass_time(sec: float) -> str:
    cs = int(round(sec * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def write_ass(chunks: list[tuple[float, float, str]], path: Path, width: int, height: int,
              style: str = "pop") -> None:
    size = int(height * {"story": 0.052, "phrase": 0.058}.get(style, 0.062))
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
        if style == "phrase":
            # 한 줄, 흰 글자 + 굵은 검은 테두리, 바로 바뀐다
            events.append(f"Dialogue: 0,{_ass_time(s)},{_ass_time(e)},Cap,,0,0,0,,"
                          f"{{\\an5\\pos({width // 2},{int(height * 0.72)})\\c&HFFFFFF&\\bord{max(5, size // 7)}\\shad2}}{safe}")
            continue
        if style == "story":
            # 흰 글자 + 굵은 검은 테두리, 아랫줄은 노랑. 튀는 효과 없이 바로 바뀐다
            top, _, bottom = safe.partition("\\N")
            body = f"{{\\c&HFFFFFF&}}{top}" + (f"\\N{{\\c&H30E0FF&}}{bottom}" if bottom else "")
            events.append(f"Dialogue: 0,{_ass_time(s)},{_ass_time(e)},Cap,,0,0,0,,"
                          f"{{\\an5\\pos({width // 2},{int(height * 0.74)})\\bord{max(5, size // 7)}\\shad2}}{body}")
            continue
        events.append(f"Dialogue: 0,{_ass_time(s)},{_ass_time(e)},Cap,,0,0,0,,"
                      f"{{\\an5\\pos({width // 2},{int(height * 0.7)})\\fscx70\\fscy70\\t(0,90,\\fscx108\\fscy108)\\t(90,160,\\fscx100\\fscy100)}}{safe}")
    path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")


def mix_audio(voice_files: list[Path], timings: list[dict], sfx: list[tuple[float, str]], total: float,
              work: Path, bgm: Path | None = None, bgm_volume: float = 0.16) -> Path:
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
    graph = ";".join(parts) + f";{''.join(labels)}amix=inputs={len(labels)}:normalize=0,apad,atrim=0:{total}"
    if bgm is not None and bgm.exists():
        # 배경음: 영상 길이만큼 반복, 말할 때는 자동으로 작아지고(사이드체인), 끝에서 서서히 줄어든다
        k = len(labels)
        inputs += ["-stream_loop", "-1", "-i", str(bgm)]
        fade = max(0.0, total - 1.5)
        graph += (f",asplit=2[fg][key];[{k}:a]aresample=44100,aformat=channel_layouts=stereo,atrim=0:{total},"
                  f"volume={bgm_volume},afade=t=in:d=0.6,afade=t=out:st={fade:.2f}:d=1.5[bg];"
                  f"[bg][key]sidechaincompress=threshold=0.02:ratio=5:attack=30:release=400[duck];"
                  f"[fg][duck]amix=inputs=2:normalize=0,atrim=0:{total}[out]")
    else:
        graph += "[out]"
    run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", graph, "-map", "[out]", str(out)])
    return out


VOICE_PAUSE = 0.6  # 한 줄 안에서 문장 사이 쉼은 이만큼까지만


def tighten_voice(path: Path) -> tuple[Path, float]:
    """음성 앞뒤의 빈 소리를 잘라 내고, 문장 사이 긴 쉼을 VOICE_PAUSE로 줄인다 (줄 사이 텀이 길어지지 않게)."""
    out = path.with_suffix(".tight.wav")
    trim = "silenceremove=start_periods=1:start_threshold=-45dB:start_silence=0.03"
    graph = (f"{trim},silenceremove=stop_periods=-1:stop_duration={VOICE_PAUSE}:stop_threshold=-45dB,"
             f"areverse,{trim.replace('0.03', '0.06')},areverse")
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(path), "-af", graph, "-ar", "44100", str(out)])
    dur = tts.audio_seconds(out)
    if dur < 0.3:  # 잘못 잘렸으면 원래 것을 쓴다
        return path, tts.audio_seconds(path)
    return out, dur


def find_blender() -> str:
    path = os.environ.get("BLENDER") or shutil.which("blender")
    if not path:
        raise SystemExit("블렌더를 찾지 못했습니다 (apt install blender 또는 BLENDER=경로)")
    return path


def _work_dirs(out_dir: Path) -> tuple[Path, Path]:
    out_dir = out_dir.resolve()
    if REPO_ROOT in out_dir.parents or out_dir == REPO_ROOT:
        if TOWN_DIR / "output" not in [out_dir, *out_dir.parents]:
            raise SystemExit("--out 은 저장소 밖이나 town/output/ 아래여야 합니다")
    work = out_dir / "work"
    work.mkdir(parents=True, exist_ok=True)
    return out_dir, work


def part_ranges(total_frames: int, parts: int) -> list[tuple[int, int]]:
    """프레임 0..total_frames(끝 포함)를 parts 조각으로 고르게 나눈다. 조각마다 (시작, 끝), 끝 포함."""
    count = total_frames + 1
    parts = max(1, min(parts, count))
    cuts = [round(k * count / parts) for k in range(parts + 1)]
    return [(cuts[k], cuts[k + 1] - 1) for k in range(parts)]


def prepare(plan_path: Path, out_dir: Path, preview: bool = False, engine: str = "EEVEE",
            samples: int | None = None) -> Path:
    """1단계: 줄마다 음성, 줄 시간, 블렌더 작업 파일(job.json), 소리 섞기, 자막. 결과는 out/work 에."""
    plan = Plan.model_validate_json(plan_path.read_text(encoding="utf-8"))
    out_dir, work = _work_dirs(out_dir)
    voice_files, durations = [], []
    for i, line in enumerate(plan.lines, start=1):
        path = work / f"line{i:02d}.mp3"
        try:
            dur = tts.synthesize(line.text, path, line.voice or plan.voice, line.rate or plan.rate,
                                 line.pitch or plan.pitch)
        except RuntimeError:
            if not line.voice:
                raise
            logger.warning("%d번째 줄 목소리 %s 실패, 기본 목소리로", i, line.voice)
            dur = tts.synthesize(line.text, path, plan.voice, line.rate or plan.rate, line.pitch or plan.pitch)
        if not tts.is_mock():
            path, dur = tighten_voice(path)
        durations.append(dur)
        voice_files.append(path)
    timings, total = line_timings(durations)
    logger.info("음성 %d줄, 전체 %.1f초 (%s)", len(timings), total, "목" if tts.is_mock() else "edge-tts")
    # 그래픽카드 없는 서버에서 빠르게: 720x1280으로 그리고 마지막에 1080x1920으로 키운다
    width, height = (540, 960) if preview else (720, 1280)
    final_w, final_h = (540, 960) if preview else (1080, 1920)
    job = {"plan": plan.model_dump(mode="json"), "lines": timings, "total": total, "fps": FPS,
           "width": width, "height": height, "final_width": final_w, "final_height": final_h, "engine": engine,
           "samples": samples or (2 if preview else 4), "out": str(work / "video.mp4"),
           "voice": "mock" if tts.is_mock() else plan.voice, "captions": plan.captions}
    if plan.style == "avatar":  # 캐릭터마다 표정별 눈 그림
        from town.engine.faces import write_eye_set

        for name, spec in plan.characters.items():
            look = spec.look
            eye_style = look.eye_style or ("bead" if look.body == "plush" else "anime")
            if look.body == "shadow":  # 그림자는 그린 눈 대신 빛나는 점 눈
                eye_style = "dot"
            if eye_style != "dot":  # dot = 예전 단순한 눈 (그림 없이)
                write_eye_set(work / "eyes" / name, look.eye, eye_style, look.cheek)
            if look.outfit:
                from town.engine.faces import write_outfit

                write_outfit(work / "eyes" / name, look.outfit, look.shirt, look.inner or "#ffffff", look.ribbon, look.skirt)
        job["eyes_dir"] = str(work / "eyes")
    job_path = work / "job.json"
    job_path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    sfx = [(tm["start"], line.sfx) for line, tm in zip(plan.lines, timings) if line.sfx]
    bgm = MUSIC_DIR / f"{plan.bgm}.mp3" if plan.bgm else None
    mix_audio(voice_files, timings, sfx, total, work, bgm, plan.bgm_volume)
    split = {"story": story_pages, "phrase": phrase_pages}.get(plan.caption_style, caption_chunks)
    chunks = [c for line, tm in zip(plan.lines, timings)
              for c in (timed_pages(line.caption, tm["start"], tm["end"]) if line.caption
                        else split(line.text, tm["start"], tm["end"]))]
    write_ass(chunks, work / "captions.ass", final_w, final_h, plan.caption_style)
    (out_dir / "captions.srt").write_text(
        "".join(f"{i}\n{_ass_time(s).replace('.', ',')}0 --> {_ass_time(e).replace('.', ',')}0\n{t.replace(chr(92) + 'N', chr(10))}\n\n"
                for i, (s, e, t) in enumerate(chunks, start=1)), encoding="utf-8")
    return job_path


def render_frames(out_dir: Path, part: int | None = None, parts: int = 1) -> Path:
    """2단계: 블렌더로 무음 영상. part를 주면 그 조각의 프레임만 그려 work/part_<번호>.mp4 로 쓴다."""
    out_dir, work = _work_dirs(out_dir)
    job = json.loads((work / "job.json").read_text(encoding="utf-8"))
    name = "video" if part is None else f"part_{part}"
    if part is not None:
        total_frames = max(1, round(float(job["total"]) * int(job["fps"])))
        job["frame_start"], job["frame_end"] = part_ranges(total_frames, parts)[part]
    target = work / f"{name}.mp4"
    job["out"] = str(target)
    job_path = work / f"job_{name}.json"
    job_path.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    log = work / f"blender_{name}.log"
    started = time.time()
    with log.open("w", encoding="utf-8") as fh:
        result = subprocess.run([find_blender(), "-b", "--factory-startup", "--python-exit-code", "1",
                                 "-P", str(BLENDER_SCRIPT), "--",
                                 "--job", str(job_path)], stdout=fh, stderr=subprocess.STDOUT)
    if result.returncode != 0 or not target.exists():
        tail = [ln for ln in log.read_text(encoding="utf-8", errors="replace").splitlines() if not ln.startswith("Fra:")]
        logger.error("블렌더 로그 끝부분:\n%s", "\n".join(tail[-40:]))
        raise SystemExit(f"블렌더 렌더 실패 (exit {result.returncode}). 로그: {log}")
    logger.info("렌더 완료 %s %.0f초", name, time.time() - started)
    return target


def finish(out_dir: Path, parts: int | None = None, started: float | None = None) -> Path:
    """3단계: (조각이 있으면 이어 붙이고) 소리와 자막을 입혀 out.mp4, summary.json."""
    out_dir, work = _work_dirs(out_dir)
    job = json.loads((work / "job.json").read_text(encoding="utf-8"))
    video = work / "video.mp4"
    if parts:
        listing = work / "parts.txt"
        listing.write_text("".join(f"file '{(work / f'part_{k}.mp4').as_posix()}'\n" for k in range(parts)),
                           encoding="utf-8")
        run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(listing),
             "-c", "copy", str(video)])
    final_w, final_h = int(job["final_width"]), int(job["final_height"])
    ass_arg = str(work / "captions.ass").replace("\\", "/").replace(":", "\\:")
    final = out_dir / "out.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video), "-i", str(work / "audio.wav"),
         "-vf", f"scale={final_w}:{final_h}:flags=lanczos" + (f",subtitles='{ass_arg}'" if job.get("captions", True) else ""), "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
         "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p",
         "-c:a", "aac", "-b:a", "192k", "-shortest", str(final)])
    summary = {"title": job["plan"]["title"], "seconds": job["total"], "lines": len(job["lines"]),
               "width": final_w, "height": final_h, "render_size": f"{job['width']}x{job['height']}",
               "engine": job["engine"], "voice": job.get("voice"), "parts": parts or 1,
               "elapsed_seconds": round(time.time() - started) if started else None, "cost_usd": 0}
    (out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    logger.info("완성: %s (%.1f초 영상)", final, job["total"])
    return final


def render(plan_path: Path, out_dir: Path, preview: bool = False, engine: str = "EEVEE",
           samples: int | None = None) -> Path:
    """한 번에 끝까지 (한 컴퓨터에서)."""
    started = time.time()
    prepare(plan_path, out_dir, preview, engine, samples)
    render_frames(out_dir)
    return finish(out_dir, started=started)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("plan", type=Path, nargs="?")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--preview", action="store_true", help="절반 크기, 적은 샘플로 빠르게")
    parser.add_argument("--engine", choices=["EEVEE", "CYCLES"], default="EEVEE")
    parser.add_argument("--samples", type=int, default=None)
    parser.add_argument("--stage", choices=["all", "prepare", "part", "finish"], default="all",
                        help="나눠 그리기: prepare(음성·자막) → part(조각마다 따로) → finish(이어 붙이기)")
    parser.add_argument("--part", type=int, default=0, help="--stage part: 몇 번째 조각 (0부터)")
    parser.add_argument("--parts", type=int, default=4, help="조각 수")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if args.stage in ("all", "prepare") and args.plan is None:
        parser.error("plan.json 경로가 필요합니다")
    if args.stage == "all":
        render(args.plan, args.out, args.preview, args.engine, args.samples)
    elif args.stage == "prepare":
        prepare(args.plan, args.out, args.preview, args.engine, args.samples)
    elif args.stage == "part":
        render_frames(args.out, args.part, args.parts)
    else:
        finish(args.out, args.parts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
