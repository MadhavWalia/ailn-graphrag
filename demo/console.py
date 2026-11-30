"""The console scenes (LDR-0065): Playwright drives the real console, step by step.

Each storyboard step of a console scene has an action here, keyed by its id. A ``Director`` moves
a visible cursor, clicks, types and holds at fixed speeds, and notes when each step starts, so
captions can be laid over the clip later. ``speed=0`` is the dry run: no holds, no glide, no
typing delay (the tests run every scene that way).

Determinism: a seeded ``Math.random`` and reduced motion (the graph lays itself out the same way,
synchronously), a fixed viewport, fixed holds, and the answer replayed from a capture. The merge
scene is undone through the API afterwards, and the entity and relation counts are checked.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from demo.local import Local
from demo.scout import HEADERS, _get
from demo.story import HERE, Scene, Step, Story, StoryError

OUT = HERE / "out"
ANSWER = OUT / "answer.json"
CLIPS = OUT / "clips"
INIT = HERE / "page_init.js"
SEED = 20261130
GLIDE_MS = 700  # the cursor's move to a target
CLICK_MS = 350
TYPE_MS = 55  # a character
SETTLE_MS = 400  # after a page loads or a panel opens, before the next move


@dataclass
class Timeline:
    """When each step started and ended, in seconds since the clip began."""

    scene: str
    steps: list[dict[str, Any]] = field(default_factory=list)
    video: str | None = None
    ready: float | None = None  # when the first page had loaded: the clip starts there


class Director:
    def __init__(self, page: Any, cfg: Local, speed: float, timeline: Timeline, shots: Path | None = None) -> None:
        self.page, self.cfg, self.speed, self.timeline, self.shots = page, cfg, speed, timeline, shots
        self.t0 = time.monotonic()
        self.client: httpx.Client | None = None
        self.before: tuple[int, int] | None = None  # the graph's counts before the merge scene
        self.merged = False

    @property
    def base(self) -> str:
        return self.cfg.server.rstrip("/")

    def ms(self, n: float) -> int:
        return int(n * self.speed)

    def pause(self, ms: float) -> None:
        if self.speed:
            self.page.wait_for_timeout(self.ms(ms))

    @contextmanager
    def step(self, step: Step) -> Iterator[None]:
        start = time.monotonic() - self.t0
        yield
        if self.speed:
            self.page.wait_for_timeout(int(step.seconds * 1000 * self.speed))
        if self.shots:
            self.shots.mkdir(parents=True, exist_ok=True)
            self.page.screenshot(path=self.shots / f"{self.timeline.scene}-{step.id}.png")
        self.timeline.steps.append(
            {
                "id": step.id,
                "caption": step.caption,
                "start": round(start, 3),
                "end": round(time.monotonic() - self.t0, 3),
            }
        )

    def goto(self, path: str) -> None:
        self.page.goto(self.base + path)
        self.page.wait_for_load_state("networkidle")
        if self.timeline.ready is None:
            self.timeline.ready = round(time.monotonic() - self.t0, 3)
        self.pause(SETTLE_MS)

    def to(self, locator: Any) -> tuple[float, float]:
        """Scroll the target into the middle of the view if it isn't, then glide the cursor to it."""
        locator.wait_for(state="visible")
        box = locator.bounding_box()
        view = self.page.viewport_size
        if box["y"] < 80 or box["y"] + box["height"] > view["height"] - 40:
            top = self.page.evaluate("window.scrollY") + box["y"] - view["height"] * 0.35
            self.scroll(max(0, top))
            box = locator.bounding_box()
        # The drawn pointer rests at the target's lower-left corner, so its arrow sits below the
        # words rather than over them; the real pointer goes to the middle, where clicks land.
        tip = box["x"] + min(12, box["width"] / 4), box["y"] + box["height"] * 0.8
        self.page.evaluate("([x, y, ms]) => window.__demoCursor.move(x, y, ms)", [*tip, self.ms(GLIDE_MS)])
        x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
        self.page.mouse.move(x, y)
        return x, y

    def park(self) -> None:
        """After a click opens a new page, the pointer glides to the bottom-right corner, off the content."""
        view = self.page.viewport_size
        self.page.evaluate(
            "([x, y, ms]) => window.__demoCursor.move(x, y, ms)",
            [view["width"] - 70, view["height"] - 70, self.ms(GLIDE_MS)],
        )

    def scroll(self, top: float) -> None:
        """A smooth scroll of fixed length (reduced motion makes the browser's own one instant)."""
        self.page.evaluate(
            """([top, ms]) => new Promise((done) => {
                 const from = window.scrollY, t0 = performance.now();
                 if (!ms) { window.scrollTo(0, top); return done(); }
                 const tick = (now) => {
                   const k = Math.min(1, (now - t0) / ms), e = k < .5 ? 2 * k * k : 1 - (-2 * k + 2) ** 2 / 2;
                   window.scrollTo(0, from + (top - from) * e);
                   k < 1 ? requestAnimationFrame(tick) : done();
                 };
                 requestAnimationFrame(tick);
               })""",
            [top, self.ms(800)],
        )

    def click(self, locator: Any) -> None:
        self.to(locator)
        self.page.evaluate("ms => window.__demoCursor.click(ms)", self.ms(CLICK_MS))  # pulses at the drawn tip
        locator.click()
        self.pause(SETTLE_MS)

    def type(self, locator: Any, text: str) -> None:
        self.click(locator)
        locator.press_sequentially(text, delay=self.ms(TYPE_MS))
        self.pause(SETTLE_MS)


# --- the scenes: one action per storyboard step --------------------------------------------------


def _documents_list(d: Director) -> None:
    d.goto(f"/stores/{d.cfg.store}/documents")
    d.page.locator("#doc-results").wait_for()


def _documents_open(d: Director) -> None:
    title = _get(d.client, f"/stores/{d.cfg.store}/documents/{d.cfg.article}")["info"].get("title") or ""
    words = " ".join(title.split()[:4]) or d.cfg.article
    d.type(d.page.locator("#doc-search"), words)
    link = d.page.locator(f'#doc-results a[href$="/documents/{d.cfg.article}"]').first
    link.wait_for()
    with d.page.expect_navigation():
        d.click(link)
    d.page.locator(".tracker").wait_for()
    d.park()


def _documents_passages(d: Director) -> None:
    fold = d.page.locator("details.fold.group", has_text="Chunks")
    d.click(fold.locator("summary").first)
    first = fold.locator("details.chunk-fold").first
    first.wait_for()
    d.click(first.locator("summary"))
    first.locator(".chunk-text").wait_for()


def _graph_search(d: Director) -> None:
    d.goto(f"/stores/{d.cfg.store}/graph")
    # Depth 1, with the page's own stepper: the term and what it links to directly, so a hub doesn't
    # open as a crowd of hundreds behind a "not all shown" notice.
    depth = d.page.locator("#graph-depth")
    for _ in range(5):
        if (depth.input_value() or "1").strip() == "1":
            break
        d.click(d.page.get_by_role("button", name="Decrease depth"))
    d.type(d.page.locator("#graph-label"), d.cfg.graph_search)
    option = d.page.locator(f'#graph-suggest li[data-value="{d.cfg.graph_search}"]')
    with d.page.expect_navigation():
        d.click(option)


def _graph_neighbours(d: Director) -> None:
    d.page.locator("#graph-canvas canvas").first.wait_for()
    d.page.wait_for_load_state("networkidle")
    d.to(d.page.locator("#graph-canvas"))


def _graph_open(d: Director) -> None:
    d.type(d.page.locator("#graph-find"), d.cfg.graph_open)
    d.page.keyboard.press("Enter")
    panel = d.page.locator("#graph-panel")
    panel.locator(".panel-name", has_text=d.cfg.graph_open).wait_for()
    d.pause(SETTLE_MS)
    # Overview is open already; Relations shows what it links to. (Documents can list hundreds.)
    d.click(panel.locator("[data-fold=relations] > summary"))


def _merge_pick(d: Director) -> None:
    d.before = _counts(d)
    d.goto(f"/stores/{d.cfg.store}/graph/merges")
    for name in d.cfg.merge_names:
        d.type(d.page.locator("#merge-add"), name)
        option = d.page.locator(f'#merge-suggest li[data-value="{name}"]')
        with d.page.expect_navigation():
            d.click(option)
    d.to(d.page.locator(".merge-chips"))


def _merge_review(d: Director) -> None:
    link = d.page.locator(".merge-pick a.cta")
    with d.page.expect_navigation():
        d.click(link)
    d.click(d.page.locator(f'label.radio:has(input[value="{d.cfg.merge_keep}"])'))


def _merge_merged(d: Director) -> None:
    with d.page.expect_navigation():
        d.click(d.page.get_by_role("button", name="Merge Into the Chosen Name"))
    d.page.locator(".merge-log tbody tr").first.wait_for()
    d.park()
    d.merged = True


def _ask_question(d: Director) -> None:
    d.goto(f"/stores/{d.cfg.store}/query")
    d.type(d.page.locator("#q-question"), d.cfg.question)
    d.click(d.page.locator("button[data-ask]"))


def _ask_answer(d: Director) -> None:
    d.page.locator("[data-answer-card]:not([hidden])").first.wait_for(timeout=300_000)


def _ask_sources(d: Director) -> None:
    d.page.locator(".answer-meta").first.wait_for(timeout=300_000)  # the answer is done
    refs = d.page.locator(".refs").last
    if refs.count():
        a = refs.locator(f'a[href$="/documents/{d.cfg.article}"]')
        d.to(a.first if a.count() else refs)
    else:
        d.to(d.page.locator(".answer-meta").last)


ACTIONS: dict[str, dict[str, Callable[[Director], None]]] = {
    "documents": {"list": _documents_list, "open-article": _documents_open, "passages": _documents_passages},
    "graph": {"search": _graph_search, "neighbours": _graph_neighbours, "open-node": _graph_open},
    "duplicates": {"pick": _merge_pick, "review": _merge_review, "merged": _merge_merged},
    "ask": {"question": _ask_question, "answer": _ask_answer, "sources": _ask_sources},
}


def check(story: Story) -> None:
    """Every console scene in the storyboard has an action for each of its steps, and no more."""
    for scene in story.scenes:
        if scene.kind != "console":
            continue
        actions = ACTIONS.get(scene.id)
        if actions is None:
            raise StoryError(f"no console scene {scene.id!r} in demo/console.py")
        if [s.id for s in scene.steps] != list(actions):
            raise StoryError(
                f"scene {scene.id}: the storyboard's steps {[s.id for s in scene.steps]} != {list(actions)}"
            )


# --- the merge, undone --------------------------------------------------------------------------


def _counts(d: Director) -> tuple[int, int]:
    s = _get(d.client, f"/stores/{d.cfg.store}/graph/summary")
    return int(s["entities"]), int(s["relations"])


def undo_merge(d: Director) -> None:
    """Undo the merge the scene made, and check the graph is back to its counts before it."""
    latest = _get(d.client, f"/stores/{d.cfg.store}/merges", limit=1)
    rows = latest if isinstance(latest, list) else latest.get("merges", [])
    if not rows or rows[0]["target"] != d.cfg.merge_keep or rows[0].get("undone_at"):
        raise StoryError("the demo's merge isn't the latest merge: undo it in Merges by hand")
    r = d.client.post(f"/stores/{d.cfg.store}/merges/{rows[0]['merge_id']}/undo")
    if r.status_code >= 400:
        raise StoryError(f"undoing the demo's merge failed: {r.status_code}; undo it in Merges by hand")
    after = _counts(d)
    if after != d.before:
        raise StoryError(f"after the undo the graph has {after} (entities, relations), not {d.before}")


# --- running a scene ----------------------------------------------------------------------------


def _init(answer: dict[str, Any]) -> str:
    js = INIT.read_text(encoding="utf-8")
    marker = '/*CONFIG*/ { seed: 1, answer: { mode: "live" } }'
    if marker not in js:
        raise StoryError("page_init.js lost its CONFIG marker")
    return js.replace(marker, json.dumps({"seed": SEED, "answer": answer}))


def answer_config(mode: str, path: Path = ANSWER) -> dict[str, Any]:
    if mode != "replay":
        return {"mode": mode}
    if not path.exists():
        raise StoryError(f"{path} doesn't exist: run `python -m demo capture` first")
    return {"mode": "replay", **json.loads(path.read_text(encoding="utf-8"))}


def run_scene(
    browser: Any,
    story: Story,
    scene: Scene,
    cfg: Local,
    *,
    speed: float = 1.0,
    answer: str = "replay",
    video_dir: Path | None = None,
    answer_file: Path = ANSWER,
    shots: Path | None = None,
) -> tuple[Timeline, dict[str, Any] | None]:
    """Play one console scene in a fresh browser context; with ``video_dir``, record it.
    Returns its timeline and, when ``answer`` is "capture", the captured answer stream."""
    width, height = story.page
    options: dict[str, Any] = {
        "viewport": {"width": width, "height": height},
        "color_scheme": story.theme,
        "reduced_motion": "reduce",
        "device_scale_factor": 1,
    }
    if video_dir:
        options |= {"record_video_dir": str(video_dir), "record_video_size": {"width": width, "height": height}}
    context = browser.new_context(**options)
    context.add_init_script(_init(answer_config(answer, answer_file) if scene.id == "ask" else {"mode": "live"}))
    page = context.new_page()
    page.set_default_timeout(60_000)
    timeline = Timeline(scene.id)
    d = Director(page, cfg, speed, timeline, shots)
    d.client = httpx.Client(base_url=cfg.api, headers=HEADERS, timeout=120)
    captured = None
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        for step in scene.steps:
            with d.step(step):
                ACTIONS[scene.id][step.id](d)
        if answer == "capture" and scene.id == "ask":
            page.wait_for_function("window.__demoAnswer && window.__demoAnswer.done", timeout=300_000)
            captured = page.evaluate("({ turn: window.__demoAnswer.turn, events: window.__demoAnswer.events })")
    finally:
        try:
            if d.merged:
                undo_merge(d)
        finally:
            d.client.close()
            video = page.video
            context.close()
            if video:
                timeline.video = str(video.path())
    if errors:
        raise StoryError(f"scene {scene.id}: the page failed: {errors[0]}")
    return timeline, captured


def save_answer(captured: dict[str, Any], cfg: Local, *, require_article: bool = True, path: Path = ANSWER) -> Path:
    """Keep the captured stream; refuse it when article A isn't among the answer's cited sources."""
    if not captured or not captured.get("events"):
        raise StoryError("no answer was captured")
    if any(e["name"] == "problem" for e in captured["events"]):
        raise StoryError("the answer ended with a problem: check the gateway, then capture again")
    done = next((e["data"] for e in captured["events"] if e["name"] == "done"), "")
    if require_article and f"/documents/{cfg.article}" not in done:
        raise StoryError("article A isn't among the answer's sources: pick another article or question, then capture")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(captured, ensure_ascii=False), encoding="utf-8")
    return path


def capture_answer(browser: Any, story: Story, cfg: Local, path: Path = ANSWER) -> Path:
    """Ask the question once in the real console, at top speed, and keep the answer's stream."""
    _, captured = run_scene(browser, story, story.scene("ask"), cfg, speed=0, answer="capture")
    return save_answer(captured or {}, cfg, path=path)


def record(
    browser: Any,
    story: Story,
    cfg: Local,
    scenes: list[str] | None = None,
    *,
    speed: float = 1.0,
    shots: bool = False,
) -> list[Timeline]:
    """Record the console scenes into demo/out/clips: a .webm and a timeline .json each (and,
    with ``shots``, a screenshot at the end of every step, for review)."""
    check(story)
    CLIPS.mkdir(parents=True, exist_ok=True)
    done = []
    for scene in story.scenes:
        if scene.kind != "console" or (scenes and scene.id not in scenes):
            continue
        timeline, _ = run_scene(
            browser, story, scene, cfg, speed=speed, video_dir=CLIPS / "raw", shots=CLIPS if shots else None
        )
        clip = CLIPS / f"{scene.id}.webm"
        Path(timeline.video).replace(clip)
        timeline.video = str(clip)
        (CLIPS / f"{scene.id}.json").write_text(json.dumps(timeline.__dict__, indent=1), encoding="utf-8")
        done.append(timeline)
    return done
