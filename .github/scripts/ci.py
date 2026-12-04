#!/usr/bin/env python3
"""The read-only half of the submission and review Actions (FreqShow docs/library.md section 12.3).

  ci.py check   --body BODY.md --library LIB --out OUT [--exe FREQSHOW --fs FREQSHOW_CHECKOUT] [--path P] [--name N]
      the submission gates; with the CLI, the library gate on the Sound placed in a staged copy of the library
      and a 10-second preview (OUT/preview.mp3, needs `lame`).
  ci.py approve --body BODY.md --library LIB --out OUT [--exe ... --fs ...] [--path P] [--name N]
      the same gates at the final place, then the Sound is written into LIB (canonical form with the CLI),
      catalogue and manifest regenerated, and with the CLI the full library gate runs on it; the changed files
      are copied to OUT/files/ for the job that commits.

Writes OUT/result.json (submission.py's result), OUT/gate.json (the CLI's report, when run) and OUT/status.json
{"cli_status": "full"|"failed", "pass": bool, "preview": bool}. Never runs git writes and needs no token.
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

CARRIER = ("tests/sounds/fire/torch.freq", "tests/sounds/fire/crackle.freq", "tests/sounds/fire/flame.freq")


def log(msg):
    print(msg, flush=True)


def run(args, timeout, out_path=None):
    log("$ " + " ".join(args))
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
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


def stage_project(lib_src, fs, root):
    """root/project/addons/freqshow/library = a copy of lib_src; the carrier Sounds and pattern pages beside it."""
    project = os.path.join(root, "project")
    staged = os.path.join(project, "addons", "freqshow", "library")
    S.copy_tree(lib_src, staged)
    if fs:
        for rel in CARRIER:
            src = os.path.join(fs, "project", *rel.split("/"))
            if os.path.exists(src):
                os.makedirs(os.path.dirname(os.path.join(project, rel)), exist_ok=True)
                shutil.copy(src, os.path.join(project, rel))
        pat = os.path.join(fs, "docs", "sound-patterns")
        if os.path.isdir(pat):
            shutil.copytree(pat, os.path.join(root, "docs", "sound-patterns"), dirs_exist_ok=True)
    return project, staged


def cli_gate(exe, project, rel, out):
    code, _ = run([exe, "library-gate", os.path.join(project, "addons", "freqshow", "library", *rel.split("/")),
                   "--json", "--project", project, "--jobs", "1"], 1200, os.path.join(out, "gate.json"))
    try:
        rep = S_json(open(os.path.join(out, "gate.json"), encoding="utf-8").read())
    except OSError:
        rep = None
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
    """OUT/preview.mp3: the first 10 seconds as the engine renders the file. Returns True when written."""
    path = os.path.join(project, "addons", "freqshow", "library", *rel.split("/"))
    tmp = tempfile.mkdtemp(prefix="preview_")
    wav = os.path.join(tmp, "preview.wav")
    role, endless = facts.get("role", "plain"), facts.get("endless", False)
    args = [exe, "render", path, "--root", project, "-o", wav]
    if role == "effect":
        carrier = os.path.join(tmp, "carrier.wav")
        if run([exe, "render", os.path.join(project, *CARRIER[0].split("/")), "--root", project, "-o", carrier,
                "--seconds", "10"], 300)[0] != 0:
            return False
        args += ["--input", carrier, "--seconds", "10"]
    elif role == "instrument":
        args += ["--note", "60:0.8:0:0.9", "--note", "64:0.8:1:0.9", "--note", "67:0.8:2:0.9", "--note", "72:0.8:3:2",
                 "--max-seconds", "10"]
    elif endless:
        args += ["--seconds", "10"]
    else:
        args += ["--plays", "4", "--sequence", "2.5", "--max-seconds", "10"]
    ok = run(args, 300)[0] == 0 and os.path.exists(wav)
    if ok and shutil.which("lame"):
        ok = run(["lame", "--quiet", "-V", "4", wav, os.path.join(out, "preview.mp3")], 120)[0] == 0
    elif ok:
        log("no lame on this machine: preview skipped")
        ok = False
    shutil.rmtree(tmp, ignore_errors=True)
    return ok and os.path.exists(os.path.join(out, "preview.mp3"))


def changed_files(lib, out):
    """Copy every file git sees as new or changed under LIB to OUT/files/ (paths relative to LIB)."""
    r = subprocess.run(["git", "-C", lib, "status", "--porcelain", "-uall"], capture_output=True, text=True)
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
    o = S.opts(argv[1:], ("--body", "--library", "--out", "--exe", "--fs", "--path", "--name"))
    lib, out = os.path.abspath(o["--library"]), os.path.abspath(o["--out"])
    exe = os.path.abspath(o["--exe"]) if o.get("--exe") else None
    fs = os.path.abspath(o["--fs"]) if o.get("--fs") else None
    os.makedirs(out, exist_ok=True)
    body = open(o["--body"], encoding="utf-8").read()
    res, sound, _ = S.evaluate(body, lib, o.get("--path") or None, o.get("--name") or None)
    status = {"cli_status": "full" if exe else "failed", "pass": res["pass"], "preview": False}
    if res["pass"]:
        rel = res["target"]["path"]
        work = tempfile.mkdtemp(prefix="gate_")
        if mode == "check":
            if exe:
                project, staged = stage_project(lib, fs, work)
                S.place(staged, res["target"], sound, exe)
        else:
            res["written"] = os.path.relpath(S.place(lib, res["target"], sound, exe), lib).replace(os.sep, "/")
            cat, notes = catalogue.write(lib, exe)
            res["catalogue_notes"] = notes
            _, m = manifest.update(lib)
            res["manifest_version"] = m["version"]
            if exe:
                project, staged = stage_project(lib, fs, work)
        if exe:
            rep = cli_gate(exe, project, rel, out)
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
