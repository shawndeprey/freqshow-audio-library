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
        check(rules(res) == ["S5"], "bad category fails S5: %s" % rules(res))
        res, _, _ = S.evaluate(body(sub_of(kind="parts"), good), lib)
        check("S4" in rules(res), "parts fails S4: %s" % rules(res))

        # unknown family with no new-family facts
        res, _, _ = S.evaluate(body(sub_of(family="squall"), good), lib)
        check(rules(res) == ["S6"], "unknown family without family_new fails S6: %s" % rules(res))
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
        check(roots == ["categories.json", "manifest.json"], "no index file at the root: %s" % roots)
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

        # a new family
        sub = sub_of(family="storm", name="wind_storm", family_new={"title": "Storm wind", "description": "Heavy storm winds."})
        res, sound, _ = S.evaluate(body(sub, good), lib)
        check(res["pass"] and res["target"]["family_new"], "new family passes: %s" % res["failures"])
        S.place(lib, res["target"], sound)
        reg = json.load(open(os.path.join(lib, "categories.json"), encoding="utf-8"))
        check(reg["kinds"]["sounds"]["wind"]["families"]["storm"] == {"ucs": "WIND / STORM"}, "registry entry for the new family")
        fj = json.load(open(os.path.join(lib, "sounds/wind/storm/family.json"), encoding="utf-8"))
        check(fj["kind"] == "sounds" and fj["family"] == "storm" and fj["title"] == "Storm wind" and fj["ucs"] == "WIND / STORM",
              "family.json for the new family: %s" % fj)
        manifest.update(lib)
        check(manifest.main([lib, "--check"]) == 0, "manifest clean after the new family")

        # a planned family (in categories.json, no folder yet) gets a family.json as the app stages it, registry untouched
        check(not os.path.exists(os.path.join(lib, "sounds/ambience/restaurant_and_bar")), "the planned family has no folder")
        reg0 = open(os.path.join(lib, "categories.json"), encoding="utf-8").read()
        sub = sub_of(category="ambience", family="restaurant_and_bar", name="bar_murmur")
        res, sound, _ = S.evaluate(body(sub, good), lib)
        check(res["pass"] and not res["target"]["family_new"], "a planned family passes as existing: %s" % res["failures"])
        S.place(lib, res["target"], sound)
        fj = json.load(open(os.path.join(lib, "sounds/ambience/restaurant_and_bar/family.json"), encoding="utf-8"))
        check(fj == {"kind": "sounds", "category": "ambience", "family": "restaurant_and_bar",
                     "ucs": "AMBIENCE / RESTAURANT & BAR", "title": "Restaurant And Bar", "pattern": "",
                     "description": "A family of ambience restaurant and bar Sounds."}, "planned family.json: %s" % fj)
        check(open(os.path.join(lib, "categories.json"), encoding="utf-8").read() == reg0, "registry untouched for a planned family")
        before = open(os.path.join(lib, "sounds/wind/general/family.json"), encoding="utf-8").read()
        res, sound, _ = S.evaluate(body(sub_of(name="wind_still"), good), lib)
        S.place(lib, res["target"], sound)
        check(open(os.path.join(lib, "sounds/wind/general/family.json"), encoding="utf-8").read() == before,
              "an existing family.json is left as it is")

        # a new effects family gets no UCS and an empty registry entry
        eff = json.load(open(os.path.join(lib, "effects/distortion/digital/crunch.freq"), encoding="utf-8"))
        for k in ("library_id", "library_version"):
            eff.pop(k, None)
        sub = sub_of(kind="effects", category="distortion", family="fuzz", name="fuzz_box",
                     family_new={"title": "Fuzz", "description": "Square-wave fuzz."})
        res, sound, _ = S.evaluate(body(sub, freq_bytes(eff)), lib)
        check(res["pass"], "new effects family passes: %s" % res["failures"])
        S.place(lib, res["target"], sound)
        reg = json.load(open(os.path.join(lib, "categories.json"), encoding="utf-8"))
        check(reg["kinds"]["effects"]["distortion"]["families"]["fuzz"] == {}, "effects registry entry is empty")

        # a new category (sounds: with its UCS name), then its first family; /approve writes the category first
        cat_new = {"title": "Lasers", "description": "Sci-fi beams and zaps.", "ucs": "LASERS"}
        sub = sub_of(category="lasers", category_new=cat_new, family="beam", name="laser_beam",
                     family_new={"title": "Beams", "description": "Long laser beams."})
        res, sound, _ = S.evaluate(body(sub, good), lib)
        check(res["pass"] and res["target"]["category_new"] and res["target"]["family_new"], "new category passes: %s" % res["failures"])
        check(res["submission"]["category_new"] == cat_new, "the submission carries category_new")
        S.place(lib, res["target"], sound)
        reg = json.load(open(os.path.join(lib, "categories.json"), encoding="utf-8"))
        check(reg["kinds"]["sounds"]["lasers"] == {"ucs": "LASERS", "title": "Lasers", "description": "Sci-fi beams and zaps.",
                                                   "families": {"beam": {"ucs": "LASERS / BEAM"}}},
              "registry entry for the new category: %s" % reg["kinds"]["sounds"].get("lasers"))
        fj = json.load(open(os.path.join(lib, "sounds/lasers/beam/family.json"), encoding="utf-8"))
        check(fj["category"] == "lasers" and fj["ucs"] == "LASERS / BEAM" and fj["title"] == "Beams", "family.json in the new category: %s" % fj)
        check(os.path.exists(os.path.join(lib, "sounds/lasers/beam/laser_beam.freq")), "the Sound in the new category")
        manifest.update(lib)
        check(manifest.main([lib, "--check"]) == 0, "manifest clean after the new category")
        # proposing a category that exists now fails S5; a reviewer's path to it uses it
        res, _, _ = S.evaluate(body(sub_of(category="lasers", category_new=cat_new, family="beam", name="laser_zap"), good), lib)
        check(rules(res) == ["S5"] and "already in categories.json" in res["failures"][0]["message"], "an existing category proposed fails S5: %s" % res["failures"])
        res, _, _ = S.evaluate(body(sub_of(category="lasers", category_new=cat_new, family="beam", name="laser_zap"), good), lib,
                               "sounds/lasers/beam", None)
        check(res["pass"] and not res["target"]["category_new"], "a reviewer's path to an existing category ignores the proposal: %s" % res["failures"])
        # incomplete proposals
        no_ucs = dict(cat_new, ucs=" ")
        res, _, _ = S.evaluate(body(sub_of(category="plasma", category_new=no_ucs, family="arc", name="plasma_arc",
                                           family_new={"title": "Arcs", "description": "Arcs."}), good), lib)
        check(rules(res) == ["S5"] and "UCS name" in res["failures"][0]["message"], "a sounds category without UCS fails S5: %s" % res["failures"])
        res, _, _ = S.evaluate(body(sub_of(category="Plasma-Guns", category_new=cat_new, family="arc", name="plasma_arc",
                                           family_new={"title": "Arcs", "description": "Arcs."}), good), lib)
        check(rules(res)[:1] == ["S5"] and "at most 24 characters" in res["failures"][0]["message"], "a bad category name fails S5: %s" % res["failures"])
        res, _, _ = S.evaluate(body(sub_of(category="plasma", category_new=cat_new, family="arc", name="plasma_arc"), good), lib)
        check(rules(res) == ["S6"], "a new category without a new family fails S6: %s" % rules(res))
        # a reviewer's path to a new category name takes the proposal there
        res, _, _ = S.evaluate(body(sub_of(category="plasma", category_new=cat_new, family="arc", name="plasma_arc",
                                           family_new={"title": "Arcs", "description": "Arcs."}), good), lib, "sounds/ion/arc", None)
        check(res["pass"] and res["target"]["category_new"] and res["target"]["path"] == "sounds/ion/arc/plasma_arc.freq",
              "a reviewer's path to a new category name: %s" % res["failures"])
        # a new effects category: no UCS in the registry or family.json
        sub = sub_of(kind="effects", category="glitch", category_new={"title": "Glitch", "description": "Broken audio.", "ucs": ""},
                     family="stutter", name="stutter_fast", family_new={"title": "Stutter", "description": "Repeats."})
        res, sound, _ = S.evaluate(body(sub, freq_bytes(eff)), lib)
        check(res["pass"], "new effects category passes: %s" % res["failures"])
        S.place(lib, res["target"], sound)
        reg = json.load(open(os.path.join(lib, "categories.json"), encoding="utf-8"))
        check(reg["kinds"]["effects"]["glitch"] == {"title": "Glitch", "description": "Broken audio.", "families": {"stutter": {}}},
              "effects category entry: %s" % reg["kinds"]["effects"].get("glitch"))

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
        reg = json.load(open(os.path.join(lib, "categories.json"), encoding="utf-8"))
        check(reg["kinds"]["sounds"]["wind"]["families"]["eddies"] == {"ucs": "WIND / EDDIES"}, "registry entry for the re-filed family")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("test_submission: %d checks passed" % CHECKS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
