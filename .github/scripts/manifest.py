#!/usr/bin/env python3
"""Write manifest.json for a FreqShow audio library folder (FreqShow docs/library.md section 12.1).

  python -I .github/scripts/manifest.py <library folder>            write <folder>/manifest.json when stale
  python -I .github/scripts/manifest.py <library folder> --check    exit 1 when manifest.json is missing or stale

Lists every file in the folder except: any path with a component starting with "." (.git/, .github/,
.gitignore, .gitattributes), Godot's *.uid files, and manifest.json at the root. Files are sorted by their
"/"-separated relative path (plain code-point order).

  version = sha256 hex of the UTF-8 text formed by "<path>\\n<sha256 hex>\\n" for every file, in that order.

A stale check compares the files and version only: "generated" (the UTC time it was written) is kept when nothing
else changed, so regenerating an unchanged library leaves the file byte-identical. Standard library only.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import sys

FORMAT = 1
NAME = "manifest.json"


def included(rel: str) -> bool:
    parts = rel.split("/")
    if any(p.startswith(".") for p in parts):
        return False
    if rel.endswith(".uid"):
        return False
    return rel != NAME


def scan(root: str) -> list[dict]:
    files = []
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if not d.startswith(".")]
        for f in fn:
            p = os.path.join(dp, f)
            rel = os.path.relpath(p, root).replace(os.sep, "/")
            if not included(rel):
                continue
            data = open(p, "rb").read()
            files.append({"path": rel, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
    files.sort(key=lambda e: e["path"])
    return files


def version_of(files: list[dict]) -> str:
    h = hashlib.sha256()
    for e in files:
        h.update(("%s\n%s\n" % (e["path"], e["sha256"])).encode("utf-8"))
    return h.hexdigest()


def build(root: str, generated: str | None = None) -> dict:
    files = scan(root)
    gen = generated or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"format": FORMAT, "version": version_of(files), "generated": gen, "count": len(files), "files": files}


def dump(obj: dict) -> str:
    return json.dumps(obj, indent=1, ensure_ascii=False) + "\n"


def read_existing(root: str) -> dict | None:
    try:
        with open(os.path.join(root, NAME), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def is_current(old: dict | None, new: dict) -> bool:
    return bool(old) and old.get("format") == new["format"] and old.get("version") == new["version"] \
        and old.get("count") == new["count"] and old.get("files") == new["files"]


def update(root: str) -> tuple[bool, dict]:
    """Write the manifest when stale. Returns (written, manifest)."""
    old = read_existing(root)
    new = build(root)
    if is_current(old, new):
        new["generated"] = old.get("generated", new["generated"])
        text = dump(new)
        try:
            same = open(os.path.join(root, NAME), encoding="utf-8", newline="").read() == text
        except OSError:
            same = False
        if same:
            return False, new
    with open(os.path.join(root, NAME), "w", encoding="utf-8", newline="\n") as f:
        f.write(dump(new))
    return True, new


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    flags = {a for a in argv if a.startswith("--")}
    if len(args) != 1 or flags - {"--check"}:
        print(__doc__)
        return 2
    root = os.path.abspath(args[0])
    if not any(os.path.isdir(os.path.join(root, k)) for k in ("sounds", "instruments", "effects", "parts")):
        print("not a library folder (no sounds/, instruments/, effects/ or parts/ folder): %s" % root)
        return 2
    if "--check" in flags:
        old, new = read_existing(root), build(root)
        ok = is_current(old, new)
        print("manifest: %d files, version %s, %s" % (new["count"], new["version"], "up to date" if ok else "STALE"))
        return 0 if ok else 1
    written, m = update(root)
    print("manifest: %d files, version %s, %s" % (m["count"], m["version"], "written" if written else "up to date"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
