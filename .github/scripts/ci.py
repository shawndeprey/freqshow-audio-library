#!/usr/bin/env python3
"""The submission and review Actions' steps (FreqShow docs/library.md section 12.3).

  ci.py check   --body BODY.md --library LIB --out OUT [--freq FILE] [--path P] [--name N]
      the submission gates S1-S9; with a pass and --freq, the submitted recipe (its exact bytes, as decoded from
      the issue) is written to FILE for the run's artifact, so a reviewer can download it and listen in the app.
  ci.py approve --body BODY.md --library LIB --out OUT [--path P] [--name N]
      the same gates at the final place, then the Sound is written into LIB (JSON with two-space indent) with
      family.json for a new family (in a new category folder too), manifest.json regenerated; the changed files are
      copied to OUT/files/ for the job that commits.
  ci.py apply   --out OUT --library LIB --message MSG.md
      the write job's half (no issue text is read here, only the gate job's JSON and files): the gate job's library
      files from OUT/files/ into LIB, the apply job's checkout of master as it is now. Every path must match the
      tree's pattern; master may have moved since the gate job ran, so the tree's part of S7 and S8 is checked again
      on it; a new family's family.json made on master meanwhile is kept. manifest.json is not copied: the caller
      regenerates it. Exit 0 when copied; 3 when refused, MSG holding the comment that says why.

The engine never runs here: no render, no library gate (the app runs that before the issue is opened). The library
holds no index or registry: the tree is the registry (a family is its folder's family.json), and the app derives
everything else from the files.

check and approve write OUT/result.json (submission.py's result) and OUT/status.json {"pass": bool}; an error while
reading the submission is a failure in the result (so the issue always gets a comment), never a crash. Never runs
git writes and needs no token. Paths in the JSON are "/"-separated on every platform.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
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


def apply(lib, out, msg_path):
    """See the module text (ci.py apply). Returns 0 (copied) or 3 (refused, the comment written to msg_path)."""
    def refuse(lines):
        with open(msg_path, "w", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")
        log("refused: " + " ".join(lines))
        return 3

    res = S.read_json(os.path.join(out, "result.json"))
    t = res.get("target") or {}
    files = res.get("files") or []
    if not res.get("pass") or not t:
        return refuse(["**Not approved:** the gate job's result is not a pass."])
    bad = [p for p in files if not isinstance(p, str) or not S.LIB_FILE_RE.fullmatch(p)]
    if bad or t.get("path") not in files:
        return refuse(["**Not approved:** the gate job handed over a path outside the library's pattern, so nothing "
                       "was written: %s." % ", ".join("`%r`" % (p,) for p in (bad or [t.get("path")])),
                       "", "A maintainer should look at the run's log before commenting `/approve` again."])
    kind, cat, fam, name = t["kind"], t["category"], t["family"], t["name"]
    fdir = os.path.join(lib, kind, cat, fam)
    fails = []
    if os.path.exists(os.path.join(fdir, name + ".freq")):
        fails.append("- `S7` %s/%s/%s/%s.freq already exists" % (kind, cat, fam, name))
    elif "%s/%s" % (cat, name) in S.used_ids(lib, cat):
        fails.append("- `S7` the id %s/%s is taken (by a Sound or a retired Sound)" % (cat, name))
    n = len(S.freq_files(fdir))
    if n + 1 > S.SOUNDS_PER_FAMILY:
        fails.append("- `S8` family %s/%s/%s would hold %d Sounds (max %d)" % (kind, cat, fam, n + 1, S.SOUNDS_PER_FAMILY))
    fams = S.families(lib, kind, cat)
    if fam not in fams and len(fams) + 1 > S.FAMILIES_PER_CATEGORY:
        fails.append("- `S8` category %s/%s would hold %d families (max %d)" % (kind, cat, len(fams) + 1, S.FAMILIES_PER_CATEGORY))
    if fails:
        return refuse(["**Not approved: master changed while this approval ran, and the gates fail there now.**", ""]
                      + fails + ["", "Comment `/approve` again with another name or place, or `/reject <reason>`."])
    for p in files:
        if p == "manifest.json":
            continue   # regenerated by the caller over the tree as it is now
        dst = os.path.join(lib, *p.split("/"))
        if p.endswith("/family.json") and os.path.exists(dst):
            continue   # the family was made on master meanwhile: its own family.json stays
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy(os.path.join(out, "files", *p.split("/")), dst)
        log("updated %s" % p)
    return 0


def main(argv):
    if not argv or argv[0] not in ("check", "approve", "apply"):
        print(__doc__)
        return 2
    mode = argv[0]
    if mode == "apply":
        o = S.opts(argv[1:], ("--out", "--library", "--message"))
        return apply(os.path.abspath(o["--library"]), os.path.abspath(o["--out"]), o["--message"])
    names = ("--body", "--library", "--out", "--path", "--name") + (("--freq",) if mode == "check" else ())
    o = S.opts(argv[1:], names)
    lib, out = os.path.abspath(o["--library"]), os.path.abspath(o["--out"])
    os.makedirs(out, exist_ok=True)
    try:
        with open(o["--body"], encoding="utf-8", errors="replace") as f:
            body = f.read()
        res, sound, data = S.evaluate(body, lib, o.get("--path") or None, o.get("--name") or None)
    except Exception as e:   # noqa: BLE001 - whatever the body holds, the issue gets a comment
        res, sound, data = {"pass": False, "failures": [{"rule": "S2", "message": "the Action could not read the "
                            "submission (%s)" % type(e).__name__}], "target": None, "submission": None,
                            "bytes": None}, None, None
    if res["pass"]:
        if mode == "check" and o.get("--freq"):
            dst = os.path.abspath(o["--freq"])
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as f:
                f.write(data)
            log("recipe written to %s (%d bytes)" % (dst, len(data)))
        if mode == "approve":
            res["written"] = os.path.relpath(S.place(lib, res["target"], sound), lib).replace(os.sep, "/")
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
