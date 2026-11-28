"""The console's measured audit (M3 step 7): on every page at 390 and 1440 px, targets of at least
24 px (WCAG 2.5.8), a visible focus indicator on every focusable element (2.4.7), no sideways
scroll with WCAG 1.4.12 text spacing or with 200 % text (1.4.4). axe and the console checks run in
the other browser tests; this covers what they don't."""

from __future__ import annotations

import time
import uuid

import httpx
import pytest

pytestmark = pytest.mark.browser
H = {"X-AILN-Client": "tests"}

MEASURE = """() => {
  const vis = (e) => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const els = [...document.querySelectorAll('a[href], button, input:not([type=hidden]), select, textarea, summary, [tabindex]:not([tabindex="-1"])')].filter(vis);
  const name = (e) => (e.getAttribute('aria-label') || e.textContent || e.name || e.id || '').trim().slice(0, 40);
  const small24 = [], small44 = [];
  for (const e of els) {
    const r = e.getBoundingClientRect();
    if (e.closest('p, li, dd, td') && e.tagName === 'A' && !e.className.includes('btn')) continue; // inline links: exception
    if (getComputedStyle(e).opacity === '0' && e.closest('label')) continue; // a hidden radio: its label is the target
    if (r.width < 24 || r.height < 24) small24.push(e.tagName + '.' + e.className + ' ' + Math.round(r.width) + 'x' + Math.round(r.height) + ' ' + name(e));
    else if (r.width < 44 || r.height < 44) small44.push(e.tagName + '.' + (e.className||'').toString().slice(0,30) + ' ' + Math.round(r.width) + 'x' + Math.round(r.height) + ' ' + name(e));
  }
  return {small24, small44: [...new Set(small44)].slice(0, 40), count: els.length};
}"""

FOCUS = """async () => {
  const els = [...document.querySelectorAll('a[href], button, input:not([type=hidden]), select, textarea, summary')].filter(e => e.getBoundingClientRect().width > 0 && getComputedStyle(e).visibility !== 'hidden');
  const bad = [];
  for (const e of els.slice(0, 80)) {
    e.focus({preventScroll: true});
    if (document.activeElement !== e) continue;
    const s = getComputedStyle(e);
    const ring = (s.outlineStyle !== 'none' && parseFloat(s.outlineWidth) > 0) || (s.boxShadow && s.boxShadow !== 'none');
    // a visually hidden input shows focus on its label (:has(:focus-visible))
    const label = e.closest('label'); const ls = label ? getComputedStyle(label) : null;
    const labelRing = ls && ls.outlineStyle !== 'none' && parseFloat(ls.outlineWidth) > 0;
    // a borderless field inside a box that rings as a whole (the Query composer, :focus-within)
    let boxRing = false;
    for (let a = e.parentElement, i = 0; a && i < 2 && !boxRing; a = a.parentElement, i++) {
      const as = getComputedStyle(a);
      boxRing = as.outlineStyle !== 'none' && parseFloat(as.outlineWidth) > 0;
    }
    if (!ring && !labelRing && !boxRing) bad.push(e.tagName + '.' + (e.className||'').toString().slice(0,30) + ' ' + (e.name||e.textContent||'').trim().slice(0,30));
  }
  document.activeElement.blur();
  return bad;
}"""


def test_every_page_passes_the_measured_audit(chromium, site):
    s = f"a-{uuid.uuid4().hex[:8]}"
    httpx.post(f"{site}/api/v1/stores", json={"name": s}, headers=H).raise_for_status()
    rid = httpx.post(
        f"{site}/api/v1/stores/{s}/documents/text",
        json={
            "texts": [
                {"source_id": "a", "text": "The CHC handles a Chargeback.", "title": "Disputes"},
                {"source_id": "long", "text": "TOOLONG x"},
            ],
            "redact": "never",
        },
        headers=H,
    ).json()["run_id"]
    while httpx.get(f"{site}/api/v1/runs/{rid}").json()["status"] == "running":
        time.sleep(0.05)
    doc = httpx.get(f"{site}/api/v1/runs/{rid}").json()["documents"][0]["doc_id"]
    pages = [
        "/stores",
        "/stores/new",
        "/stores/import",
        f"/stores/{s}/documents",
        f"/stores/{s}/documents/{doc}",
        f"/stores/{s}/ingest",
        f"/stores/{s}/ingest?mode=text",
        f"/stores/{s}/runs",
        f"/stores/{s}/runs/{rid}",
        f"/stores/{s}/query",
        f"/stores/{s}/overview",
        "/settings",
        f"/stores/{s}/documents/repair",
        f"/stores/{s}/ingest?mode=loader",
        f"/stores/{s}/graph",
        f"/stores/{s}/graph?label=*",
        f"/stores/{s}/graph?label=*&view=table",
        f"/stores/{s}/graph/resolve",
        f"/stores/{s}/graph/merges",
        f"/stores/{s}/graph/aliases",
        f"/stores/{s}/graph/legend",
        "/nope",
    ]
    out = {}
    for width in (390, 1440):
        ctx = chromium.new_context(viewport={"width": width, "height": 900}, bypass_csp=True)
        page = ctx.new_page()
        page.keyboard.press("Tab")
        for p in pages:
            page.goto(site + p)
            m = page.evaluate(MEASURE)
            m["focus_missing"] = page.evaluate(FOCUS)
            # WCAG 1.4.12 text spacing
            page.add_style_tag(
                content="* { line-height: 1.5 !important; letter-spacing: 0.12em !important; word-spacing: 0.16em !important; } p { margin-bottom: 2em !important; }"
            )
            m["spacing_overflow"] = page.evaluate(
                "document.documentElement.scrollWidth > document.documentElement.clientWidth"
            )
            page.goto(site + p)
            page.add_style_tag(content="html { font-size: 200% !important; }")
            m["zoom200_overflow"] = page.evaluate(
                "document.documentElement.scrollWidth > document.documentElement.clientWidth"
            )
            if m["zoom200_overflow"]:
                m["culprits"] = page.evaluate(
                    """() => { const w = document.documentElement.clientWidth; return [...document.querySelectorAll('main *, .rail *')].filter(e => e.getBoundingClientRect().right > w + 1 ).filter(e => ![...e.children].some(c => c.getBoundingClientRect().right > w + 1)).slice(0, 5).map(e => e.tagName + '.' + (e.className||'').toString().slice(0, 30) + ' ' + Math.round(e.getBoundingClientRect().right) + ' ' + (e.textContent||'').trim().slice(0, 30)); }"""
                )
            out[f"{width} {p.replace(s, 'S').replace(doc, 'DOC').replace(rid, 'RUN')}"] = m
        page.context.close()
    problems = {
        k: {
            key: v[key]
            for key in ("small24", "focus_missing", "spacing_overflow", "zoom200_overflow", "culprits")
            if v.get(key)
        }
        for k, v in out.items()
        if v["small24"] or v["focus_missing"] or v["spacing_overflow"] or v["zoom200_overflow"]
    }
    assert problems == {}
