"""The frame renderer (LDR-0066): a motion scene, frame by frame, into an MP4.

A motion scene is a page whose picture is a pure function of the frame number
(``demo/motion/timeline.js``). The renderer loads it once, checks the typeface really is the one
asked for (a fallback would change every frame), then for each frame calls ``demo.render(n)``,
screenshots the page and pipes the PNGs into ffmpeg at a constant frame rate. The same scene and
data give the same frames on any run; only the encoder's bytes can differ between ffmpeg versions.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from demo.explainer import _tokens
from demo.film import ffmpeg
from demo.story import HERE, StoryError

MOTION = HERE / "motion"
SCENES = MOTION / "scenes"
FONT = "BentonSans"
# Chromium switches that make a frame's pixels independent of the frames drawn before it: text
# anti-aliased one way only (no LCD text), painted in software, in sRGB, without partial raster.
LAUNCH_ARGS = [
    "--disable-lcd-text",
    "--disable-gpu",
    "--disable-gpu-compositing",
    "--force-color-profile=srgb",
    "--disable-partial-raster",
]


def launch(browser_type: Any) -> Any:
    """A Chromium for rendering motion scenes (close it when done), wherever it is (demo.chrome)."""
    from demo import chrome

    return chrome.launch(browser_type, args=LAUNCH_ARGS)


def scenes() -> list[str]:
    """The motion scenes on disk, by id (the file name without .js)."""
    return sorted(p.stem for p in SCENES.glob("*.js"))


def page_html(scene: str, data: dict[str, Any] | None = None) -> str:
    """One self-contained page: the console's tokens, the visual system, the timeline, the scene."""
    path = SCENES / f"{scene}.js"
    if not path.exists():
        raise StoryError(f"no motion scene {scene!r} (have: {', '.join(scenes())})")
    css = _tokens() + "\n" + (MOTION / "motion.css").read_text(encoding="utf-8")
    js = (
        "\n".join((MOTION / name).read_text(encoding="utf-8") for name in ("timeline.js", "base.js", "kit.js"))
        + "\n"
        + path.read_text(encoding="utf-8")
    )
    blob = json.dumps(data or {}, ensure_ascii=False).replace("</", "<\\/")
    html = (MOTION / "page.html").read_text(encoding="utf-8")
    return html.replace("/*CSS*/", css).replace("/*DATA*/", blob).replace("/*JS*/", js)


# A font is in use when text set in it measures differently from the same text in two fallbacks.
_FONT_CHECK = """(font) => {
  const probe = "The quick brown fox, 0123456789 · ARTICLES";
  const c = document.createElement("canvas").getContext("2d");
  const width = (family) => { c.font = `40px ${family}`; return c.measureText(probe).width; };
  return width(`"${font}", monospace`) !== width("monospace") && width(`"${font}", serif`) !== width("serif");
}"""


def open_scene(
    browser: Any, scene: str, data: dict[str, Any] | None, size: tuple[int, int], *, font: str | None = FONT
):
    """A page with the scene loaded, its fonts ready, and the typeface checked. Returns (page, frames)."""
    page = browser.new_page(viewport={"width": size[0], "height": size[1]}, device_scale_factor=1)
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.set_content(page_html(scene, data))
    page.evaluate("document.fonts.ready.then(() => true)")
    if errors:
        page.close()
        raise StoryError(f"motion scene {scene}: {errors[0]}")
    if font and not page.evaluate(_FONT_CHECK, font):
        page.close()
        raise StoryError(
            f"{font} isn't installed here, so the film would fall back to another typeface; render on the Mac"
        )
    frames = int(page.evaluate("window.demo.frames"))
    if frames <= 0:
        page.close()
        raise StoryError(f"motion scene {scene} has no frames")
    page.errors = errors
    return page, frames


def frame_png(page: Any, n: int) -> bytes:
    page.evaluate("n => window.demo.render(n)", n)
    if page.errors:
        raise StoryError(f"frame {n}: {page.errors[0]}")
    return page.screenshot(type="png", animations="disabled", caret="hide")


def stills(
    browser: Any, scene: str, data: dict[str, Any] | None, numbers: list[int], out: Path, **kw: Any
) -> list[Path]:
    """PNGs of chosen frames, for review."""
    out.mkdir(parents=True, exist_ok=True)
    page, frames = open_scene(browser, scene, data, kw.pop("size", (1920, 1080)), **kw)
    paths = []
    try:
        for n in numbers:
            path = out / f"{scene}-{min(n, frames - 1):05d}.png"
            path.write_bytes(frame_png(page, min(n, frames - 1)))
            paths.append(path)
    finally:
        page.close()
    return paths


def render(
    browser: Any,
    scene: str,
    data: dict[str, Any] | None,
    out: Path,
    *,
    fps: int = 30,
    size: tuple[int, int] = (1920, 1080),
    font: str | None = FONT,
) -> tuple[Path, int]:
    """Every frame of the scene into an H.264 MP4 at a constant frame rate. Returns (path, frames)."""
    page, frames = open_scene(browser, scene, data, size, font=font)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [ffmpeg(), "-y", "-hide_banner", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(fps),
           "-c:v", "png", "-i", "-", "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "18",
           "-pix_fmt", "yuv420p", "-r", str(fps), "-movflags", "+faststart", str(out)]  # fmt: skip
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        for n in range(frames):
            proc.stdin.write(frame_png(page, n))
        proc.stdin.close()
        err = proc.stderr.read().decode(errors="replace")
        if proc.wait() != 0:
            raise StoryError(f"ffmpeg failed: {err.strip()[-500:]}")
    except BaseException:
        proc.kill()
        raise
    finally:
        page.close()
    return out, frames
