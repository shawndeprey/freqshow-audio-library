#!/usr/bin/env python3
"""The read-only half of the submission and review Actions (FreqShow docs/library.md section 12.3).

  ci.py check   --body BODY.md --library LIB --out OUT [--freq FILE] [--path P] [--name N]
      the submission gates S1-S8; with a pass and --freq, the submitted recipe (its exact bytes, as decoded from
      the issue) is written to FILE for the run's artifact, so a reviewer can download it and listen in the app.
  ci.py approve --body BODY.md --library LIB --out OUT [--path P] [--name N]
      the same gates at the final place, then the Sound is written into LIB (JSON with two-space indent),
      family.json and the registry entry where needed, catalogue.json and manifest.json regenerated; the changed
      files are copied to OUT/files/ for the job that commits.

The engine never runs here: no render, no library gate (the app runs that before the issue is opened). The catalogue
row of a Sound placed here carries null engine facts (length, instance memory, content hash) until catalogue.json is
regenerated with the engine from a clone (catalogue.py --exe).

Writes OUT/result.json (submission.py's result) and OUT/status.json {"pass": bool}. Never runs git writes and needs
no token. Paths in the JSON are "/"-separated on every platform.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import catalogue  # noqa: E402
import manifest  # noqa: E402
import submission as S  # noqa: E402


def log(msg):
    print(msg, flush=True)


def changed_files(lib, out):
    """Copy every file git sees as new or changed under LIB to OUT/files/ (paths relative to LIB)."""
    r = subprocess.run(["git", "-C", lib, "-c", "core.quotepath=off", "status", "--porcelain", "-uall"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    paths = []
    for line in r.stdout.splitlines():
        p = line[3:].strip().strip('"')
        if " -> " in p:
            p = p.split(" -> ", 1)[1]
        if p.startswith(".github/") or not os.path.isfile(os.path.join(lib, p)):
            continue
        dst = os.path.join(out, "files", *p.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy(os.path.join(lib, p), dst)
        paths.append(p)
    return paths


def main(argv):
    if not argv or argv[0] not in ("check", "approve"):
        print(__doc__)
        return 2
    mode = argv[0]
    names = ("--body", "--library", "--out", "--path", "--name") + (("--freq",) if mode == "check" else ())
    o = S.opts(argv[1:], names)
    lib, out = os.path.abspath(o["--library"]), os.path.abspath(o["--out"])
    os.makedirs(out, exist_ok=True)
    body = open(o["--body"], encoding="utf-8").read()
    res, sound, data = S.evaluate(body, lib, o.get("--path") or None, o.get("--name") or None)
    if res["pass"]:
        if mode == "check" and o.get("--freq"):
            dst = os.path.abspath(o["--freq"])
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as f:
                f.write(data)
            log("recipe written to %s (%d bytes)" % (dst, len(data)))
        if mode == "approve":
            res["written"] = os.path.relpath(S.place(lib, res["target"], sound), lib).replace(os.sep, "/")
            _, notes = catalogue.write(lib)
            res["catalogue_notes"] = notes
            _, m = manifest.update(lib)
            res["manifest_version"] = m["version"]
            res["files"] = changed_files(lib, out)
    status = {"pass": res["pass"]}
    with open(os.path.join(out, "result.json"), "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(res, indent=1, ensure_ascii=False) + "\n")
    with open(os.path.join(out, "status.json"), "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(status) + "\n")
    log(json.dumps(status))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
