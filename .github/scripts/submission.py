#!/usr/bin/env python3
"""Submissions to the FreqShow audio library (FreqShow docs/library.md section 12.3). Standard library only.

  submission.py gate    --body BODY.md --library DIR [--path kind/category/family] [--name NAME]
                        [--stage LIBDIR] [--out RESULT.json]
      parse the issue body, run the submission gates S1-S8 against the library DIR; with --stage and a pass,
      LIBDIR becomes a copy of DIR with the Sound placed (library_id, library_version, family.json, registry
      entries for a new category and family). Prints the result JSON; exit 0 on a pass, 1 otherwise.
  submission.py approve --body BODY.md --library DIR [--path ...] [--name ...] [--out RESULT.json]
      the same gates, then the Sound is placed in DIR itself (JSON with two-space indent, not the engine's
      canonical form) and catalogue.json and manifest.json are regenerated.
  submission.py sample  --library DIR --out BODY.md
      a valid body (the library's Wind as sounds/wind/general/wind_sample.freq) for the Actions' push-time test.
  submission.py command --comment COMMENT.md
      parse a review comment: {"command": "approve"|"reject"|null, "path", "name", "reason"}.
  submission.py comment --result RESULT.json [--artifact-url URL] [--artifact-name NAME]
      the Markdown of the Action's comment on the issue; URL is the workflow run that holds the submitted recipe
      as the artifact NAME (e.g. issue-12.freq: a zip holding that file).

No engine runs here: the reviewer downloads the recipe and listens in the FreqShow app.

The issue body (written by the app): the marker <!-- freqshow-submission v1 -->, a fenced `json submission` block
{"kind", "category", "category_new": {"title", "description", "ucs"} | null, "family",
"family_new": {"title", "description"} | null, "name", "app_version", "note"} (category_new is absent from bodies
written before 2026-12-05: read as null),
and the recipe as a fenced `json freq` block (the file's text; CRLF read as LF; a final newline is added when
missing) or a fenced `text freq-gz` block (base64 of the gzip of the file's exact bytes; whitespace ignored).
Since 2026-12-05 the app puts each block in a <details> element (collapsed on GitHub); fences are found anywhere
in the body, so bodies with and without the wrapper read the same.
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
import catalogue  # noqa: E402
import manifest  # noqa: E402

MARKER = "<!-- freqshow-submission v1 -->"
MAX_BYTES = 102400
SUBMIT_KINDS = ("sounds", "instruments", "effects")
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


def registry_kinds(lib):
    reg = read_json(os.path.join(lib, "categories.json"))
    kinds = reg["kinds"]
    if "_same_as" in kinds.get("parts", {}):
        kinds = dict(kinds)
        kinds["parts"] = kinds[kinds["parts"]["_same_as"]]
    return reg, kinds


def freq_files(folder):
    return sorted(f for f in os.listdir(folder) if f.endswith(".freq")) if os.path.isdir(folder) else []


def used_ids(lib, category):
    """Ids <category>/<name> taken in this category (every kind): live Sounds and retired names."""
    ids = set()
    for kind in catalogue.KINDS:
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
    try:
        for r in read_json(os.path.join(lib, "catalogue.json")).get("sounds", []):
            if r.get("category") == category and r.get("id"):
                ids.add(r["id"])
    except (OSError, ValueError):
        pass
    return ids


def new_category_ok(kind, cat_new):
    """A proposed category's facts are complete: a title and a description, and for sounds its UCS category name."""
    return (isinstance(cat_new, dict) and bool(str(cat_new.get("title", "")).strip())
            and bool(str(cat_new.get("description", "")).strip())
            and (kind != "sounds" or bool(str(cat_new.get("ucs", "")).strip())))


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
    cat_new = sub.get("category_new")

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
    reg, kinds = registry_kinds(lib)
    if kind not in SUBMIT_KINDS:
        fail("S4", "kind '%s' must be sounds, instruments or effects" % kind)
    # S5 category (or a new one: a valid folder name not in the registry, with a title and description; UCS for
    # sounds). A reviewer's path naming a category that exists uses it and ignores a proposal.
    cats = kinds.get(kind, {}) if kind in SUBMIT_KINDS else {}
    is_new_cat = False
    if kind in SUBMIT_KINDS and category in cats and isinstance(cat_new, dict) and not path_override:
        fail("S5", "category '%s' is already in categories.json for %s: choose it instead of proposing it" % (category, kind))
    elif kind in SUBMIT_KINDS and category not in cats:
        if not isinstance(cat_new, dict):
            fail("S5", "category '%s' is not in categories.json for %s" % (category, kind))
        elif not isinstance(category, str) or not FOLDER_RE.match(category):
            fail("S5", "category '%s' must be lowercase a-z, digits and _, start with a letter, at most 24 characters"
                 % category)
        elif new_category_ok(kind, cat_new):
            is_new_cat = True
        else:
            fail("S5", "category '%s' is not in categories.json for %s and no new category %s were given"
                 % (category, kind, "title, description and UCS name" if kind == "sounds" else "title and description"))
    # S6 family
    is_new = False
    if not isinstance(family, str) or not FOLDER_RE.match(family):
        fail("S6", "family '%s' must be lowercase a-z, digits and _, start with a letter, at most 24 characters" % family)
    elif category in cats or is_new_cat:
        if is_new_cat or family not in (cats[category].get("families") or {}):
            if isinstance(fam_new, dict) and str(fam_new.get("title", "")).strip() and str(fam_new.get("description", "")).strip():
                is_new = True
            elif path_override:
                # a reviewer re-filing into a family that does not exist yet: it is created, titled from its folder name
                is_new = True
                fam_new = {"title": " ".join(w.capitalize() for w in family.split("_") if w),
                           "description": "A family of %s %s Sounds." % (str(category).replace("_", " "), family.replace("_", " "))}
            else:
                fail("S6", "family '%s' is not in categories.json under %s/%s and no new family title and description were given"
                     % (family, kind, category))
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
    limits = reg.get("limits", {})
    max_s, max_f = int(limits.get("sounds_per_family", 20)), int(limits.get("families_per_category", 30))
    if (category in cats or is_new_cat) and isinstance(family, str) and FOLDER_RE.match(family):
        n = len(freq_files(os.path.join(lib, kind, category, family)))
        if n + 1 > max_s:
            fail("S8", "family %s/%s/%s would hold %d Sounds (max %d)" % (kind, category, family, n + 1, max_s))
        if is_new:
            nf = 0 if is_new_cat else len(cats[category].get("families") or {})
            if nf + 1 > max_f:
                fail("S8", "category %s/%s would hold %d families (max %d)" % (kind, category, nf + 1, max_f))
    target = None
    if not fails:
        target = {"kind": kind, "category": category, "family": family, "name": name,
                  "path": "%s/%s/%s/%s.freq" % (kind, category, family, name),
                  "id": "%s/%s" % (category, name), "category_new": is_new_cat,
                  "category_title": str(cat_new.get("title", "")).strip() if is_new_cat else "",
                  "category_description": str(cat_new.get("description", "")).strip() if is_new_cat else "",
                  "category_ucs": str(cat_new.get("ucs", "")).strip() if is_new_cat and kind == "sounds" else "",
                  "family_new": is_new,
                  "family_title": (fam_new or {}).get("title", "") if is_new else "",
                  "family_description": (fam_new or {}).get("description", "") if is_new else ""}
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


def ucs_for(kinds, target):
    if target["kind"] != "sounds":
        return ""
    cu = (kinds.get("sounds", {}).get(target["category"]) or {}).get("ucs", "")
    return ("%s / %s" % (cu, target["family"].upper().replace("_", " "))) if cu else ""


def place(lib, target, sound):
    """Writes the registry entries for a new category (first) and a new family, the Sound, and family.json when the
    folder has none. Returns the path."""
    reg_path = os.path.join(lib, "categories.json")
    if target.get("category_new") or target["family_new"]:
        raw = read_json(reg_path)
        if target.get("category_new"):
            entry = {"ucs": target["category_ucs"]} if target["kind"] == "sounds" else {}
            entry.update({"title": target["category_title"], "description": target["category_description"], "families": {}})
            raw["kinds"][target["kind"]][target["category"]] = entry
        if target["family_new"]:
            raw["kinds"][target["kind"]][target["category"]].setdefault("families", {})[target["family"]] = \
                {"ucs": ucs_for(raw["kinds"], target)} if target["kind"] == "sounds" else {}
        with open(reg_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps(raw, indent=1, ensure_ascii=False) + "\n")
    reg, kinds = registry_kinds(lib)
    fdir = os.path.join(lib, target["kind"], target["category"], target["family"])
    os.makedirs(fdir, exist_ok=True)
    fjp = os.path.join(fdir, "family.json")
    if not os.path.exists(fjp):
        # A new family: title and description from the submission. A planned family (in categories.json, no folder
        # yet): the registry's ucs, a title from the folder name and a generic line, as the app stages it
        # (fq_submit.gd stage()), so the app's library gate (P2) does not fail on something the submitter cannot change.
        cat, fam = target["category"], target["family"]
        if target["family_new"]:
            ucs, title, desc = ucs_for(kinds, target), target["family_title"], target["family_description"]
        else:
            entry = (kinds.get(target["kind"], {}).get(cat) or {}).get("families", {}).get(fam) or {}
            ucs = entry.get("ucs", ucs_for(kinds, target))
            title = " ".join(w.capitalize() for w in fam.split("_") if w)
            desc = "A family of %s %s Sounds." % (cat.replace("_", " "), fam.replace("_", " "))
        fj = {"kind": target["kind"], "category": cat, "family": fam, "ucs": ucs,
              "title": title.strip(), "pattern": "", "description": desc.strip()}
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
           "submission": {k: sub.get(k) for k in ("kind", "category", "category_new", "family", "family_new", "name",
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
            cat, notes = catalogue.write(lib)
            res["catalogue_notes"] = notes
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
