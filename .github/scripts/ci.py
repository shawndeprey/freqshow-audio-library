#!/usr/bin/env python3
"""The read-only half of the submission and review Actions (FreqShow docs/library.md section 12.3).

  ci.py check   --body BODY.md --library LIB --out OUT [--exe FREQSHOW] [--path P] [--name N]
      the submission gates; with the CLI, the library gate on the Sound placed in a staged copy of the library
      and a 10-second preview (OUT/preview.mp3, written by the CLI through libmp3lame.dll beside it; OUT/preview.wav
      when that fails).
  ci.py approve --body BODY.md --library LIB --out OUT [--exe FREQSHOW] [--path P] [--name N]
      the same gates at the final place, then the Sound is written into LIB (canonical form with the CLI),
      catalogue and manifest regenerated, and with the CLI the full library gate runs on it; the changed files
      are copied to OUT/files/ for the job that commits.

The CLI is the prebuilt Windows freqshow.exe of the `freqshow-models` repository's `cli` release (FreqShow docs/library.md
12.3). The full gate runs on every Sound (cli_status "full"). Two things of the FreqShow repository are not public
and do not come with it: the pattern pages (F5 is a warning) and the carrier an effect's seed-1 render plays over,
so for an effect that render's K1 "render failed" is dropped and L3 is a warning; its `check` (K1), V1, V2 and
C1-C3 still run. Without --exe, cli_status is "failed".

Writes OUT/result.json (submission.py's result), OUT/gate.json (the CLI's report, when run; for an effect as
adjusted above, the CLI's own in OUT/gate_cli.json) and OUT/status.json
{"cli_status": "full"|"failed", "pass": bool, "preview": "mp3"|"wav"|false}. Never runs git writes and
needs no token. Paths in the JSON are "/"-separated on every platform.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import catalogue  # noqa: E402
import manifest  # noqa: E402
import submission as S  # noqa: E402

# An effect's preview plays over 10 s of this library Sound (the gate's own carrier is not public).
PREVIEW_CARRIER = "sounds/wind/general/wind.freq"


def log(msg):
    print(msg, flush=True)


def run(args, timeout, out_path=None):
    log("$ " + " ".join(args))
    try:
        r = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        log("timed out after %d s" % timeout)
        return 124, ""
    if out_path:
        with open(out_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(r.stdout)
    tail = (r.stdout + r.stderr).strip().splitlines()[-15:]
    for line in tail:
        log("  " + line)
    return r.returncode, r.stdout


def stage_project(lib_src, root):
    """root/project/addons/freqshow/library = a copy of lib_src (the gate finds the project from it)."""
    project = os.path.join(root, "project")
    staged = os.path.join(project, "addons", "freqshow", "library")
    S.copy_tree(lib_src, staged)
    return project, staged


def role_of(exe, project, rel):
    """The Sound's role from `freqshow info --json` ("plain", "instrument", "effect"), or "" when it gives none."""
    _, text = run([exe, "info", os.path.join(project, "addons", "freqshow", "library", *rel.split("/")), "--json",
                   "--root", project], 120)
    return str((S_json(text) or {}).get("role") or "")


NO_CARRIER_FAIL = {"rule": "K1", "message": "render failed"}
NO_CARRIER_WARN = {"rule": "L3", "message": "not run here: an effect's seed-1 render and level check play over a carrier "
                   "that is not public (its `check` renders ran)"}


def cli_gate(exe, project, rel, out, effect):
    args = [exe, "library-gate", os.path.join(project, "addons", "freqshow", "library", *rel.split("/")),
            "--json", "--project", project, "--jobs", "1"]
    gate = os.path.join(out, "gate.json")
    run(args, 1200, gate)
    try:
        rep = S_json(open(gate, encoding="utf-8").read())
    except OSError:
        rep = None
    if effect and rep:
        shutil.copy(gate, os.path.join(out, "gate_cli.json"))
        for s in rep.get("sounds") or []:
            if NO_CARRIER_FAIL in (s.get("fail") or []):
                s["fail"] = [f for f in s["fail"] if f != NO_CARRIER_FAIL]
                s["warn"] = (s.get("warn") or []) + [NO_CARRIER_WARN]
            s["pass"] = not s.get("fail")
        summ = rep.get("summary") or {}
        summ["pass"] = sum(1 for s in rep.get("sounds") or [] if s["pass"])
        summ["fail"] = len(rep.get("sounds") or []) - summ["pass"]
        with open(gate, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(rep, indent=1, ensure_ascii=False) + "\n")
    return rep


def S_json(text):
    i, j = text.find("{"), text.rfind("}")
    if i < 0 or j < i:
        return None
    try:
        return json.loads(text[i:j + 1])
    except ValueError:
        return None


def preview(exe, project, rel, facts, out):
    """OUT/preview.mp3 (else OUT/preview.wav): the first 10 seconds as the engine renders the file.
    Returns "mp3", "wav" or False."""
    lib = os.path.join(project, "addons", "freqshow", "library")
    path = os.path.join(lib, *rel.split("/"))
    tmp = tempfile.mkdtemp(prefix="preview_")
    role, endless = facts.get("role", "plain"), facts.get("endless", False)
    args = [exe, "render", path, "--root", project]
    if role == "effect":
        carrier = os.path.join(tmp, "carrier.wav")
        if run([exe, "render", os.path.join(lib, *PREVIEW_CARRIER.split("/")), "--root", project, "-o", carrier,
                "--seconds", "10"], 300)[0] != 0:
            shutil.rmtree(tmp, ignore_errors=True)
            return False
        args += ["--input", carrier, "--seconds", "10"]
    elif role == "instrument":
        args += ["--note", "60:0.8:0:0.9", "--note", "64:0.8:1:0.9", "--note", "67:0.8:2:0.9", "--note", "72:0.8:3:2",
                 "--max-seconds", "10"]
    elif endless:
        args += ["--seconds", "10"]
    else:
        args += ["--plays", "4", "--sequence", "2.5", "--max-seconds", "10"]
    got = False
    for ext, extra in (("mp3", ["--quality", "6"]), ("wav", ["--bits", "16"])):   # quality 6 = LAME -V 4
        dst = os.path.join(out, "preview." + ext)
        if run(args + ["-o", dst] + extra, 300)[0] == 0 and os.path.isfile(dst) and os.path.getsize(dst) > 0:
            got = ext
            break
        if os.path.exists(dst):
            os.remove(dst)
    shutil.rmtree(tmp, ignore_errors=True)
    return got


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
    o = S.opts(argv[1:], ("--body", "--library", "--out", "--exe", "--path", "--name"))
    lib, out = os.path.abspath(o["--library"]), os.path.abspath(o["--out"])
    exe = os.path.abspath(o["--exe"]) if o.get("--exe") else None
    os.makedirs(out, exist_ok=True)
    body = open(o["--body"], encoding="utf-8").read()
    res, sound, _ = S.evaluate(body, lib, o.get("--path") or None, o.get("--name") or None)
    status = {"cli_status": "full" if exe else "failed", "pass": res["pass"], "preview": False}
    if res["pass"]:
        rel = res["target"]["path"]
        work = tempfile.mkdtemp(prefix="gate_")
        if mode == "check":
            if exe:
                project, staged = stage_project(lib, work)
                S.place(staged, res["target"], sound, exe)
        else:
            res["written"] = os.path.relpath(S.place(lib, res["target"], sound, exe), lib).replace(os.sep, "/")
            cat, notes = catalogue.write(lib, exe)
            res["catalogue_notes"] = notes
            _, m = manifest.update(lib)
            res["manifest_version"] = m["version"]
            if exe:
                project, staged = stage_project(lib, work)
        if exe:
            rep = cli_gate(exe, project, rel, out, role_of(exe, project, rel) == "effect")
            sounds = (rep or {}).get("sounds") or []
            if not sounds:
                status["pass"] = False
            elif any(s.get("fail") for s in sounds):
                status["pass"] = False
            if mode == "check" and sounds:
                status["preview"] = preview(exe, project, rel, sounds[0].get("facts") or {}, out)
        shutil.rmtree(work, ignore_errors=True)
        if mode == "approve" and status["pass"]:
            res["files"] = changed_files(lib, out)
    with open(os.path.join(out, "result.json"), "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(res, indent=1, ensure_ascii=False) + "\n")
    with open(os.path.join(out, "status.json"), "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(status) + "\n")
    log(json.dumps(status))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
