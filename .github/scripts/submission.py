#!/usr/bin/env python3
"""Submissions to the FreqShow audio library (FreqShow docs/library.md section 12.3). Standard library only.

  submission.py gate    --body BODY.md --library DIR [--path kind/category/family] [--name NAME]
                        [--stage LIBDIR] [--out RESULT.json]
      parse the issue body, run the submission gates S1-S9 against the library DIR; with --stage and a pass,
      LIBDIR becomes a copy of DIR with the Sound placed (library_id, library_version, family.json for a new
      family). Prints the result JSON; exit 0 on a pass, 1 otherwise.
  submission.py approve --body BODY.md --library DIR [--path ...] [--name ...] [--out RESULT.json]
      the same gates, then the Sound is placed in DIR itself (JSON with two-space indent, not the engine's
      canonical form) and manifest.json is regenerated. A local tool: the review Action commits the Sound only as
      `freqshow format` writes it (ci.py engine, ci.py apply).
  submission.py sample  --library DIR --out BODY.md
      a valid body (the library's Wind as sounds/wind/general/wind_sample.freq; without Wind, the first Synth Sound
      of the tree) for the Actions' push-time test.
  submission.py command --comment COMMENT.md
      parse a review comment: {"command": "approve"|"reject"|"unknown"|null, "force", "path", "name", "reason"}; the
      command word in any case; /force-approve is "approve" with force true (it approves past a failed library gate);
      "unknown" for a first word that starts like a command and is none (reason: the word).
  submission.py comment --result RESULT.json [--artifact-url URL] [--artifact-name NAME]
                        [--render RENDER.json] [--render-job RESULT]
      the Markdown of the Action's comment on the issue; URL is the workflow run that holds the submitted recipe
      as the artifact NAME (e.g. issue-12.freq: a zip holding that file). On a pass, RENDER is the render job's
      report (ci.py render: the library gate's verdict, the clip, its length and peak, the CLI's version) and
      RESULT that job's result (success, failure, cancelled, skipped): with RESULT and no readable RENDER the
      comment says the engine did not run and why.
  submission.py verdict --result RESULT.json [--render RENDER.json]
      prints yes when the submission gates and (when RENDER is readable) the library gate passed, else no.
  submission.py reply   --command COMMAND.json      the comment for a /reject or an unknown command.
  submission.py approved --result RESULT.json --url URL [--engine ENGINE.json] [--force]
      the comment on an approved issue; with --force, it says the approval was forced and lists the library gate's
      failures from ENGINE (ci.py engine's report) that it overrode.
  submission.py event   --event $GITHUB_EVENT_PATH [--body BODY.md] [--comment COMMENT.md]
      write the issue body and the comment body from the event payload to files (never through the environment).

No engine runs here: ci.py render runs the FreqShow CLI in the render job; the reviewer listens in the FreqShow app.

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
               full UCS name "CATEGORY / FAMILY" in upper case (exactly one " / "), required for sounds, "" otherwise;
               in an existing category its category part must be the tree's (category_ucs). It is written to the
               new family.json with the title and description ({kind, category, family, ucs, title, pattern: "",
               description}).
  category_new no longer sent. In a body written before 2026-12-05 only its `ucs` is read, as a fallback for a
               missing family_new.ucs (a bare "CATEGORY" is joined to the family); the rest is ignored. A body with
               neither fails S6 (the app's gates read it the same way).
  /approve kind/category/family  a reviewer's path may name a family or category not there yet: it is created.
               When the path keeps the body's family, the body's family_new gives its title, description and UCS;
               otherwise it is titled from its folder name with an empty description (the approve comment asks the
               reviewer to write one), its UCS from the tree's category part, else the body's, else the category
               folder name in upper case.

  S9 text fields (2026-12-05): every field of the block is a string (null or missing reads as ""; family_new an
               object or null; other keys are ignored). After stripping the characters up to U+0020 at either end,
               lengths in characters (code points): a new family's title 3 to 48, one line, printable (no Unicode
               category Cc or Cf, no U+2028/U+2029), starting with a letter, no two spaces in a row; its description
               20 to 160, one line, printable, ending with a full stop; for sounds its ucs matched whole by UCS_RE;
               the note at most 1,000 characters and 20 lines, printable but for new lines; app_version "" or three
               numbers. family_new's texts are read only for a family that does not exist and is kept from the body,
               and only when given (an empty one is S6's, and so is a ucs that is not "X / Y" in upper case).

The gates S1-S9 here and in the app (project/app/editor/submit/fq_submit_gates.gd) are the same rules, order and
messages; change both together. test_submission.py's TEXT_VECTORS and the app's suite_gates.gd hold the same vectors.
"""
from __future__ import annotations

import base64
import binascii
import gzip
import io
import json
import math
import os
import re
import shutil
import sys
import unicodedata
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import manifest  # noqa: E402

MARKER = "<!-- freqshow-submission v1 -->"
MAX_BYTES = 102400
MAX_READ = 2 * 1024 * 1024   # S1: a gz block is decoded this far at most; a larger file is "over 2 MB"
MAX_DEPTH = 64               # S2: levels of nested objects and arrays (the deepest shipped Sound has 13)
BOM = b"\xef\xbb\xbf"        # S2: a file that starts with a UTF-8 byte order mark is refused
SOUNDS_PER_FAMILY = 20       # S8
FAMILIES_PER_CATEGORY = 30   # S8
SUBMIT_KINDS = ("sounds", "instruments", "effects")
KINDS = ("sounds", "instruments", "effects", "parts")   # every kind folder of the tree
FORBIDDEN_KEYS = ("link", "file", "use", "shared", "tracks")
# Matched whole (fullmatch: "$" would also match before a final newline, so "wind\n" would pass).
FOLDER_RE = re.compile(r"[a-z][a-z0-9_]{0,23}")   # N1: folders start with a letter, at most 24
NAME_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")     # S7: start with a letter, at most 32
# S9 text fields: lengths in characters (code points) after strip(EDGE)
TITLE_MIN, TITLE_MAX = 3, 48
DESCRIPTION_MIN, DESCRIPTION_MAX = 20, 160
UCS_RE = re.compile(r"[A-Z][A-Z0-9-]{0,23} / [A-Z][A-Z0-9-]{0,23}")   # matched whole
NOTE_MAX, NOTE_LINES = 1000, 20
VERSION_RE = re.compile(r"[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}")        # matched whole; "" allowed
SHOW_MAX = 40                # a value in an S9 message: at most this many characters, then an ellipsis
EDGE = "".join(chr(i) for i in range(33))   # what the app's strip_edges removes: U+0000 to U+0020
LINE_BREAKS = ("\n", "\r", "\u2028", "\u2029")
# The library files an approve may write (the apply job refuses any other path from the gate job).
LIB_FILE_RE = re.compile(r"(sounds|instruments|effects)/[a-z0-9_]+/[a-z0-9_]+/[a-z0-9_]+\.(freq|json)|manifest\.json")
FENCE_RE = re.compile(r"^(?P<fence>`{3,}|~{3,})[ \t]*(?P<info>[^\n`]*?)[ \t]*\n(?P<body>.*?)\n?^(?P=fence)[ \t]*$",
                      re.M | re.S)


class Fail(Exception):
    pass


def folder_ok(s):
    return isinstance(s, str) and FOLDER_RE.fullmatch(s) is not None


def name_ok(s):
    return isinstance(s, str) and NAME_RE.fullmatch(s) is not None


def hidden(ch):
    """A control (Cc) or format character (Cf: zero-width, bidi override, BOM), or a line or paragraph separator."""
    return unicodedata.category(ch) in ("Cc", "Cf") or ch in "\u2028\u2029"


def hidden_char(s, allow=""):
    """The code of the first hidden character of s, those in allow aside; -1 when there is none."""
    for ch in s:
        if ch not in allow and hidden(ch):
            return ord(ch)
    return -1


def show_text(s):
    """A text in an S9 message as the app writes it (fq_submit_gates.gd show_text): the first 40 characters (then an
    ellipsis), hidden characters as \\n, \\r, \\t or \\uXXXX, in single quotes."""
    return "'%s'" % escape_hidden(s[:SHOW_MAX] + ("\u2026" if len(s) > SHOW_MAX else ""))


def escape_hidden(s):
    """s with each hidden character written as \\n, \\r, \\t or \\uXXXX (lower-case hex, at least four digits)."""
    esc = {"\n": "\\n", "\r": "\\r", "\t": "\\t"}
    return "".join(esc.get(ch, "\\u%04x" % ord(ch)) if hidden(ch) else ch for ch in s)


def type_name(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "a boolean"
    if isinstance(v, (int, float)):
        return "a number"
    if isinstance(v, list):
        return "a list"
    if isinstance(v, dict):
        return "an object"
    if isinstance(v, str):
        return "a string"
    return type(v).__name__


def _line_problem(s):
    if any(b in s for b in LINE_BREAKS):
        return "must be one line"
    c = hidden_char(s)
    return "must hold only printable characters (it has U+%04X)" % c if c >= 0 else ""


def title_problem(s):
    """S9: what is wrong with a new family's title ("" when nothing); s is stripped."""
    if not TITLE_MIN <= len(s) <= TITLE_MAX:
        return "must be %d to %d characters (it has %d)" % (TITLE_MIN, TITLE_MAX, len(s))
    why = _line_problem(s)
    if why:
        return why
    if not s[0].isalpha():
        return "must start with a letter"
    if "  " in s:
        return "must not hold two spaces in a row"
    return ""


def description_problem(s):
    if not DESCRIPTION_MIN <= len(s) <= DESCRIPTION_MAX:
        return "must be %d to %d characters (it has %d)" % (DESCRIPTION_MIN, DESCRIPTION_MAX, len(s))
    why = _line_problem(s)
    if why:
        return why
    return "" if s.endswith(".") else "must end with a full stop"


def ucs_problem(s):
    if UCS_RE.fullmatch(s) is None:
        return ("must be CATEGORY / FAMILY: capitals A-Z, digits and -, each part starting with a letter and at most 24 "
                "characters")
    return ""


def note_problem(s):
    if len(s) > NOTE_MAX:
        return "must be at most %d characters (it has %d)" % (NOTE_MAX, len(s))
    lines = s.count("\n") + 1
    if lines > NOTE_LINES:
        return "must be at most %d lines (it has %d)" % (NOTE_LINES, lines)
    c = hidden_char(s, "\n")
    return "must hold only printable characters and new lines (it has U+%04X)" % c if c >= 0 else ""


def version_problem(s):
    return "must be three numbers like 0.9.0" if s and VERSION_RE.fullmatch(s) is None else ""


def show(v):
    """A value in a gate message, as the app writes it (fq_submit_gates.gd _repr): None, true/false, 'text', 2."""
    if v is None:
        return "None"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return "'%s'" % v
    if isinstance(v, float) and math.isfinite(v) and v.is_integer():
        return str(int(v))
    return str(v)


def nesting(data):
    """The deepest nesting of objects and arrays in JSON bytes (brackets inside strings not counted); stops counting
    past MAX_DEPTH. Checked before parsing, so a deep file fails S2 the same way here and in the app."""
    depth = top = 0
    in_str = esc = False
    for b in data:
        if in_str:
            if esc:
                esc = False
            elif b == 0x5C:
                esc = True
            elif b == 0x22:
                in_str = False
        elif b == 0x22:
            in_str = True
        elif b == 0x7B or b == 0x5B:
            depth += 1
            if depth > top:
                top = depth
                if top > MAX_DEPTH:
                    break
        elif b == 0x7D or b == 0x5D:
            depth -= 1
    return top


def _no_constant(name):
    raise ValueError("%s is not JSON" % name)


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
    # checked before parsing: whether json.loads raises RecursionError depends on the platform's C stack limit
    if nesting(b["json submission"].encode("utf-8")) > MAX_DEPTH:
        raise Fail("S2", "the `json submission` block is nested too deeply")
    try:
        sub = json.loads(b["json submission"])
    except ValueError as e:
        raise Fail("S2", "the `json submission` block is not JSON: %s" % e)
    except RecursionError:
        raise Fail("S2", "the `json submission` block is nested too deeply")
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
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as g:
                data = g.read(MAX_READ + 1)   # the real size for S1's message, up to 2 MB
        except (OSError, EOFError, zlib.error) as e:
            raise Fail("S2", "the `text freq-gz` block is not gzip: %s" % e)
    else:
        raise Fail("S2", "no `json freq` or `text freq-gz` block")
    return sub, data


def parse_command(text):
    """The command word is read in any case (`/Approve` is `/approve`, as GitHub's startsWith that starts the job).
    `/force-approve` takes the same path and name as `/approve` and sets force.
    A first word that starts like a command but is none (`/approved`, `/reject:`) is "unknown", the word in reason."""
    text = text.replace("\r\n", "\n").strip()
    first = text.split("\n", 1)[0].strip()
    rest = text.split("\n", 1)[1].strip() if "\n" in text else ""
    out = {"command": None, "force": False, "path": None, "name": None, "reason": ""}
    words = first.split()
    if not words:
        return out
    word = words[0].lower()
    if word in ("/approve", "/force-approve"):
        out["command"], out["force"] = "approve", word == "/force-approve"
        for w in words[1:3]:
            if "/" in w and out["path"] is None:
                out["path"] = w.strip("/")
            elif out["name"] is None:
                out["name"] = w
    elif word == "/reject":
        out["command"] = "reject"
        out["reason"] = (" ".join(words[1:]) + ("\n" + rest if rest else "")).strip()
    elif word.startswith("/approve") or word.startswith("/reject") or word.startswith("/force"):
        out["command"] = "unknown"
        out["reason"] = words[0]
    return out


# ------------------------------------------------------------------ the library
def read_json(path):
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def families(lib, kind, category):
    """{family: its family.json (a dict)} of <kind>/<category>/: the families that exist (a folder holding a
    family.json). Empty when the category does not exist."""
    out = {}
    if kind not in KINDS or not folder_ok(category):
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
    """A category's UCS name: the part before " / " in its families' ucs, from the first family in name order that has
    one. Should the tree's families disagree, that first one is the category's name (the others are not consulted)."""
    for fj in fams.values():
        u = str(fj.get("ucs") or "")
        if " / " in u:
            return u.split(" / ", 1)[0].strip()
    return ""


def ucs_ok(u):
    """A family's UCS name: "CATEGORY / FAMILY", upper case, exactly one " / " between two parts that are both there."""
    p = u.split(" / ")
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
        cu = "%s / %s" % (cu, sub["family"].upper().replace("_", "-"))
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

    # S1 size (a gz block is decoded at most MAX_READ + 1 bytes far: larger is "over 2 MB")
    if len(data) > MAX_READ:
        fail("S1", "the file is over 2 MB; at most %d (100 KB)" % MAX_BYTES)
    elif len(data) > MAX_BYTES:
        fail("S1", "the file is %d bytes; at most %d (100 KB)" % (len(data), MAX_BYTES))
    # S2 JSON: no byte order mark, at most MAX_DEPTH levels deep, parses, an object, format the number 1, a type
    sound = None
    if len(data) <= MAX_BYTES:   # a larger file is not read further
        if data.startswith(BOM):
            fail("S2", "the file starts with a UTF-8 byte order mark (BOM): save it without one")
        elif nesting(data) > MAX_DEPTH:
            fail("S2", "the file is nested too deeply (more than %d levels)" % MAX_DEPTH)
        else:
            try:
                sound = json.loads(data.decode("utf-8"), parse_constant=_no_constant)
            except (UnicodeDecodeError, ValueError) as e:
                fail("S2", "the recipe is not JSON: %s" % e)
            except RecursionError:
                fail("S2", "the file is nested too deeply (more than %d levels)" % MAX_DEPTH)
    if sound is not None:
        fmt = sound.get("format") if isinstance(sound, dict) else None
        if not isinstance(sound, dict):
            fail("S2", "the recipe is not a Sound (not a JSON object)")
            sound = None
        elif isinstance(fmt, bool) or not isinstance(fmt, (int, float)) or fmt != 1:
            # the number 1 (1 or 1.0: the app's JSON reads every number as a float); true is not 1
            fail("S2", "the recipe's format is %s; must be 1" % show(fmt))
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
        if not folder_ok(category):
            fail("S5", "category '%s' must be lowercase a-z, digits and _, start with a letter, at most 24 characters"
                 % category)
        elif fams:
            cat_ok = True
        elif isinstance(fam_new, dict) or path_override:
            cat_ok = is_new_cat = True
        else:
            fail("S5", "category '%s' does not exist yet: propose a new family in it" % category)
    # S6 family: it exists (<kind>/<category>/<family>/family.json), or it is new with a title, a description and, for
    # sounds, its UCS name, whose category part is the one the category's families use. A reviewer's path into a family
    # not there yet creates it: the body's title and description when the path keeps the body's family, else titled
    # from its folder name with an empty description (the approve comment asks the reviewer to write one).
    is_new, fam_ucs, fam_title, fam_desc = False, "", "", ""
    kept = not path_override or (kind, category, family) == (sub.get("kind"), sub.get("category"), sub.get("family"))
    if not folder_ok(family):
        fail("S6", "family '%s' must be lowercase a-z, digits and _, start with a letter, at most 24 characters" % family)
    elif cat_ok and family not in fams:
        proposed = (isinstance(fam_new, dict) and str(fam_new.get("title", "")).strip(EDGE)
                    and str(fam_new.get("description", "")).strip(EDGE))
        if kept and proposed:
            is_new = True
            fam_title, fam_desc = str(fam_new["title"]).strip(EDGE), str(fam_new["description"]).strip(EDGE)
        elif path_override:
            is_new = True
            fam_title = from_folder(family)
        else:
            fail("S6", "family '%s' does not exist under %s/%s and no new family title and description were given"
                 % (family, kind, category))
        if is_new and kind == "sounds":
            given = submitted_ucs(sub)
            # The category's UCS name in the tree; should its families disagree, the first in name order (category_ucs).
            part = category_ucs(fams)
            if path_override and not (kept and given):
                # a reviewer's path elsewhere: the category part from the tree, else from the submitted UCS when the
                # category is the same, else (a reviewer's new category) its folder name
                if not part and given and category == sub.get("category"):
                    part = given.split(" / ", 1)[0].strip()
                if not part:
                    part = category.upper().replace("_", "-")
                fam_ucs = "%s / %s" % (part, family.upper().replace("_", "-"))
            else:
                fam_ucs = given
            if not ucs_ok(fam_ucs):
                is_new = False
                fail("S6", "new family '%s' needs its UCS name in family_new.ucs: \"CATEGORY / FAMILY\" in upper case "
                     "(got %s)" % (family, show(fam_ucs)))
            elif part and fam_ucs.split(" / ")[0].strip() != part:
                is_new = False
                fail("S6", "new family '%s' has the UCS name '%s': it must start with '%s / ' like the other families "
                     "of %s/%s" % (family, fam_ucs, part, kind, category))
    # S7 name
    if not name_ok(name):
        fail("S7", "name '%s' must be lowercase a-z, digits and _, start with a letter, at most 32 characters" % name)
    elif folder_ok(category) and kind in SUBMIT_KINDS and isinstance(family, str):
        fdir = os.path.join(lib, kind, category, family)
        if os.path.exists(os.path.join(fdir, name + ".freq")):
            fail("S7", "%s/%s/%s/%s.freq already exists" % (kind, category, family, name))
        elif "%s/%s" % (category, name) in used_ids(lib, category):
            fail("S7", "the id %s/%s is taken (by a Sound or a retired Sound)" % (category, name))
    # S8 limits
    if cat_ok and folder_ok(family):
        n = len(freq_files(os.path.join(lib, kind, category, family)))
        if n + 1 > SOUNDS_PER_FAMILY:
            fail("S8", "family %s/%s/%s would hold %d Sounds (max %d)" % (kind, category, family, n + 1, SOUNDS_PER_FAMILY))
        if is_new and len(fams) + 1 > FAMILIES_PER_CATEGORY:
            fail("S8", "category %s/%s would hold %d families (max %d)"
                 % (kind, category, len(fams) + 1, FAMILIES_PER_CATEGORY))
    # S9 text fields (the module text). family_new's texts only for a family that does not exist, kept from the body.
    new_fam = isinstance(fam_new, dict) and kept and not (isinstance(family, str) and family in fams)
    for k in ("kind", "category", "family", "family_new", "name", "app_version", "note"):
        v = sub.get(k)
        if k == "family_new":
            if v is not None and not isinstance(v, dict):
                fail("S9", "family_new must be an object or null (got %s)" % type_name(v))
                continue
            for sk in ("title", "description", "ucs"):
                sv = v.get(sk) if isinstance(v, dict) else None
                if sv is not None and not isinstance(sv, str):
                    fail("S9", "family_new.%s must be a string (got %s)" % (sk, type_name(sv)))
                    continue
                st = (sv or "").strip(EDGE)
                if not new_fam or not st or (sk == "ucs" and (kind != "sounds" or not ucs_ok(st))):
                    continue
                why = (title_problem if sk == "title" else description_problem if sk == "description" else ucs_problem)(st)
                if why:
                    fail("S9", "family_new.%s %s %s" % (sk, show_text(st), why))
            continue
        if v is not None and not isinstance(v, str):
            fail("S9", "%s must be a string (got %s)" % (k, type_name(v)))
            continue
        s = (v or "").strip(EDGE)
        why = version_problem(s) if k == "app_version" else note_problem(s) if k == "note" else ""
        if why:
            fail("S9", "%s %s %s" % (k, show_text(s), why))
    target = None
    if not fails:
        target = {"kind": kind, "category": category, "family": family, "name": name,
                  "path": "%s/%s/%s/%s.freq" % (kind, category, family, name),
                  "id": "%s/%s" % (category, name), "category_new": is_new_cat,
                  "family_new": is_new,
                  "family_ucs": fam_ucs if is_new else "",
                  "family_title": fam_title if is_new else "",
                  "family_description": fam_desc if is_new else ""}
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
    try:
        fails, target, sound = run_gates(sub, data, lib, path, name)
    except RecursionError:   # not reached past the nesting check; kept so a deep file can never crash the job
        fails, target, sound = [{"rule": "S2", "message": "the file is nested too deeply (more than %d levels)"
                                 % MAX_DEPTH}], None, None
    res = {"pass": not fails, "failures": fails, "target": target, "bytes": len(data),
           "submission": {k: sub.get(k) for k in ("kind", "category", "family", "family_new", "name",
                                                   "app_version", "note")}}
    return res, sound, data


REVIEW_HEAD = "### For the reviewer"
REJECT_LINE = "- `/reject <reason>` closes the issue with the reason, e.g. `/reject Too close to metal/impact/anvil.`"
ONLY_MAINTAINERS = "Only a command from the repository's owner, a member or a collaborator counts; it must start the comment."
FORCE_LINE = ("- `/force-approve [kind/category/family] [name]` approves despite a failed library gate (the submission "
              "gates must still pass); its comment lists the failures it overrode.")
COMMAND_FORMS = ["- `/approve` adds it as submitted.",
                 "- `/approve sounds/metal/impact` re-files it to kind/category/family (a family not there yet is created).",
                 "- `/approve anvil_ring` renames the file and its id.",
                 "- `/approve sounds/metal/impact anvil_ring` does both.",
                 REJECT_LINE]


def reviewer_lines(res, artifact_name=None, gate_failed=False):
    """The reviewer's instructions every gate comment ends with (the reject form only when the gates failed; the
    force form when the submission gates passed and the library gate failed)."""
    if not res.get("pass"):
        return [REVIEW_HEAD, "", REJECT_LINE, "", ONLY_MAINTAINERS]
    listen = ("1. Listen: download `%s` from the run's Artifacts (a zip), unzip it and open the `.freq` in the FreqShow app."
              % artifact_name) if artifact_name else ("1. Listen: save the recipe in the issue body as a `.freq` file "
                                                      "(a `text freq-gz` block is base64 of its gzip) and open it in the FreqShow app.")
    forms = COMMAND_FORMS[:-1] + ([FORCE_LINE] if gate_failed else []) + COMMAND_FORMS[-1:]
    return [REVIEW_HEAD, "", listen, "2. Comment one command:"] + ["   " + f for f in forms] + [
            "",
            "The gates run again at the final place; a refused approve says why: fix it and comment again. " + ONLY_MAINTAINERS]


def md_text(s):
    """A gate message on one line of a comment: S5-S7 messages echo the submitted text as it is, so hidden characters
    are written as escapes (no line of its own, no header), < as &lt; (no HTML) and @ as &#64; (no mention)."""
    return escape_hidden(s).replace("<", "&lt;").replace("@", "&#64;")


JOB_SAYS = {"skipped": "was skipped", "cancelled": "was cancelled", "failure": "failed before writing its report"}


def number(v, fmt):
    try:
        return fmt % float(v)
    except (TypeError, ValueError):
        return "?"


def suggest_lines(suggest, res):
    """The engine's view of the Sound's place (`freqshow suggest`, via the render report): the top candidate with its
    UCS and score, its reasons, and one line when it is confident and differs from the submitter's choice. A note,
    never a gate. [] for a missing or malformed report."""
    try:
        c = suggest["candidates"][0]
        cat, fam = str(c["category"]), str(c["family"])
        out = ["Suggested: %s / %s (%s), score %.2f" % (md_text(cat), md_text(fam), md_text(str(c.get("ucs") or "no UCS")),
                                                       float(c["score"]))]
        why = [md_text(str(w)) for w in (c.get("why") or [])[:4]]
        if why:
            out[0] += ". " + "; ".join(why) + "."
        t = res.get("target") or {}
        if suggest.get("confident") is True and t and (t.get("category"), t.get("family")) != (cat, fam):
            if t.get("family_new") and not c.get("family_new"):
                out.append("The submitter proposes the new family %s / %s; the engine's first pick is the existing family %s / %s."
                           % (md_text(str(t.get("category"))), md_text(str(t.get("family"))), md_text(cat), md_text(fam)))
            else:
                out.append("The submitter chose %s / %s; the engine's first pick is %s / %s."
                           % (md_text(str(t.get("category"))), md_text(str(t.get("family"))), md_text(cat), md_text(fam)))
        return out
    except (KeyError, IndexError, TypeError, ValueError, AttributeError):
        return []


def engine_lines(render, render_job, artifact_url=None, res=None):
    """(verdict, after) from the render job's report: the library gate's verdict, then the clip's download line and
    the CLI's version. Both [] when neither a report nor the job's result was given."""
    if not isinstance(render, dict):
        if not render_job:
            return [], []
        why = JOB_SAYS.get(render_job, "ended with '%s' and wrote no report" % md_text(str(render_job)).replace("`", "'")[:40])
        log = " (see [the run's log](%s))" % artifact_url if artifact_url and render_job == "failure" else ""
        return ["**Library gate: not run**: the render job %s%s, so there is no engine verdict and no clip." % (why, log)], []
    gate = render.get("gate") if isinstance(render.get("gate"), dict) else {}
    if gate.get("pass"):
        verdict = ["**Library gate: PASS** (the FreqShow CLI's full rule set)."]
    else:
        verdict = ["**Library gate failed:**", ""]
        for f in gate.get("fail") or [{"rule": "-", "message": "no verdict"}]:
            f = f if isinstance(f, dict) else {}
            verdict.append("- `%s` %s" % (md_text(str(f.get("rule"))).replace("`", "'"), md_text(str(f.get("message")))))
    clip = render.get("clip")
    if clip and artifact_url:
        clip = md_text(str(clip)).replace("`", "'")
        after = ["Clip: a render of the Sound (%s s, peak %s dBFS) is under **Artifacts** on [this check's run](%s), "
                 "as `%s` (a zip holding `%s`; sign in to GitHub to download; kept 90 days)."
                 % (number(render.get("seconds"), "%.2f"), number(render.get("peak_dbfs"), "%.2f"), artifact_url,
                    clip, clip)]
    else:
        after = ["Clip unavailable: the render failed (%s)." % md_text(str(render.get("render_error") or "no clip"))]
    sg = suggest_lines(render.get("suggest"), res) if res is not None else []
    if sg:
        after += [""] + sg
    v = render.get("version")
    after += ["", "Engine: FreqShow CLI %s." % (md_text(str(v)).replace("`", "'") if v else "of unknown version")]
    return verdict, after


def comment_markdown(res, artifact_url=None, artifact_name=None, render=None, render_job=None):
    """artifact_url: the workflow run holding the submitted recipe as the artifact artifact_name (and the clip).
    render: the render job's report (ci.py render), render_job: that job's result; see engine_lines."""
    t = res.get("target") or {}
    lines = []
    if res.get("pass"):
        lines.append("**PASS**: `%s` (id `%s`, %s bytes). The submission gates passed." % (t.get("path"), t.get("id"),
                                                                                         res.get("bytes")))
        lines.append("")
        verdict, after = engine_lines(render, render_job, artifact_url, res)
        if verdict:
            lines += verdict + [""]
        if artifact_url:
            name = artifact_name or "the .freq file"
            lines.append("Download: the `.freq` file is under **Artifacts** on [this check's run](%s), as `%s` "
                         "(a zip holding `%s`; sign in to GitHub to download; kept 90 days)." % (artifact_url, name, name))
        else:
            lines.append("Download unavailable: the recipe is in the issue body above.")
        if after:
            lines += [""] + after
    else:
        lines.append("**Gate failed:**")
        lines.append("")
        for f in res.get("failures") or []:
            lines.append("- `%s` %s" % (f.get("rule"), md_text(str(f.get("message")))))
    lines.append("")
    gate = render.get("gate") if isinstance(render, dict) else None
    lines += reviewer_lines(res, (artifact_name or "issue.freq") if artifact_url else None,
                            isinstance(gate, dict) and not gate.get("pass"))
    return "\n".join(lines) + "\n"


def verdict(res, render=None):
    """True when the submission gates passed and, given the render job's report, the library gate too."""
    if not res.get("pass"):
        return False
    gate = render.get("gate") if isinstance(render, dict) else None
    return not isinstance(gate, dict) or bool(gate.get("pass"))


def read_optional(path):
    """The JSON at path, or None when there is no path, no file or no JSON object in it."""
    try:
        d = read_json(path) if path else None
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def reply_markdown(cmd):
    """The comment for a /reject, or for a command word that is none of the commands (parse_command's "unknown")."""
    if cmd.get("command") == "reject":
        return "**Rejected.**" + ("\n\n" + cmd["reason"] if cmd.get("reason") else "") + "\n"
    if cmd.get("command") == "unknown":
        return "\n".join(["Unknown command `%s`: nothing was done. The commands (the first word of the comment, in any "
                          "case):" % str(cmd.get("reason") or "").replace("`", "'"), ""] + COMMAND_FORMS[:-1]
                         + [FORCE_LINE] + COMMAND_FORMS[-1:] + ["", ONLY_MAINTAINERS]) + "\n"
    return ""


def gate_failures(engine):
    """The library gate's failures in ci.py engine's report (engine.json), as comment lines."""
    gate = engine.get("gate") if isinstance(engine, dict) else None
    if not isinstance(gate, dict) or gate.get("pass"):
        return []
    return ["- `%s` %s" % (md_text(str(f.get("rule"))).replace("`", "'"), md_text(str(f.get("message"))))
            for f in (gate.get("fail") or [{"rule": "-", "message": "no verdict"}]) if isinstance(f, dict)]


def approved_markdown(res, url, engine=None, forced=False):
    """The comment on an approved issue: the file's link and, for a new family made with an empty description (a
    reviewer's path to another family than the body's), the reviewer's to-do. forced (a /force-approve): the comment
    says so and lists the library gate's failures from engine (ci.py engine's report) that it overrode."""
    t = res.get("target") or {}
    fails = gate_failures(engine) if forced else []
    if forced and fails:
        lines = ["**Approved (forced)** and added to the library: %s" % url, "",
                 "`/force-approve` overrode these library gate failures:", ""] + fails + [""]
    elif forced:
        lines = ["**Approved (forced)** and added to the library: %s" % url, "",
                 "The library gate passed, so `/force-approve` overrode nothing.", ""]
    else:
        lines = ["**Approved** and added to the library: %s" % url, ""]
    lines += ["It reaches every FreqShow app on its next library sync."]
    if t.get("family_new") and not t.get("family_description"):
        fj = "%s/%s/%s/family.json" % (t.get("kind"), t.get("category"), t.get("family"))
        lines += ["", "**To do:** the new family `%s/%s/%s` was created titled \"%s\" with an empty description: edit "
                  "`%s` on `master` to describe it (and retitle it if needed)."
                  % (t.get("kind"), t.get("category"), t.get("family"), t.get("family_title"), fj)]
    return "\n".join(lines) + "\n"


def sample_source(lib):
    """(kind, category, family, stem) of the Sound the push-time sample copies: the library's Wind when it is there,
    else the first Synth Sound (name order) in a sounds family with room for one more. None when there is none."""
    wind = ("sounds", "wind", "general", "wind")
    cands = [wind] if os.path.isfile(os.path.join(lib, *wind[:3], "wind.freq")) else []
    sdir = os.path.join(lib, "sounds")
    for cat in sorted(os.listdir(sdir)) if os.path.isdir(sdir) else []:
        for fam in families(lib, "sounds", cat):
            for f in freq_files(os.path.join(sdir, cat, fam)):
                cands.append(("sounds", cat, fam, f[:-5]))
    for kind, cat, fam, stem in cands:
        fdir = os.path.join(lib, kind, cat, fam)
        if len(freq_files(fdir)) >= SOUNDS_PER_FAMILY:
            continue
        try:
            d = read_json(os.path.join(fdir, stem + ".freq"))
        except (OSError, ValueError):
            continue
        if isinstance(d, dict) and d.get("type") == "synth":
            return kind, cat, fam, stem
    return None


def write_sample(lib, out):
    """A valid submission body (a library Sound as a new Sound, gzip block) for the Actions' own push-time test: the
    library's Wind as sounds/wind/general/wind_sample.freq when it is there (sample_source otherwise)."""
    src = sample_source(lib)
    if src is None:
        raise SystemExit("no Synth Sound in %s to make the sample from" % lib)
    kind, cat, fam, stem = src
    d = read_json(os.path.join(lib, kind, cat, fam, stem + ".freq"))
    for k in ("library_id", "library_version"):
        d.pop(k, None)
    d["name"] = "%s (sample)" % (d.get("name") or from_folder(stem))
    taken = used_ids(lib, cat)
    name, i = stem[:24] + "_sample", 2
    while "%s/%s" % (cat, name) in taken:
        name, i = "%s_sample%d" % (stem[:22], i), i + 1
    data = (json.dumps(d, indent=2) + "\n").encode("utf-8")
    sub = {"kind": kind, "category": cat, "family": fam, "family_new": None, "name": name,
           "app_version": "", "note": "The Actions' own sample submission."}
    enc = base64.b64encode(gzip.compress(data, mtime=0)).decode("ascii")
    text = "\n".join([MARKER, "", "Sample submission.", "", "```json submission", json.dumps(sub), "```", "",
                      "```text freq-gz"] + [enc[i:i + 76] for i in range(0, len(enc), 76)] + ["```", ""])
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def write_event(event_path, body_out=None, comment_out=None):
    """The issue body and the comment body from the workflow's event payload ($GITHUB_EVENT_PATH), written to files
    as they are (an empty or missing text is written as ""). No environment variable carries them: one is capped at
    128 KiB on Linux, and a 65,536-character body of multi-byte text is larger."""
    with open(event_path, encoding="utf-8") as f:
        ev = json.load(f)
    for out, obj in ((body_out, ev.get("issue")), (comment_out, ev.get("comment"))):
        if out:
            text = (obj or {}).get("body") or ""
            with open(out, "w", encoding="utf-8", newline="") as f:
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
        o = opts(rest, ("--result", "--artifact-url", "--artifact-name", "--render", "--render-job"))
        res = read_json(o["--result"])
        sys.stdout.write(comment_markdown(res, o.get("--artifact-url") or None, o.get("--artifact-name") or None,
                                          read_optional(o.get("--render")), o.get("--render-job") or None))
        return 0
    if cmd == "verdict":
        o = opts(rest, ("--result", "--render"))
        print("yes" if verdict(read_json(o["--result"]), read_optional(o.get("--render"))) else "no")
        return 0
    if cmd == "reply":
        o = opts(rest, ("--command",))
        sys.stdout.write(reply_markdown(read_json(o["--command"])))
        return 0
    if cmd == "approved":
        o = opts(rest, ("--result", "--url", "--engine"), ("--force",))
        sys.stdout.write(approved_markdown(read_json(o["--result"]), o["--url"], read_optional(o.get("--engine")),
                                           bool(o.get("--force"))))
        return 0
    if cmd == "event":
        o = opts(rest, ("--event", "--body", "--comment"))
        write_event(o["--event"], o.get("--body"), o.get("--comment"))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
