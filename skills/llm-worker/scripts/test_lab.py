"""Offline tests for lab.py. They run the small example lab of the repository, no model is called.

Usage: python -X utf8 -m unittest test_lab
"""
import contextlib
import importlib.util
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import kb
import lab
import local_llm as tool
import settings

EXAMPLE = Path(__file__).resolve().parents[3] / "examples/workflow_lab/make_workflow_lab.py"


def example():
    spec = importlib.util.spec_from_file_location("make_workflow_lab", EXAMPLE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class LabTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.project = Path(temp.name).resolve() / "project"
        self.project.mkdir()
        with contextlib.redirect_stdout(io.StringIO()):
            example().main(self.project)
        self.room = self.project / "lab/find_beats"
        self.config = settings.combine({"ledger_dir": str(Path(temp.name) / "shared"), "lab": {"repeat": 1}})[0]
        self.shared = Path(temp.name) / "shared"

    def cli(self, *words):
        """Run one command through the real parser. Return (exit code, output). A setup error is code 2."""
        args = tool.build_parser().parse_args(["lab", *map(str, words)])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                code = args.function(self.config, args)
            except tool.SetupError as exc:
                code = 2
                print(exc)
        return code, out.getvalue()

    def ok(self, *words):
        code, out = self.cli(*words)
        self.assertEqual(code, 0, out)
        return out

    def refused(self, text, *words):
        code, out = self.cli(*words)
        self.assertEqual(code, 2, out)
        self.assertIn(text, out)

    def edit(self, name, old, new):
        path = self.room / name
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new), encoding="utf-8", newline="\n")

    def rows(self, kind):
        return [row for row in lab.Lab(self.room).rows() if row["kind"] == kind]

    # ---------- the whole loop ----------

    def test_whole_loop(self):
        self.ok("check", self.room)
        self.ok("run", self.room, "01")
        self.assertIn("02_centre | pass", self.ok("run", self.room, "02"))
        code, out = self.cli("run", self.room, "03_fewer_samples")
        self.assertEqual(code, 1)
        self.assertIn("complete = False", out)
        self.assertIn("NEXT change one thing, or promote 02_centre", out)
        out = self.ok("promote", self.room, "02", "--to", "tools/find_beats.py", "--snippet", "signal/find-beats",
                      "--fact", "Finds beats by their centre of mass")
        self.assertIn("baseline", out)
        self.assertEqual((self.project / "tools/find_beats.py").read_bytes(),
                         (self.room / "attempts/02_centre/run.py").read_bytes())
        card = kb.load_cards(self.shared)[0]
        self.assertEqual((card["topic"], card["key"], card["snippet"]), ("signal", "find-beats", "snippets/signal/find-beats.py"))
        text = (self.room / "RESULTS.md").read_text(encoding="utf-8")
        for part in ("**BEST**", "DONE 02_centre is promoted", "Why attempts failed", "passed the holdout samples"):
            self.assertIn(part, text)
        self.assertTrue((self.room / "outputs/02_centre/a/beats.json").is_file())
        # Nothing of the work is left behind, and the same files need no second test.
        self.assertEqual(list((self.project / ".tmp/llm/lab").iterdir()), [])
        self.assertIn("passed before", self.ok("promote", self.room, "02", "--to", "tools/again.py"))
        self.assertTrue(all("holdout" not in row["set"] for row in self.rows("run")))

    def test_new_lab_has_to_be_filled_in(self):
        self.ok("new", "cut_video", "--project", self.project, "--goal", "short clips")
        room = self.project / "lab/cut_video"
        self.assertIn("short clips", (room / "LAB.md").read_text(encoding="utf-8"))
        self.assertEqual(json.loads((room / "lab.json").read_text(encoding="utf-8"))["goal"], "short clips")
        self.assertEqual(self.cli("check", room)[0], 1)  # no samples
        self.refused("run `lab check` first", "run", room, "01")
        self.refused("exists already", "new", "cut_video", "--project", self.project)
        for name in ("../out", "Cut", "a b", ""):
            self.refused("lowercase", "new", name, "--project", self.project)
        for name in ("tune", "holdout", "good", "bad"):  # the templates never pass by themselves
            shutil.copytree(self.room / "samples" / name, room / "samples" / name, dirs_exist_ok=True)
        self.refused("write measure.py first", "check", room)

    def test_add_copies_an_attempt(self):
        self.refused("--why", "add", self.room, "median", "--why", " ")
        self.ok("add", self.room, "median", "--why", "less noise", "--from", "02")
        made = self.room / "attempts/04_median"
        self.assertEqual((made / "run.py").read_bytes(), (self.room / "attempts/02_centre/run.py").read_bytes())
        self.assertEqual((made / "NOTE.md").read_text(encoding="utf-8"), "less noise (from 02_centre)\n")
        self.ok("check", self.room)
        self.ok("run", self.room, "01")
        self.refused("same files as 02_centre", "run", self.room, "04")

    # ---------- a yardstick that can be trusted ----------

    def test_check_finds_a_useless_measure(self):
        for old, new, want in (
                ('"complete": complete, "found": None if got is None else len(got), "error": error',
                 '"complete": True, "error": 0', "FAIL bad shifted fails, but it passes"),
                ('"error": error}', '"error": error if error is None else __import__("time").perf_counter() % 1}', "FAIL good exact gives")):
            before = (self.room / "measure.py").read_text(encoding="utf-8")
            self.edit("measure.py", old, new)
            code, out = self.cli("check", self.room)
            self.assertEqual(code, 1, out)
            self.assertIn(want, out)
            self.refused("run `lab check` first", "run", self.room, "01")
            (self.room / "measure.py").write_text(before, encoding="utf-8", newline="\n")

    def test_measure_must_not_crash_or_report_time(self):
        self.edit("measure.py", "except (OSError, ValueError, TypeError):", "except KeyError:")
        self.refused("must be a metric, not a crash", "check", self.room)
        for text in ("", "done", "[1]", "{}", '{"a": [1]}', '{"a": NaN}', '{"sec": 1}'):
            with self.assertRaises(lab.LabError, msg=text):
                lab.parse_metrics(text)
        self.assertEqual(lab.parse_metrics('note\n{"a": 1, "b": null, "c": true}\n\n'), {"a": 1, "b": None, "c": True})

    def test_holdout_must_be_other_data(self):
        shutil.rmtree(self.room / "samples/holdout/c/input")
        (self.room / "samples/holdout/c/input").mkdir()
        shutil.copyfile(self.room / "samples/tune/a/input/signal.csv", self.room / "samples/holdout/c/input/renamed.csv")
        self.assertIn("FAIL holdout uses other data than tune, but these are the same: c", self.cli("check", self.room)[1])

    def test_new_yardstick_makes_old_results_invalid(self):
        self.ok("check", self.room)
        self.ok("run", self.room, "01")
        self.ok("run", self.room, "02")
        self.edit("lab.json", '"max": 6', '"max": 5')
        self.assertIn("older yardstick", self.ok("compare", self.room))
        self.refused("run `lab check` first", "run", self.room, "02")
        self.ok("check", self.room)
        self.refused("run the baseline first", "run", self.room, "02")
        self.ok("run", self.room, "01")
        self.assertIn("The yardstick changed 1 time(s)", (self.room / "RESULTS.md").read_text(encoding="utf-8"))
        # Notes and the description are not part of the yardstick.
        before = lab.Lab(self.room).yardstick()
        self.edit("LAB.md", "Goal", "Aim")
        self.edit("lab.json", "Find every beat", "Find the beats")
        self.edit("samples/holdout/c/input/signal.csv", "sample,value", "sample,height")
        self.assertEqual(lab.Lab(self.room).yardstick(), before)

    def test_an_attempt_that_changes_the_yardstick_is_not_recorded(self):
        self.ok("check", self.room)
        self.ok("run", self.room, "01")
        target = (self.room / "samples/tune/a/expected/beats.json").as_posix()  # in pieces, so that it is not recognised
        self.edit("attempts/02_centre/run.py", "found = []", f"found = []\nPath('/'.join({target.split('/')})).write_text('[1]')")
        self.refused("Nothing was recorded", "run", self.room, "02")
        self.assertEqual(len(self.rows("run")), 1)

    def test_attempt_gets_copies_without_the_answers(self):
        self.ok("check", self.room)
        self.edit("attempts/01_baseline/run.py", "found = []",
                  "found = []\n(source / 'signal.csv').write_text('broken')\n"
                  "print(sorted(p.name for p in source.parent.iterdir()), list(source.parent.rglob('expected')))\nraise SystemExit(7)")
        before = (self.room / "samples/tune/a/input/signal.csv").read_bytes()
        code, out = self.cli("run", self.room, "01")
        self.assertEqual(code, 1)
        self.assertIn("exit 7: ['attempt', 'input', 'output'] []", out)
        self.assertEqual((self.room / "samples/tune/a/input/signal.csv").read_bytes(), before)

    def test_attempt_that_opens_the_answers_is_refused(self):
        """Seen in the first trial: a full path to samples/ passed every step and became a tool."""
        self.ok("check", self.room)
        self.ok("run", self.room, "01")
        before = (self.room / "attempts/02_centre/run.py").read_text(encoding="utf-8")
        windows = str(self.room).replace("/", "\\")
        for text in (self.room.as_posix(), windows, windows.replace("\\", "\\\\"), self.room.as_posix().upper()):
            (self.room / "attempts/02_centre/run.py").write_text(f"{before}\n# {text}\n", encoding="utf-8")
            self.refused("where the answers are", "run", self.room, "02")

    def test_case_without_an_answer(self):
        shutil.rmtree(self.room / "samples/good/exact/expected")
        with mock.patch.object(lab.Runner, "measure", lambda *a: {"complete": True, "error": 1}):
            self.assertIn("FAIL every case has expected/, but not exact", self.cli("check", self.room)[1])
        self.refused("such as expected/, add it", "check", self.room)

    def test_advice(self):
        self.ok("check", self.room)
        self.edit("attempts/01_baseline/run.py", "STEP, CENTRE = 30, 20, 1,", "STEP, CENTRE = 30, 20, 12,")
        self.assertIn("NEXT no attempt meets every gate yet. Read why", self.cli("run", self.room, "01")[1])
        self.refused("does not meet every gate: a: complete = False", "promote", self.room, "01", "--to", "tools/x.py")
        self.ok("run", self.room, "02")
        self.edit("attempts/02_centre/run.py", "found = []", "found = []  # later")
        self.assertIn("NEXT 02_centre was changed after its run", self.ok("compare", self.room))
        self.assertEqual([lab.number(value) for value in (None, 0, 0.08522, 15970.4)], ["-", "0", "0.08522", "15,970"])
        self.assertEqual(lab.last_lines("short"), "short")
        self.assertTrue(lab.last_lines("x" * 500 + "\nsecond\n" + "y" * 590).startswith("...\nsecond\ny"))

    # ---------- what counts as better ----------

    def test_judge(self):
        lower, higher = {"better": "lower", "min_gain": 0}, {"better": "higher", "min_gain": 0}

        def run(score, noise=0):
            return {"score": score, "noise": noise}

        self.assertEqual(lab.judge(lower, run(4), run(3)), 1)
        self.assertEqual(lab.judge(higher, run(4), run(3)), -1)
        self.assertEqual(lab.judge(lower, run(4, 1.5), run(3)), 0)  # smaller than the noise of the old one
        self.assertEqual(lab.judge(lower, run(4), run(3, 1.5)), 0)
        self.assertEqual(lab.judge({**lower, "min_gain": 2}, run(4), run(3)), 0)
        self.assertEqual(lab.judge(lower, run(0.1 + 0.2), run(0.3)), 0)

    def test_gates(self):
        gates = {"a": {"equals": True}, "b": {"min": 1, "max": 2}}
        self.assertEqual(lab.gate_failures(gates, {"a": True, "b": 1.5}), [])
        for metrics in ({"a": 1, "b": 1}, {"a": True}, {"a": True, "b": None}, {"a": True, "b": 3}, {"a": True, "b": True},
                        {"a": True, "b": "2"}):
            self.assertTrue(lab.gate_failures(gates, metrics), metrics)

    def test_noise_and_average_over_cases(self):
        self.config["lab"]["repeat"] = 3
        answers = iter([1, 5, 2, 6, 3, 7])  # case a, case b, three times
        runner = lab.Runner(lab.Lab(self.room), None, tool.tmp_dir(self.project, "lab"), 9, 200)
        with mock.patch.object(runner, "once", lambda *a: ({"error": next(answers), "sec": 1}, [])):
            result = runner.series("01_baseline", "tune", 3)
        self.assertEqual((result["score"], result["noise"], result["repeat"]), (4, 2, 3))
        self.assertEqual(result["cases"]["b"]["values"], [5, 6, 7])
        old = {"cases": {"a": {"values": [1]}, "b": {"values": [9]}}}
        new = {"cases": {"a": {"values": [2]}, "b": {"values": [1]}}}
        self.assertEqual(lab.worse_cases({"better": "lower", "min_gain": 0}, old, new), ["a"])

    def test_rounds_are_limited(self):
        self.config["lab"]["max_rounds"] = 1
        self.ok("check", self.room)
        self.ok("run", self.room, "01")
        self.assertIn("STOP all 1 rounds are used", self.ok("run", self.room, "02"))
        self.refused("all 1 rounds are used", "run", self.room, "03")
        self.ok("run", self.room, "02")  # the same files again are not a new round
        self.edit("attempts/02_centre/run.py", "LIMIT, GAP", "LIMIT,  GAP")
        self.refused("all 1 rounds are used", "run", self.room, "02")  # editing in place is

    def test_stop_after_two_without_gain(self):
        self.ok("check", self.room)
        for number in ("01", "02"):
            self.ok("run", self.room, number)
        for name in ("one", "two"):
            self.ok("add", self.room, name, "--why", "x")
            self.edit(f"attempts/0{4 if name == 'one' else 5}_{name}/run.py", "found = []", f"found = []  # {name}")
        self.ok("run", self.room, "04")
        self.assertIn("STOP 2 attempts in a row without a gain. Promote 02_centre", self.ok("run", self.room, "05"))

    # ---------- promote ----------

    def ready_to_promote(self):
        self.ok("check", self.room)
        self.ok("run", self.room, "01")
        self.ok("run", self.room, "02")

    def test_promote_guards(self):
        self.refused("run `lab check` first", "promote", self.room, "02", "--to", "tools/x.py")
        self.ready_to_promote()
        self.cli("run", self.room, "03")
        self.refused("is not the best attempt", "promote", self.room, "01", "--to", "tools/x.py")
        self.refused("is not the best attempt", "promote", self.room, "03", "--to", "tools/x.py")
        self.refused("outside the project", "promote", self.room, "02", "--to", "../x.py")
        for closed in ("lab/x.py", ".local_llm/x.py", ".tmp/x.py", ".git/hooks"):
            self.refused("choose a folder such as tools/", "promote", self.room, "02", "--to", closed)
        (self.project / "tools").mkdir()
        (self.project / "tools/x.py").write_text("mine", encoding="utf-8")
        self.refused("exists already", "promote", self.room, "02", "--to", "tools/x.py")
        self.refused("needs --fact", "promote", self.room, "02", "--to", "tools/y.py", "--snippet", "a/b")
        self.assertEqual((self.project / "tools/x.py").read_text(encoding="utf-8"), "mine")
        self.assertEqual(self.rows("promote"), [])
        kb.upsert_card(self.shared, topic="a", key="b", fact="older", verify_cmd="x")
        self.refused("snippet a/b exists already", "promote", self.room, "02", "--to", "tools/y.py", "--snippet", "a/b",
                     "--fact", "new")
        self.ok("promote", self.room, "02", "--to", "tools/x.py", "--replace")
        self.assertNotEqual((self.project / "tools/x.py").read_text(encoding="utf-8"), "mine")
        self.edit("attempts/02_centre/run.py", "found = []", "found = []  # later")
        self.assertIn("code changed after this run", self.ok("compare", self.room))
        self.refused("is new or changed", "promote", self.room, "02", "--to", "tools/z.py")

    def test_snippet_with_a_private_path_is_refused(self):
        self.ok("check", self.room)
        self.ok("run", self.room, "01")
        self.edit("attempts/02_centre/run.py", "found = []", f"found = []  # {self.project.as_posix()}/data")
        self.ok("run", self.room, "02")
        self.refused("path of this computer", "promote", self.room, "02", "--to", "tools/x.py")
        self.refused("path of this computer", "promote", self.room, "02", "--to", "tools/x.py", "--snippet", "a/b", "--fact", "f")
        self.assertFalse((self.project / "tools").exists())

    def test_holdout_that_refused_once_is_used_up(self):
        # An attempt that learned the tune samples by heart.
        answers = {name: json.loads((self.room / f"samples/tune/{name}/expected/beats.json").read_text(encoding="utf-8"))
                   for name in ("a", "b")}
        self.edit("attempts/02_centre/run.py", "found = []",
                  f"for known in {list(answers.values())}:\n    if abs(known[0] - sum(beats[0]) / len(beats[0])) < 1:\n"
                  "        (output / 'beats.json').write_text(json.dumps(known))\n        raise SystemExit\nfound = []\nbeats = []")
        self.ready_to_promote()
        code, out = self.cli("promote", self.room, "02", "--to", "tools/x.py")
        self.assertEqual(code, 1, out)
        self.assertFalse((self.project / "tools").exists())
        self.assertIn("refused", (self.room / "RESULTS.md").read_text(encoding="utf-8"))
        self.refused("no longer unseen", "promote", self.room, "02", "--to", "tools/x.py")
        example().record(self.room / "samples/holdout/c", 77)
        self.refused("run `lab check` first", "promote", self.room, "02", "--to", "tools/x.py")
        self.ok("check", self.room)
        self.assertEqual(self.cli("promote", self.room, "02", "--to", "tools/x.py")[0], 1)  # new data, same verdict

    def test_attempt_with_more_files_becomes_a_folder(self):
        self.ok("check", self.room)
        self.ok("run", self.room, "01")
        (self.room / "attempts/02_centre/helper.py").write_text("x = 1\n", encoding="utf-8")
        self.ok("run", self.room, "02")
        self.refused("Use a folder for --to", "promote", self.room, "02", "--to", "tools/x.py")
        self.ok("promote", self.room, "02", "--to", "tools/find_beats")
        self.assertEqual(sorted(path.name for path in (self.project / "tools/find_beats").iterdir()), ["helper.py", "run.py"])

    def test_outputs_made_by_hand(self):
        """Work inside a live editor can not be started by this script, but it can be measured."""
        self.ok("check", self.room)
        made = self.project / "made"
        for name in ("a", "b"):
            shutil.copytree(self.room / f"samples/tune/{name}/expected", made / name)
        self.assertIn("by hand", self.ok("run", self.room, "01", "--outputs", made))
        self.assertIsNone(self.rows("run")[0]["sec"])
        shutil.rmtree(made / "b")
        self.refused("has no folder for b", "run", self.room, "01", "--outputs", made)

    # ---------- files and settings ----------

    def test_wrong_lab_json(self):
        good = json.loads((self.room / "lab.json").read_text(encoding="utf-8"))
        lab.check_spec(good)
        lab.check_spec(lab.SPEC_TEMPLATE)
        for change in ({"gate": {}}, {"gates": {}}, {"gates": {"a": {}}}, {"gates": {"a": {"max": "6"}}}, {"run": "python x"},
                       {"run": ["{attempt}"]}, {"run": ["{attempt}", "{output}", "{expected}"]}, {"measure": ["{output}"]},
                       {"primary": {"name": "error"}}, {"primary": {"name": "error", "better": "less"}},
                       {"primary": {"name": "error", "better": "lower", "min_gain": -1}}):
            with self.assertRaises(lab.LabError, msg=change):
                lab.check_spec({**good, **change})
        with self.assertRaises(lab.LabError):
            lab.Lab(self.project)
        shutil.copytree(self.room, self.project / "elsewhere")
        with self.assertRaisesRegex(lab.LabError, "<project>/lab/<name>"):
            lab.Lab(self.project / "elsewhere")

    def test_time_as_primary_and_timeout(self):
        self.edit("lab.json", '"name": "error"', '"name": "sec"')
        self.edit("lab.json", '"min_gain": 0.1', '"min_gain": 0')
        self.ok("check", self.room)
        self.ok("run", self.room, "01")
        self.assertGreater(self.rows("run")[0]["score"], 0)
        self.refused("have no time", "run", self.room, "01", "--outputs", self.project)
        self.config["timeout_sec"]["check"] = 2
        self.edit("attempts/02_centre/run.py", "found = []", "found = []\n__import__('time').sleep(30)")
        code, out = self.cli("run", self.room, "02")
        self.assertEqual(code, 1)
        self.assertIn("took too long", out)

    def test_large_sample_is_refused(self):
        self.ok("check", self.room)
        self.config["bench"]["max_copy_mb"] = 0
        self.refused("smaller sample", "run", self.room, "01")

    def test_bench_and_other_folders_named_lab(self):
        (self.project / "lab/notes").mkdir()
        (self.project / "lab/notes/mine.txt").write_text("x", encoding="utf-8")
        (self.project / "STATE.md").write_text("# STATE\n", encoding="utf-8")
        self.assertEqual(lab.folders(self.project), [self.room])
        self.assertEqual(lab.folders(self.shared), [])
        target = self.project.parent / "copy"
        tool.bench_copy(self.config, tool.Plan(self.project), self.project, self.project / "none", target)
        self.assertTrue((target / "lab/notes/mine.txt").is_file())
        self.assertFalse((target / "lab/find_beats").exists())

    def test_agents_may_not_open_the_lab(self):
        agents = Path(__file__).resolve().parents[3] / "agents"
        for name in ("local-worker", "local-runner"):
            text = (agents / f"{name}.md").read_text(encoding="utf-8")
            for action in ("read", "edit"):
                for item in ("samples/*", "attempts/*", "outputs/*", "results.jsonl", "RESULTS.md", "LAB.md"):
                    self.assertIn(f'- action: {action}\n    resource: "lab/*/{item}"\n    effect: deny', text)

    def test_project_settings_are_found_from_the_lab_path(self):
        tool.save_json(self.project / ".local_llm/settings.json", {"lab": {"max_rounds": 2}})
        args = tool.build_parser().parse_args(["lab", "compare", str(self.room)])
        self.assertEqual(tool.project_settings(args)[1], {"lab": {"max_rounds": 2}})


if __name__ == "__main__":
    unittest.main()
