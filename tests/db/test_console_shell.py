"""The console's shell (M3 step 1): pages, headers, cookies and errors, from the server's side.
The browser scenarios are in ``test_console_browser.py``."""

from __future__ import annotations

import re
import uuid
from html import unescape
from html.parser import HTMLParser

import pytest


class Outline(HTMLParser):
    """Headings in order, labelled controls, ids, and every <script>/<link> URL."""

    def __init__(self) -> None:
        super().__init__()
        self.headings: list[int] = []
        self.ids: list[str] = []
        self.assets: list[str] = []
        self.inline_scripts: list[str] = []
        self.handlers: list[str] = []
        self._in_script = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if re.fullmatch(r"h[1-6]", tag):
            self.headings.append(int(tag[1]))
        if "id" in a:
            self.ids.append(a["id"])
        if tag == "script":
            if a.get("src"):
                self.assets.append(a["src"])
            else:
                self._in_script = True
        if tag == "link" and a.get("href"):
            self.assets.append(a["href"])
        self.handlers += [k for k in a if k.startswith("on")]
        if "style" in a and tag != "svg":
            self.handlers.append(f"style on {tag}")

    def handle_data(self, data):
        if self._in_script and data.strip():
            self.inline_scripts.append(data)

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_script = False


def outline(html: str) -> Outline:
    parser = Outline()
    parser.feed(html)
    return parser


@pytest.fixture
def console(lightrag_db, tmp_path):
    from tests.db.conftest import make_server

    client, _ = make_server(lightrag_db, tmp_path / "home", console_gallery=True)
    with client:
        yield client


def _store(console) -> str:
    name = f"s-{uuid.uuid4().hex[:10]}"
    assert console.post("/api/v1/stores", json={"name": name, "label": "Help center"}).status_code == 201
    return name


def test_stores_page_renders_the_shell(console):
    name = _store(console)
    response = console.get("/stores")
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")
    html = response.text
    page = outline(html)
    assert page.headings[0] == 1 and all(b - a <= 1 for a, b in zip(page.headings, page.headings[1:], strict=False))
    assert len(page.ids) == len(set(page.ids)), "duplicate ids"
    assert not page.handlers, f"inline handlers or styles: {page.handlers}"
    assert "<title>Stores · AILN GraphRAG</title>" in html
    assert 'href="#main"' in html and 'id="main"' in html
    assert f'href="/stores/{name}"' in html and "Help center" in html
    assert 'aria-current="page"' in html  # the Stores area
    # Every asset is local and versioned by its content.
    assert page.assets and all(re.fullmatch(r"/static/[\w./-]+\?v=[0-9a-f]{10}", u) for u in page.assets)


def test_security_headers_and_the_theme_snippet_hash(console):
    import base64
    import hashlib

    response = console.get("/stores")
    csp = response.headers["content-security-policy"]
    assert (
        "default-src 'self'" in csp and "frame-ancestors 'none'" in csp and "'unsafe-inline'" not in csp.split(";")[1]
    )
    (snippet,) = outline(response.text).inline_scripts
    digest = base64.b64encode(hashlib.sha256(snippet.encode()).digest()).decode()
    assert f"'sha256-{digest}'" in csp  # the only inline script, allowed by its hash
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "content-security-policy" not in console.get("/api/v1/health").headers  # the API (and /api/docs) unaffected


def test_csrf_cookie_matches_the_page_token_and_guards_writes(lightrag_db, tmp_path):
    from fastapi.testclient import TestClient

    from tests.db.conftest import make_server

    client, _ = make_server(lightrag_db, tmp_path / "home")
    with TestClient(client.app, base_url=str(client.base_url)) as browser:  # no X-AILN-Client: a browser
        page = browser.get("/stores")
        token = re.search(r'name="csrf-token" content="([^"]+)"', page.text).group(1)
        cookie = page.cookies.get("ailn_csrf")
        assert token and token == cookie
        assert (
            "httponly" in page.headers["set-cookie"].lower() and "samesite=strict" in page.headers["set-cookie"].lower()
        )
        refused = browser.post("/api/v1/stores", json={"name": "x-csrf"})
        assert refused.status_code == 403 and refused.json()["error"]["code"] == "csrf_required"
        made = browser.post(
            "/api/v1/stores", json={"name": f"c-{uuid.uuid4().hex[:8]}"}, headers={"X-CSRF-Token": token}
        )
        assert made.status_code == 201
        again = browser.get("/stores")
        assert "set-cookie" not in again.headers or "ailn_csrf" not in again.headers["set-cookie"]  # kept, not rotated


def test_unknown_pages_and_stores_render_errors_in_the_shell(console):
    missing = console.get("/no/such/page")
    assert (
        missing.status_code == 404
        and "This page doesn't exist." in unescape(missing.text)
        and 'class="rail"' in missing.text
    )
    store = console.get("/stores/no-such-store", follow_redirects=False)
    assert store.status_code == 404 and "We couldn't find that store." in unescape(store.text)
    api = console.get("/api/v1/no-such")
    assert api.status_code == 404 and api.json()["error"]["code"] == "not_found"  # the API keeps JSON


def test_htmx_errors_are_notification_fragments(console):
    response = console.get("/stores/no-such-store", headers={"HX-Request": "true"})
    assert response.status_code == 404
    assert response.headers["hx-retarget"] == "#notices" and response.text.lstrip().startswith('<div class="notice')
    assert 'role="alert"' in response.text and "<html" not in response.text


def test_home_redirects_and_the_store_is_remembered(console):
    assert console.get("/", follow_redirects=False).headers["location"] == "/stores"
    name = _store(console)
    chosen = console.get(f"/stores/{name}", follow_redirects=False)
    assert chosen.status_code == 303 and "ailn_store" in chosen.headers["set-cookie"]
    assert console.get("/", follow_redirects=False).headers["location"] == f"/stores/{name}"
    page = console.get("/stores").text
    assert re.search(rf'<a href="/stores/{name}" aria-current="page">', page)  # the switcher marks it
    assert f"· {name} ·" not in page.split("</title>")[0]  # Stores is not a store page


def test_running_runs_show_in_the_title(console):
    name = _store(console)

    async def mark():
        await console.app.state.rag.registry.pool.execute(
            "INSERT INTO ailn.ingest_run (run_id, store, source, started_by) VALUES ($1, $2, 'test', 'python')",
            f"run_{uuid.uuid4().hex[:8]}",
            name,
        )

    console.portal.call(mark)
    try:
        assert re.search(r"<title>\(\d+ running\) Stores", console.get("/stores").text)
    finally:

        async def done():
            await console.app.state.rag.registry.pool.execute(
                "UPDATE ailn.ingest_run SET status = 'succeeded', finished_at = now() WHERE store = $1", name
            )

        console.portal.call(done)


def test_empty_state_without_stores(lightrag_db, tmp_path, monkeypatch):
    from tests.db.conftest import make_server

    client, rag = make_server(lightrag_db, tmp_path / "home")
    with client:

        async def none():
            return []

        monkeypatch.setattr(rag, "store_summaries", none)
        monkeypatch.setattr(rag, "stores", none)
        page = client.get("/stores").text
    assert '<h2 id="empty-title">No stores yet</h2>' in page and "No stores yet." in page  # page and switcher


def test_database_down_is_said_not_crashed(lightrag_db, tmp_path, monkeypatch):
    from tests.db.conftest import make_server

    client, rag = make_server(lightrag_db, tmp_path / "home")
    with client:

        async def down():
            raise ConnectionRefusedError()

        monkeypatch.setattr(rag, "stores", down)
        page = client.get("/stores")
        assert (
            page.status_code == 200
            and "We couldn't reach the database." in unescape(page.text)
            and 'role="alert"' in page.text
        )
        monkeypatch.setattr(rag, "store_summaries", down)
        store = client.get("/stores/anything")
        assert (
            store.status_code == 503
            and unescape(store.text).split("<main")[1].count("We couldn't reach the database.") == 1
        )


def test_flash_shows_once_and_rejects_tampering(console):
    from fastapi.responses import Response

    from ailn_graphrag.console.web import flash

    class Req:
        app = console.app

    holder = Response()
    flash(Req(), holder, "success", "Store chc created.", "Add its first documents.")
    value = holder.headers["set-cookie"].split(";")[0].split("=", 1)[1]
    console.cookies.set("ailn_flash", value)
    shown = console.get("/stores")
    assert "Store chc created." in shown.text and 'class="notice success"' in shown.text
    console.cookies.delete("ailn_flash")
    assert "Store chc created." not in console.get("/stores").text
    console.cookies.set("ailn_flash", value[:-2] + "00")
    assert "Store chc created." not in console.get("/stores").text


def test_static_assets_and_vendor_record(console):
    from ailn_graphrag.console.web import STATIC

    for name in ("console.css", "console.js", "vendor/htmx-2.0.11.min.js", "favicon.svg"):
        assert console.get(f"/static/{name}").status_code == 200
    vendor = (STATIC / "vendor" / "VENDOR.md").read_text()
    import hashlib

    for file in (STATIC / "vendor").glob("*.js"):
        assert hashlib.sha256(file.read_bytes()).hexdigest() in vendor, f"{file.name} not recorded in VENDOR.md"


def test_budgets():
    """The quality bar: ≤ 100 KB JS and ≤ 50 KB CSS compressed on first load, for every page's own
    set of scripts (M3 plan)."""
    import gzip

    from ailn_graphrag.console.web import STATIC

    def size(*files):
        return sum(len(gzip.compress((STATIC / f).read_bytes(), 9)) for f in files)

    base = ("vendor/htmx-2.0.11.min.js", "console.js")
    pages = {
        "any page": base,
        "ingest": (*base, "ingest.js"),
        "a live run": (*base, "vendor/htmx-ext-sse-2.2.4.min.js"),
        "query": (*base, "query.js"),  # Graph Looked At's island loads only when it is opened
        "runs": (*base, "date_range.js"),
    }
    sizes = {name: size(*files) for name, files in pages.items()}
    assert all(n <= 100_000 for n in sizes.values()), sizes
    assert size("console.css") <= 50_000
    # Graph: reported against its own budget (C06 quality bar; m4-plan: under 250 KB).
    graph = size(*base, "graph.js", "vendor/graph/graph-bundle.js")
    assert graph <= 250_000, graph
    assert size("graph_embed.js", "vendor/graph/graph-bundle.js") <= 250_000


def test_gallery_is_off_by_default(lightrag_db, tmp_path):
    from tests.db.conftest import make_server

    client, _ = make_server(lightrag_db, tmp_path / "home")
    with client:
        assert client.get("/_components").status_code == 404


def test_stylesheet_braces_balance():
    """An unclosed @media block silently scopes everything after it to phones."""
    from ailn_graphrag.console.web import STATIC

    css = re.sub(r"/\*.*?\*/", "", (STATIC / "console.css").read_text(), flags=re.DOTALL)
    depth = 0
    for char in css:
        depth += {"{": 1, "}": -1}.get(char, 0)
        assert depth >= 0
    assert depth == 0


def test_colours_come_from_tokens():
    """DESIGN.md: a component rule uses a semantic token, never a raw colour; raw values live only
    in the :root token layers (light and both dark definitions)."""
    from ailn_graphrag.console.web import STATIC

    css = re.sub(r"/\*.*?\*/", "", (STATIC / "console.css").read_text(), flags=re.DOTALL)
    for block in re.findall(r"(:root[^{]*\{[^}]*\})", css):
        css = css.replace(block, "")
    assert re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(", css) == []


def test_unexpected_error_is_a_plain_page(lightrag_db, tmp_path, monkeypatch):
    """A server error renders the shell's error page: what happened and what to do, no trace."""
    from tests.db.conftest import make_server

    client, rag = make_server(lightrag_db, tmp_path / "home")
    with TestClientNoRaise(client) as c:

        async def boom():
            raise RuntimeError("secret detail that must not show")

        monkeypatch.setattr(rag, "store_summaries", boom)
        page = c.get("/stores")
    text = unescape(page.text)
    assert page.status_code == 500 and "We couldn't load this page." in text
    assert "secret detail" not in text and "Traceback" not in text and 'class="rail"' in page.text


def TestClientNoRaise(client):
    from fastapi.testclient import TestClient

    return TestClient(
        client.app, base_url=str(client.base_url), headers={"X-AILN-Client": "tests"}, raise_server_exceptions=False
    )
