"""Which Chromium to launch (LDR-0066): Playwright's own, or one placed by hand.

On the enterprise Mac, `playwright install chromium` can't download, so Chrome for Testing is
placed by hand under Playwright's cache folder and launched by path (as `cfr-v1/src/chc/scraping`
does). The order:

1. `AILN_CHROMIUM`: a path to the browser's executable;
2. Playwright's own browser, when it is installed;
3. the newest Chrome for Testing (or Chromium) under Playwright's cache folder.

`AILN_CHROMIUM_HEADED=1` shows the window (some managed Macs won't run it headless).
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from demo.story import StoryError

ENV = "AILN_CHROMIUM"
HEADED = "AILN_CHROMIUM_HEADED"


def cache_dirs() -> list[Path]:
    """Where Playwright keeps browsers: its own setting, then the default for this system."""
    if os.environ.get("PLAYWRIGHT_BROWSERS_PATH") not in (None, "", "0"):
        return [Path(os.environ["PLAYWRIGHT_BROWSERS_PATH"])]
    home = Path.home()
    return [home / "Library/Caches/ms-playwright", home / ".cache/ms-playwright", home / "AppData/Local/ms-playwright"]


def placed() -> Path | None:
    """The newest browser placed by hand under Playwright's cache folder, if any."""
    patterns = [
        "chromium-*/chrome-mac*/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing",
        "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
        "chromium-*/chrome-linux*/chrome",
        "chromium-*/chrome-win*/chrome.exe",
    ]
    found = [p for d in cache_dirs() if d.is_dir() for pat in patterns for p in d.glob(pat) if p.is_file()]
    revision = lambda p: int(m.group(1)) if (m := re.search(r"chromium-(\d+)", str(p))) else 0
    return max(found, key=lambda p: (revision(p), str(p)), default=None)


def headed() -> bool:
    return os.environ.get(HEADED, "") not in ("", "0", "false", "no")


def launch(browser_type: Any, *, args: list[str] | None = None, headless: bool | None = None) -> Any:
    """Launch Chromium from wherever it is (see the module's docstring)."""
    options: dict[str, Any] = {"args": args or [], "headless": not headed() if headless is None else headless}
    explicit = os.environ.get(ENV)
    if explicit:
        if not Path(explicit).is_file():
            raise StoryError(f"{ENV}={explicit} isn't a file: point it at the browser's executable")
        return browser_type.launch(executable_path=explicit, **options)
    try:
        return browser_type.launch(**options)
    except Exception as exc:  # Playwright's own browser isn't installed: look for a placed one
        if "executable doesn't exist" not in str(exc).lower():
            raise
        path = placed()
        if path is None:
            raise StoryError(
                f"no Chromium: run `playwright install chromium`, or place Chrome for Testing under "
                f"{cache_dirs()[0]}/chromium-<n>/, or set {ENV} to its executable"
            ) from exc
        return browser_type.launch(executable_path=str(path), **options)
