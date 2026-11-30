"""`python -m demo check`: find text that doesn't show properly in the motion scenes (LDR-0066).

Every motion scene is drawn with the real capture at a frame every `every` seconds. On each, every
visible piece of text is measured, and these are reported, with a still of each (a red box marks
the text, an orange one what it collides with):

- **off frame**: text running past the frame's edge;
- **in caption band**: text below 940 px in a scene with a caption bar;
- **overlap**: two pieces of text over each other (more than 6 % of the smaller);
- **covers a dot**: text over a dot on a map;
- **cut off**: text clipped by its box (a passage cut to two lines on purpose is listed as such).

The check measures with the fonts installed where it runs: run it on the Mac for BentonSans.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from demo.story import HERE, Story

OUT = HERE / "out" / "check"

# Measures one frame. Text: elements whose own text nodes say something, and SVG <text>. Visible:
# opacity (with every ancestor's) over 0.25 and not hidden.
_MEASURE = """([band, bar]) => {
  const seen = (e) => {
    let o = 1;
    for (let n = e; n && n.nodeType === 1; n = n.parentElement) {
      const cs = getComputedStyle(n);
      if (cs.visibility === "hidden" || cs.display === "none") return 0;
      o *= parseFloat(cs.opacity);
    }
    return o;
  };
  const texts = [];
  const all = document.querySelectorAll(".m-stage *");
  for (const e of all) {
    const own = [...e.childNodes].filter((n) => n.nodeType === 3 && n.textContent.trim()).map((n) => n.textContent.trim()).join(" ");
    const isSvgText = e.tagName === "text" || e.tagName === "tspan";
    if (!own && !(isSvgText && e.textContent.trim() && e.tagName === "text")) continue;
    if (e.tagName === "tspan") continue;
    const o = seen(e);
    if (o < 0.25) continue;
    const r = e.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) continue;
    let clipped = false, clamp = false;
    if (!isSvgText) {
      const cs = getComputedStyle(e);
      // A line clamp or an ellipsis cuts text on purpose (it shows "…").
      clamp = (cs.webkitLineClamp && cs.webkitLineClamp !== "none") || cs.textOverflow === "ellipsis";
      clipped = (cs.overflow !== "visible" || clamp) && (e.scrollHeight > e.clientHeight + 2 || e.scrollWidth > e.clientWidth + 2);
    }
    texts.push({ text: (own || e.textContent).trim().slice(0, 80), x: r.left, y: r.top, w: r.width, h: r.height, clipped, clamp, svg: isSvgText });
  }
  const dots = [...document.querySelectorAll(".m-stage circle")].filter((c) => seen(c) > 0.25 && parseFloat(c.getAttribute("r") || 0) >= 6)
    .map((c) => { const r = c.getBoundingClientRect(); return { x: r.left, y: r.top, w: r.width, h: r.height }; });
  const issues = [];
  const area = (a) => a.w * a.h;
  const inter = (a, b) => Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) * Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
  for (const t of texts) {
    if (t.x < -1 || t.y < -1 || t.x + t.w > 1921 || t.y + t.h > 1081) issues.push({ kind: "off frame", a: t });
    if (bar && t.y + t.h > band + 1) issues.push({ kind: "in caption band", a: t });
    if (t.clipped) issues.push({ kind: t.clamp ? "cut to its lines (on purpose)" : "cut off", a: t });
  }
  for (let i = 0; i < texts.length; i++) for (let j = i + 1; j < texts.length; j++) {
    const a = texts[i], b = texts[j];
    // A box inside another (a label in its card) isn't an overlap; text over text is.
    const k = inter(a, b);
    const contains = (p, q) => p.x <= q.x + 1 && p.y <= q.y + 1 && p.x + p.w >= q.x + q.w - 1 && p.y + p.h >= q.y + q.h - 1;
    if (k > 0.06 * Math.min(area(a), area(b)) && !contains(a, b) && !contains(b, a)) issues.push({ kind: "overlap", a, b });
  }
  for (const t of texts.filter((t) => t.svg)) for (const d of dots) {
    if (inter(t, d) > 0.3 * area(d)) issues.push({ kind: "covers a dot", a: t, b: d });
  }
  return issues;
}"""

_MARK = """(boxes) => {
  document.querySelectorAll(".check-box").forEach((n) => n.remove());
  for (const [b, colour] of boxes) {
    const d = document.createElement("div");
    d.className = "check-box";
    d.style.cssText = `position:fixed;left:${b.x - 3}px;top:${b.y - 3}px;width:${b.w + 6}px;height:${b.h + 6}px;border:3px solid ${colour};z-index:99999;pointer-events:none`;
    document.body.append(d);
  }
}"""


BRIEF = 1.0  # seconds: an issue seen for less is a moment in motion (things passing), listed apart


@dataclass
class Issue:
    scene: str
    frame: int
    kind: str
    text: str
    other: str
    still: Path | None = None
    seconds: float = 0.0  # how long it lasts, as sampled

    @property
    def brief(self) -> bool:
        return self.seconds < BRIEF

    def line(self) -> str:
        at = f"{self.frame / 30:5.1f} s"
        with_ = f'  ↔ "{self.other}"' if self.other else ""
        return f'{self.scene:<13}{at} for {self.seconds:4.1f} s  {self.kind:<30}"{self.text[:60]}"{with_[:70]}'


def check(
    browser: Any,
    story: Story,
    data_for: Any,
    scenes: Iterable[str] | None = None,
    *,
    every: float = 0.5,
    out: Path = OUT,
    font: str | None = None,
) -> list[Issue]:
    """Measure the motion scenes; each distinct issue once, at its first frame, with a still.
    ``data_for(scene)`` gives a scene's page data (film.scene_data)."""
    from demo import frames

    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.png"):
        old.unlink()
    found: list[Issue] = []
    for scene in story.scenes:
        if scene.kind != "motion" or (scenes and scene.id not in scenes):
            continue
        page, n = frames.open_scene(browser, scene.id, data_for(scene), story.size, font=font)
        band = story.size[1] - story.caption_bar
        keys: dict[tuple[str, str, str], Issue] = {}
        step = max(1, round(every * story.fps))
        try:
            for f in range(0, n, step):
                page.evaluate("f => window.demo.render(f)", f)
                for raw in page.evaluate(_MEASURE, [band, scene.captions]):
                    a, b = raw["a"], raw.get("b")
                    other = b.get("text", "a dot") if b else ""
                    key = (raw["kind"], a["text"], other)
                    if key in keys:
                        keys[key].seconds += step / story.fps
                        continue
                    issue = Issue(scene.id, f, raw["kind"], a["text"], other, seconds=step / story.fps)
                    keys[key] = issue
                    if not raw["kind"].endswith("(on purpose)"):
                        page.evaluate(_MARK, [[a, "#E00"]] + ([[b, "#F80"]] if b else []))
                        issue.still = out / f"{scene.id}-{f:05d}-{len(found):03d}.png"
                        issue.still.write_bytes(page.screenshot(type="png"))
                        page.evaluate(_MARK, [])
                    found.append(issue)
        finally:
            page.close()
    return found


def problems(issues: list[Issue]) -> list[Issue]:
    """The issues that need fixing: lasting ones, not cut on purpose."""
    return [i for i in issues if not i.kind.endswith("(on purpose)") and not i.brief]


def report(issues: list[Issue]) -> str:
    real = problems(issues)
    brief = [i for i in issues if not i.kind.endswith("(on purpose)") and i.brief]
    meant = [i for i in issues if i.kind.endswith("(on purpose)")]
    lines = [f"{len(real)} problem(s); {len(brief)} brief, in motion; {len(meant)} cut on purpose."]
    lines += [i.line() + (f"\n{'':>21}{i.still}" if i.still else "") for i in real]
    for title, group in (("Brief (under 1 s, while things move):", brief), ("Cut on purpose:", meant)):
        if group:
            lines.append(title)
            lines += ["  " + i.line() for i in group]
    return "\n".join(lines)
