"""Build the "Try OpenBacktestAudit" site into _site/. Python 3.10+, stdlib only.

    python3 web/build.py
    python3 -m http.server --directory _site      # then open http://localhost:8000

The site holds unchanged copies of audit.py, bootstrap.py and provenance.py. Pyodide and the time
zone data are downloaded once into web/.downloads/ and refused if their hash is not the one below.
The build also runs the command line on the synthetic files, for the page to compare itself with.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

WEB = Path(__file__).resolve().parent
ROOT = WEB.parent
SITE = ROOT/"_site"
PROGRAMS = ("audit.py", "bootstrap.py", "provenance.py")
PAGE = ("index.html", "try.css", "try.js", "run.js", "worker.js", "engine.js", "settings.js",
        "selfcheck.html", "selfcheck.js", "compare.js", "THIRD_PARTY.txt")

# Exact releases, with the SHA-256 of each archive. Change version and hash together.
PYODIDE = ("https://registry.npmjs.org/pyodide/-/pyodide-314.0.8.tgz", "9a52704e0ae5b07aaacb8e4fed9f1658e8024694a078695ea45ac79dee4cefcb")
TZDATA = ("https://files.pythonhosted.org/packages/0a/66/9a06c2227fedfd4919f0eaaa8b94377d9730882a7e4f95823c9a331ab5e1/"
          "tzdata-2026.6-py2.py3-none-any.whl", "0a10eec6e13ef16b627fabed9a5f2ba61a62b1c67f327305f4e7e412a70b4aec")
PYODIDE_FILES = ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")

CASES = [  # name, trade file, feature file or None, options that differ from the page's defaults
    ("The page's example", "examples/try_page_trades.csv", "examples/try_page_features.csv", {}),
    ("The example without features", "examples/try_page_trades.csv", None, {}),
    ("The example, New York days, 90%, seed 7", "examples/try_page_trades.csv", "examples/try_page_features.csv",
     {"day_timezone": "America/New_York", "confidence": 0.9, "seed": 7, "drop_best": 0}),
    ("Clean trades and features", "examples/clean.csv", "examples/features_clean.csv", {}),
    ("Clean trades, lookahead in features", "examples/clean.csv", "examples/features_lookahead.csv", {}),
    ("120 trades on shared days", "examples/same_day_trades.csv", None, {}),
    ("Overnight trades, Tokyo days", "web/cases/overnight.csv", None, {"day_timezone": "Asia/Tokyo"}),
    ("Broken rows", "web/cases/broken_rows.csv", "web/cases/broken_features.csv", {}),
    ("Every trade has an error", "web/cases/all_excluded.csv", None, {}),
    ("Headers only", "web/cases/headers_only.csv", None, {}),
    ("A required column is missing", "web/cases/missing_column.csv", None, {}),
    ("Markup and odd characters in names", "web/cases/odd_text.csv", "web/cases/odd_features.csv", {}),
]


def download(source):
    url, wanted = source
    kept = WEB/".downloads"/url.rsplit("/", 1)[1]
    if not kept.exists():
        kept.parent.mkdir(exist_ok=True)
        with urllib.request.urlopen(url, timeout=120) as answer:
            kept.write_bytes(answer.read())
    data = kept.read_bytes()
    found = hashlib.sha256(data).hexdigest()
    if found != wanted:
        kept.unlink()
        raise SystemExit(f"{url} has SHA-256 {found}, expected {wanted}. Nothing was built.")
    return data


def provenance_mode():
    """The switch in settings.js, checked against what audit.py can do."""
    mode = re.search(r'^export const PROVENANCE = "(off|findings|totals)";$',
                     (WEB/"settings.js").read_text(encoding="utf-8"), re.M)
    if not mode:
        raise SystemExit("web/settings.js: PROVENANCE must be off, findings or totals")
    if mode[1] == "totals" and "--provenance" not in (ROOT/"audit.py").read_text(encoding="utf-8"):
        raise SystemExit('web/settings.js says "totals", but audit.py has no --provenance option yet')
    return mode[1]


def command_line(ledger, features, mode, options):
    """Run the real command line in an empty folder, under the file names that the page uses."""
    argv = ["trades.csv", "--drop-best", str(options["drop_best"]), "--bootstrap", str(options["bootstrap"]),
            "--confidence", str(options["confidence"]), "--seed", str(options["seed"]),
            "--day-timezone", options["day_timezone"]]
    with tempfile.TemporaryDirectory() as folder:
        shutil.copy(ROOT/ledger, Path(folder)/"trades.csv")
        if features:
            shutil.copy(ROOT/features, Path(folder)/"features.csv")

        def program(name, arguments):
            done = subprocess.run([sys.executable, str(ROOT/name), *arguments], cwd=folder,
                                  capture_output=True, text=True, encoding="utf-8", check=False)
            return {"code": done.returncode, "out": done.stdout}

        if features and mode == "totals":
            return [program("audit.py", [*argv, "--provenance", "features.csv"])]
        runs = [program("audit.py", argv)]
        if features and mode == "findings" and runs[0]["out"]:
            runs.append(program("provenance.py", ["trades.csv", "features.csv"]))
        return runs


def expected(mode):
    cases = []
    for name, ledger, features, changed in CASES:
        options = {"mode": mode, "drop_best": 5, "bootstrap": 10000, "confidence": 0.95, "seed": 0,
                   "day_timezone": "UTC", **changed}
        cases.append({"name": name, "ledger": ledger, "features": features if mode != "off" else None, "options": options,
                      "runs": command_line(ledger, features if mode != "off" else None, mode, options)})
    return {"python": ".".join(map(str, sys.version_info[:3])), "cases": cases}


def version():
    """The commit, and whether any file differs from it."""
    def git(*arguments):
        return subprocess.run(["git", *arguments], cwd=ROOT, capture_output=True, text=True, check=False).stdout.strip()
    commit = git("rev-parse", "--short=12", "HEAD") or "unknown"
    return commit + (" with local changes" if git("status", "--porcelain") else "")


def build():
    mode = provenance_mode()
    runtime, zones = download(PYODIDE), download(TZDATA)
    if SITE.exists():
        shutil.rmtree(SITE)
    for folder in ("app", "python", "examples", "web/cases"):
        (SITE/folder).mkdir(parents=True)
    for name in PAGE:
        shutil.copy(WEB/name, SITE/name)
    for name in PROGRAMS:
        shutil.copy(ROOT/name, SITE/"app"/name)
    shutil.copy(WEB/"adapter.py", SITE/"app/adapter.py")
    shutil.copy(ROOT/"LICENSE", SITE/"LICENSE.txt")
    shutil.copytree(WEB/"licenses", SITE/"licenses")
    for path in {p for _, ledger, features, _ in CASES for p in (ledger, features) if p}:
        shutil.copy(ROOT/path, SITE/path)
    with tarfile.open(fileobj=io.BytesIO(runtime)) as archive:
        for name in PYODIDE_FILES:
            (SITE/"python"/name).write_bytes(archive.extractfile(f"package/{name}").read())
    (SITE/"python/tzdata.zip").write_bytes(zones)  # A wheel is a zip file, and Python can import from it.
    for name, data in (("expected.json", expected(mode)), ("version.json", {"commit": version()})):
        (SITE/name).write_text(json.dumps(data, indent=1), encoding="utf-8")
    size = sum(f.stat().st_size for f in SITE.rglob("*") if f.is_file())
    print(f"Built {SITE} ({size / 1e6:.1f} MB, provenance: {mode})")


if __name__ == "__main__":
    build()
