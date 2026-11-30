// The film's timeline (LDR-0066): every value is a pure function of the frame number, so frame n
// draws the same picture every time, on any machine, at any render speed. No clocks, no
// requestAnimationFrame, no CSS transitions, no randomness.
(() => {
  const FPS = 30;
  const clamp = (v, lo = 0, hi = 1) => Math.min(hi, Math.max(lo, v));
  const lerp = (a, b, t) => a + (b - a) * t;

  // A cubic-bezier easing, solved numerically (Newton, then bisection): the same curves as CSS.
  function bezier(x1, y1, x2, y2) {
    const cx = 3 * x1, bx = 3 * (x2 - x1) - cx, ax = 1 - cx - bx;
    const cy = 3 * y1, by = 3 * (y2 - y1) - cy, ay = 1 - cy - by;
    const sx = (t) => ((ax * t + bx) * t + cx) * t;
    const sy = (t) => ((ay * t + by) * t + cy) * t;
    const dx = (t) => (3 * ax * t + 2 * bx) * t + cx;
    return (x) => {
      if (x <= 0) return 0;
      if (x >= 1) return 1;
      let t = x;
      for (let i = 0; i < 8; i++) {
        const e = sx(t) - x, d = dx(t);
        if (Math.abs(e) < 1e-7) return sy(t);
        if (Math.abs(d) < 1e-7) break;
        t -= e / d;
      }
      let lo = 0, hi = 1;
      t = x;
      for (let i = 0; i < 40; i++) {
        const v = sx(t);
        if (Math.abs(v - x) < 1e-7) break;
        if (v < x) lo = t; else hi = t;
        t = (lo + hi) / 2;
      }
      return sy(t);
    };
  }

  // Three easings for the whole film (the user's plan: few style rules).
  const ease = {
    linear: (t) => t,
    enter: bezier(0.2, 0.7, 0.2, 1), // things arriving: quick, then settling
    move: bezier(0.45, 0.05, 0.25, 1), // things moving from one place to another
    exit: bezier(0.4, 0, 1, 1), // things leaving: gentle start, quick end
  };

  const s = (seconds) => Math.round(seconds * FPS); // seconds to frames

  // Progress of a tween that starts at `start` and lasts `dur` frames: 0 before, 1 after.
  const p = (frame, start, dur, curve = "move") => {
    if (dur <= 0) return frame >= start ? 1 : 0;
    return (ease[curve] || ease.move)(clamp((frame - start) / dur));
  };

  // A value between `from` and `to` (numbers, or arrays of numbers) over [start, start + dur).
  const tween = (frame, start, dur, from, to, curve = "move") => {
    const t = p(frame, start, dur, curve);
    return Array.isArray(from) ? from.map((a, i) => lerp(a, to[i], t)) : lerp(from, to, t);
  };

  // Keyframes: [[frame, value, curve-into-it], ...], sorted; held before the first and after the last.
  const keys = (frame, list) => {
    if (frame <= list[0][0]) return list[0][1];
    for (let i = 1; i < list.length; i++) {
      const [f1, v1, c] = list[i], [f0, v0] = list[i - 1];
      if (frame < f1) return tween(frame, f0, f1 - f0, v0, v1, c || "move");
    }
    return list[list.length - 1][1];
  };

  // An element in and out: opacity and a short rise, by frame.
  const appear = (frame, start, dur = s(0.5), out = null, outDur = s(0.4)) => {
    const inT = p(frame, start, dur, "enter");
    const outT = out === null ? 0 : p(frame, out, outDur, "exit");
    return { opacity: inT * (1 - outT), y: (1 - inT) * 16 - outT * 8 };
  };

  // Draw a stroke from 0 to its full length: the dash pattern for progress t.
  const draw = (length, t) => ({ dasharray: `${length} ${length}`, dashoffset: length * (1 - clamp(t)) });

  // The frame a staggered item starts at.
  const stagger = (start, i, gap = s(0.12)) => start + i * gap;

  window.motion = { FPS, clamp, lerp, bezier, ease, s, p, tween, keys, appear, draw, stagger };
})();
