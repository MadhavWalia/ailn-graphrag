"""Vendor the Graph viewer's libraries as one ES module (LDR-0052). Run by hand, once per upgrade:

    python scripts/vendor_graph.py

It resolves the packages below and their dependencies from the npm registry, checks each tarball
against its published integrity hash, and bundles ``scripts/graph_entry.mjs`` with the standalone
esbuild binary (itself an npm tarball, a native executable: no Node). The output and the licences
go to ``src/ailn_graphrag/console/static/vendor/graph/``; ``VENDOR.md`` there lists every package,
version, licence and SHA-256. Building the wheel or running the server needs none of this.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "src/ailn_graphrag/console/static/vendor/graph"
ENTRY = ROOT / "scripts/graph_entry.mjs"
REGISTRY = "https://registry.npmjs.org"
TOP = {
    "sigma": "4.0.6",
    "graphology": "0.26.0",
    "graphology-layout": "0.6.1",
    "graphology-layout-force": "0.2.4",
    "graphology-layout-forceatlas2": "0.10.1",
    "graphology-layout-noverlap": "0.4.2",
    "graphology-shortest-path": "2.1.0",
    "@sigma/node-border": "4.0.0",  # the surface ring that separates overlapping nodes
}
ESBUILD = "0.28.2"
SKIP = {"graphology-types"}  # TypeScript types only (peer dependencies)


def _get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as r:
        return r.read()


_meta: dict[str, dict] = {}


def meta(name: str) -> dict:
    if name not in _meta:
        _meta[name] = json.loads(_get(f"{REGISTRY}/{name.replace('/', '%2F')}"))
    return _meta[name]


def _v(text: str) -> tuple[int, int, int] | None:
    m = re.fullmatch(r"v?(\d+)(?:\.(\d+|x|\*))?(?:\.(\d+|x|\*))?", text.strip())
    if not m:
        return None
    return tuple(int(p) if p and p.isdigit() else -1 for p in m.groups())  # type: ignore[return-value]


def _satisfies(version: str, rng: str) -> bool:
    """npm ranges as used by these packages: exact, ^, ~, x-ranges, >=/</<=/>, spaces (and), ||."""
    if "-" in version:  # no pre-releases
        return False
    have = tuple(int(p) for p in version.split("."))
    for alternative in rng.split("||"):
        parts = alternative.split() or ["*"]
        if all(_one(have, p) for p in parts):
            return True
    return False


def _one(have: tuple[int, ...], part: str) -> bool:
    if part in ("*", "x", "latest"):
        return True
    for op in (">=", "<=", ">", "<", "^", "~", "="):
        if part.startswith(op):
            want = _v(part[len(op) :])
            break
    else:
        op, want = "", _v(part)
    if want is None:
        raise ValueError(f"range not understood: {part}")
    w = tuple(max(p, 0) for p in want)
    if op == ">=":
        return have >= w
    if op == ">":
        return have > w
    if op == "<=":
        return have <= w
    if op == "<":
        return have < w
    if op == "^":
        if w[0] > 0:
            return have >= w and have[0] == w[0]
        if w[1] > 0:
            return have >= w and have[:2] == w[:2]
        return have == w
    if op == "~":
        return have >= w and have[:2] == w[:2]
    # exact or x-range
    return all(want[i] < 0 or have[i] == want[i] for i in range(3))


def resolve(name: str, rng: str) -> str:
    versions = [v for v in meta(name)["versions"] if _satisfies(v, rng)]
    if not versions:
        raise LookupError(f"nothing satisfies {name}@{rng}")
    return max(versions, key=lambda v: tuple(int(p) for p in v.split(".")))


def fetch(name: str, version: str, into: Path) -> dict:
    info = meta(name)["versions"][version]
    data = _get(info["dist"]["tarball"])
    algo, digest = info["dist"]["integrity"].split("-", 1)
    if base64.b64encode(hashlib.new(algo, data).digest()).decode() != digest:
        raise RuntimeError(f"{name}@{version}: integrity check failed")
    target = into / "node_modules" / name
    target.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        for member in tar.getmembers():
            parts = Path(member.name).parts[1:]  # drop "package/"
            if not parts or ".." in parts or not (member.isfile() or member.isdir()):
                continue
            dest = target.joinpath(*parts)
            if member.isdir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(tar.extractfile(member).read())  # type: ignore[union-attr]
    return {
        "name": name,
        "version": version,
        "license": info.get("license", "?"),
        "integrity": info["dist"]["integrity"],
    }


def esbuild_binary(into: Path) -> Path:
    system = {"Linux": "linux", "Darwin": "darwin"}[platform.system()]
    arch = {"x86_64": "x64", "AMD64": "x64", "arm64": "arm64", "aarch64": "arm64"}[platform.machine()]
    fetch(f"@esbuild/{system}-{arch}", ESBUILD, into)
    binary = into / "node_modules" / f"@esbuild/{system}-{arch}" / "bin" / "esbuild"
    binary.chmod(0o755)
    return binary


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        installed: dict[str, dict] = {}
        queue = list(TOP.items())
        while queue:
            name, rng = queue.pop(0)
            if name in SKIP:
                continue
            version = TOP.get(name) or resolve(name, rng)
            if name in installed:
                if not _satisfies(installed[name]["version"], rng):
                    raise RuntimeError(
                        f"{name}: {installed[name]['version']} doesn't satisfy {rng} (nesting not supported)"
                    )
                continue
            installed[name] = fetch(name, version, work)
            for dep, dep_rng in (meta(name)["versions"][version].get("dependencies") or {}).items():
                queue.append((dep, dep_rng))
        binary = esbuild_binary(work)
        shutil.copy(ENTRY, work / "entry.mjs")
        if OUT.exists():
            for old in OUT.glob("graph-bundle*.js"):
                old.unlink()
        OUT.mkdir(parents=True, exist_ok=True)
        out = OUT / "graph-bundle.js"
        subprocess.run(
            [
                str(binary),
                "entry.mjs",
                "--bundle",
                "--format=esm",
                "--minify",
                "--target=es2020",
                "--legal-comments=none",
                f"--outfile={out}",
            ],
            cwd=work,
            check=True,
        )
        licences = []
        for name in sorted(installed):
            pkg = work / "node_modules" / name
            text = next((p.read_text(errors="replace") for p in sorted(pkg.glob("LICEN[CS]E*"))), "")
            licences.append(
                f"## {name} {installed[name]['version']} ({installed[name]['license']})\n\n{text.strip()}\n"
            )
        (OUT / "LICENSES.md").write_text("# Licences of the graph bundle\n\n" + "\n".join(licences))
        sha = hashlib.sha256(out.read_bytes()).hexdigest()
        rows = "\n".join(
            f"| {n} | {installed[n]['version']} | {installed[n]['license']} | `{installed[n]['integrity'][:22]}…` |"
            for n in sorted(installed)
        )
        (OUT / "VENDOR.md").write_text(
            "# Graph bundle (LDR-0052)\n\n"
            f"`graph-bundle.js`: one ES module from `scripts/graph_entry.mjs`, built with esbuild {ESBUILD}\n"
            "(standalone binary) by `python scripts/vendor_graph.py`. Licences: `LICENSES.md`.\n\n"
            f"SHA-256 of `graph-bundle.js`: `{sha}` ({out.stat().st_size:,} bytes)\n\n"
            "| Package | Version | Licence | npm integrity |\n|---|---|---|---|\n" + rows + "\n"
        )
        print(f"{out.relative_to(ROOT)}: {out.stat().st_size:,} bytes, sha256 {sha}")
        print(", ".join(f"{n}@{installed[n]['version']}" for n in sorted(installed)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
