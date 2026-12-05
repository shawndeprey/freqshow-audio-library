#!/usr/bin/env python3
"""Self-test of submission.py and manifest.py (no engine, no network, standard library only).

  python -I .github/scripts/test_submission.py

Works on a temporary copy of this repository's library tree; exit 1 on the first failed check.
"""
from __future__ import annotations

import base64
import copy
import gzip
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
import manifest  # noqa: E402
import submission as S  # noqa: E402

CHECKS = 0


def check(cond, what):
    global CHECKS
    CHECKS += 1
    if not cond:
        print("FAIL: %s" % what)
        sys.exit(1)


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


def main():
    tmp = tempfile.mkdtemp(prefix="freqshow_sub_")
    try:
        lib = os.path.join(tmp, "lib")
        S.copy_tree(REPO, lib)
        for f in ("README.md", ".gitignore", ".gitattributes"):
            if os.path.exists(os.path.join(REPO, f)):
                shutil.copy(os.path.join(REPO, f), lib)
        manifest.update(lib)
        wind = json.load(open(os.path.join(lib, "sounds/wind/general/wind.freq"), encoding="utf-8"))
        for k in ("library_id", "library_version"):
            wind.pop(k, None)
        wind["name"] = "Wind (gusty)"
        good = freq_bytes(wind)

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

        # over 100 KB
        big = copy.deepcopy(wind)
        big["description"] = "Wind. " + "x" * 110000
        res, _, _ = S.evaluate(body(sub_of(), freq_bytes(big), gz=True), lib)
        check(rules(res) == ["S1"], "over 100 KB fails S1 only: %s" % rules(res))

        # a Layered file
        layered = {"format": 1, "type": "layered", "name": "Layer", "tracks": [{"blocks": [
            {"id": "a", "sound": {"embed": {"type": "synth", "units": []}}, "length": 1}]}]}
        res, _, _ = S.evaluate(body(sub_of(), freq_bytes(layered)), lib)
        check(rules(res) == ["S3"], "layered fails S3: %s" % rules(res))
        check("tracks" in res["failures"][0]["message"], "S3 names the tracks key")

        # a Synth with an effects slot carrying a link
        linked = copy.deepcopy(wind)
        linked["effects"] = [{"id": "room", "sound": {"link": "addons/freqshow/library/effects/space/reverb/room.freq"}}]
        res, _, _ = S.evaluate(body(sub_of(), freq_bytes(linked)), lib)
        check(rules(res) == ["S3"] and "'link'" in res["failures"][0]["message"], "effects link fails S3: %s" % res["failures"])

        # a Synth embedding a Recorded Sound
        rec = copy.deepcopy(wind)
        rec["effects"] = [{"id": "x", "sound": {"embed": {"type": "recorded", "file": "a.wav"}}}]
        res, _, _ = S.evaluate(body(sub_of(), freq_bytes(rec)), lib)
        check(rules(res) == ["S3"], "embedded recorded fails S3: %s" % rules(res))

        # bad category, bad kind, parts
        res, _, _ = S.evaluate(body(sub_of(category="lasers"), good), lib)
        check(rules(res) == ["S5"] and "does not exist yet" in res["failures"][0]["message"], "unknown category fails S5: %s" % res["failures"])
        res, _, _ = S.evaluate(body(sub_of(kind="parts"), good), lib)
        check("S4" in rules(res), "parts fails S4: %s" % rules(res))

        # unknown family with no new-family facts
        res, _, _ = S.evaluate(body(sub_of(family="squall"), good), lib)
        check(rules(res) == ["S6"] and "does not exist" in res["failures"][0]["message"], "unknown family without family_new fails S6: %s" % res["failures"])
        res, _, _ = S.evaluate(body(sub_of(family="Squall Big"), good), lib)
        check(rules(res) == ["S6"], "bad family name fails S6: %s" % rules(res))

        # duplicate name (same folder), id taken in another family of the category, bad name
        res, _, _ = S.evaluate(body(sub_of(name="wind"), good), lib)
        check(rules(res) == ["S7"], "duplicate file fails S7: %s" % rules(res))
        res, _, _ = S.evaluate(body(sub_of(name="wind_breeze"), good), lib)
        check(rules(res) == ["S7"] and "taken" in res["failures"][0]["message"], "id taken elsewhere fails S7: %s" % res["failures"])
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
        check(rules(res) == ["S7"] and "taken" in res["failures"][0]["message"], "an id taken in another kind fails S7: %s" % res["failures"])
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
        check(rules(res) == ["S2"], "format 2 fails S2: %s" % rules(res))
        res, _, _ = S.evaluate(body(sub_of(), b'not json\n'), lib)
        check(rules(res) == ["S2"], "not JSON fails S2: %s" % rules(res))

        # S8: a full family
        fdir = os.path.join(lib, "sounds/wind/general")
        full = os.path.join(tmp, "full")
        S.copy_tree(lib, full)
        for i in range(19):
            shutil.copy(os.path.join(fdir, "wind.freq"), os.path.join(full, "sounds/wind/general/w%s.freq" % chr(97 + i)))
        res, _, _ = S.evaluate(body(sub_of(), good), full)
        check(rules(res) == ["S8"], "a 21st Sound fails S8: %s" % rules(res))

        # overrides: /approve path and name
        res, _, _ = S.evaluate(body(sub_of(category="lasers"), good), lib, "sounds/wind/vegetation", "wind_rustle")
        check(res["pass"] and res["target"]["path"] == "sounds/wind/vegetation/wind_rustle.freq", "overrides apply: %s" % res)

        # approve a valid Synth into an existing family
        v0 = manifest.build(lib)["version"]
        res, sound, _ = S.evaluate(body(sub_of(), good), lib)
        fp = S.place(lib, res["target"], sound)
        placed = json.load(open(fp, encoding="utf-8"))
        keys = list(placed)
        check(placed["library_id"] == "wind/wind_gusty" and placed["library_version"] == 1, "library_id and version set")
        check(keys.index("library_id") == keys.index("tags") + 1, "library_id placed after tags")
        _, m = manifest.update(lib)
        check(m["version"] != v0 and any(f["path"] == "sounds/wind/general/wind_gusty.freq" for f in m["files"]), "manifest updated")
        check(manifest.main([lib, "--check"]) == 0, "manifest --check is clean after update")
        written, _ = manifest.update(lib)
        check(not written, "an unchanged library leaves manifest.json untouched")
        res, _, _ = S.evaluate(body(sub_of(), good), lib)
        check(rules(res) == ["S7"], "the same submission again fails S7")

        # a new family (ucs as the app sends it since 2026-12-05)
        sub = sub_of(family="storm", name="wind_storm",
                     family_new={"title": "Storm wind", "description": "Heavy storm winds.", "ucs": "WIND / STORM"})
        res, sound, _ = S.evaluate(body(sub, good), lib)
        check(res["pass"] and res["target"]["family_new"] and not res["target"]["category_new"], "new family passes: %s" % res["failures"])
        S.place(lib, res["target"], sound)
        fj = json.load(open(os.path.join(lib, "sounds/wind/storm/family.json"), encoding="utf-8"))
        check(fj == {"kind": "sounds", "category": "wind", "family": "storm", "ucs": "WIND / STORM", "title": "Storm wind",
                     "pattern": "", "description": "Heavy storm winds."}, "family.json for the new family: %s" % fj)
        check(list(fj) == list(json.load(open(os.path.join(lib, "sounds/wind/general/family.json"), encoding="utf-8"))),
              "the new family.json has the existing files' fields in their order")
        check(sorted(f for f in os.listdir(lib) if f.endswith(".json")) == ["manifest.json"], "no registry written at the root")
        manifest.update(lib)
        check(manifest.main([lib, "--check"]) == 0, "manifest clean after the new family")
        # the family exists now: a second Sound joins it and family_new is ignored
        res, _, _ = S.evaluate(body(dict(sub, name="wind_gale"), good), lib)
        check(res["pass"] and not res["target"]["family_new"], "the new family exists now: %s" % res["failures"])
        # a body without family_new.ucs (before 2026-12-05) takes the category part from the tree
        res, _, _ = S.evaluate(body(sub_of(family="squall", name="wind_squall",
                                           family_new={"title": "Squalls", "description": "Sudden squalls."}), good), lib)
        check(res["pass"] and res["target"]["family_ucs"] == "WIND / SQUALL", "ucs from the tree's category part: %s" % res)
        # a family ucs that is not "CATEGORY / FAMILY" in upper case fails S6
        for bad in ("wind / squall", "SQUALL", " / SQUALL"):
            res, _, _ = S.evaluate(body(sub_of(family="squall", name="wind_squall",
                                               family_new={"title": "S", "description": "S.", "ucs": bad}), good), lib)
            check(rules(res) == ["S6"] and "UCS" in res["failures"][0]["message"], "ucs %r fails S6: %s" % (bad, res["failures"]))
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
                     family_new={"title": "Fuzz", "description": "Square-wave fuzz.", "ucs": ""})
        res, sound, _ = S.evaluate(body(sub, freq_bytes(eff)), lib)
        check(res["pass"], "new effects family passes: %s" % res["failures"])
        S.place(lib, res["target"], sound)
        fj = json.load(open(os.path.join(lib, "effects/distortion/fuzz/family.json"), encoding="utf-8"))
        check(fj["ucs"] == "" and fj["kind"] == "effects" and fj["title"] == "Fuzz", "effects family.json: %s" % fj)

        # a new category: a new family in a new folder; approve writes family.json there
        fam_new = {"title": "Beams", "description": "Long laser beams.", "ucs": "LASERS / BEAM"}
        sub = sub_of(category="lasers", family="beam", name="laser_beam", family_new=fam_new)
        res, sound, _ = S.evaluate(body(sub, good), lib)
        check(res["pass"] and res["target"]["category_new"] and res["target"]["family_new"], "new category passes: %s" % res["failures"])
        check("category_new" not in res["submission"], "the submission record has no category_new")
        S.place(lib, res["target"], sound)
        fj = json.load(open(os.path.join(lib, "sounds/lasers/beam/family.json"), encoding="utf-8"))
        check(fj == {"kind": "sounds", "category": "lasers", "family": "beam", "ucs": "LASERS / BEAM", "title": "Beams",
                     "pattern": "", "description": "Long laser beams."}, "family.json in the new category: %s" % fj)
        check(os.path.exists(os.path.join(lib, "sounds/lasers/beam/laser_beam.freq")), "the Sound in the new category")
        manifest.update(lib)
        check(manifest.main([lib, "--check"]) == 0, "manifest clean after the new category")
        # the category exists now: a new family in it takes its UCS category part from the tree; an old body's
        # category_new for it is ignored
        res, _, _ = S.evaluate(body(sub_of(category="lasers", family="pulse", name="laser_pulse",
                                           category_new={"title": "X", "description": "X", "ucs": "LASERS"},
                                           family_new={"title": "Pulses", "description": "Short pulses."}), good), lib)
        check(res["pass"] and not res["target"]["category_new"] and res["target"]["family_ucs"] == "LASERS / PULSE",
              "a new family in the new category: %s" % res)
        res, _, _ = S.evaluate(body(sub_of(category="lasers", family="beam", name="laser_zap",
                                           category_new={"title": "X", "description": "X", "ucs": "LASERS"}), good), lib)
        check(res["pass"] and not res["target"]["category_new"], "an old body proposing an existing category: %s" % res["failures"])
        # a category that does not exist, without a new family, fails S5 only
        res, _, _ = S.evaluate(body(sub_of(category="plasma", family="arc", name="plasma_arc"), good), lib)
        check(rules(res) == ["S5"] and "does not exist yet: propose a new family in it" in res["failures"][0]["message"],
              "a new category without a new family fails S5: %s" % res["failures"])
        # a new sounds category needs the family's UCS name; an old body's category_new.ucs supplies the category part
        res, _, _ = S.evaluate(body(sub_of(category="plasma", family="arc", name="plasma_arc",
                                           family_new={"title": "Arcs", "description": "Arcs."}), good), lib)
        check(rules(res) == ["S6"] and "UCS" in res["failures"][0]["message"], "a new sounds category without UCS fails S6: %s" % res["failures"])
        res, _, _ = S.evaluate(body(sub_of(category="plasma", family="arc", name="plasma_arc",
                                           category_new={"title": "Plasma", "description": "P.", "ucs": "PLASMA"},
                                           family_new={"title": "Arcs", "description": "Arcs."}), good), lib)
        check(res["pass"] and res["target"]["category_new"] and res["target"]["family_ucs"] == "PLASMA / ARC",
              "an old body's category_new.ucs as the category part: %s" % res)
        res, _, _ = S.evaluate(body(sub_of(category="Plasma-Guns", family="arc", name="plasma_arc",
                                           family_new={"title": "Arcs", "description": "Arcs.", "ucs": "PLASMA / ARC"}), good), lib)
        check(rules(res)[:1] == ["S5"] and "at most 24 characters" in res["failures"][0]["message"], "a bad category name fails S5: %s" % res["failures"])
        # a reviewer's path to a new category name: created there, its UCS from the folder name
        res, _, _ = S.evaluate(body(sub_of(category="plasma", family="arc", name="plasma_arc",
                                           family_new={"title": "Arcs", "description": "Arcs.", "ucs": "PLASMA / ARC"}), good),
                               lib, "sounds/ion/arc", None)
        check(res["pass"] and res["target"]["category_new"] and res["target"]["path"] == "sounds/ion/arc/plasma_arc.freq"
              and res["target"]["family_ucs"] == "ION / ARC" and res["target"]["family_title"] == "Arcs",
              "a reviewer's path to a new category name: %s" % res)
        res, _, _ = S.evaluate(body(sub_of(category="plasma", family="arc", name="plasma_arc"), good), lib, "sounds/zap/bolt", None)
        check(res["pass"] and res["target"]["family_title"] == "Bolt" and res["target"]["family_ucs"] == "ZAP / BOLT",
              "a reviewer's path to a new category without a proposal: %s" % res)
        # a new effects category needs no UCS
        sub = sub_of(kind="effects", category="glitch", family="stutter", name="stutter_fast",
                     family_new={"title": "Stutter", "description": "Repeats.", "ucs": ""})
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
                        family_new={"title": "Cyclone", "description": "Cyclones.", "ucs": "WIND / CYCLONE"})
        res, _, _ = S.evaluate(body(newfam, good), cats)
        check(res["pass"], "a 30th family passes: %s" % res["failures"])
        d = os.path.join(cats, "sounds/wind/f99")
        os.makedirs(d)
        shutil.copy(os.path.join(cats, "sounds/wind/general/family.json"), d)
        res, _, _ = S.evaluate(body(newfam, good), cats)
        check(rules(res) == ["S8"] and "max 30" in res["failures"][0]["message"], "a 31st family fails S8: %s" % res["failures"])
        shutil.rmtree(cats)

        # review commands
        c = S.parse_command("/approve sounds/wind/storm wind_squall\r\nthanks")
        check(c == {"command": "approve", "path": "sounds/wind/storm", "name": "wind_squall", "reason": ""}, "approve with path and name: %s" % c)
        check(S.parse_command("/approve")["command"] == "approve", "bare approve")
        c = S.parse_command("/approve wind_squall")
        check(c["path"] is None and c["name"] == "wind_squall", "approve with a name only")
        c = S.parse_command("/reject Too loud.\nTry again.")
        check(c["command"] == "reject" and c["reason"] == "Too loud.\nTry again.", "reject with a reason: %s" % c)
        check(S.parse_command("Looks good, /approve later")["command"] is None, "a command must start the comment")

        # the comment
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
        md = S.comment_markdown(res)
        check(md.startswith("**PASS**") and "Download unavailable" in md and "### For the reviewer" in md
              and "save the recipe in the issue body" in md, "pass comment without a run URL")
        res, _, _ = S.evaluate(body(sub_of(category="photons"), good), lib)
        md = S.comment_markdown(res, url, "issue-7.freq")
        check(md.startswith("**Gate failed") and "`S5`" in md and url not in md, "S5 listed in the fail comment, no download line")
        tail = md[md.index("### For the reviewer"):] if "### For the reviewer" in md else ""
        check("`/reject <reason>`" in tail and "/approve" not in tail and "collaborator" in tail, "fail comment: the reject form only: %s" % tail)

        # a reviewer re-filing into a family not there yet: it is created, titled from its folder name
        res, sound, _ = S.evaluate(body(sub_of(name="wind_eddy"), good), lib, "sounds/wind/eddies", None)
        check(res["pass"] and res["target"]["family_new"] and res["target"]["family_title"] == "Eddies", "re-file creates the family: %s" % res)
        S.place(lib, res["target"], sound)
        fj = json.load(open(os.path.join(lib, "sounds/wind/eddies/family.json"), encoding="utf-8"))
        check(fj["ucs"] == "WIND / EDDIES" and fj["title"] == "Eddies" and fj["description"] == "A family of wind eddies Sounds.",
              "family.json for the re-filed family: %s" % fj)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("test_submission: %d checks passed" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
