#!/usr/bin/env python3
"""Submissions to the FreqShow audio library (FreqShow docs/library.md section 12.3). Standard library only.

  submission.py gate    --body BODY.md --library DIR [--path kind/category/family] [--name NAME]
                        [--stage LIBDIR] [--out RESULT.json]
      parse the issue body, run the submission gates S1-S8 against the library DIR; with --stage and a pass,
      LIBDIR becomes a copy of DIR with the Sound placed (library_id, library_version, family.json for a new
      family). Prints the result JSON; exit 0 on a pass, 1 otherwise.
  submission.py approve --body BODY.md --library DIR [--path ...] [--name ...] [--out RESULT.json]
      the same gates, then the Sound is placed in DIR itself (JSON with two-space indent, not the engine's
      canonical form) and manifest.json is regenerated.
  submission.py sample  --library DIR --out BODY.md
      a valid body (the library's Wind as sounds/wind/general/wind_sample.freq) for the Actions' push-time test.
  submission.py command --comment COMMENT.md
      parse a review comment: {"command": "approve"|"reject"|null, "path", "name", "reason"}.
  submission.py comment --result RESULT.json [--artifact-url URL] [--artifact-name NAME]
      the Markdown of the Action's comment on the issue; URL is the workflow run that holds the submitted recipe
      as the artifact NAME (e.g. issue-12.freq: a zip holding that file).

No engine runs here: the reviewer downloads the recipe and listens in the FreqShow app.

The tree is the registry (2026-12-05): the kinds are fixed (KINDS); a category exists when <kind>/<category>/ holds
at least one family folder with a family.json; a family exists when <kind>/<category>/<family>/family.json exists.
A category has no facts of its own: its UCS name is the part before " / " in its families' ucs. The limits are
SOUNDS_PER_FAMILY and FAMILIES_PER_CATEGORY below.

The issue body (written by the app): the marker <!-- freqshow-submission v1 -->, a fenced `json submission` block
{"kind", "category", "family", "family_new": {"title", "description", "ucs"} | null, "name", "app_version", "note"},
and the recipe as a fenced `json freq` block (the file's text; CRLF read as LF; a final newline is added when
missing) or a fenced `text freq-gz` block (base64 of the gzip of the file's exact bytes; whitespace ignored).
Since 2026-12-05 the app puts each block in a <details> element (collapsed on GitHub); fences are found anywhere
in the body, so bodies with and without the wrapper read the same.

  family_new   required when the family does not exist (S6), and so when the category does not exist (S5: a new
               category is a new family in a new folder); ignored when the family exists. `ucs` is the family's
               full UCS name "CATEGORY / FAMILY" in upper case, required for sounds, "" otherwise; it is written to
               the new family.json with the title and description ({kind, category, family, ucs, title,
               pattern: "", description}).
  category_new no longer sent. In a body written before 2026-12-05 only its `ucs` is read, as a fallback for a
               missing family_new.ucs (a bare "CATEGORY" is joined to the family); the rest is ignored. A body with
               neither, in an existing category, takes the category part from the tree.
  /approve kind/category/family  a reviewer's path may name a family or category not there yet: it is created,
               titled from its folder name unless the body's family_new applies, its UCS from the tree's category
               part, else the body's, else the category folder name in upper case.
"""
from __future__ import annotations

import base64
import binascii
import gzip
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import manifest  # noqa: E402

MARKER = "<!-- freqshow-submission v1 -->"
MAX_BYTES = 102400
SOUNDS_PER_FAMILY = 20       # S8
FAMILIES_PER_CATEGORY = 30   # S8
SUBMIT_KINDS = ("sounds", "instruments", "effects")
KINDS = ("sounds", "instruments", "effects", "parts")   # every kind folder of the tree
FORBIDDEN_KEYS = ("link", "file", "use", "shared", "tracks")
FOLDER_RE = re.compile(r"^[a-z][a-z0-9_]{0,23}$")   # N1: folders start with a letter, at most 24
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,31}$")     # S7: start with a letter, at most 32
FENCE_RE = re.compile(r"^(?P<fence>`{3,}|~{3,})[ \t]*(?P<info>[^\n`]*?)[ \t]*\n(?P<body>.*?)\n?^(?P=fence)[ \t]*$",
                      re.M | re.S)


class Fail(Exception):
    pass


# ------------------------------------------------------------------ parsing
def blocks(body):
    """{info string: content} of the fenced code blocks (first one of each info string wins)."""
    out = {}
    for m in FENCE_RE.finditer(body):
        info = " ".join(m.group("info").split())
        out.setdefault(info, m.group("body"))
    return out


def parse_body(body):
    """(submission dict, file bytes). Raises Fail(rule, message) on a malformed body."""
    body = body.replace("\r\n", "\n").replace("\r", "\n")
    if MARKER not in body:
        raise Fail("S2", "the issue body has no submission marker")
    b = blocks(body)
    if "json submission" not in b:
        raise Fail("S2", "no `json submission` block")
    try:
        sub = json.loads(b["json submission"])
    except ValueError as e:
        raise Fail("S2", "the `json submission` block is not JSON: %s" % e)
    if not isinstance(sub, dict):
        raise Fail("S2", "the `json submission` block is not an object")
    if "json freq" in b:
        text = b["json freq"]
        if not text.endswith("\n"):
            text += "\n"
        data = text.encode("utf-8")
    elif "text freq-gz" in b:
        try:
            raw = base64.b64decode("".join(b["text freq-gz"].split()), validate=True)
        except (binascii.Error, ValueError) as e:
            raise Fail("S2", "the `text freq-gz` block is not base64: %s" % e)
        try:
            with gzip.GzipFile(fileobj=__import__("io").BytesIO(raw)) as g:
                data = g.read(MAX_BYTES + 1)
        except (OSError, EOFError) as e:
            raise Fail("S2", "the `text freq-gz` block is not gzip: %s" % e)
    else:
        raise Fail("S2", "no `json freq` or `text freq-gz` block")
    return sub, data


def parse_command(text):
    text = text.replace("\r\n", "\n").strip()
    first = text.split("\n", 1)[0].strip()
    rest = text.split("\n", 1)[1].strip() if "\n" in text else ""
    out = {"command": None, "path": None, "name": None, "reason": ""}
    words = first.split()
    if not words:
        return out
    if words[0] == "/approve":
        out["command"] = "approve"
        for w in words[1:3]:
            if "/" in w and out["path"] is None:
                out["path"] = w.strip("/")
            elif out["name"] is None:
                out["name"] = w
    elif words[0] == "/reject":
        out["command"] = "reject"
        out["reason"] = (" ".join(words[1:]) + ("\n" + rest if rest else "")).strip()
    return out


# ------------------------------------------------------------------ the library
def read_json(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def families(lib, kind, category):
    """{family: its family.json (a dict)} of <kind>/<category>/: the families that exist (a folder holding a
    family.json). Empty when the category does not exist."""
    out = {}
    if kind not in KINDS or not isinstance(category, str) or not FOLDER_RE.match(category):
        return out
    cdir = os.path.join(lib, kind, category)
    if not os.path.isdir(cdir):
        return out
    for fam in sorted(os.listdir(cdir)):
        fjp = os.path.join(cdir, fam, "family.json")
        if os.path.isfile(fjp):
            try:
                fj = read_json(fjp)
            except (OSError, ValueError):
                fj = {}
            out[fam] = fj if isinstance(fj, dict) else {}
    return out


def category_ucs(fams):
    """A category's UCS name: the part before " / " in its families' ucs (the first family that has one)."""
    for fj in fams.values():
        u = str(fj.get("ucs") or "")
        if " / " in u:
            return u.split(" / ", 1)[0].strip()
    return ""


def ucs_ok(u):
    """A family's UCS name: "CATEGORY / FAMILY", upper case, both parts present."""
    p = u.split(" / ", 1)
    return len(p) == 2 and bool(p[0].strip()) and bool(p[1].strip()) and u == u.upper()


def from_folder(name):
    return " ".join(w.capitalize() for w in name.split("_") if w)


def freq_files(folder):
    return sorted(f for f in os.listdir(folder) if f.endswith(".freq")) if os.path.isdir(folder) else []


def used_ids(lib, category):
    """Ids <category>/<name> taken in this category, found by walking the tree (every kind): each Sound's file name
    and library_id, and the names family.json lists as retired."""
    ids = set()
    for kind in KINDS:
        cdir = os.path.join(lib, kind, category)
        if not os.path.isdir(cdir):
            continue
        for fam in os.listdir(cdir):
            fdir = os.path.join(cdir, fam)
            for f in freq_files(fdir):
                ids.add("%s/%s" % (category, f[:-5]))
                try:
                    lid = read_json(os.path.join(fdir, f)).get("library_id")
                    if lid:
                        ids.add(lid)
                except (OSError, ValueError):
                    pass
            fjp = os.path.join(fdir, "family.json")
            if os.path.exists(fjp):
                try:
                    for stem, e in (read_json(fjp).get("sounds") or {}).items():
                        if isinstance(e, dict) and e.get("retired"):
                            ids.add("%s/%s" % (category, stem))
                except (OSError, ValueError):
                    pass
    return ids


def submitted_ucs(sub):
    """The family UCS the body gives: family_new.ucs; else (bodies before 2026-12-05) category_new.ucs, whole when it
    holds " / ", else as the category part joined to the submitted family. "" when neither is there."""
    fn, cn = sub.get("family_new"), sub.get("category_new")
    u = str(fn.get("ucs") or "").strip() if isinstance(fn, dict) else ""
    if u:
        return u
    cu = str(cn.get("ucs") or "").strip() if isinstance(cn, dict) else ""
    if cu and " / " not in cu and isinstance(sub.get("family"), str):
        cu = "%s / %s" % (cu, sub["family"].upper().replace("_", " "))
    return cu


def walk(obj, fn, path="$"):
    fn(obj, path)
    if isinstance(obj, dict):
        for k, v in obj.items():
            walk(v, fn, "%s.%s" % (path, k))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            walk(v, fn, "%s[%d]" % (path, i))


# ------------------------------------------------------------------ the gates
def run_gates(sub, data, lib, path_override=None, name_override=None):
    """Returns (failures [{rule, message}], target dict or None, decoded Sound or None)."""
    fails = []

    def fail(rule, msg):
        fails.append({"rule": rule, "message": msg})

    kind, category, family = sub.get("kind"), sub.get("category"), sub.get("family")
    if path_override:
        parts = path_override.split("/")
        if len(parts) != 3:
            fail("S4", "the path '%s' is not kind/category/family" % path_override)
        else:
            kind, category, family = parts
    name = name_override or sub.get("name")
    fam_new = sub.get("family_new")

    # S1 size
    if len(data) > MAX_BYTES:
        fail("S1", "the file is %d bytes; at most %d (100 KB)" % (len(data), MAX_BYTES))
    # S2 JSON
    sound = None
    if len(data) <= MAX_BYTES:   # a larger file is not read further (the gz block is decoded only that far)
        try:
            sound = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as e:
            fail("S2", "the recipe is not JSON: %s" % e)
    if sound is not None:
        if not isinstance(sound, dict):
            fail("S2", "the recipe is not a Sound (not a JSON object)")
            sound = None
        elif sound.get("format") != 1:
            fail("S2", "the recipe's format is %r; must be 1" % (sound.get("format"),))
        elif not isinstance(sound.get("type"), str):
            fail("S2", "the recipe has no type: not a Sound")
    # S3 synth only
    if isinstance(sound, dict):
        found = []

        def visit(o, p):
            if isinstance(o, dict):
                for k in FORBIDDEN_KEYS:
                    if k in o:
                        found.append("'%s' at %s" % (k, p))
                if o.get("type") in ("layered", "recorded"):
                    found.append("a %s Sound at %s" % (o["type"], p))
                if isinstance(o.get("embed"), dict) and o["embed"].get("type", "synth") != "synth":
                    found.append("a %s Sound at %s.embed" % (o["embed"].get("type"), p))
        walk(sound, visit)
        top = "" if sound.get("type") == "synth" else "type is '%s'; only Synth Sounds can be submitted" % sound.get("type")
        found = [f for f in found if not (f.startswith("a ") and f.endswith(" at $"))]   # the top type is said above
        if found:
            more = " and %d more" % (len(found) - 3) if len(found) > 3 else ""
            top += ("; " if top else "") + "the Sound must be self-contained: found %s%s" % (", ".join(found[:3]), more)
        if top:
            fail("S3", top)
    # S4 kind
    if kind not in SUBMIT_KINDS:
        fail("S4", "kind '%s' must be sounds, instruments or effects" % kind)
    # S5 category: it exists in the tree (a folder <kind>/<category>/ with a family.json under it), or it is new (a
    # valid folder name) and the family is proposed as new with it. A reviewer's path may name a new category.
    fams = families(lib, kind, category) if kind in SUBMIT_KINDS else {}
    cat_ok = is_new_cat = False
    if kind in SUBMIT_KINDS:
        if not isinstance(category, str) or not FOLDER_RE.match(category):
            fail("S5", "category '%s' must be lowercase a-z, digits and _, start with a letter, at most 24 characters"
                 % category)
        elif fams:
            cat_ok = True
        elif isinstance(fam_new, dict) or path_override:
            cat_ok = is_new_cat = True
        else:
            fail("S5", "category '%s' does not exist yet: propose a new family in it" % category)
    # S6 family: it exists (<kind>/<category>/<family>/family.json), or it is new with a title, a description and, for
    # sounds, its UCS name. A reviewer's path into a family not there yet creates it, titled from its folder name.
    is_new, fam_ucs = False, ""
    if not isinstance(family, str) or not FOLDER_RE.match(family):
        fail("S6", "family '%s' must be lowercase a-z, digits and _, start with a letter, at most 24 characters" % family)
    elif cat_ok and family not in fams:
        if isinstance(fam_new, dict) and str(fam_new.get("title", "")).strip() and str(fam_new.get("description", "")).strip():
            is_new = True
        elif path_override:
            is_new = True
            fam_new = {"title": from_folder(family),
                       "description": "A family of %s %s Sounds." % (category.replace("_", " "), family.replace("_", " "))}
        else:
            fail("S6", "family '%s' does not exist under %s/%s and no new family title and description were given"
                 % (family, kind, category))
        if is_new and kind == "sounds":
            given = submitted_ucs(sub)
            moved = (category, family) != (sub.get("category"), sub.get("family"))
            if given and not moved:
                fam_ucs = given
            else:
                # a reviewer's path elsewhere (or an old body with no UCS): the category part from the tree, else from
                # the submitted UCS when the category is the same, else (a reviewer's new category) its folder name
                part = category_ucs(fams)
                if not part and given and category == sub.get("category"):
                    part = given.split(" / ", 1)[0].strip()
                if not part and path_override:
                    part = category.upper().replace("_", " ")
                fam_ucs = "%s / %s" % (part, family.upper().replace("_", " ")) if part else ""
            if not ucs_ok(fam_ucs):
                is_new = False
                fail("S6", "new family '%s' needs its UCS name in family_new.ucs: \"CATEGORY / FAMILY\" in upper case "
                     "(got %r)" % (family, fam_ucs))
    # S7 name
    if not isinstance(name, str) or not NAME_RE.match(name):
        fail("S7", "name '%s' must be lowercase a-z, digits and _, start with a letter, at most 32 characters" % name)
    elif isinstance(category, str) and FOLDER_RE.match(category) and kind in SUBMIT_KINDS and isinstance(family, str):
        fdir = os.path.join(lib, kind, category, family)
        if os.path.exists(os.path.join(fdir, name + ".freq")):
            fail("S7", "%s/%s/%s/%s.freq already exists" % (kind, category, family, name))
        elif "%s/%s" % (category, name) in used_ids(lib, category):
            fail("S7", "the id %s/%s is taken (by a Sound or a retired Sound)" % (category, name))
    # S8 limits
    if cat_ok and isinstance(family, str) and FOLDER_RE.match(family):
        n = len(freq_files(os.path.join(lib, kind, category, family)))
        if n + 1 > SOUNDS_PER_FAMILY:
            fail("S8", "family %s/%s/%s would hold %d Sounds (max %d)" % (kind, category, family, n + 1, SOUNDS_PER_FAMILY))
        if is_new and len(fams) + 1 > FAMILIES_PER_CATEGORY:
            fail("S8", "category %s/%s would hold %d families (max %d)"
                 % (kind, category, len(fams) + 1, FAMILIES_PER_CATEGORY))
    target = None
    if not fails:
        target = {"kind": kind, "category": category, "family": family, "name": name,
                  "path": "%s/%s/%s/%s.freq" % (kind, category, family, name),
                  "id": "%s/%s" % (category, name), "category_new": is_new_cat,
                  "family_new": is_new,
                  "family_ucs": fam_ucs if is_new else "",
                  "family_title": str((fam_new or {}).get("title", "")).strip() if is_new else "",
                  "family_description": str((fam_new or {}).get("description", "")).strip() if is_new else ""}
    return fails, target, sound


# ------------------------------------------------------------------ placing a Sound
def with_library_keys(sound, lid):
    """The Sound with library_id and library_version 1, placed after tags (the canonical key order)."""
    out, placed = {}, False
    for k, v in sound.items():
        if k in ("library_id", "library_version"):
            continue
        out[k] = v
        if k == "tags":
            out["library_id"], out["library_version"], placed = lid, 1, True
    if not placed:
        out["library_id"], out["library_version"] = lid, 1
    return out


def place(lib, target, sound):
    """Writes family.json for a new family (its folder, and a new category's, are created) and the Sound. Returns the
    Sound's path. Nothing else is written: the tree is the registry."""
    fdir = os.path.join(lib, target["kind"], target["category"], target["family"])
    os.makedirs(fdir, exist_ok=True)
    fjp = os.path.join(fdir, "family.json")
    if target["family_new"] and not os.path.exists(fjp):
        fj = {"kind": target["kind"], "category": target["category"], "family": target["family"],
              "ucs": target["family_ucs"], "title": target["family_title"], "pattern": "",
              "description": target["family_description"]}
        with open(fjp, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(fj, indent=1, ensure_ascii=False) + "\n")
    fp = os.path.join(fdir, target["name"] + ".freq")
    with open(fp, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(with_library_keys(sound, target["id"]), indent=2, ensure_ascii=False) + "\n")
    return fp


def copy_tree(src, dst):
    if os.path.exists(dst):
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".git", ".github", "*.uid"))


# ------------------------------------------------------------------ results and comments
def evaluate(body, lib, path=None, name=None):
    try:
        sub, data = parse_body(body)
    except Fail as e:
        return {"pass": False, "failures": [{"rule": e.args[0], "message": e.args[1]}], "target": None,
                "submission": None, "bytes": None}, None, None
    fails, target, sound = run_gates(sub, data, lib, path, name)
    res = {"pass": not fails, "failures": fails, "target": target, "bytes": len(data),
           "submission": {k: sub.get(k) for k in ("kind", "category", "family", "family_new", "name",
                                                   "app_version", "note")}}
    return res, sound, data


REVIEW_HEAD = "### For the reviewer"
REJECT_LINE = "- `/reject <reason>` closes the issue with the reason, e.g. `/reject Too close to metal/impact/anvil.`"
ONLY_MAINTAINERS = "Only a command from the repository's owner, a member or a collaborator counts; it must start the comment."


def reviewer_lines(res, artifact_name=None):
    """The reviewer's instructions every gate comment ends with (the reject form only when the gates failed)."""
    if not res.get("pass"):
        return [REVIEW_HEAD, "", REJECT_LINE, "", ONLY_MAINTAINERS]
    listen = ("1. Listen: download `%s` from the run's Artifacts (a zip), unzip it and open the `.freq` in the FreqShow app."
              % artifact_name) if artifact_name else         ("1. Listen: save the recipe in the issue body as a `.freq` file (a `text freq-gz` block is base64 of its gzip) "
         "and open it in the FreqShow app.")
    return [REVIEW_HEAD, "", listen,
            "2. Comment one command:",
            "   - `/approve` adds it as submitted.",
            "   - `/approve sounds/metal/impact` re-files it to kind/category/family (a family not there yet is created).",
            "   - `/approve anvil_ring` renames the file and its id.",
            "   - `/approve sounds/metal/impact anvil_ring` does both.",
            "   " + REJECT_LINE,
            "",
            "The gates run again at the final place; a refused approve says why: fix it and comment again. " + ONLY_MAINTAINERS]


def comment_markdown(res, artifact_url=None, artifact_name=None):
    """artifact_url: the workflow run holding the submitted recipe as the artifact artifact_name."""
    t = res.get("target") or {}
    lines = []
    if res.get("pass"):
        lines.append("**PASS**: `%s` (id `%s`, %s bytes). The submission gates passed." % (t.get("path"), t.get("id"),
                                                                                         res.get("bytes")))
        lines.append("")
        if artifact_url:
            name = artifact_name or "the .freq file"
            lines.append("Download: the `.freq` file is under **Artifacts** on [this check's run](%s), as `%s` "
                         "(a zip holding `%s`; sign in to GitHub to download; kept 90 days)." % (artifact_url, name, name))
        else:
            lines.append("Download unavailable: the recipe is in the issue body above.")
    else:
        lines.append("**Gate failed:**")
        lines.append("")
        for f in res.get("failures") or []:
            lines.append("- `%s` %s" % (f.get("rule"), f.get("message")))
    lines.append("")
    lines += reviewer_lines(res, (artifact_name or "issue.freq") if artifact_url else None)
    return "\n".join(lines) + "\n"


def write_sample(lib, out):
    """A valid submission body (the library's Wind as a new Sound, gzip block) for the Actions' own push-time test."""
    with open(os.path.join(lib, "sounds", "wind", "general", "wind.freq"), encoding="utf-8") as f:
        d = json.load(f)
    for k in ("library_id", "library_version"):
        d.pop(k, None)
    d["name"] = "Wind (sample)"
    data = (json.dumps(d, indent=2) + "\n").encode("utf-8")
    sub = {"kind": "sounds", "category": "wind", "family": "general", "family_new": None, "name": "wind_sample",
           "app_version": "ci", "note": "The Actions' own sample submission."}
    enc = base64.b64encode(gzip.compress(data, mtime=0)).decode("ascii")
    text = "\n".join([MARKER, "", "Sample submission.", "", "```json submission", json.dumps(sub), "```", "",
                      "```text freq-gz"] + [enc[i:i + 76] for i in range(0, len(enc), 76)] + ["```", ""])
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def write_out(res, out):
    text = json.dumps(res, indent=1, ensure_ascii=False) + "\n"
    if out:
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
    sys.stdout.write(text)


def opts(argv, names, flags=()):
    o, it = {}, iter(argv)
    for a in it:
        if a in flags:
            o[a] = True
        elif a in names:
            o[a] = next(it, None)
        else:
            raise SystemExit("unknown argument %s\n\n%s" % (a, __doc__))
    return o


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd, rest = argv[0], argv[1:]
    if cmd in ("gate", "approve"):
        o = opts(rest, ("--body", "--library", "--path", "--name", "--stage", "--out"))
        body = open(o["--body"], encoding="utf-8").read()
        lib = os.path.abspath(o["--library"])
        res, sound, data = evaluate(body, lib, o.get("--path"), o.get("--name"))
        if res["pass"] and cmd == "gate" and o.get("--stage"):
            stage = os.path.abspath(o["--stage"])
            copy_tree(lib, stage)
            res["staged_file"] = place(stage, res["target"], sound)
        if res["pass"] and cmd == "approve":
            res["written"] = place(lib, res["target"], sound)
            _, m = manifest.update(lib)
            res["manifest_version"] = m["version"]
        write_out(res, o.get("--out"))
        return 0 if res["pass"] else 1
    if cmd == "sample":
        o = opts(rest, ("--library", "--out"))
        write_sample(os.path.abspath(o["--library"]), o["--out"])
        return 0
    if cmd == "command":
        o = opts(rest, ("--comment",))
        write_out(parse_command(open(o["--comment"], encoding="utf-8").read()), None)
        return 0
    if cmd == "comment":
        o = opts(rest, ("--result", "--artifact-url", "--artifact-name"))
        res = read_json(o["--result"])
        sys.stdout.write(comment_markdown(res, o.get("--artifact-url") or None, o.get("--artifact-name") or None))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
