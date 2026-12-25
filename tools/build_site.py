"""Build the project page's generated files into site/built/ (not committed).

    python tools/build_site.py                  # everything
    python tools/build_site.py --results-only   # only the sample results (no download)

- results.json   the samples in site/samples.json, run through the real agent_core
- agent_core.zip the package of this checkout, for the checker that runs in the visitor's browser
- pyodide/       Python for the browser, from the npm registry, checked against a pinned hash

After it, any static file server can show the page: python -m http.server --directory site
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import io
import json
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
SITE = REPO_ROOT / "site"
BUILT = SITE / "built"
for folder in (REPO_ROOT, SITE):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

from report import inspect  # noqa: E402

PYODIDE_VERSION = "314.0.8"
PYODIDE_SHA512 = "74Wq1kXOC+CCEzAfxuRAO701nAcCMLjf8NrwvWpu8S41dVMXwXmLQ05dYB+F4e46AdnGo0oq7YHSVUpHsoarLQ=="
PYODIDE_FILES = ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")


def load_samples() -> dict[str, Any]:
    return json.loads((SITE / "samples.json").read_text(encoding="utf-8"))


def run_sample(sample: dict[str, Any]) -> dict[str, Any]:
    """Write one sample to files with short names and check it, as a person would on the command line."""
    given = sample.get("after_file") or {"name": "draft_after.md", "content": sample.get("after", "")}
    with tempfile.TemporaryDirectory(prefix="agent-core-site-") as folder, contextlib.chdir(folder):
        Path("draft_before.md").write_text(sample["before"], encoding="utf-8")
        Path(given["name"]).write_text(given["content"], encoding="utf-8")
        return inspect(sample["profile"], "draft_before.md", given["name"])


def build_results() -> None:
    results = {}
    for sample in load_samples()["samples"]:
        result = run_sample(sample)
        if result["verdict"] != sample["verdict"]:
            raise SystemExit(f"見本「{sample['tab']}」の判定が {sample['verdict']} ではなく {result['verdict']} になりました。")
        results[sample["id"]] = result
    text = json.dumps({"samples": results}, ensure_ascii=False, separators=(",", ":"))
    (BUILT / "results.json").write_text(text + "\n", encoding="utf-8", newline="\n")


def pack_agent_core() -> None:
    """The package as an install would lay it out, with only the assets that the checks read."""
    files = {path: path.relative_to(REPO_ROOT).as_posix()
             for path in (REPO_ROOT / "agent_core").rglob("*") if path.suffix in (".py", ".toml")}
    for name in ("profiles", "rules"):
        files |= {path: f"agent_core/_bundled/{name}/{path.name}" for path in (REPO_ROOT / name).glob("*.toml")}
    with zipfile.ZipFile(BUILT / "agent_core.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for path, name in sorted(files.items(), key=lambda item: item[1]):
            archive.writestr(zipfile.ZipInfo(name), path.read_bytes(), zipfile.ZIP_DEFLATED)


def fetch_pyodide() -> None:
    url = f"https://registry.npmjs.org/pyodide/-/pyodide-{PYODIDE_VERSION}.tgz"
    with urllib.request.urlopen(url, timeout=120) as answer:
        package = answer.read()
    if base64.b64encode(hashlib.sha512(package).digest()).decode("ascii") != PYODIDE_SHA512:
        raise SystemExit(f"{url} のハッシュが記録と違います。")
    target = BUILT / "pyodide"
    target.mkdir(exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(package), mode="r:gz") as archive:
        for name in PYODIDE_FILES:
            member = archive.extractfile(f"package/{name}")
            assert member is not None
            (target / name).write_bytes(member.read())


def main() -> int:
    parser = argparse.ArgumentParser(description="Build site/built/ for the project page.")
    parser.add_argument("--results-only", action="store_true", help="Only run the samples; skip the package and Pyodide")
    args = parser.parse_args()
    BUILT.mkdir(parents=True, exist_ok=True)
    build_results()
    if not args.results_only:
        pack_agent_core()
        fetch_pyodide()
    for path in sorted(p for p in BUILT.rglob("*") if p.is_file()):
        print(f"{path.relative_to(REPO_ROOT).as_posix()}  {path.stat().st_size:,} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
