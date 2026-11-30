"""The film (LDR-0065): cards, the explainer and the console clips, captioned and joined.

- ``values`` fills the captions' placeholders: {title} and {uses} from the local file (or the
  storyboard's defaults), {documents}, {entities} and {relations} from the captured explainer data.
- ``play`` records a page that steps itself (the cards, the explainer) the way ``console`` records
  the console: a fresh context, a fixed hold per step, a timeline.
- ``captions`` renders each step's caption as a 1920x140 bar image, in the console's font.
- ``build`` trims each clip to its first frame, lays the captions over it at their logged times,
  fades it in and out, and joins the scenes into ``demo/out/demo.mp4`` (H.264, no audio).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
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
CARDS = HERE / "cards"
CARD_KINDS = {"title": "title", "recap": "recap", "uses": "list"}  # any other card step: a statement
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
        "uses": "; ".join(uses),
        "uses_list": list(uses),
        "documents": f"{int(counts.get('documents', 0)):,}",
        "entities": f"{int(counts.get('entities', 0)):,}",
        "relations": f"{int(counts.get('relations', 0)):,}",
    }


def fill(caption: str, vals: dict[str, Any]) -> str:
    return caption.format(**{k: v for k, v in vals.items() if k != "uses_list"})


def caption_html(text: str, size: tuple[int, int]) -> str:
    w, h = size
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>{_tokens()}
html, body {{ margin: 0; }}
.bar {{ width: {w}px; height: {h}px; display: flex; align-items: center; justify-content: center;
  padding: 0 160px; box-sizing: border-box; background: {BAR}; color: #fff; font-family: var(--sans);
  font-size: 36px; line-height: 1.3; text-align: center; -webkit-font-smoothing: antialiased; }}
</style></head><body><div class="bar"><span class="text"></span></div></body></html>"""


def captions(browser: Any, story: Story, vals: dict[str, Any], out: Path = CAPTIONS) -> dict[str, Path]:
    """One bar image per step of the captioned scenes (explainer and console), keyed scene/step."""
    out.mkdir(parents=True, exist_ok=True)
    w, h = story.size[0], story.caption_bar
    page = browser.new_page(viewport={"width": w, "height": h})
    made = {}
    try:
        page.set_content(caption_html("", (w, h)))
        for scene in story.scenes:
            if scene.kind == "card":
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


# --- playing a self-stepping page ---------------------------------------------------------------


def cards_html(scene: Scene, vals: dict[str, Any]) -> str:
    data = {
        "cards": {
            s.id: {"caption": fill(s.caption, vals), "kind": CARD_KINDS.get(s.id, "statement")} for s in scene.steps
        },
        "uses": vals["uses_list"],
    }
    html = (CARDS / "page.html").read_text(encoding="utf-8")
    css = _tokens() + "\n" + (CARDS / "page.css").read_text(encoding="utf-8")
    js = (CARDS / "page.js").read_text(encoding="utf-8")
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return html.replace("/*CSS*/", css).replace("/*DATA*/", blob).replace("/*JS*/", js)


def play(
    browser: Any,
    html: str,
    scene: Scene,
    size: tuple[int, int],
    *,
    speed: float = 1.0,
    video_dir: Path | None = None,
) -> Timeline:
    """Load a page with ``window.demo.go(step)`` and step through the scene, holding each step for
    its seconds (at least until the page's own transitions settle); with ``video_dir``, record it."""
    w, h = size
    options: dict[str, Any] = {"viewport": {"width": w, "height": h}, "color_scheme": "light"}
    if video_dir:
        options |= {"record_video_dir": str(video_dir), "record_video_size": {"width": w, "height": h}}
    context = browser.new_context(**options)
    page = context.new_page()
    t0 = time.monotonic()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    timeline = Timeline(scene.id)
    try:
        page.set_content(html)
        missing = [s.id for s in scene.steps if s.id not in page.evaluate("window.demo.steps")]
        if missing:
            raise StoryError(f"scene {scene.id}: the page has no step {missing[0]!r}")
        timeline.ready = round(time.monotonic() - t0, 3)
        page.wait_for_timeout(int(LEAD * 1000 * speed))
        for step in scene.steps:
            start = time.monotonic() - t0
            page.evaluate("s => window.demo.go(s)", step.id)
            hold = max(step.seconds * 1000, page.evaluate("s => window.demo.settle(s)", step.id))
            page.wait_for_timeout(int(hold * speed))
            timeline.steps.append(
                {
                    "id": step.id,
                    "caption": step.caption,
                    "start": round(start, 3),
                    "end": round(time.monotonic() - t0, 3),
                }
            )
    finally:
        video = page.video
        context.close()
        if video:
            timeline.video = str(video.path())
    if errors:
        raise StoryError(f"scene {scene.id}: the page failed: {errors[0]}")
    return timeline


def record_pages(
    browser: Any,
    story: Story,
    vals: dict[str, Any],
    explainer_html: str | None,
    scenes: list[str] | None = None,
    *,
    speed: float = 1.0,
    clips: Path = CLIPS,
) -> list[Timeline]:
    """Record the card scenes (the full frame) and the explainer (the frame above the caption bar)."""
    clips.mkdir(parents=True, exist_ok=True)
    done = []
    for scene in story.scenes:
        if scene.kind == "console" or (scenes and scene.id not in scenes):
            continue
        if scene.kind == "card":
            html, size = cards_html(scene, vals), story.size
        else:
            if explainer_html is None:
                raise StoryError("no explainer data: run `python -m demo capture` first")
            html, size = explainer_html, story.page
        timeline = play(browser, html, scene, size, speed=speed, video_dir=clips / "raw")
        clip = clips / f"{scene.id}.webm"
        Path(timeline.video).replace(clip)
        timeline.video = str(clip)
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
        raise StoryError(f"no clip for scene {scene_id}: run `python -m demo record` first")
    return json.loads(path.read_text(encoding="utf-8"))


def segment(story: Story, scene: Scene, caption_files: dict[str, Path], clips: Path, out: Path, index: int) -> Path:
    """One scene: its clip from LEAD before its first step to its last step's end, at a constant frame
    rate, on the full frame (captioned scenes sit above the bar), with fades in and out."""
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
    if scene.kind != "card":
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
    filters.append(
        f"[{last}]fade=t=in:st=0:d={FADE}:color=0xF4F4F4,"
        f"fade=t=out:st={max(0.0, length - FADE):.3f}:d={FADE}:color=0xF4F4F4,format=yuv420p[out]"
    )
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
    parts = [segment(story, s, caption_files, clips, out.parent / "segments", i) for i, s in enumerate(story.scenes)]
    listing = out.parent / "segments" / "list.txt"
    listing.write_text("".join(f"file '{p.resolve()}'\n" for p in parts), encoding="utf-8")
    _run([ffmpeg(), "-y", "-hide_banner", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy",
          "-movflags", "+faststart", str(out)])  # fmt: skip
    return out
