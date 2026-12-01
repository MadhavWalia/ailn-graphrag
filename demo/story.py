"""The storyboard: load it, check it, and time it (LDR-0065).

A step holds for its ``hold`` or its caption's reading time, whichever is longer. Reading time is
2.5 words a second and never under 3 s, a pace for viewers who are reading, not skimming.
"""

from __future__ import annotations

import re
import string
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).parent
STORYBOARD = HERE / "storyboard.yml"
KINDS = {"motion", "console"}  # LDR-0066: frame-rendered scenes, and the real console
PLACEHOLDERS = {"title", "tagline", "uses", "documents", "entities", "relations"}
WORDS_PER_SECOND = 2.5
MIN_HOLD = 3.0


class StoryError(ValueError):
    """The storyboard or the local file is wrong; the message says where."""


@dataclass(frozen=True)
class Step:
    id: str
    caption: str
    hold: float

    @property
    def reading(self) -> float:
        """Seconds to read the caption at a comfortable pace."""
        words = len(re.findall(r"\S+", self.caption))
        return max(MIN_HOLD, words / WORDS_PER_SECOND)

    @property
    def seconds(self) -> float:
        return max(self.hold, self.reading)


@dataclass(frozen=True)
class Scene:
    id: str
    kind: str
    steps: tuple[Step, ...]
    captions: bool = True  # False: the scene draws its words itself (title, recap); no caption bar
    continues: bool = False  # starts on the last frame of the scene before it: no fade at that join

    @property
    def seconds(self) -> float:
        # A motion scene's beats are timed in its animation, so they hold exactly; a console step
        # holds for its caption's reading time when that is longer.
        return sum(s.hold if self.kind == "motion" else s.seconds for s in self.steps)

    def starts(self) -> list[tuple[Step, float, float]]:
        """Each beat of a motion scene with its start and end in seconds."""
        out, at = [], 0.0
        for s in self.steps:
            out.append((s, at, at + s.hold))
            at += s.hold
        return out


@dataclass(frozen=True)
class Story:
    size: tuple[int, int]
    caption_bar: int
    theme: str
    fps: int
    defaults: dict[str, Any]
    scenes: tuple[Scene, ...] = field(default_factory=tuple)

    @property
    def seconds(self) -> float:
        return sum(s.seconds for s in self.scenes)

    @property
    def page(self) -> tuple[int, int]:
        """The browser viewport: the frame less the caption bar."""
        return self.size[0], self.size[1] - self.caption_bar

    def scene(self, scene_id: str) -> Scene:
        for s in self.scenes:
            if s.id == scene_id:
                return s
        raise StoryError(f"no scene {scene_id!r} in the storyboard")


def _fields(text: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


def load(path: Path = STORYBOARD) -> Story:
    """Read and check the storyboard: unique ids, known kinds, known placeholders, positive holds."""
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    video = raw.get("video") or {}
    size = tuple(video.get("size") or (1920, 1080))
    bar = int(video.get("caption_bar", 140))
    if len(size) != 2 or not 0 < bar < size[1]:
        raise StoryError("video.size must be [width, height], with caption_bar inside the height")
    scenes: list[Scene] = []
    seen: set[str] = set()
    for i, s in enumerate(raw.get("scenes") or []):
        sid, kind = s.get("id"), s.get("kind")
        where = f"scene {i + 1} ({sid or 'no id'})"
        if not sid or sid in seen:
            raise StoryError(f"{where}: every scene needs its own id")
        if kind not in KINDS:
            raise StoryError(f"{where}: kind must be one of {', '.join(sorted(KINDS))}")
        seen.add(sid)
        steps: list[Step] = []
        step_ids: set[str] = set()
        for j, t in enumerate(s.get("steps") or []):
            at = f"{where}, step {j + 1} ({t.get('id') or 'no id'})"
            tid, caption, hold = t.get("id"), str(t.get("caption") or "").strip(), t.get("hold", 0)
            if not tid or tid in step_ids:
                raise StoryError(f"{at}: every step in a scene needs its own id")
            if not caption:
                raise StoryError(f"{at}: a caption is required")
            unknown = _fields(caption) - PLACEHOLDERS
            if unknown:
                raise StoryError(f"{at}: unknown placeholder {{{min(unknown)}}}")
            if not isinstance(hold, int | float) or hold <= 0:
                raise StoryError(f"{at}: hold must be a positive number of seconds")
            step = Step(tid, caption, float(hold))
            if kind == "motion" and s.get("captions", True) and step.reading > step.hold:
                raise StoryError(f"{at}: the caption needs {step.reading:.1f} s to read but its beat lasts {hold} s")
            step_ids.add(tid)
            steps.append(step)
        if not steps:
            raise StoryError(f"{where}: a scene needs at least one step")
        continues = bool(s.get("continues", False))
        if continues and (not scenes or kind != "motion" or scenes[-1].kind != "motion"):
            raise StoryError(f"{where}: only a motion scene after a motion scene can continue it")
        scenes.append(Scene(sid, kind, tuple(steps), bool(s.get("captions", True)), continues))
    if not scenes:
        raise StoryError("the storyboard has no scenes")
    return Story(
        size=(int(size[0]), int(size[1])),
        caption_bar=bar,
        theme=str(video.get("theme", "light")),
        fps=int(video.get("fps", 30)),
        defaults=dict(raw.get("defaults") or {}),
        scenes=tuple(scenes),
    )


def clock(seconds: float) -> str:
    m, s = divmod(round(seconds), 60)
    return f"{m}:{s:02d}"


def plan_text(story: Story) -> str:
    """The scenes and steps with their times, and the total: what `python -m demo plan` prints."""
    lines: list[str] = []
    at = 0.0
    for scene in story.scenes:
        lines.append(f"{clock(at):>5}  {scene.id} ({scene.kind}, {scene.seconds:.0f} s)")
        for step in scene.steps:
            secs = step.hold if scene.kind == "motion" else step.seconds
            stretched = "  (reading time)" if scene.kind != "motion" and step.reading > step.hold else ""
            shown = step.caption if scene.captions else f"[drawn] {step.caption}"
            lines.append(f"{'':>5}    {step.id:<14}{secs:>5.1f} s  {shown}{stretched}")
            at += secs
    lines.append(f"{clock(at):>5}  end. Total {clock(at)} ({at:.0f} s), before the console's clicks and typing.")
    return "\n".join(lines)
