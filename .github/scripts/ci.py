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
  ci.py render  --out OUT --freq FILE --library LIB --cli EXE --work DIR --clip CLIP.mp3
      the render job (Windows, the FreqShow CLI from the releases repository): the check job's result (OUT/result.json)
      and its recipe FILE are staged as the Godot project DIR/proj (LIB copied to addons/freqshow/library, the Sound
      placed at its target, then rewritten in the engine's canonical form; a library Synth Sound as the gate's effect
      carrier), then `freqshow library-gate --json` (the full rule set) and `freqshow render` to the MP3 CLIP: an
      effect processes 4 s of the carrier, an instrument plays C4 E4 G4 C5, anything else plays as the game would.
      Writes OUT/render.json {"version", "gate": {"pass", "fail": [{rule, message}]}, "role", "clip", "seconds",
      "peak_dbfs", "render_error"}. Exit 0 when the library gate passes, 1 otherwise.

check, approve and apply never run the engine (the app runs the library gate before the issue is opened). The library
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


CARRIER = "tests/sounds/fire/torch.freq"   # the effect carrier library-gate renders, relative to the project
NOTES = ["C4:0.8:0:0.45", "E4:0.8:0.5:0.45", "G4:0.8:1:0.45", "C5:0.8:1.5:1"]


def stage(lib, out, freq, proj):
    """The check job's Sound placed at its target in a copy of LIB, as the Godot project PROJ that library-gate reads
    (PROJ/addons/freqshow/library), plus the carrier library-gate renders for an effect: a library Synth Sound (the
    Wind, else sample_source's). Returns the placed file's path. Raises ValueError for a result that is not a pass or
    a target outside the library's pattern."""
    res = S.read_json(os.path.join(out, "result.json"))
    t = res.get("target") or {}
    if not res.get("pass") or not isinstance(t.get("path"), str) or not S.LIB_FILE_RE.fullmatch(t["path"]):
        raise ValueError("the check job's result is not a pass with a target in the library's pattern")
    library = os.path.join(proj, "addons", "freqshow", "library")
    S.copy_tree(lib, library)
    with open(freq, "rb") as f:
        sound = json.loads(f.read().decode("utf-8"))
    placed = S.place(library, t, sound)
    src = S.sample_source(lib)
    if src:
        dst = os.path.join(proj, *CARRIER.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy(os.path.join(lib, *src[:3], src[3] + ".freq"), dst)
    return placed


def run_cli(cli, args, timeout=600):
    """(exit code, stdout, stderr) of the CLI; a launch failure or a timeout is exit code -1 with the reason."""
    try:
        r = subprocess.run(list(cli) + args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.SubprocessError) as e:
        return -1, "", "%s: %s" % (type(e).__name__, e)


def first_line(*texts):
    for t in texts:
        for line in (t or "").splitlines():
            if line.strip():
                return line.strip()[:300]
    return ""


def cli_version(cli):
    """The version in VERSION.json beside the CLI (the release zip carries it), else None."""
    try:
        v = S.read_json(os.path.join(os.path.dirname(os.path.abspath(cli[-1])), "VERSION.json")).get("version")
        return v if isinstance(v, str) and v else None
    except (OSError, ValueError, AttributeError):
        return None


def render_job(lib, out, freq, cli, work, clip):
    """See the module text (ci.py render). cli is the command as a list (the exe, or an interpreter and a script)."""
    rep = {"version": cli_version(cli), "gate": None, "role": None, "clip": None, "seconds": None, "peak_dbfs": None,
           "render_error": None}

    def finish(code):
        with open(os.path.join(out, "render.json"), "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(rep, indent=1, ensure_ascii=False) + "\n")
        log(json.dumps(rep, ensure_ascii=False))
        return code

    proj = os.path.join(work, "proj")
    try:
        placed = stage(lib, out, freq, proj)
    except (OSError, ValueError, KeyError, UnicodeDecodeError) as e:
        rep["gate"] = {"pass": False, "fail": [{"rule": "-", "message": "the Sound could not be staged (%s)" % e}]}
        return finish(1)
    code, so, se = run_cli(cli, ["format", placed, "-o", placed], 120)
    if code != 0:
        log("format: exit %d %s" % (code, first_line(se, so)))
    code, so, se = run_cli(cli, ["library-gate", placed, "--project", proj, "--json"])
    log(so + se)
    try:
        g = json.loads(so)["sounds"][0]
        rep["gate"] = {"pass": bool(g.get("pass")) and code == 0,
                       "fail": [{"rule": str(f.get("rule")), "message": str(f.get("message"))} for f in g.get("fail") or []]}
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        rep["gate"] = {"pass": False, "fail": [{"rule": "-", "message": "the library gate gave no report (exit %d: %s)"
                                                % (code, first_line(se, so))}]}
    if not rep["gate"]["pass"] and not rep["gate"]["fail"]:
        rep["gate"]["fail"] = [{"rule": "-", "message": "the library gate exited %d" % code}]
    code, so, se = run_cli(cli, ["info", placed, "--json"], 120)
    try:
        rep["role"] = json.loads(so).get("role")
    except (ValueError, AttributeError):
        pass
    args = ["render", placed, "-o", os.path.abspath(clip), "--json"]
    if rep["role"] == "effect":
        wav = os.path.join(work, "carrier.wav")
        run_cli(cli, ["render", os.path.join(proj, *CARRIER.split("/")), "-o", wav, "--seconds", "4", "--seed", "1"], 120)
        args += ["--input", wav]
    elif rep["role"] == "instrument":
        for n in NOTES:
            args += ["--note", n]
    if os.path.exists(clip):
        os.remove(clip)
    code, so, se = run_cli(cli, args, 300)
    try:
        r = json.loads(so)["renders"][0]
        rep["seconds"], rep["peak_dbfs"] = float(r["seconds"]), float(r["peak_dbfs"])
    except (ValueError, KeyError, IndexError, TypeError):
        pass
    if code == 0 and os.path.isfile(clip):
        rep["clip"] = os.path.basename(clip)
    else:
        rep["render_error"] = "exit %d: %s" % (code, first_line(se, so))
    return finish(0 if rep["gate"]["pass"] else 1)


def main(argv):
    if not argv or argv[0] not in ("check", "approve", "apply", "render"):
        print(__doc__)
        return 2
    mode = argv[0]
    if mode == "render":
        o = S.opts(argv[1:], ("--out", "--freq", "--library", "--cli", "--work", "--clip"))
        return render_job(os.path.abspath(o["--library"]), os.path.abspath(o["--out"]), o["--freq"], [os.path.abspath(o["--cli"])],
                          os.path.abspath(o["--work"]), o["--clip"])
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
