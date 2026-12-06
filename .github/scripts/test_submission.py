#!/usr/bin/env python3
"""Self-test of submission.py, ci.py and manifest.py (no engine, no network, standard library only).

  python -I .github/scripts/test_submission.py

Works on a fixture library it builds in a temporary folder (make_library): nothing of this repository's tree is read,
so adding or removing a Sound can never fail it. Exit 1 on the first failed check.
"""
from __future__ import annotations

import base64
import contextlib
import copy
import gzip
import io
import json
import os
import re
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
WORKFLOWS = os.path.join(os.path.dirname(HERE), "workflows")
sys.path.insert(0, HERE)
import ci  # noqa: E402
import manifest  # noqa: E402
import submission as S  # noqa: E402

CHECKS = 0

WIND = {"format": 1, "type": "synth", "name": "Wind", "description": "An outdoor wind bed.", "tags": ["wind", "loop"],
        "library_id": "wind/wind", "library_version": 1, "seed": 7, "length": 4.0,
        "units": [{"id": "n", "type": "noise@1"}, {"id": "f", "type": "svf@1", "in": "n", "cutoff": 800}], "out": "f"}
CRUNCH = {"format": 1, "type": "synth", "role": "effect", "name": "Crunch", "description": "Bit crush.",
          "tags": ["distortion"], "library_id": "distortion/crunch", "library_version": 1,
          "units": [{"id": "c", "type": "crush@1", "bits": 6}], "out": "c"}


def check(cond, what):
    global CHECKS
    CHECKS += 1
    if not cond:
        print("FAIL: %s" % what)
        sys.exit(1)


def put(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def family_json(kind, cat, fam, ucs, title):
    return {"kind": kind, "category": cat, "family": fam, "ucs": ucs, "title": title, "pattern": "",
            "description": "The %s family." % fam}


def make_library(root, wind=True):
    """The fixture: sounds/wind/general (wind.freq), sounds/wind/vegetation (wind_breeze.freq), effects/distortion/
    digital (crunch.freq), each with its family.json; a README and manifest.json. wind=False leaves out general."""
    put(os.path.join(root, "README.md"), "A fixture library.\n")
    put(os.path.join(root, ".gitignore"), "*.uid\n")
    fams = [("sounds", "wind", "vegetation", "WIND / VEGETATION", "Wind in vegetation",
             {"wind_breeze": dict(WIND, name="Breeze", library_id="wind/wind_breeze")}),
            ("effects", "distortion", "digital", "", "Digital", {"crunch": CRUNCH})]
    if wind:
        fams.insert(0, ("sounds", "wind", "general", "WIND / GENERAL", "Wind", {"wind": WIND}))
    for kind, cat, fam, ucs, title, sounds in fams:
        put(os.path.join(root, kind, cat, fam, "family.json"),
            json.dumps(family_json(kind, cat, fam, ucs, title), indent=1) + "\n")
        for stem, d in sounds.items():
            put(os.path.join(root, kind, cat, fam, stem + ".freq"), json.dumps(d, indent=2) + "\n")
    manifest.update(root)


def body(sub, freq_bytes=None, gz=False, marker=True, details=True):
    """The app's body: since 2026-12-05 each block sits in a <details> element (details=False: the earlier form)."""
    o = ["<details><summary>Submission data (read by the Action)</summary>", ""] if details else []
    c = ["", "</details>"] if details else []
    parts = [S.MARKER if marker else "", "", "A Sound for the library."] + [""] + o + ["```json submission",
             json.dumps(sub), "```"] + c + [""]
    if details:
        parts += ["<details><summary>The recipe: %s.freq (%d B)</summary>" % (sub.get("name", "x"), len(freq_bytes or b"")), ""]
    if gz:
        enc = base64.b64encode(gzip.compress(freq_bytes)).decode("ascii")
        parts += ["```text freq-gz"] + [enc[i:i + 76] for i in range(0, len(enc), 76)] + ["```"]
    else:
        parts += ["```json freq", freq_bytes.decode("utf-8").rstrip("\n"), "```"]
    return "\r\n".join(parts + c) + "\r\n"   # GitHub stores issue bodies with CRLF


def sub_of(**kw):
    d = {"kind": "sounds", "category": "wind", "family": "general", "family_new": None, "name": "wind_gusty",
         "app_version": "0.6.0", "note": "test"}
    d.update(kw)
    return d


def freq_bytes(d):
    return (json.dumps(d, indent=2) + "\n").encode("utf-8")


def rules(res):
    return [f["rule"] for f in res["failures"]]


def msg(res, i=0):
    return res["failures"][i]["message"] if len(res["failures"]) > i else ""


def main():
    tmp = tempfile.mkdtemp(prefix="freqshow_sub_")
    try:
        lib = os.path.join(tmp, "lib")
        make_library(lib)
        wind = json.load(open(os.path.join(lib, "sounds/wind/general/wind.freq"), encoding="utf-8"))
        for k in ("library_id", "library_version"):
            wind.pop(k, None)
        wind["name"] = "Wind (gusty)"
        good = freq_bytes(wind)
        test_basics(tmp, lib, wind, good)
        test_parity(tmp, lib, wind, good)
        test_text_fields(tmp, lib, good)
        test_families(tmp, lib, wind, good)
        test_commands_and_comments(tmp, lib, good)
        test_refile(tmp, lib, good)
        test_ci(tmp, lib, good)
        test_render_job(tmp, good)
        test_engine_job(tmp, good)
        test_sample_and_event(tmp)
        test_workflows()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("test_submission: %d checks passed" % CHECKS)
    return 0


def test_basics(tmp, lib, wind, good):
    # a valid Synth
    res, sound, data = S.evaluate(body(sub_of(), good), lib)
    check(res["pass"], "valid synth passes: %s" % res["failures"])
    check(data == good, "json freq block decodes to the exact file (CRLF read as LF)")
    check(res["target"]["path"] == "sounds/wind/general/wind_gusty.freq", "target path")
    check(res["target"]["id"] == "wind/wind_gusty", "target id")

    # the gz path decodes the exact bytes
    res, sound, data = S.evaluate(body(sub_of(), good, gz=True), lib)
    check(res["pass"] and data == good, "gz path passes with identical bytes: %s" % res["failures"])

    # the earlier body form (no <details> wrappers, tickets before 2026-12-05) reads the same
    res, sound, data = S.evaluate(body(sub_of(), good, details=False), lib)
    check(res["pass"] and data == good, "body without <details> wrappers passes with identical bytes")
    res, sound, data = S.evaluate(body(sub_of(), good, gz=True, details=False), lib)
    check(res["pass"] and data == good, "gz body without <details> wrappers passes")

    # a Layered file
    layered = {"format": 1, "type": "layered", "name": "Layer", "tracks": [{"blocks": [
        {"id": "a", "sound": {"embed": {"type": "synth", "units": []}}, "length": 1}]}]}
    res, _, _ = S.evaluate(body(sub_of(), freq_bytes(layered)), lib)
    check(rules(res) == ["S3"], "layered fails S3: %s" % rules(res))
    check("tracks" in msg(res), "S3 names the tracks key")

    # a Synth with an effects slot carrying a link
    linked = copy.deepcopy(wind)
    linked["effects"] = [{"id": "room", "sound": {"link": "addons/freqshow/library/effects/space/reverb/room.freq"}}]
    res, _, _ = S.evaluate(body(sub_of(), freq_bytes(linked)), lib)
    check(rules(res) == ["S3"] and "'link'" in msg(res), "effects link fails S3: %s" % res["failures"])

    # a Synth embedding a Recorded Sound
    rec = copy.deepcopy(wind)
    rec["effects"] = [{"id": "x", "sound": {"embed": {"type": "recorded", "file": "a.wav"}}}]
    res, _, _ = S.evaluate(body(sub_of(), freq_bytes(rec)), lib)
    check(rules(res) == ["S3"], "embedded recorded fails S3: %s" % rules(res))

    # bad category, bad kind, parts
    res, _, _ = S.evaluate(body(sub_of(category="lasers"), good), lib)
    check(rules(res) == ["S5"] and "does not exist yet" in msg(res), "unknown category fails S5: %s" % res["failures"])
    res, _, _ = S.evaluate(body(sub_of(kind="parts"), good), lib)
    check("S4" in rules(res), "parts fails S4: %s" % rules(res))

    # unknown family with no new-family facts
    res, _, _ = S.evaluate(body(sub_of(family="squall"), good), lib)
    check(rules(res) == ["S6"] and "does not exist" in msg(res), "unknown family without family_new fails S6: %s" % res["failures"])
    res, _, _ = S.evaluate(body(sub_of(family="Squall Big"), good), lib)
    check(rules(res) == ["S6"], "bad family name fails S6: %s" % rules(res))

    # duplicate name (same folder), id taken in another family of the category, bad name
    res, _, _ = S.evaluate(body(sub_of(name="wind"), good), lib)
    check(rules(res) == ["S7"], "duplicate file fails S7: %s" % rules(res))
    res, _, _ = S.evaluate(body(sub_of(name="wind_breeze"), good), lib)
    check(rules(res) == ["S7"] and "taken" in msg(res), "id taken elsewhere fails S7: %s" % res["failures"])
    res, _, _ = S.evaluate(body(sub_of(name="Wind-2"), good), lib)
    check(rules(res) == ["S7"], "bad name fails S7: %s" % rules(res))

    # ids are found by walking the tree (no index file): another kind's folder, a library_id, a retired name
    ids = os.path.join(tmp, "ids")
    S.copy_tree(lib, ids)
    roots = sorted(f for f in os.listdir(ids) if f.endswith(".json"))
    check(roots == ["manifest.json"], "no index or registry file at the root: %s" % roots)
    os.makedirs(os.path.join(ids, "parts/wind/bits"))
    shutil.copy(os.path.join(ids, "sounds/wind/general/wind.freq"), os.path.join(ids, "parts/wind/bits/wind_ghost.freq"))
    res, _, _ = S.evaluate(body(sub_of(name="wind_ghost"), good), ids)
    check(rules(res) == ["S7"] and "taken" in msg(res), "an id taken in another kind fails S7: %s" % res["failures"])
    relabelled = dict(json.load(open(os.path.join(ids, "sounds/wind/general/wind.freq"), encoding="utf-8")), library_id="wind/wind_old")
    with open(os.path.join(ids, "sounds/wind/vegetation/wind_new.freq"), "w", encoding="utf-8") as f:
        json.dump(relabelled, f)
    res, _, _ = S.evaluate(body(sub_of(name="wind_old"), good), ids)
    check(rules(res) == ["S7"], "an id held as another file's library_id fails S7: %s" % rules(res))
    fjp = os.path.join(ids, "sounds/wind/general/family.json")
    fj = json.load(open(fjp, encoding="utf-8"))
    fj.setdefault("sounds", {})["wind_gone"] = {"retired": "2026-12-05", "replaced_by": "wind/wind"}
    with open(fjp, "w", encoding="utf-8") as f:
        json.dump(fj, f)
    res, _, _ = S.evaluate(body(sub_of(name="wind_gone"), good), ids)
    check(rules(res) == ["S7"], "a retired id fails S7: %s" % rules(res))
    res, _, _ = S.evaluate(body(sub_of(name="wind_free"), good), ids)
    check(res["pass"], "a free id passes: %s" % res["failures"])
    shutil.rmtree(ids)

    # malformed bodies
    res, _, _ = S.evaluate(body(sub_of(), good, marker=False), lib)
    check(rules(res) == ["S2"], "no marker fails S2")
    res, _, _ = S.evaluate(body(sub_of(), b'{"format": 2, "type": "synth"}\n'), lib)
    check(rules(res) == ["S2"] and msg(res) == "the recipe's format is 2; must be 1", "format 2 fails S2: %s" % res["failures"])
    res, _, _ = S.evaluate(body(sub_of(), b'not json\n'), lib)
    check(rules(res) == ["S2"], "not JSON fails S2: %s" % rules(res))
    res, _, _ = S.evaluate(body(sub_of(), b'{"format": 1, "type": "synth", "x": NaN}\n'), lib)
    check(rules(res) == ["S2"] and "not JSON" in msg(res), "NaN is not JSON (the app's parser refuses it too): %s" % res["failures"])

    # S8: a full family
    fdir = os.path.join(lib, "sounds/wind/general")
    full = os.path.join(tmp, "full")
    S.copy_tree(lib, full)
    for i in range(19):
        shutil.copy(os.path.join(fdir, "wind.freq"), os.path.join(full, "sounds/wind/general/w%s.freq" % chr(97 + i)))
    res, _, _ = S.evaluate(body(sub_of(), good), full)
    check(rules(res) == ["S8"], "a 21st Sound fails S8: %s" % rules(res))
    shutil.rmtree(full)

    # overrides: /approve path and name
    res, _, _ = S.evaluate(body(sub_of(category="lasers"), good), lib, "sounds/wind/vegetation", "wind_rustle")
    check(res["pass"] and res["target"]["path"] == "sounds/wind/vegetation/wind_rustle.freq", "overrides apply: %s" % res)

    # approve a valid Synth into an existing family (on a copy: the fixture stays as built for the later tests)
    lib2 = os.path.join(tmp, "approve")
    S.copy_tree(lib, lib2)
    shutil.copy(os.path.join(lib, "README.md"), lib2)
    v0 = manifest.build(lib2)["version"]
    res, sound, _ = S.evaluate(body(sub_of(), good), lib2)
    fp = S.place(lib2, res["target"], sound)
    placed = json.load(open(fp, encoding="utf-8"))
    keys = list(placed)
    check(placed["library_id"] == "wind/wind_gusty" and placed["library_version"] == 1, "library_id and version set")
    check(keys.index("library_id") == keys.index("tags") + 1, "library_id placed after tags")
    _, m = manifest.update(lib2)
    check(m["version"] != v0 and any(f["path"] == "sounds/wind/general/wind_gusty.freq" for f in m["files"]), "manifest updated")
    check(manifest.main([lib2, "--check"]) == 0, "manifest --check is clean after update")
    written, _ = manifest.update(lib2)
    check(not written, "an unchanged library leaves manifest.json untouched")
    res, _, _ = S.evaluate(body(sub_of(), good), lib2)
    check(rules(res) == ["S7"], "the same submission again fails S7")
    shutil.rmtree(lib2)


def test_parity(tmp, lib, wind, good):
    """The S1-S8 details the app's fq_submit_gates.gd reads the same way (the review of 2026-12-05)."""
    # names and folders are matched whole: "$" would let a final newline through
    for bad in ("wind_zz\n", "wind\n", "a" * 25):
        check(not S.folder_ok(bad), "folder %r is refused" % bad)
    check(S.folder_ok("a" * 24) and S.name_ok("a" * 32) and not S.name_ok("a" * 33) and not S.name_ok("wind_x\n"),
          "folder and name lengths, and a newline in a name")
    res, _, _ = S.evaluate(body(sub_of(family="wind_zz\n", family_new={"title": "Zephyrs", "description": "Soft zephyrs in the long grass.", "ucs": "WIND / ZZ"}), good), lib)
    check(rules(res) == ["S6"] and "at most 24 characters" in msg(res), "a family with a final newline fails S6: %s" % res["failures"])
    res, _, _ = S.evaluate(body(sub_of(name="wind_x\n"), good), lib)
    check(rules(res) == ["S7"], "a name with a final newline fails S7: %s" % res["failures"])
    res, _, _ = S.evaluate(body(sub_of(category="wind\n"), good), lib)
    check(rules(res)[:1] == ["S5"] and "at most 24 characters" in msg(res), "a category with a final newline fails S5: %s" % res["failures"])
    check(S.LIB_FILE_RE.fullmatch("sounds/wind/general/wind.freq") and not S.LIB_FILE_RE.fullmatch("sounds/wind/general/wind.freq\n")
          and not S.LIB_FILE_RE.fullmatch("sounds/../general/x.freq"), "the apply job's path pattern is matched whole")

    # S2 format: the number 1 (1.0 too: the app's JSON reads every number as a float); true is not 1
    res, _, _ = S.evaluate(body(sub_of(), freq_bytes(dict(wind, format=True))), lib)
    check(rules(res) == ["S2"] and msg(res) == "the recipe's format is true; must be 1", "format true fails S2: %s" % res["failures"])
    res, _, _ = S.evaluate(body(sub_of(), freq_bytes(dict(wind, format=1.0))), lib)
    check(res["pass"], "format 1.0 passes: %s" % res["failures"])
    res, _, _ = S.evaluate(body(sub_of(), freq_bytes(dict(wind, format="1"))), lib)
    check(rules(res) == ["S2"] and msg(res) == "the recipe's format is '1'; must be 1", "format '1' fails S2: %s" % res["failures"])
    res, _, _ = S.evaluate(body(sub_of(), b'{"type": "synth"}\n'), lib)
    check(rules(res) == ["S2"] and msg(res) == "the recipe's format is None; must be 1", "no format fails S2: %s" % res["failures"])

    # S1: a gz body over 100 KB says its real size; over 2 MB says so
    big = copy.deepcopy(wind)
    big["description"] = "Wind. " + "x" * 110000
    res, _, _ = S.evaluate(body(sub_of(), freq_bytes(big), gz=True), lib)
    check(rules(res) == ["S1"] and msg(res) == "the file is %d bytes; at most 102400 (100 KB)" % len(freq_bytes(big)),
          "over 100 KB fails S1 only, with the real size: %s" % res["failures"])
    huge = dict(wind, description="x" * (S.MAX_READ + 10))
    res, _, data = S.evaluate(body(sub_of(), freq_bytes(huge), gz=True), lib)
    check(rules(res) == ["S1"] and msg(res) == "the file is over 2 MB; at most 102400 (100 KB)" and len(data) == S.MAX_READ + 1,
          "over 2 MB fails S1, decoded no further: %s" % res["failures"])

    # S2: a byte order mark is refused, in either block
    bom = S.BOM + good
    res, _, _ = S.evaluate(body(sub_of(), bom, gz=True), lib)
    check(rules(res) == ["S2"] and msg(res) == "the file starts with a UTF-8 byte order mark (BOM): save it without one",
          "a BOM in the gz block fails S2: %s" % res["failures"])
    res, _, _ = S.evaluate(body(sub_of(), bom), lib)
    check(rules(res) == ["S2"] and "byte order mark" in msg(res), "a BOM in the json freq block fails S2: %s" % res["failures"])

    # S2: nesting, checked before parsing (64 levels pass, 65 fail; a deep file never crashes the job)
    def nested(levels):
        inner = "[" * (levels - 1) + "]" * (levels - 1)
        return ('{"format": 1, "type": "synth", "deep": %s, "s": "[[[[{{{{"}\n' % inner).encode("utf-8")
    check(S.nesting(nested(64)) == 64, "nesting counts levels, not brackets in strings: %d" % S.nesting(nested(64)))
    res, _, _ = S.evaluate(body(sub_of(), nested(64)), lib)
    check(res["pass"], "64 levels pass: %s" % res["failures"])
    res, _, _ = S.evaluate(body(sub_of(), nested(65)), lib)
    check(rules(res) == ["S2"] and msg(res) == "the file is nested too deeply (more than 64 levels)", "65 levels fail S2: %s" % res["failures"])
    res, _, _ = S.evaluate(body(sub_of(), nested(40000), gz=True), lib)
    check(rules(res) == ["S2"] and "nested too deeply" in msg(res), "40,000 levels fail S2: %s" % res["failures"])
    deep_sub = S.MARKER + "\n```json submission\n" + "[" * 100000 + "]" * 100000 + "\n```\n```json freq\n{}\n```\n"
    res, _, _ = S.evaluate(deep_sub, lib)
    check(rules(res) == ["S2"] and "nested too deeply" in msg(res), "a deep submission block fails S2: %s" % res["failures"])
    out = os.path.join(tmp, "deep_out")
    bp = os.path.join(tmp, "deep_body.md")
    put(bp, deep_sub)
    check(ci.main(["check", "--body", bp, "--library", lib, "--out", out]) == 0, "ci.py check survives a deep body")
    r = json.load(open(os.path.join(out, "result.json"), encoding="utf-8"))
    check(r["pass"] is False and rules(r) == ["S2"], "ci.py writes the S2 failure for a deep body (so a comment is posted)")
    shutil.rmtree(out)

    # S6 UCS: exactly one " / "; required for a new sounds family in an existing category too; its category part is
    # the tree's
    check(not S.ucs_ok("WIND / SQUALL / X") and S.ucs_ok("WIND / SEA GUSTS"), "ucs_ok: exactly one ' / '")
    res, _, _ = S.evaluate(body(sub_of(family="squall", name="wind_squall",
                                       family_new={"title": "Squalls", "description": "Sudden, short squalls of wind.", "ucs": "WIND / SQUALL / X"}), good), lib)
    check(rules(res) == ["S6"] and "UCS" in msg(res), "two ' / ' fail S6: %s" % res["failures"])
    for empty in ("", None):
        fn = {"title": "Squalls", "description": "Sudden, short squalls of wind."}
        if empty is not None:
            fn["ucs"] = empty
        res, _, _ = S.evaluate(body(sub_of(family="squall", name="wind_squall", family_new=fn), good), lib)
        check(rules(res) == ["S6"] and msg(res) == "new family 'squall' needs its UCS name in family_new.ucs: \"CATEGORY / "
              "FAMILY\" in upper case (got '')", "no UCS in an existing category fails S6 (%r): %s" % (empty, res["failures"]))
    res, _, _ = S.evaluate(body(sub_of(family="squall", name="wind_squall",
                                       family_new={"title": "Squalls", "description": "Sudden, short squalls of wind.", "ucs": "GUST / SQUALL"}), good), lib)
    check(rules(res) == ["S6"] and msg(res) == "new family 'squall' has the UCS name 'GUST / SQUALL': it must start with "
          "'WIND / ' like the other families of sounds/wind", "a UCS category part unlike the tree's fails S6: %s" % res["failures"])
    res, _, _ = S.evaluate(body(sub_of(family="squall", name="wind_squall",
                                       family_new={"title": "Squalls", "description": "Sudden, short squalls of wind.", "ucs": "WIND / SQUALL"}), good), lib)
    check(res["pass"] and res["target"]["family_ucs"] == "WIND / SQUALL", "the tree's category part passes: %s" % res["failures"])
    # families that disagree: the first in name order names the category
    odd = os.path.join(tmp, "odd")
    S.copy_tree(lib, odd)
    put(os.path.join(odd, "sounds/wind/aaa/family.json"), json.dumps(family_json("sounds", "wind", "aaa", "AIR / AAA", "A")))
    check(S.category_ucs(S.families(odd, "sounds", "wind")) == "AIR", "disagreeing families: the first in name order")
    res, _, _ = S.evaluate(body(sub_of(family="squall", name="wind_squall",
                                       family_new={"title": "Squalls", "description": "Sudden, short squalls of wind.", "ucs": "WIND / SQUALL"}), good), odd)
    check(rules(res) == ["S6"] and "'AIR / '" in msg(res), "disagreeing families: checked against the first: %s" % res["failures"])
    shutil.rmtree(odd)
    check(S.show(True) == "true" and S.show(None) == "None" and S.show(2.0) == "2" and S.show("x") == "'x'"
          and S.show(1.5) == "1.5", "values in messages read as the app writes them")


# S9: one list of vectors per field, the same as the app's suite_gates.gd (TEXT_VECTORS there): (field, value, why);
# why "" passes. Values are given as they reach the rule (after strip).
UCS_WHY = "must be CATEGORY / FAMILY: capitals A-Z, digits and -, each part starting with a letter and at most 24 characters"
VERSION_WHY = "must be three numbers like 0.9.0"
PRINT = "must hold only printable characters (it has U+%s)"
PRINT_NL = "must hold only printable characters and new lines (it has U+%s)"
TEXT_VECTORS = [
    ("title", "Sea gusts", ""),
    ("title", "Abc", ""),
    ("title", "A" + "b" * 47, ""),
    ("title", "Éclats de verre", ""),
    ("title", "水の音", ""),
    ("title", "Ab", "must be 3 to 48 characters (it has 2)"),
    ("title", "A" + "b" * 48, "must be 3 to 48 characters (it has 49)"),
    ("title", "Door\ncreaks", "must be one line"),
    ("title", "Door\u2028creaks", "must be one line"),
    ("title", "Door\u200bcreaks", PRINT % "200B"),
    ("title", "Door\u202ecreaks", PRINT % "202E"),
    ("title", "Door\tcreaks", PRINT % "0009"),
    ("title", "\ufeffDoor", PRINT % "FEFF"),
    ("title", "1 door", "must start with a letter"),
    ("title", "\u00a0Door", "must start with a letter"),
    ("title", "Door  creaks", "must not hold two spaces in a row"),
    ("description", "Wind blowing in off the sea.", ""),
    ("description", "x" * 19 + ".", ""),
    ("description", "A" + "b" * 158 + ".", ""),
    ("description", "Too short.", "must be 20 to 160 characters (it has 10)"),
    ("description", "A" + "b" * 159 + ".", "must be 20 to 160 characters (it has 161)"),
    ("description", "Wind blowing in off the sea", "must end with a full stop"),
    ("description", "Wind blowing in.\nOff the sea.", "must be one line"),
    ("description", "Wind blowing in\u0007 off the sea.", PRINT % "0007"),
    ("description", "Wind blowing in off the sea.\u2066", PRINT % "2066"),
    ("ucs", "WIND / SEA-GUSTS", ""),
    ("ucs", "SCI-FI / LASER2", ""),
    ("ucs", "W" * 24 + " / " + "G" * 24, ""),
    ("ucs", "WIND / SEA GUSTS", UCS_WHY),
    ("ucs", "WIND/GUSTS", UCS_WHY),
    ("ucs", "WIND / gusts", UCS_WHY),
    ("ucs", "1WIND / GUSTS", UCS_WHY),
    ("ucs", "WIND / -GUSTS", UCS_WHY),
    ("ucs", "W" * 25 + " / GUSTS", UCS_WHY),
    ("ucs", "WIND / GUSTS\n", UCS_WHY),
    ("ucs", "WIND / ÉTÉ", UCS_WHY),
    ("note", "", ""),
    ("note", "Made from scratch.\nListen for the tail.", ""),
    ("note", "x" * 1000, ""),
    ("note", "a\n" * 19 + "a", ""),
    ("note", "x" * 1001, "must be at most 1000 characters (it has 1001)"),
    ("note", "a\n" * 20 + "a", "must be at most 20 lines (it has 21)"),
    ("note", "a\r\nb", PRINT_NL % "000D"),
    ("note", "a\tb", PRINT_NL % "0009"),
    ("note", "a\u200db", PRINT_NL % "200D"),
    ("note", "a\u2029b", PRINT_NL % "2029"),
    ("app_version", "", ""),
    ("app_version", "0.9.0", ""),
    ("app_version", "10.20.300", ""),
    ("app_version", "0.9", VERSION_WHY),
    ("app_version", "ci", VERSION_WHY),
    ("app_version", "1.2.3.4", VERSION_WHY),
    ("app_version", "1000.0.0", VERSION_WHY),
    ("app_version", "0.9.0\n", VERSION_WHY),
    ("app_version", "٠.٩.٠", VERSION_WHY),
]


def test_text_fields(tmp, lib, good):
    """S9 (the app's suite_gates.gd _s9 holds the twins)."""
    rule = {"title": S.title_problem, "description": S.description_problem, "ucs": S.ucs_problem,
            "note": S.note_problem, "app_version": S.version_problem}
    for field, value, why in TEXT_VECTORS:
        check(rule[field](value) == why, "S9 %s %r: %r, not %r" % (field, value, rule[field](value), why))
    check(S.show_text("a\nb\u200b" + "x" * 50) == "'a\\nb\\u200b" + "x" * 36 + "…'", "show_text: %s" % S.show_text("a\nb\u200b" + "x" * 50))
    check(S.show_text("\U000e0001") == "'\\ue0001'" and S.show_text("") == "''", "show_text: a tag character, empty")
    sq = dict(family="squall", name="wind_squall")
    fn = {"title": "Squalls", "description": "Sudden, short squalls of wind.", "ucs": "WIND / SQUALL"}

    def gate(**kw):
        res, _, _ = S.evaluate(body(sub_of(**kw), good), lib)
        return res
    res = gate(**sq, family_new=dict(fn, title="Ab"))
    check(rules(res) == ["S9"] and msg(res) == "family_new.title 'Ab' must be 3 to 48 characters (it has 2)",
          "a short title fails S9: %s" % res["failures"])
    res = gate(**sq, family_new=dict(fn, description="Wind " * 260))
    check(rules(res) == ["S9"] and msg(res) == "family_new.description '" + "Wind " * 8 + "…' must be 20 to 160 "
          "characters (it has 1299)", "a 1,300-character description fails S9: %s" % res["failures"])
    res = gate(**sq, family_new=dict(fn, title="  Squalls  ", description=" Sudden, short squalls of wind.\n"))
    check(res["pass"] and res["target"]["family_title"] == "Squalls", "texts are read stripped: %s" % res["failures"])
    res = gate(**sq, family_new=dict(fn, ucs="WIND / SQUALL GUSTS"))
    check(rules(res) == ["S9"] and msg(res) == "family_new.ucs 'WIND / SQUALL GUSTS' " + UCS_WHY, "a space in a UCS part: %s" % res["failures"])
    res = gate(**sq, family_new=dict(fn, ucs="wind / squall"))
    check(rules(res) == ["S6"], "a UCS not in the S6 form is S6's alone: %s" % res["failures"])
    res = gate(family_new={"title": "T", "description": "D", "ucs": "x y"})
    check(res["pass"], "an existing family ignores family_new's texts: %s" % res["failures"])
    res = gate(kind="effects", category="distortion", family="fuzz", name="fuzz_box", family_new=dict(fn, ucs="any thing"))
    check("S9" not in rules(res), "no UCS rule outside sounds: %s" % res["failures"])
    res = gate(note="a\tb")
    check(rules(res) == ["S9"] and msg(res) == "note 'a\\tb' must hold only printable characters and new lines (it has U+0009)",
          "a tab in the note fails S9: %s" % res["failures"])
    res = gate(note="  Made from scratch.\n\n")
    check(res["pass"], "the note is read stripped: %s" % res["failures"])
    res = gate(note="x" * 1300)
    check(rules(res) == ["S9"] and msg(res).endswith("must be at most 1000 characters (it has 1300)"), "a long note: %s" % res["failures"])
    res = gate(app_version="ci")
    check(rules(res) == ["S9"] and msg(res) == "app_version 'ci' must be three numbers like 0.9.0", "app_version 'ci': %s" % res["failures"])
    res = gate(app_version=None, note=None)
    check(res["pass"], "null app_version and note read as '': %s" % res["failures"])
    sub = sub_of()
    del sub["app_version"], sub["note"]
    res, _, _ = S.evaluate(body(sub, good), lib)
    check(res["pass"], "a body without app_version and note passes: %s" % res["failures"])
    res = gate(extra=5, category_new={"title": 3})
    check(res["pass"], "unknown keys are ignored: %s" % res["failures"])
    for kw, want in ((dict(kind=5), "kind must be a string (got a number)"),
                     (dict(note=["a"]), "note must be a string (got a list)"),
                     (dict(app_version=True), "app_version must be a string (got a boolean)"),
                     (dict(name={"a": 1}), "name must be a string (got an object)"),
                     (dict(family_new="x"), "family_new must be an object or null (got a string)"),
                     (dict(sq, family_new=dict(fn, title=5)), "family_new.title must be a string (got a number)"),
                     (dict(family_new={"title": "T", "ucs": False}), "family_new.ucs must be a string (got a boolean)")):
        res = gate(**kw)
        s9 = [f["message"] for f in res["failures"] if f["rule"] == "S9"]
        check(s9 == [want], "%s: %s" % (want, res["failures"]))
    # the comment writes a message on its line: no header, no HTML, no mention from the submitted text
    res = gate(category="wind\n### Hi @someone <b>x")
    md = S.comment_markdown(res)
    line = [ln for ln in md.splitlines() if ln.startswith("- `S5`")]
    check(len(line) == 1 and "\\n### Hi &#64;someone &lt;b>x" in line[0] and "\n### Hi" not in md, "the S5 line is escaped: %s" % md)


def test_families(tmp, lib, wind, good):
    lib = os.path.join(tmp, "fam")
    make_library(lib)
    # a new family (ucs as the app sends it since 2026-12-05)
    sub = sub_of(family="storm", name="wind_storm",
                 family_new={"title": "Storm wind", "description": "Heavy storm winds over open land.", "ucs": "WIND / STORM"})
    res, sound, _ = S.evaluate(body(sub, good), lib)
    check(res["pass"] and res["target"]["family_new"] and not res["target"]["category_new"], "new family passes: %s" % res["failures"])
    S.place(lib, res["target"], sound)
    fj = json.load(open(os.path.join(lib, "sounds/wind/storm/family.json"), encoding="utf-8"))
    check(fj == {"kind": "sounds", "category": "wind", "family": "storm", "ucs": "WIND / STORM", "title": "Storm wind",
                 "pattern": "", "description": "Heavy storm winds over open land."}, "family.json for the new family: %s" % fj)
    check(list(fj) == list(json.load(open(os.path.join(lib, "sounds/wind/general/family.json"), encoding="utf-8"))),
          "the new family.json has the existing files' fields in their order")
    check(sorted(f for f in os.listdir(lib) if f.endswith(".json")) == ["manifest.json"], "no registry written at the root")
    manifest.update(lib)
    check(manifest.main([lib, "--check"]) == 0, "manifest clean after the new family")
    # the family exists now: a second Sound joins it and family_new is ignored
    res, _, _ = S.evaluate(body(dict(sub, name="wind_gale"), good), lib)
    check(res["pass"] and not res["target"]["family_new"], "the new family exists now: %s" % res["failures"])
    # a family ucs that is not "CATEGORY / FAMILY" in upper case fails S6
    for bad in ("wind / squall", "SQUALL", " / SQUALL"):
        res, _, _ = S.evaluate(body(sub_of(family="squall", name="wind_squall",
                                           family_new={"title": "Squalls", "description": "Sudden, short squalls of wind.", "ucs": bad}), good), lib)
        check(rules(res) == ["S6"] and "UCS" in msg(res), "ucs %r fails S6: %s" % (bad, res["failures"]))
    before = open(os.path.join(lib, "sounds/wind/general/family.json"), encoding="utf-8").read()
    res, sound, _ = S.evaluate(body(sub_of(name="wind_still"), good), lib)
    S.place(lib, res["target"], sound)
    check(open(os.path.join(lib, "sounds/wind/general/family.json"), encoding="utf-8").read() == before,
          "an existing family.json is left as it is")

    # a folder without family.json is not a family, and a category with no family.json is not a category
    os.makedirs(os.path.join(lib, "sounds/wind/empty"))
    res, _, _ = S.evaluate(body(sub_of(family="empty", name="wind_empty"), good), lib)
    check(rules(res) == ["S6"], "a folder without family.json is not a family: %s" % rules(res))
    os.makedirs(os.path.join(lib, "sounds/hollow/nothing"))
    res, _, _ = S.evaluate(body(sub_of(category="hollow", family="nothing", name="hollow_x"), good), lib)
    check(rules(res) == ["S5"], "a category with no family.json is not a category: %s" % rules(res))
    shutil.rmtree(os.path.join(lib, "sounds/hollow"))
    shutil.rmtree(os.path.join(lib, "sounds/wind/empty"))

    # a new effects family gets no UCS
    eff = json.load(open(os.path.join(lib, "effects/distortion/digital/crunch.freq"), encoding="utf-8"))
    for k in ("library_id", "library_version"):
        eff.pop(k, None)
    sub = sub_of(kind="effects", category="distortion", family="fuzz", name="fuzz_box",
                 family_new={"title": "Fuzz", "description": "Square-wave fuzz, hard and bright.", "ucs": ""})
    res, sound, _ = S.evaluate(body(sub, freq_bytes(eff)), lib)
    check(res["pass"], "new effects family passes: %s" % res["failures"])
    S.place(lib, res["target"], sound)
    fj = json.load(open(os.path.join(lib, "effects/distortion/fuzz/family.json"), encoding="utf-8"))
    check(fj["ucs"] == "" and fj["kind"] == "effects" and fj["title"] == "Fuzz", "effects family.json: %s" % fj)

    # a new category: a new family in a new folder; approve writes family.json there
    fam_new = {"title": "Beams", "description": "Long, bright laser beams.", "ucs": "LASERS / BEAM"}
    sub = sub_of(category="lasers", family="beam", name="laser_beam", family_new=fam_new)
    res, sound, _ = S.evaluate(body(sub, good), lib)
    check(res["pass"] and res["target"]["category_new"] and res["target"]["family_new"], "new category passes: %s" % res["failures"])
    check("category_new" not in res["submission"], "the submission record has no category_new")
    S.place(lib, res["target"], sound)
    fj = json.load(open(os.path.join(lib, "sounds/lasers/beam/family.json"), encoding="utf-8"))
    check(fj == {"kind": "sounds", "category": "lasers", "family": "beam", "ucs": "LASERS / BEAM", "title": "Beams",
                 "pattern": "", "description": "Long, bright laser beams."}, "family.json in the new category: %s" % fj)
    check(os.path.exists(os.path.join(lib, "sounds/lasers/beam/laser_beam.freq")), "the Sound in the new category")
    manifest.update(lib)
    check(manifest.main([lib, "--check"]) == 0, "manifest clean after the new category")
    # the category exists now: an old body's category_new.ucs still gives the category part; it must be the tree's
    res, _, _ = S.evaluate(body(sub_of(category="lasers", family="pulse", name="laser_pulse",
                                       category_new={"title": "X", "description": "X", "ucs": "LASERS"},
                                       family_new={"title": "Pulses", "description": "Short laser pulses, one by one."}), good), lib)
    check(res["pass"] and not res["target"]["category_new"] and res["target"]["family_ucs"] == "LASERS / PULSE",
          "an old body's category_new.ucs in the new category: %s" % res)
    res, _, _ = S.evaluate(body(sub_of(category="lasers", family="pulse", name="laser_pulse",
                                       family_new={"title": "Pulses", "description": "Short laser pulses, one by one."}), good), lib)
    check(rules(res) == ["S6"] and "needs its UCS" in msg(res), "no UCS at all fails S6, even in an existing category: %s" % res["failures"])
    res, _, _ = S.evaluate(body(sub_of(category="lasers", family="beam", name="laser_zap",
                                       category_new={"title": "X", "description": "X", "ucs": "LASERS"}), good), lib)
    check(res["pass"] and not res["target"]["category_new"], "an old body proposing an existing category: %s" % res["failures"])
    # a category that does not exist, without a new family, fails S5 only
    res, _, _ = S.evaluate(body(sub_of(category="plasma", family="arc", name="plasma_arc"), good), lib)
    check(rules(res) == ["S5"] and "does not exist yet: propose a new family in it" in msg(res),
          "a new category without a new family fails S5: %s" % res["failures"])
    # a new sounds category needs the family's UCS name; an old body's category_new.ucs supplies the category part
    res, _, _ = S.evaluate(body(sub_of(category="plasma", family="arc", name="plasma_arc",
                                       family_new={"title": "Arcs", "description": "Electric arcs between two points."}), good), lib)
    check(rules(res) == ["S6"] and "UCS" in msg(res), "a new sounds category without UCS fails S6: %s" % res["failures"])
    res, _, _ = S.evaluate(body(sub_of(category="plasma", family="arc", name="plasma_arc",
                                       category_new={"title": "Plasma", "description": "P.", "ucs": "PLASMA"},
                                       family_new={"title": "Arcs", "description": "Electric arcs between two points."}), good), lib)
    check(res["pass"] and res["target"]["category_new"] and res["target"]["family_ucs"] == "PLASMA / ARC",
          "an old body's category_new.ucs as the category part: %s" % res)
    res, _, _ = S.evaluate(body(sub_of(category="Plasma-Guns", family="arc", name="plasma_arc",
                                       family_new={"title": "Arcs", "description": "Electric arcs between two points.", "ucs": "PLASMA / ARC"}), good), lib)
    check(rules(res)[:1] == ["S5"] and "at most 24 characters" in msg(res), "a bad category name fails S5: %s" % res["failures"])
    # a new effects category needs no UCS
    sub = sub_of(kind="effects", category="glitch", family="stutter", name="stutter_fast",
                 family_new={"title": "Stutter", "description": "Repeats of one short slice.", "ucs": ""})
    res, sound, _ = S.evaluate(body(sub, freq_bytes(eff)), lib)
    check(res["pass"] and res["target"]["category_new"], "new effects category passes: %s" % res["failures"])
    S.place(lib, res["target"], sound)
    fj = json.load(open(os.path.join(lib, "effects/glitch/stutter/family.json"), encoding="utf-8"))
    check(fj["ucs"] == "" and fj["category"] == "glitch", "effects category family.json: %s" % fj)

    # S8: a category of 30 families takes no new one (29 does)
    cats = os.path.join(tmp, "cats")
    S.copy_tree(lib, cats)
    have = len(S.families(cats, "sounds", "wind"))
    for i in range(S.FAMILIES_PER_CATEGORY - 1 - have):
        d = os.path.join(cats, "sounds/wind/f%02d" % i)
        os.makedirs(d)
        shutil.copy(os.path.join(cats, "sounds/wind/general/family.json"), d)
    newfam = sub_of(family="cyclone", name="wind_cyclone",
                    family_new={"title": "Cyclone", "description": "Cyclones, turning and roaring.", "ucs": "WIND / CYCLONE"})
    res, _, _ = S.evaluate(body(newfam, good), cats)
    check(res["pass"], "a 30th family passes: %s" % res["failures"])
    d = os.path.join(cats, "sounds/wind/f99")
    os.makedirs(d)
    shutil.copy(os.path.join(cats, "sounds/wind/general/family.json"), d)
    res, _, _ = S.evaluate(body(newfam, good), cats)
    check(rules(res) == ["S8"] and "max 30" in msg(res), "a 31st family fails S8: %s" % res["failures"])
    shutil.rmtree(cats)
    shutil.rmtree(lib)


def test_commands_and_comments(tmp, lib, good):
    c = S.parse_command("/approve sounds/wind/storm wind_squall\r\nthanks")
    check(c == {"command": "approve", "force": False, "path": "sounds/wind/storm", "name": "wind_squall", "reason": ""},
          "approve with path and name: %s" % c)
    # /force-approve: the same path and name forms, force set; in any case
    c = S.parse_command("/force-approve sounds/wind/storm wind_squall\nthe gate is wrong here")
    check(c == {"command": "approve", "force": True, "path": "sounds/wind/storm", "name": "wind_squall", "reason": ""},
          "force-approve with path and name: %s" % c)
    for t, want in (("/force-approve", (None, None)), ("/Force-Approve wind_x", (None, "wind_x")),
                    ("/FORCE-APPROVE sounds/wind/storm", ("sounds/wind/storm", None))):
        c = S.parse_command(t)
        check(c["command"] == "approve" and c["force"] and (c["path"], c["name"]) == want, "%s reads as forced: %s" % (t, c))
    check(not S.parse_command("/approve")["force"] and not S.parse_command("/reject x")["force"], "approve and reject are not forced")
    check(S.parse_command("/approve")["command"] == "approve", "bare approve")
    c = S.parse_command("/approve wind_squall")
    check(c["path"] is None and c["name"] == "wind_squall", "approve with a name only")
    c = S.parse_command("/reject Too loud.\nTry again.")
    check(c["command"] == "reject" and c["reason"] == "Too loud.\nTry again.", "reject with a reason: %s" % c)
    check(S.parse_command("Looks good, /approve later")["command"] is None, "a command must start the comment")
    # the command word in any case (GitHub's startsWith, which starts the job, ignores case)
    c = S.parse_command("/Approve sounds/wind/storm Wind_X")
    check(c["command"] == "approve" and c["path"] == "sounds/wind/storm" and c["name"] == "Wind_X", "/Approve reads as /approve: %s" % c)
    check(S.parse_command("/REJECT Nope")["command"] == "reject" and S.parse_command("/REJECT Nope")["reason"] == "Nope", "/REJECT")
    for w in ("/approved", "/Approve:", "/rejects", "/force-approved", "/force", "/Force-approve:"):
        c = S.parse_command(w + " please")
        check(c["command"] == "unknown" and c["reason"] == w, "%s is an unknown command: %s" % (w, c))
    reply = S.reply_markdown(S.parse_command("/approved"))
    check(reply.startswith("Unknown command `/approved`: nothing was done.") and all(f in reply for f in S.COMMAND_FORMS)
          and S.FORCE_LINE in reply and reply.index(S.FORCE_LINE) < reply.index(S.REJECT_LINE)
          and "collaborator" in reply, "the unknown-command reply lists the six forms: %s" % reply)
    check(len(S.COMMAND_FORMS) == 5 and S.COMMAND_FORMS[-1] == S.REJECT_LINE, "five command forms, reject last")
    check(S.parse_command(S.FORCE_LINE[3:S.FORCE_LINE.index("`", 3)])["force"], "the force line's command reads as forced")
    check(S.reply_markdown(S.parse_command("/reject Too loud.")) == "**Rejected.**\n\nToo loud.\n", "the reject reply")
    check(S.reply_markdown(S.parse_command("/reject")) == "**Rejected.**\n", "a reject with no reason")

    # the gate comment
    res, _, _ = S.evaluate(body(sub_of(name="wind_calm"), good), lib)
    url = "https://github.com/o/r/actions/runs/123"
    md = S.comment_markdown(res, url, "issue-7.freq")
    check(md.startswith("**PASS**") and url in md and "`issue-7.freq`" in md and "Artifacts" in md and "sign in" in md
          and "open the `.freq` in the FreqShow app" in md, "pass comment with the download line: %s" % md)
    # every pass comment ends with the reviewer's instructions: each command form with its example, as parse_command reads it
    check("### For the reviewer" in md and md.index("### For the reviewer") > md.index("Download:"), "reviewer section after the download")
    tail = md[md.index("### For the reviewer"):]
    check(len(tail.strip().splitlines()) <= 15, "reviewer section under 15 lines: %d" % len(tail.strip().splitlines()))
    for ex, want in (("/approve", (None, None)), ("/approve sounds/metal/impact", ("sounds/metal/impact", None)),
                     ("/approve anvil_ring", (None, "anvil_ring")),
                     ("/approve sounds/metal/impact anvil_ring", ("sounds/metal/impact", "anvil_ring"))):
        check("`%s`" % ex in tail, "the reviewer section shows %s" % ex)
        c = S.parse_command(ex)
        check(c["command"] == "approve" and (c["path"], c["name"]) == want, "%s reads as documented: %s" % (ex, c))
    check("`/reject <reason>`" in tail and S.parse_command("/reject Too close to metal/impact/anvil.")["command"] == "reject",
          "the reject form and its example")
    check("gates run again at the final place" in tail and "collaborator" in tail, "the final-place and who-counts lines")
    check("Library gate" not in md and "Preview" not in md, "no library gate or preview lines")
    check("/force-approve" not in md, "no force form without a failed library gate")
    md = S.comment_markdown(res)
    check(md.startswith("**PASS**") and "Download unavailable" in md and "### For the reviewer" in md
          and "save the recipe in the issue body" in md, "pass comment without a run URL")
    res, _, _ = S.evaluate(body(sub_of(category="photons"), good), lib)
    md = S.comment_markdown(res, url, "issue-7.freq")
    check(md.startswith("**Gate failed") and "`S5`" in md and url not in md, "S5 listed in the fail comment, no download line")
    tail = md[md.index("### For the reviewer"):] if "### For the reviewer" in md else ""
    check("`/reject <reason>`" in tail and "/approve" not in tail and "collaborator" in tail, "fail comment: the reject form only: %s" % tail)
    s5 = res
    check("Library gate" not in S.comment_markdown(s5, url, "issue-7.freq", {"gate": {"pass": True}}, "success")
          and "Library gate" not in S.comment_markdown(s5, url, "issue-7.freq", None, "skipped"),
          "a failed submission gets no library gate lines")
    test_engine_comment(lib, good, url)


def test_engine_comment(lib, good, url):
    """The render job's lines in the gate comment: the library gate's verdict first, the clip, the CLI's version."""
    res, _, _ = S.evaluate(body(sub_of(name="wind_calm"), good), lib)
    ok = {"version": "0.9.0", "gate": {"pass": True, "fail": []}, "role": "plain", "clip": "issue-7.mp3",
          "seconds": 6.48, "peak_dbfs": -5.99, "render_error": None}
    md = S.comment_markdown(res, url, "issue-7.freq", ok, "success")
    order = [md.find(x) for x in ("**PASS**", "**Library gate: PASS**", "Download:", "Clip:", "Engine: FreqShow CLI 0.9.0.",
                                  "### For the reviewer")]
    check(-1 not in order and order == sorted(order), "PASS, the verdict, the recipe, the clip, the version, the reviewer: %s" % md)
    clip = md[md.index("Clip:"):].splitlines()[0]
    check("(6.48 s, peak -5.99 dBFS)" in clip and "[this check's run](%s)" % url in clip and "`issue-7.mp3`" in clip
          and "kept 90 days" in clip and "sign in" in clip, "the clip line, in the recipe's style: %s" % clip)
    bad = dict(ok, gate={"pass": False, "fail": [{"rule": "F1", "message": "description is 642 characters (need 40 to 600)"},
                                                 {"rule": "N3", "message": "name '<b>x</b> @someone' holds jargon"}]})
    md = S.comment_markdown(res, url, "issue-7.freq", bad, "failure")
    check("**Library gate failed:**" in md and "- `F1` description is 642 characters (need 40 to 600)" in md
          and md.index("**Library gate failed:**") < md.index("Download:"), "the library gate's failures before the download: %s" % md)
    check("&lt;b>x&lt;/b> &#64;someone" in md and "<b>" not in md and "@someone" not in md, "a failure message makes no tag or mention")
    check("Clip:" in md and "Engine: FreqShow CLI 0.9.0." in md, "a failed library gate still links its clip and names the CLI")
    tail = md[md.index("### For the reviewer"):]
    check("   " + S.FORCE_LINE in tail and tail.index(S.FORCE_LINE) < tail.index(S.REJECT_LINE) and "`/approve`" in tail
          and len(tail.strip().splitlines()) <= 15, "a failed library gate: the force form beside the others: %s" % tail)
    check("/force-approve" not in S.comment_markdown(res, url, "issue-7.freq", ok, "success")
          and "/force-approve" not in S.comment_markdown(res, url, "issue-7.freq", None, "failure"),
          "no force form when the library gate passed or did not run")
    md = S.comment_markdown(res, url, "issue-7.freq", dict(ok, clip=None, render_error="exit 1: boom"), "success")
    check("Clip unavailable: the render failed (exit 1: boom)." in md and "`issue-7.mp3`" not in md, "no clip: why: %s" % md)
    md = S.comment_markdown(res, url, "issue-7.freq", dict(ok, version=None, seconds="x"), "success")
    check("Engine: FreqShow CLI of unknown version." in md and "(? s," in md, "no version, a bad length: %s" % md)
    for job, want in (("skipped", "the render job was skipped,"), ("cancelled", "the render job was cancelled,"),
                      ("failure", "the render job failed before writing its report (see [the run's log](%s))" % url),
                      ("odd`x", "ended with 'odd'x' and wrote no report")):
        md = S.comment_markdown(res, url, "issue-7.freq", None, job)
        check(md.count("**Library gate: not run**") == 1 and want in md and "Download:" in md and "Clip:" not in md
              and md.index("not run") < md.index("Download:"), "render job %s: the comment says so: %s" % (job, md))
    check("Library gate" not in S.comment_markdown(res, url, "issue-7.freq"), "no render options: no engine lines")
    # the engine's suggestion: a note after the clip, never a gate
    sg = {"ok": True, "kind": "sounds", "ucs_version": "8.2.1", "confident": True,
          "candidates": [{"category": "wind", "family": "general", "family_new": None, "ucs": "WIND / GENERAL", "score": 0.713,
                          "why": ["name matches", "tonal"]}]}
    md = S.comment_markdown(res, url, "issue-7.freq", dict(ok, suggest=sg), "success")
    check("Suggested: wind / general (WIND / GENERAL), score 0.71. name matches; tonal." in md and "The submitter chose" not in md
          and md.index("Clip:") < md.index("Suggested:") < md.index("Engine: FreqShow"), "suggestion agreeing: no disagreement line: %s" % md)
    sg2 = dict(sg, candidates=[dict(sg["candidates"][0], category="magic", family="teleport", ucs="MAGIC / POOF")])
    md = S.comment_markdown(res, url, "issue-7.freq", dict(ok, suggest=sg2), "success")
    check("The submitter chose wind / general; the engine's first pick is magic / teleport." in md and S.verdict(res, dict(ok, suggest=sg2)),
          "suggestion disagreeing and confident: one plain line, no gate change: %s" % md)
    md = S.comment_markdown(res, url, "issue-7.freq", dict(ok, suggest=dict(sg2, confident=False)), "success")
    check("Suggested: magic / teleport" in md and "The submitter chose" not in md, "not confident: the suggestion only")
    res_new = dict(res, target=dict(res["target"], family="squall", family_new=True))
    md = S.comment_markdown(res_new, url, "issue-7.freq", dict(ok, suggest=sg), "success")
    check("The submitter proposes the new family wind / squall; the engine's first pick is the existing family wind / general." in md,
          "new family against an existing top pick: %s" % md)
    for bad_sg in (None, "x", {}, {"candidates": []}, {"candidates": [{"category": "a"}]}, {"candidates": [5]},
                   {"candidates": [{"category": "a", "family": "b", "score": "n"}]}):
        md = S.comment_markdown(res, url, "issue-7.freq", dict(ok, suggest=bad_sg), "success")
        check("Suggested:" not in md and "Engine: FreqShow CLI 0.9.0." in md, "suggest %r: no line, comment intact" % (bad_sg,))
    check("Suggested:" not in S.comment_markdown(res, url, "issue-7.freq", ok, "success"), "no suggest key: no line")
    # the verdict the labels follow
    check(S.verdict(res) and S.verdict(res, ok) and not S.verdict(res, bad) and S.verdict(res, None)
          and not S.verdict({"pass": False}, ok), "verdict: the submission gates and, given a report, the library gate")
    check(S.read_optional(None) is None and S.read_optional(os.path.join(lib, "none.json")) is None
          and S.read_optional(os.path.join(lib, "manifest.json")) is not None, "read_optional: None for no path or no file")
    # through main, as the report job calls it (the report missing: the render job failed)
    tmp = os.path.dirname(lib)
    rp, rj = os.path.join(tmp, "result.json"), os.path.join(tmp, "render.json")
    put(rp, json.dumps(res))
    put(rj, json.dumps(bad))
    for argv, want in ((["comment", "--result", rp, "--artifact-url", url, "--artifact-name", "issue-7.freq", "--render",
                         os.path.join(tmp, "absent.json"), "--render-job", "failure"], "**Library gate: not run**"),
                       (["comment", "--result", rp, "--artifact-url", url, "--artifact-name", "issue-7.freq", "--render", rj,
                         "--render-job", "failure"], "**Library gate failed:**"),
                       (["verdict", "--result", rp, "--render", rj], "no"),
                       (["verdict", "--result", rp, "--render", os.path.join(tmp, "absent.json")], "yes")):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = S.main(argv)
        check(rc == 0 and want in buf.getvalue(), "submission.py %s: %s" % (" ".join(argv[:1] + argv[-2:]), buf.getvalue()[:80]))


FAKE_CLI = r'''import json, os, sys
a = sys.argv[1:]
with open(os.environ["FAKE_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(a) + "\n")
mode = os.environ.get("FAKE_MODE", "")
if a[0] == "format":
    # a stand-in for the canonical form: four-space JSON
    if mode == "noformat":
        print("freqshow format: the Sound has errors", file=sys.stderr); sys.exit(1)
    text = json.dumps(json.load(open(a[1], encoding="utf-8")), indent=4) + "\n"
    if "--check" in a:
        sys.exit(0 if open(a[1], encoding="utf-8").read() == text and mode != "nocheck" else 1)
    open(a[a.index("-o") + 1], "w", encoding="utf-8", newline="\n").write(text)
    sys.exit(0)
if a[0] == "library-gate":
    if mode == "nojson":
        print("crashed"); sys.exit(3)
    fail = [{"rule": "F1", "message": "description is 642 characters (need 40 to 600)"}] if mode == "fail" else []
    print(json.dumps({"sounds": [{"pass": not fail, "fail": fail, "facts": {}}], "summary": {}}))
    sys.exit(1 if fail else 0)
if a[0] == "suggest":
    if mode == "suggest_old":
        print("usage: freqshow <command>", file=sys.stderr); sys.exit(2)
    if mode == "suggest_bad":
        print("{not json"); sys.exit(0)
    print(json.dumps({"ok": True, "kind": a[a.index("--kind") + 1] if "--kind" in a else None, "ucs_version": "8.2.1",
                      "candidates": [{"category": "wind", "family": "general", "family_new": None, "ucs": "WIND / GENERAL",
                                      "score": 0.71, "why": ["name matches"]}], "confident": True})); sys.exit(0)
if a[0] == "info":
    print(json.dumps({"ok": True, "role": os.environ.get("FAKE_ROLE", "plain")})); sys.exit(0)
if a[0] == "render":
    if mode == "norender":
        print("freqshow render: the Sound has errors", file=sys.stderr); sys.exit(1)
    out = a[a.index("-o") + 1]
    open(out, "wb").write(b"ID3")
    print(json.dumps({"ok": True, "renders": [{"file": out, "seconds": 2.5, "peak_dbfs": -3.25}]})); sys.exit(0)
sys.exit(2)
'''


def placed_of(calls):
    return calls[0][1]


def test_render_job(tmp, good):
    """ci.py render with a stand-in CLI (a Python script): staging, the commands, the report, the exit code."""
    lib = os.path.join(tmp, "rlib")
    make_library(lib)
    res, sound, data = S.evaluate(body(sub_of(name="wind_calm"), good), lib)
    out, work = os.path.join(tmp, "rout"), os.path.join(tmp, "rwork")
    os.makedirs(out, exist_ok=True)
    put(os.path.join(out, "result.json"), json.dumps(res))
    freq = os.path.join(tmp, "issue-7.freq")
    with open(freq, "wb") as f:
        f.write(data)
    # staging: the Sound at its target in a copy of the library, with its library keys, and the carrier
    proj = os.path.join(tmp, "rproj")
    placed = ci.stage(lib, out, freq, proj)
    plib = os.path.join(proj, "addons", "freqshow", "library")
    check(placed == os.path.join(plib, "sounds", "wind", "general", "wind_calm.freq") and os.path.isfile(placed),
          "stage places the Sound at its target: %s" % placed)
    d = json.load(open(placed, encoding="utf-8"))
    check(d["library_id"] == "wind/wind_calm" and d["library_version"] == 1 and d["name"] == sound["name"], "the staged Sound's keys")
    check(os.path.isfile(os.path.join(plib, "manifest.json")) and not os.path.exists(os.path.join(lib, "sounds/wind/general/wind_calm.freq")),
          "the library is copied with its manifest; the checkout is untouched")
    check(json.load(open(os.path.join(proj, *ci.CARRIER.split("/")), encoding="utf-8"))["name"] == "Wind",
          "the library's Wind is the effect carrier")
    for r in (dict(res, **{"pass": False}), dict(res, target=dict(res["target"], path="../x.freq"))):
        put(os.path.join(out, "result.json"), json.dumps(r))
        try:
            ci.stage(lib, out, freq, proj)
            check(False, "stage refuses %s" % r["target"]["path"])
        except ValueError:
            check(True, "stage refuses a failed result or a path outside the pattern")
    put(os.path.join(out, "result.json"), json.dumps(res))

    script = os.path.join(tmp, "fake_cli.py")
    put(script, FAKE_CLI)
    put(os.path.join(tmp, "VERSION.json"), json.dumps({"version": "9.8.7"}))
    logp = os.path.join(tmp, "fake.log")
    clip = os.path.join(work, "issue-7.mp3")
    os.makedirs(work, exist_ok=True)

    def run(mode="", role="plain"):
        if os.path.exists(logp):
            os.remove(logp)
        os.environ.update(FAKE_LOG=logp, FAKE_MODE=mode, FAKE_ROLE=role)
        with contextlib.redirect_stdout(io.StringIO()):
            rc = ci.render_job(lib, out, freq, [sys.executable, "-I", script], work, clip)
        calls = [json.loads(x) for x in open(logp, encoding="utf-8").read().splitlines()] if os.path.exists(logp) else []
        return rc, json.load(open(os.path.join(out, "render.json"), encoding="utf-8")), calls

    rc, rep, calls = run()
    check(rc == 0 and rep["gate"] == {"pass": True, "fail": []} and rep["clip"] == "issue-7.mp3" and rep["seconds"] == 2.5
          and rep["peak_dbfs"] == -3.25 and rep["role"] == "plain" and rep["render_error"] is None, "a pass: %s" % rep)
    check(rep["version"] == "9.8.7", "the version from the VERSION.json beside the CLI: %s" % rep["version"])
    check([c[0] for c in calls] == ["format", "library-gate", "suggest", "info", "render"], "format, gate, suggest, info, render: %s" % calls)
    check(calls[2][1] == placed_of(calls) and calls[2][2:] == ["--library", lib, "--top", "3", "--json", "--kind", "sounds"]
          and rep["suggest"]["candidates"][0]["family"] == "general", "suggest on the formatted Sound, the kind passed, kept in the report: %s" % calls[2])
    rc2, rep2, calls2 = run("suggest_old")
    check(rc2 == 0 and rep2["suggest"] is None and rep2["clip"] == "issue-7.mp3" and rep2["gate"]["pass"],
          "a CLI without suggest: null, nothing else changes")
    rc2, rep2, calls2 = run("suggest_bad")
    check(rc2 == 0 and rep2["suggest"] is None and rep2["clip"] == "issue-7.mp3", "malformed suggest output: null, no failure")
    check(calls[0][1:] == [calls[0][1], "-o", calls[0][1]] and calls[1][2:] == ["--project", calls[1][3], "--json"]
          and calls[1][3] == os.path.join(work, "proj"), "format in place, the gate on the staged project: %s" % calls[:2])
    check("--note" not in calls[4] and "--input" not in calls[4] and calls[4][calls[4].index("-o") + 1] == os.path.abspath(clip),
          "a plain Sound renders as it is, to the clip")
    check(ci.cli_version([os.path.join(work, "x.exe")]) is None, "no VERSION.json beside the CLI: no version")
    rc, rep, calls = run("fail")
    check(rc == 1 and not rep["gate"]["pass"] and rep["gate"]["fail"][0]["rule"] == "F1" and rep["clip"] == "issue-7.mp3",
          "a library gate failure: exit 1, the reason, the clip still made: %s" % rep)
    rc, rep, calls = run("nojson")
    check(rc == 1 and rep["gate"]["fail"][0]["message"] == "the library gate gave no report (exit 3: crashed)",
          "a gate that writes no JSON is a failure with its exit code: %s" % rep)
    rc, rep, calls = run(role="effect")
    r = [c for c in calls if c[0] == "render"]
    check(len(r) == 2 and r[0][1].endswith("torch.freq") and r[0][-4:] == ["--seconds", "4", "--seed", "1"]
          and r[1][r[1].index("--input") + 1] == os.path.join(work, "carrier.wav"), "an effect processes 4 s of the carrier: %s" % r)
    rc, rep, calls = run(role="instrument")
    r = [c for c in calls if c[0] == "render"][0]
    check([r[i + 1] for i, x in enumerate(r) if x == "--note"] == ci.NOTES, "an instrument plays the four notes: %s" % r)
    rc, rep, calls = run("norender")
    check(rc == 0 and rep["clip"] is None and rep["render_error"] == "exit 1: freqshow render: the Sound has errors"
          and not os.path.exists(clip), "a failed render: no clip, the reason: %s" % rep)
    rc, rep, calls = run()
    check(rc == 0 and os.path.isfile(clip), "a clip again after a failed render")
    put(os.path.join(out, "result.json"), json.dumps(dict(res, **{"pass": False})))
    rc, rep, calls = run()
    check(rc == 1 and rep["gate"]["fail"][0]["rule"] == "-" and "could not be staged" in rep["gate"]["fail"][0]["message"]
          and calls == [], "a result that is not a pass is never given to the CLI: %s" % rep)
    put(os.path.join(out, "result.json"), json.dumps(res))
    with contextlib.redirect_stdout(io.StringIO()):
        rc = ci.render_job(lib, out, freq, [os.path.join(tmp, "no_such_cli.exe")], work, clip)
    rep = json.load(open(os.path.join(out, "render.json"), encoding="utf-8"))
    check(rc == 1 and "gave no report (exit -1" in rep["gate"]["fail"][0]["message"] and rep["clip"] is None,
          "a CLI that does not start: a failure with the reason, no clip: %s" % rep)
    for k in ("FAKE_LOG", "FAKE_MODE", "FAKE_ROLE"):
        os.environ.pop(k, None)
    for d in (lib, out, work, proj):
        shutil.rmtree(d, ignore_errors=True)


def approve_out(lib, out, sub, good, path=None, name=None):
    """ci.py approve's half as main runs it: the gates at the final place, the Sound placed in lib, the changed files
    copied to out/files (lib is not a git checkout here: the files are listed by hand)."""
    res, sound, _ = S.evaluate(body(sub, good), lib, path, name)
    S.place(lib, res["target"], sound)
    manifest.update(lib)
    t = res["target"]
    res["files"] = ["manifest.json", t["path"]] + (["%s/%s/%s/family.json" % (t["kind"], t["category"], t["family"])]
                                                   if t["family_new"] else [])
    if os.path.exists(out):
        shutil.rmtree(out)
    for p in res["files"]:
        dst = os.path.join(out, "files", *p.split("/"))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copy(os.path.join(lib, *p.split("/")), dst)
    put(os.path.join(out, "result.json"), json.dumps(res))
    return res


def test_engine_job(tmp, good):
    """ci.py engine with a stand-in CLI: approve's files staged over master, format in place and --check, the library
    gate at the final place, the formatted Sound and the report."""
    gate, master = os.path.join(tmp, "egate"), os.path.join(tmp, "emaster")
    out, work, eng = os.path.join(tmp, "eout"), os.path.join(tmp, "ework"), os.path.join(tmp, "eeng")
    make_library(gate)
    make_library(master)
    sub = sub_of(family="squall", name="wind_squall",
                 family_new={"title": "Squalls", "description": "Sudden, short squalls of wind.", "ucs": "WIND / SQUALL"})
    res = approve_out(gate, out, sub, good)
    target = res["target"]["path"]
    script = os.path.join(tmp, "fake_cli.py")
    put(script, FAKE_CLI)
    logp = os.path.join(tmp, "efake.log")

    def run(mode=""):
        for d in (work, eng):
            shutil.rmtree(d, ignore_errors=True)
        if os.path.exists(logp):
            os.remove(logp)
        os.environ.update(FAKE_LOG=logp, FAKE_MODE=mode, FAKE_ROLE="plain")
        with contextlib.redirect_stdout(io.StringIO()):
            rc = ci.engine_job(master, out, [sys.executable, "-I", script], work, eng)
        calls = [json.loads(x) for x in open(logp, encoding="utf-8").read().splitlines()] if os.path.exists(logp) else []
        return rc, json.load(open(os.path.join(eng, "engine.json"), encoding="utf-8")), calls

    rc, rep, calls = run()
    placed = os.path.join(work, "proj", "addons", "freqshow", "library", *target.split("/"))
    check(rc == 0 and rep["path"] == target and rep["format"] == {"ok": True, "error": None}
          and rep["gate"] == {"pass": True, "fail": []}, "engine: a pass: %s" % rep)
    check([c[0] for c in calls] == ["format", "format", "library-gate"] and calls[0][1:] == [placed, "-o", placed]
          and calls[1][1:] == [placed, "--check"] and calls[2][1] == placed
          and calls[2][2:4] == ["--project", os.path.join(work, "proj")], "format in place, --check, the gate: %s" % calls)
    formatted = open(os.path.join(eng, "files", *target.split("/")), encoding="utf-8").read()
    check(formatted == json.dumps(json.load(open(os.path.join(gate, *target.split("/")), encoding="utf-8")), indent=4) + "\n"
          and formatted == open(placed, encoding="utf-8").read(), "the formatted Sound is the CLI's bytes")
    plib = os.path.join(work, "proj", "addons", "freqshow", "library")
    check(os.path.isfile(os.path.join(plib, "sounds/wind/squall/family.json")) and os.path.isfile(os.path.join(plib, "sounds/wind/general/wind.freq"))
          and os.path.isfile(os.path.join(work, "proj", *ci.CARRIER.split("/"))), "master, approve's files over it, the carrier")
    check(not os.path.exists(os.path.join(master, *target.split("/"))), "the checkout is untouched")
    rc, rep, calls = run("fail")
    check(rc == 0 and rep["format"]["ok"] and not rep["gate"]["pass"] and rep["gate"]["fail"][0]["rule"] == "F1",
          "engine: a failed library gate is reported, exit 0: %s" % rep)
    rc, rep, calls = run("noformat")
    check(rc == 0 and not rep["format"]["ok"] and rep["format"]["error"] == "exit 1: freqshow format: the Sound has errors"
          and not os.path.exists(os.path.join(eng, "files")) and calls[-1][0] == "library-gate",
          "engine: format fails: no formatted file, the reason, the gate still run: %s" % rep)
    rc, rep, calls = run("nocheck")
    check(rc == 0 and not rep["format"]["ok"] and [c[0] for c in calls][:2] == ["format", "format"]
          and not os.path.exists(os.path.join(eng, "files")), "engine: a file --check calls not canonical is not handed on")
    for bad in (dict(res, **{"pass": False}), dict(res, files=res["files"] + ["../x.json"]), dict(res, files=["manifest.json"])):
        put(os.path.join(out, "result.json"), json.dumps(bad))
        rc, rep, calls = run()
        check(rc == 0 and rep["path"] is None and not rep["format"]["ok"] and not rep["gate"]["pass"] and calls == [],
              "engine: a result that is not a clean pass never reaches the CLI: %s" % rep)
    put(os.path.join(out, "result.json"), json.dumps(res))
    with contextlib.redirect_stdout(io.StringIO()):
        rc = ci.main(["engine", "--out", out, "--library", master, "--cli", os.path.join(tmp, "no_such_cli.exe"),
                      "--work", work, "--engine", eng])
    rep = json.load(open(os.path.join(eng, "engine.json"), encoding="utf-8"))
    check(rc == 0 and not rep["format"]["ok"] and "exit -1" in rep["format"]["error"] and not rep["gate"]["pass"],
          "engine through main, a CLI that does not start: %s" % rep)
    for k in ("FAKE_LOG", "FAKE_MODE", "FAKE_ROLE"):
        os.environ.pop(k, None)
    for d in (gate, master, out, work, eng):
        shutil.rmtree(d, ignore_errors=True)


def test_refile(tmp, lib, good):
    """A reviewer's path: the body's family_new only when the path keeps the body's family (docs/library.md 12.3)."""
    lib = os.path.join(tmp, "refile")
    make_library(lib)
    squall = sub_of(family="squall", name="wind_squall",
                    family_new={"title": "Squalls", "description": "Sudden, short squalls of wind.", "ucs": "WIND / SQUALL"})
    # kept: the body's title, description and UCS
    res, _, _ = S.evaluate(body(squall, good), lib, "sounds/wind/squall", None)
    t = res["target"]
    check(res["pass"] and t["family_title"] == "Squalls" and t["family_description"] == "Sudden, short squalls of wind."
          and t["family_ucs"] == "WIND / SQUALL", "a path that keeps the body's family keeps its proposal: %s" % t)
    check("To do" not in S.approved_markdown(res, "https://x/y"), "no to-do when the body's description is used")
    # moved: titled from the folder, empty description, the to-do in the approve comment
    res, sound, _ = S.evaluate(body(squall, good), lib, "sounds/wind/sea_breeze", None)
    t = res["target"]
    check(res["pass"] and t["family_new"] and t["family_title"] == "Sea Breeze" and t["family_description"] == ""
          and t["family_ucs"] == "WIND / SEA-BREEZE", "a re-file to another family drops the body's proposal: %s" % t)
    S.place(lib, t, sound)
    fj = json.load(open(os.path.join(lib, "sounds/wind/sea_breeze/family.json"), encoding="utf-8"))
    check(fj["title"] == "Sea Breeze" and fj["description"] == "" and fj["ucs"] == "WIND / SEA-BREEZE",
          "family.json for the re-filed family: %s" % fj)
    md = S.approved_markdown(res, "https://github.com/o/r/blob/master/sounds/wind/sea_breeze/wind_squall.freq")
    check(md.startswith("**Approved** and added to the library: https://github.com/o/r/blob/master/")
          and "**To do:**" in md and "`sounds/wind/sea_breeze/family.json`" in md and "\"Sea Breeze\"" in md,
          "the approve comment asks for the description: %s" % md)
    # a reviewer's path into a family not there yet with no proposal in the body: the same
    res, _, _ = S.evaluate(body(sub_of(name="wind_eddy"), good), lib, "sounds/wind/eddies", None)
    check(res["pass"] and res["target"]["family_new"] and res["target"]["family_title"] == "Eddies"
          and res["target"]["family_description"] == "" and res["target"]["family_ucs"] == "WIND / EDDIES",
          "re-file without a proposal creates the family: %s" % res)
    # a reviewer's path to a new category: created there, its UCS from the folder name, titled from the folder
    res, _, _ = S.evaluate(body(sub_of(category="plasma", family="arc", name="plasma_arc",
                                       family_new={"title": "Arcs", "description": "Electric arcs between two points.", "ucs": "PLASMA / ARC"}), good),
                           lib, "sounds/ion/arc", None)
    check(res["pass"] and res["target"]["category_new"] and res["target"]["path"] == "sounds/ion/arc/plasma_arc.freq"
          and res["target"]["family_ucs"] == "ION / ARC" and res["target"]["family_title"] == "Arc"
          and res["target"]["family_description"] == "", "a reviewer's path to a new category name: %s" % res)
    res, _, _ = S.evaluate(body(sub_of(category="plasma", family="arc", name="plasma_arc"), good), lib, "sounds/zap/bolt", None)
    check(res["pass"] and res["target"]["family_title"] == "Bolt" and res["target"]["family_ucs"] == "ZAP / BOLT",
          "a reviewer's path to a new category without a proposal: %s" % res)
    shutil.rmtree(lib)


def test_ci(tmp, lib, good):
    """ci.py apply: the write job's copy into master as it is then."""
    gate = os.path.join(tmp, "gate")
    master = os.path.join(tmp, "master")
    out = os.path.join(tmp, "out")
    make_library(gate)
    make_library(master)
    sub = sub_of(family="squall", name="wind_squall",
                 family_new={"title": "Squalls", "description": "Sudden, short squalls of wind.", "ucs": "WIND / SQUALL"})
    res, sound, _ = S.evaluate(body(sub, good), gate)
    S.place(gate, res["target"], sound)
    manifest.update(gate)
    res["files"] = ["manifest.json", "sounds/wind/squall/family.json", "sounds/wind/squall/wind_squall.freq"]

    def stage(r):
        if os.path.exists(out):
            shutil.rmtree(out)
        for p in r.get("files") or []:
            src = os.path.join(gate, *p.split("/"))
            if os.path.isfile(src):
                dst = os.path.join(out, "files", *p.split("/"))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copy(src, dst)
        put(os.path.join(out, "result.json"), json.dumps(r))

    msg_path = os.path.join(tmp, "apply.md")
    stage(res)
    target = res["target"]["path"]
    eng = os.path.join(tmp, "eng")
    canonical = json.dumps(json.load(open(os.path.join(gate, *target.split("/")), encoding="utf-8")), indent=4) + "\n"

    def engine(path=target, fmt=True, gate_pass=True, file=True):
        """ci.py engine's report and formatted Sound as the apply job downloads them."""
        if os.path.exists(eng):
            shutil.rmtree(eng)
        fails = [] if gate_pass else [{"rule": "F1", "message": "description is 642 characters (need 40 to 600)"},
                                      {"rule": "N3", "message": "name '<b>x</b>' holds jargon"}]
        put(os.path.join(eng, "engine.json"), json.dumps({"version": "0.9.0", "path": path,
            "format": {"ok": fmt, "error": None if fmt else "exit 1: freqshow format: the Sound has errors"},
            "gate": {"pass": gate_pass, "fail": fails}}))
        if file:
            put(os.path.join(eng, "files", *target.split("/")), canonical)

    def fresh():
        d = os.path.join(tmp, "master5")
        shutil.rmtree(d, ignore_errors=True)
        make_library(d)
        return d

    # the engine report: without it, for another path, with format failed, nothing is written
    check(ci.apply(fresh(), out, msg_path) == 4 and "gave no report" in open(msg_path, encoding="utf-8").read(),
          "apply without the engine report is refused (4)")
    engine(path="sounds/wind/squall/other.freq")
    check(ci.apply(fresh(), out, msg_path, eng) == 4, "an engine report for another path is refused (4)")
    for kw in ({"fmt": False, "file": False}, {"file": False}):
        engine(**kw)
        for force in (False, True):
            m5 = fresh()
            check(ci.apply(m5, out, msg_path, eng, force) == 3 and not os.path.exists(os.path.join(m5, *target.split("/")))
                  and "could not write the Sound in canonical form" in open(msg_path, encoding="utf-8").read(),
                  "no canonical Sound: refused, forced or not (%s, force %s)" % (kw, force))
    check("exit 1: freqshow format: the Sound has errors" not in open(msg_path, encoding="utf-8").read(),
          "a missing formatted file is refused even when format reported ok")
    # a failed library gate: refused with its reasons and how to override; /force-approve commits it
    engine(gate_pass=False)
    m5 = fresh()
    check(ci.apply(m5, out, msg_path, eng) == 3 and not os.path.exists(os.path.join(m5, *target.split("/"))),
          "a failed library gate blocks /approve")
    m = open(msg_path, encoding="utf-8").read()
    check(m.startswith("**Not approved: the library gate fails at the final place.**")
          and "- `F1` description is 642 characters (need 40 to 600)" in m and "&lt;b>x&lt;/b>" in m
          and "`/force-approve`" in m and ci.FORCE_HINT in m, "the block lists the failures and the override: %s" % m)
    check(ci.apply(m5, out, msg_path, eng, True) == 0 and open(os.path.join(m5, *target.split("/")), encoding="utf-8").read() == canonical,
          "/force-approve commits past a failed library gate, the formatted bytes")
    engine()
    man_before = open(os.path.join(master, "manifest.json"), encoding="utf-8").read()
    check(ci.apply(master, out, msg_path, eng) == 0, "apply copies a passing result")
    check(os.path.isfile(os.path.join(master, "sounds/wind/squall/wind_squall.freq"))
          and os.path.isfile(os.path.join(master, "sounds/wind/squall/family.json")), "the Sound and the new family.json are copied")
    check(open(os.path.join(master, *target.split("/")), encoding="utf-8").read() == canonical
          and canonical != open(os.path.join(out, "files", *target.split("/")), encoding="utf-8").read(),
          "the Sound committed is the engine job's formatted bytes, not approve's two-space JSON")
    check(open(os.path.join(master, "manifest.json"), encoding="utf-8").read() == man_before,
          "manifest.json is not copied (the caller regenerates it)")
    # master has it now: a second apply of the same result is refused with a comment, not a crash
    check(ci.apply(master, out, msg_path, eng) == 3, "apply onto a master that has the Sound is refused")
    m = open(msg_path, encoding="utf-8").read()
    check(m.startswith("**Not approved: master changed") and "`S7` sounds/wind/squall/wind_squall.freq already exists" in m,
          "the refusal says why: %s" % m)
    # the id taken on master in another family meanwhile
    master2 = os.path.join(tmp, "master2")
    make_library(master2)
    put(os.path.join(master2, "sounds/wind/vegetation/wind_squall.freq"), json.dumps(WIND))
    check(ci.apply(master2, out, msg_path, eng) == 3 and "the id wind/wind_squall is taken" in open(msg_path, encoding="utf-8").read(),
          "an id taken on master meanwhile is refused")
    # the family made on master meanwhile: its family.json stays
    master3 = os.path.join(tmp, "master3")
    make_library(master3)
    mine = json.dumps(family_json("sounds", "wind", "squall", "WIND / SQUALL", "Master's squalls"))
    put(os.path.join(master3, "sounds/wind/squall/family.json"), mine)
    check(ci.apply(master3, out, msg_path, eng) == 0 and open(os.path.join(master3, "sounds/wind/squall/family.json"),
          encoding="utf-8").read() == mine, "a family.json made on master meanwhile is kept")
    # a path outside the pattern (a newline, a parent folder, another root file) is refused with a comment
    for bad in ("sounds/wind/squall/wind_squall.freq\n", "../x.json", ".github/workflows/x.yml"):
        r = dict(res, files=res["files"] + [bad])
        put(os.path.join(out, "result.json"), json.dumps(r))
        rc = ci.apply(os.path.join(tmp, "master4"), out, msg_path, eng)
        check(rc == 3 and "outside the library's pattern" in open(msg_path, encoding="utf-8").read(), "path %r refused: %d" % (bad, rc))
    put(os.path.join(out, "result.json"), json.dumps(dict(res, **{"pass": False})))
    check(ci.apply(master, out, msg_path, eng, True) == 3, "a failed result is never applied, even forced")
    # through main, as the apply job calls it
    put(os.path.join(out, "result.json"), json.dumps(res))
    engine(gate_pass=False)
    for extra, want in (([], 3), (["--force"], 0)):
        with contextlib.redirect_stdout(io.StringIO()):
            rc = ci.main(["apply", "--out", out, "--library", fresh(), "--message", msg_path, "--engine", eng] + extra)
        check(rc == want, "ci.py apply %s: %d" % (extra, rc))
    # the approved comment: forced, it says so and lists what it overrode
    url = "https://github.com/o/r/blob/master/" + target
    rpt = json.load(open(os.path.join(eng, "engine.json"), encoding="utf-8"))
    md = S.approved_markdown(res, url, rpt, True)
    check(md.startswith("**Approved (forced)** and added to the library: " + url)
          and "`/force-approve` overrode these library gate failures:" in md
          and "- `F1` description is 642 characters (need 40 to 600)" in md and "- `N3` name '&lt;b>x&lt;/b>' holds jargon" in md
          and md.rstrip().endswith("on its next library sync."), "the forced approve comment: %s" % md)
    check(S.approved_markdown(res, url, rpt) == S.approved_markdown(res, url), "a plain approve ignores the report")
    check(S.approved_markdown(res, url, dict(rpt, gate={"pass": True, "fail": []}), True).startswith("**Approved (forced)**")
          and "overrode nothing" in S.approved_markdown(res, url, dict(rpt, gate={"pass": True, "fail": []}), True),
          "a forced approve of a passing Sound says it overrode nothing")
    for extra, want in ((["--engine", os.path.join(eng, "engine.json"), "--force"], "**Approved (forced)**"),
                        (["--engine", os.path.join(eng, "engine.json")], "**Approved** and added")):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = S.main(["approved", "--result", os.path.join(out, "result.json"), "--url", url] + extra)
        check(rc == 0 and buf.getvalue().startswith(want), "submission.py approved %s: %s" % (extra, buf.getvalue()[:60]))
    for d in (gate, master, master2, master3, out, eng, os.path.join(tmp, "master5")):
        shutil.rmtree(d, ignore_errors=True)


def test_sample_and_event(tmp):
    # the push-time sample: the library's Wind when it is there, else the first Synth Sound; it passes the gates
    for wind, want in ((True, "sounds/wind/general/wind_sample.freq"), (False, "sounds/wind/vegetation/wind_breeze_sample.freq")):
        lib = os.path.join(tmp, "sample")
        make_library(lib, wind=wind)
        bp = os.path.join(tmp, "sample.md")
        S.write_sample(lib, bp)
        res, _, _ = S.evaluate(open(bp, encoding="utf-8").read(), lib)
        check(res["pass"] and res["target"]["path"] == want, "the sample (wind=%s) passes as %s: %s" % (wind, want, res))
        shutil.rmtree(lib)
    # the event payload to files: a 65,536-character body of multi-byte text, and a null body
    text = ("é水\U0001f30a\r\n" * 20000)[:65536]
    ev = os.path.join(tmp, "event.json")
    put(ev, json.dumps({"issue": {"number": 3, "body": text}, "comment": {"body": "/approve"}}))
    bo, co = os.path.join(tmp, "b.md"), os.path.join(tmp, "c.md")
    check(S.main(["event", "--event", ev, "--body", bo, "--comment", co]) == 0, "event writes the files")
    with open(bo, encoding="utf-8", newline="") as f:
        check(f.read() == text, "the body is written as it is (CRLF kept, multi-byte text)")
    check(len(text.encode("utf-8")) > 128 * 1024, "the test body is over the 128 KiB environment cap")
    check(open(co, encoding="utf-8").read() == "/approve", "the comment is written")
    put(ev, json.dumps({"issue": {"number": 3, "body": None}}))
    S.write_event(ev, bo, co)
    check(open(bo, encoding="utf-8").read() == "" and open(co, encoding="utf-8").read() == "", "a null body or no comment is ''")


def test_workflows():
    """What a hand trace of the workflows rests on (GitHub runs them; these guard the edits)."""
    def read(name):
        with open(os.path.join(WORKFLOWS, name), encoding="utf-8") as f:
            return f.read()
    if not os.path.isdir(WORKFLOWS):
        return
    texts = {n: read(n) for n in sorted(os.listdir(WORKFLOWS)) if n.endswith(".yml")}
    for n, t in texts.items():
        check("\t" not in t, "%s has no tabs" % n)
        check("BODY: ${{" not in t and "COMMENT: ${{" not in t, "%s passes no issue text through the environment" % n)
    review = texts.get("review.yml", "")
    check(review.count("ref: master") == 3, "the three review checkouts take master as it is now")
    check(review.count("startsWith(github.event.comment.body, '/force-approve')") == 2
          and review.count("startsWith(github.event.comment.body, '/approve')") == 2,
          "/force-approve joins library-write and starts the gate job like /approve")
    ej = review[review.index("\n  engine:"):review.index("\n  apply:")] if "\n  engine:" in review and "\n  apply:" in review else ""
    check("runs-on: windows-latest" in ej and "needs: gate" in ej and "needs.gate.outputs.pass == 'true'" in ej
          and "needs.gate.outputs.command == 'approve'" in ej, "the engine job runs on Windows after a passing gate job")
    check("gh release download --repo shawndeprey/freqshow-releases --pattern 'freqshow-cli-*-windows.zip'" in ej
          and "ci.py engine" in ej and "contents: read" in ej and "issues:" not in ej and "contents: write" not in ej
          and ej.count("GH_TOKEN") == 1 and ej.index("GH_TOKEN") < ej.index("gh release download") < ej.index("ci.py engine")
          and "persist-credentials: false" in ej, "the engine job: the release CLI, read-only, the token only on the download")
    aj = review[review.index("\n  apply:"):] if "\n  apply:" in review else ""
    check("needs: [gate, engine]" in aj and "!cancelled()" in aj and "needs.gate.result == 'success'" in aj
          and "name: engine" in aj and "continue-on-error: true" in aj, "apply runs whatever the engine job did")
    check('--engine "$ENG" "${force[@]}"' in aj and 'cmp "$ENG/files/${target}" "${target}"' in aj
          and aj.index("cmp ") < aj.index("git commit") and "FORCE: ${{ needs.gate.outputs.force }}" in aj
          and '--engine "$ENG/engine.json" "${force[@]}"' in aj, "apply: the engine's bytes, compared before the commit; force passed on")
    check("--remove-label gate-passed" in review and 'if [ "$rc" -eq 3 ]; then refused label' in review,
          "a refused approve swaps gate-passed for gate-failed")
    check("cancel-in-progress: false" in review and "'library-write'" in review, "commands queue in one group, none cancelled in progress")
    check("Review command on #" in review and "Review command on #" in texts.get("review-cancelled.yml", ""),
          "the cancelled-run notice reads the issue from review.yml's run-name")
    check("submission.py event" in texts.get("submission.yml", "") and "submission.py event" in review,
          "the issue text comes from the event payload")
    sub = texts.get("submission.yml", "")
    rj = sub[sub.index("\n  render:"):sub.index("\n  report:")] if "\n  render:" in sub and "\n  report:" in sub else ""
    check("runs-on: windows-latest" in rj and "needs: check" in rj and "needs.check.outputs.artifact != ''" in rj,
          "the render job runs on Windows after check, only with a recipe")
    check("gh release download --repo shawndeprey/freqshow-releases --pattern 'freqshow-cli-*-windows.zip'" in rj
          and "ci.py render" in rj and "contents: read" in rj and "issues:" not in rj, "the render job: the release CLI, read-only")
    check(rj.count("GH_TOKEN") == 1 and rj.index("GH_TOKEN") < rj.index("gh release download") < rj.index("ci.py render")
          and "persist-credentials: false" in rj, "the token only on the download step, never beside the CLI's run")
    check(rj.count("retention-days: 90") == 1 and "name: render" in rj and rj.count("always()") == 2,
          "the clip kept 90 days; the clip and the report uploaded even when the gate fails")
    rp = sub[sub.index("\n  report:"):] if "\n  report:" in sub else ""
    check("needs: [check, render]" in rp and "!cancelled()" in rp and "needs.check.result == 'success'" in rp
          and "RENDER_JOB: ${{ needs.render.result }}" in rp and "--render-job" in rp and "submission.py verdict" in rp
          and "continue-on-error: true" in rp, "the report job comments whatever the render job did")
    check(all(re.search(r"uses: actions/[a-z-]+@v\d+$", ln.strip()) for ln in sub.splitlines() if "uses:" in ln),
          "every action pinned to a major version")
    man = texts.get("manifest.yml", "")
    check(man.index("selftest:") > man.index("Regenerate and commit"), "the self-test is its own job after the manifest's")


if __name__ == "__main__":
    sys.exit(main())
