"""The film (LDR-0065, LDR-0066): motion scenes and console clips, captioned and joined.

- ``values`` fills the captions' placeholders: {title} and {uses} from the local file (or the
  storyboard's defaults), {documents}, {entities} and {relations} from the capture.
- ``render_motion`` renders the motion scenes frame by frame; their timelines are the storyboard's
  beats. The console scenes are recorded by ``demo.console``.
- ``captions`` renders each step's caption as a 1920x140 bar image, in the console's font (scenes
  with ``captions: false`` draw their words themselves).
- ``build`` trims each clip to its first frame, lays the captions over it at their logged times,
  fades it in and out, and joins the scenes into ``demo/out/demo.mp4`` (H.264, no audio).
"""

from __future__ import annotations

import base64
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from demo.console import CLIPS, Timeline
from demo.explainer import _tokens
from demo.local import Local
from demo.story import HERE, Scene, Story, StoryError

OUT = HERE / "out"
CAPTIONS = OUT / "captions"
SEGMENTS = OUT / "segments"
FILM = OUT / "demo.mp4"
BAR = "#00175A"  # the caption band: DLS Brand Deep Blue, white text on it
FADE = 0.4  # seconds, in and out of every scene
LEAD = 0.3  # seconds kept before a clip's first step, so a fade doesn't eat it


# --- captions -----------------------------------------------------------------------------------


def values(story: Story, cfg: Local | None, data: dict[str, Any]) -> dict[str, Any]:
    over = cfg.overrides if cfg else {}
    counts = data.get("counts") or {}
    uses = over.get("uses") or story.defaults.get("uses") or []
    return {
        "title": over.get("title") or story.defaults.get("title", ""),
        "tagline": over.get("tagline") or story.defaults.get("tagline", ""),
        "uses": "; ".join(uses),
        "answer": over.get("answer") or "",
        "question": cfg.question if cfg else "",  # as the local file words it now (no capture again)
        "highlights": [str(m).strip() for m in over.get("highlights") or []],
        "uses_list": list(uses),
        "documents": f"{int(counts.get('documents', 0)):,}",
        "entities": f"{int(counts.get('entities', 0)):,}",
        "relations": f"{int(counts.get('relations', 0)):,}",
    }


def fill(caption: str, vals: dict[str, Any]) -> str:
    return caption.format(
        **{k: v for k, v in vals.items() if k not in ("uses_list", "answer", "question", "highlights")}
    )


def caption_html(text: str, size: tuple[int, int]) -> str:
    w, h = size
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>{_tokens()}
html, body {{ margin: 0; }}
.bar {{ width: {w}px; height: {h}px; display: flex; align-items: center; justify-content: center;
  padding: 0 160px; box-sizing: border-box; background: {BAR}; color: #fff; font-family: var(--sans);
  font-size: 36px; line-height: 1.3; text-align: center; -webkit-font-smoothing: antialiased; }}
</style></head><body><div class="bar"><span class="text"></span></div></body></html>"""


def captions(browser: Any, story: Story, vals: dict[str, Any], out: Path = CAPTIONS) -> dict[str, Path]:
    """One bar image per step of the captioned scenes, keyed scene/step."""
    out.mkdir(parents=True, exist_ok=True)
    w, h = story.size[0], story.caption_bar
    page = browser.new_page(viewport={"width": w, "height": h})
    made = {}
    try:
        page.set_content(caption_html("", (w, h)))
        for scene in story.scenes:
            if not scene.captions:
                continue
            for step in scene.steps:
                page.evaluate("t => { document.querySelector('.text').textContent = t; }", fill(step.caption, vals))
                lines = page.evaluate(
                    "Math.round(document.querySelector('.text').getBoundingClientRect().height / 46.8)"
                )
                if lines > 2:
                    raise StoryError(f"{scene.id}/{step.id}: the caption needs {lines} lines in the bar; keep it to 2")
                path = out / f"{scene.id}-{step.id}.png"
                page.screenshot(path=path)
                made[f"{scene.id}/{step.id}"] = path
    finally:
        page.close()
    return made


# --- motion scenes ------------------------------------------------------------------------------


def scene_data(
    scene: Scene, vals: dict[str, Any], data: dict[str, Any], background: Path | None = None
) -> dict[str, Any]:
    """The capture, plus what a scene draws itself: its beats' filled captions, the tagline, the
    uses, and (for the title) its background picture, inlined so the page loads nothing."""
    film: dict[str, Any] = {
        "captions": {s.id: fill(s.caption, vals) for s in scene.steps},
        "tagline": vals.get("tagline", ""),
        "uses": vals["uses_list"],
        "highlights": vals.get("highlights", []),
    }
    if background is not None and scene.id == "title":
        if not background.is_file():
            raise StoryError(f"title_background {background} isn't a file")
        kind = {".png": "png", ".jpg": "jpeg", ".jpeg": "jpeg", ".webp": "webp"}.get(background.suffix.lower())
        if kind is None:
            raise StoryError("title_background must be a .png, .jpg or .webp picture")
        film["background"] = f"data:image/{kind};base64," + base64.b64encode(background.read_bytes()).decode()
    from demo import console, explainer

    data = explainer.prepare(data, console.ANSWER if data is not None and data.get("chunks") else None)
    if vals.get("answer"):
        data = {**data, "answer": vals["answer"]}
    if vals.get("question"):  # the question reworded in the local file: shown as worded there
        data = {**data, "question": vals["question"]}
    return {**data, "film": film}


def background_of(cfg: Local | None) -> Path | None:
    """The title's picture from the local file, relative to the repository's root."""
    raw = (cfg.overrides if cfg else {}).get("title_background")
    return (HERE.parent / raw).resolve() if raw else None


def render_motion(
    browser: Any,
    story: Story,
    vals: dict[str, Any],
    data: dict[str, Any],
    scenes: list[str] | None = None,
    *,
    clips: Path = CLIPS,
    font: str | None = None,
    background: Path | None = None,
) -> list[Timeline]:
    """Render the motion scenes frame by frame into ``clips`` (an MP4 and a timeline each). The
    timeline comes from the storyboard's beats, and the scene must last exactly as long."""
    from demo import frames  # frames imports ffmpeg() from here

    clips.mkdir(parents=True, exist_ok=True)
    done = []
    for scene in story.scenes:
        if scene.kind != "motion" or (scenes and scene.id not in scenes):
            continue
        path = clips / f"{scene.id}.mp4"
        _, n = frames.render(
            browser, scene.id, scene_data(scene, vals, data, background), path, fps=story.fps, size=story.size,
            font=frames.FONT if font is None else (font or None),
        )  # fmt: skip
        want = round(scene.seconds * story.fps)
        if n != want:
            raise StoryError(f"scene {scene.id}: the animation has {n} frames, the storyboard's beats {want}")
        timeline = Timeline(scene.id, video=str(path), ready=0.0)
        timeline.steps = [
            {"id": s.id, "caption": s.caption, "start": round(a, 3), "end": round(b, 3)} for s, a, b in scene.starts()
        ]
        (clips / f"{scene.id}.json").write_text(json.dumps(timeline.__dict__, indent=1), encoding="utf-8")
        done.append(timeline)
    return done


# --- ffmpeg -------------------------------------------------------------------------------------


def ffmpeg() -> str:
    """ffmpeg on the PATH (Homebrew's on the Mac), else the one bundled in imageio-ffmpeg."""
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError as exc:
        raise StoryError("no ffmpeg: `brew install ffmpeg`, or `uv pip install imageio-ffmpeg`") from exc


def _run(args: list[str]) -> str:
    done = subprocess.run(args, capture_output=True, text=True, check=False)
    if done.returncode != 0:
        tail = "\n".join(done.stderr.strip().splitlines()[-6:])
        raise StoryError(f"ffmpeg failed:\n{tail}")
    return done.stderr


def duration(path: Path) -> float:
    """A media file's length in seconds, from ffmpeg's own report (no ffprobe needed)."""
    err = subprocess.run(
        [ffmpeg(), "-hide_banner", "-i", str(path)], check=False, capture_output=True, text=True
    ).stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", err)
    if not m:
        raise StoryError(f"no duration for {path}")
    h, mi, s = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(s)


def _timeline(scene_id: str, clips: Path) -> dict[str, Any]:
    path = clips / f"{scene_id}.json"
    if not path.exists():
        raise StoryError(f"no clip for scene {scene_id}: run `python -m demo render` and `python -m demo record` first")
    return json.loads(path.read_text(encoding="utf-8"))


def segment(
    story: Story,
    scene: Scene,
    caption_files: dict[str, Path],
    clips: Path,
    out: Path,
    index: int,
    *,
    fade_out: bool = True,
) -> Path:
    """One scene: its clip from LEAD before its first step to its last step's end, at a constant frame
    rate, on the full frame (captioned scenes sit above the bar), with fades in and out. A scene that
    ``continues`` the one before it starts on that scene's last frame: neither fades at that join."""
    tl = _timeline(scene.id, clips)
    steps = tl["steps"]
    # From the first loaded frame (a console clip opens on a blank page until its first page loads).
    start = tl["ready"] if tl.get("ready") is not None else max(0.0, steps[0]["start"] - LEAD)
    length = steps[-1]["end"] - start
    w, h = story.size
    fps = story.fps
    inputs = ["-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i", tl["video"]]
    chain = f"[0:v]fps={fps},setpts=PTS-STARTPTS,scale={w}:-2:flags=lanczos,pad={w}:{h}:0:0:color={BAR}[v0]"
    filters = [chain]
    last = "v0"
    if scene.captions:
        for i, step in enumerate(steps):
            png = caption_files.get(f"{scene.id}/{step['id']}")
            if png is None:
                raise StoryError(f"no caption image for {scene.id}/{step['id']}")
            inputs += ["-i", str(png)]
            a, b = max(0.0, step["start"] - start), step["end"] - start
            filters.append(
                f"[{last}][{i + 1}:v]overlay=0:{h - story.caption_bar}:enable='between(t,{a:.3f},{b:.3f})'[v{i + 1}]"
            )
            last = f"v{i + 1}"
    fades = [] if scene.continues else [f"fade=t=in:st=0:d={FADE}:color=0xF4F4F4"]
    if fade_out:
        fades.append(f"fade=t=out:st={max(0.0, length - FADE):.3f}:d={FADE}:color=0xF4F4F4")
    filters.append(f"[{last}]{','.join([*fades, 'format=yuv420p'])}[out]")
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{index:02d}-{scene.id}.mp4"
    _run(
        [ffmpeg(), "-y", "-hide_banner", *inputs, "-filter_complex", ";".join(filters), "-map", "[out]",
         "-an", "-r", str(fps), "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
         "-movflags", "+faststart", str(path)]
    )  # fmt: skip
    return path


def build(story: Story, caption_files: dict[str, Path], clips: Path = CLIPS, out: Path = FILM) -> Path:
    """Every scene as a segment, then the segments joined (same codec, so no re-encode)."""
    scenes = story.scenes
    parts = [
        segment(
            story, s, caption_files, clips, out.parent / "segments", i,
            fade_out=not (i + 1 < len(scenes) and scenes[i + 1].continues),
        )
        for i, s in enumerate(scenes)
    ]  # fmt: skip
    listing = out.parent / "segments" / "list.txt"
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in parts), encoding="utf-8")
    _run([ffmpeg(), "-y", "-hide_banner", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy",
          "-movflags", "+faststart", str(out)])  # fmt: skip
    return out
