# Vendored test assets

| File | Package | Version | Source | SHA-256 | Licence |
|---|---|---|---|---|---|
| `axe-core-4.14.0.min.js` | `axe-core` | 4.14.0 | `https://registry.npmjs.org/axe-core/-/axe-core-4.14.0.tgz`, `axe.min.js` | `20c09fe157a8a34a30e241aaa1fcdade657734f08ab379ecfbeb7d45cc46e878` | MPL-2.0 (`axe-core-LICENSE`) |

Used by the browser tests only (`tests/db/test_console_browser.py`, `_axe`); never in the wheel.
Vendored instead of `axe-playwright-python` because the internal index carries only 0.1.1, which
bundles axe-core 4.4.3 (no WCAG 2.2 rules). Update by replacing the file, its name's version, this
table and `AXE` in the test helper.
