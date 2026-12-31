"""Offline tests for local_llm.py. No model is called.

Usage: python -X utf8 -m unittest test_local_llm
"""
import argparse
import contextlib
import io
import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import check_plan
import creative
import guard
import ledger
import local_llm as tool

STATE = """# STATE — t

**โหมด:** CHECKPOINT
**TASK ถัดไป:** P0.1

## 2. กฎ

- R1 no

## 3. งาน

| [ ] | P0.1 | a | b |
| [ ] | P1.1 | a | b |

## 4. ค่าคงที่

| ชื่อ | ค่า |
|---|---|
| fps | 24 |

## 5. บันทึก

| วันที่ | Task | ผล | หมายเหตุ |
|---|---|---|---|
"""
STEP = """# {phase}

intro line

## {phase}.1 make a file

ตรวจ:
```text
python -c "print(open('{phase}.txt').read())"
```

ต้องได้: `ok`

ถ้าไม่ผ่าน:
1. stop
"""


class ToolTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / "steps").mkdir()
        self.write("STATE.md", STATE)
        self.write("CONTEXT.md", "c\n")
        for phase in ("P0", "P1"):
            self.write(f"steps/{phase}.md", STEP.format(phase=phase))
        example = Path(__file__).resolve().parents[3] / "config.example.json"
        self.config = tool.load_json(tool.CONFIG if tool.CONFIG.is_file() else example)
        self.config.update({"model": "test/model", "allowed_models": ["test/*"]})
        self.config["max_attempts"] = 2
        shared = tempfile.TemporaryDirectory()
        self.addCleanup(shared.cleanup)
        self.config["ledger_dir"] = shared.name

    def write(self, name, text):
        (self.root / name).write_text(text, encoding="utf-8", newline="\n")

    def run_command(self, function, **values):
        defaults = {"plan": self.root, "model": None, "project": None, "untested": True,
                    "all": False, "task": None, "note": None, "fixture": None, "runs": None, "approved": False}
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = function(self.config, argparse.Namespace(**{**defaults, **values}))
        return code, out.getvalue()

    def test_example_plan_is_valid(self):
        self.assertEqual(check_plan.check(self.root)[1], [])

    def test_missing_check_is_an_error(self):
        self.write("steps/P0.md", "# P0\n\n## P0.1 x\n\nต้องได้: ok\n")
        errors = " ".join(check_plan.check(self.root)[1])
        self.assertIn("no code block", errors)
        self.assertIn("no value in backticks", errors)

    def test_expected_value(self):
        for expected, output, want in [
            ("517", "x\n517\n", True), ("517", "5170", False), ("30721 517", "30721   517", True),
            ("500..520", "n\n517", True), ("500..520", "521", False), ("1..5", "abc", False),
            (r"re:^OK \d+$", "a\nOK 12\n", True), ("ok", "", False)]:
            self.assertEqual(tool.matches(expected, output), want, (expected, output))

    def test_answers(self):
        for want, got, ok in [(517, "517", True), (30721, "30,721", True), ("D:\\out", "D:\\\\out", True),
                              (["B", "A"], ["A", "B"], False), ("no", "No", True), ("yes", False, False)]:
            self.assertEqual(tool.is_correct({"answer": want}, got), ok, (want, got))
        self.assertEqual(tool.parse_reply('```json\n{"q1": 1}\n```'), {"q1": 1})
        self.assertEqual(tool.parse_reply("no json"), {})

    def test_same_answer_is_split(self):
        questions = [{"id": str(n), "answer": 3} for n in range(3)]
        self.assertEqual([len(b) for b in tool.make_batches(questions, 4, "s")], [1, 1, 1])

    def test_seal_detects_changes_but_not_progress(self):
        self.run_command(tool.cmd_seal)
        plan = tool.Plan(self.root)
        plan.record("P0.1", "x", "ok", "a|b")
        plan.verify_seal()
        self.assertEqual(plan.next_task(), "P1.1")
        self.assertIn("**TASK ถัดไป:** P1.1", plan.state)
        self.write("steps/P1.md", STEP.format(phase="P1") + "\nextra\n")
        with self.assertRaises(tool.SetupError):
            tool.Plan(self.root).verify_seal()

    def test_block_and_unblock(self):
        self.run_command(tool.cmd_seal)
        with self.assertRaises(tool.SetupError):
            self.run_command(tool.cmd_done, task="P0.1")  # never started
        self.run_command(tool.cmd_next)
        self.assertEqual(self.run_command(tool.cmd_done, task="P0.1")[0], 1)
        with self.assertRaises(tool.Blocked):
            self.run_command(tool.cmd_done, task="P0.1")
        self.assertTrue((self.root / "BLOCKED.md").is_file())
        with self.assertRaises(tool.Blocked):
            self.run_command(tool.cmd_next)
        self.run_command(tool.cmd_unblock, task="P0.1")
        self.assertFalse((self.root / "BLOCKED.md").exists())
        self.write("P0.txt", "ok")
        self.run_command(tool.cmd_next)
        self.assertEqual(self.run_command(tool.cmd_done, task="P0.1")[0], 0)

    def test_work_retries_then_stops_at_checkpoint(self):
        self.run_command(tool.cmd_seal)
        packets = []

        def model(config, name, role, message, cwd, attachment=None, **_):
            packets.append(attachment)
            if len(packets) == 2:
                self.write("P0.txt", "ok")
            return {"text": "", "in": 0, "out": 0, "sec": 0, "work_sec": 0, "error": "", "timeout": False}

        with mock.patch.object(tool, "call_model", model):
            code, out = self.run_command(tool.cmd_work, all=True)
        self.assertEqual((code, len(packets)), (0, 2))
        self.assertIn("previous attempt failed", packets[1])
        self.assertIn("CHECKPOINT", out)

    def test_work_stops_when_model_edits_plan(self):
        self.run_command(tool.cmd_seal)

        def model(*args, **kwargs):
            self.write("STATE.md", STATE.replace("[ ] | P0.1", "[x] | P0.1"))
            return {"text": "", "in": 0, "out": 0, "sec": 0, "work_sec": 0, "error": "", "timeout": False}

        with mock.patch.object(tool, "call_model", model), self.assertRaises(tool.SetupError):
            self.run_command(tool.cmd_work)

    def test_diet_cannot_drop_a_constant_the_task_names(self):
        plan = tool.Plan(self.root)
        self.assertNotIn("fps", plan.packet("P0.1", {"| fps | 24 |"}))
        self.write("steps/P0.md", STEP.format(phase="P0").replace("make a file", "use fps"))
        plan = tool.Plan(self.root)
        self.assertIn("| fps | 24 |", plan.packet("P0.1", {"| fps | 24 |"}))

    def test_next_prints_the_done_command(self):
        self.run_command(tool.cmd_seal)
        self.assertTrue(self.run_command(tool.cmd_next)[1].rstrip().endswith("P0.1"))

    def reply(self, text="", out=1):
        return {"text": text, "in": 5, "out": out, "sec": 1.0, "work_sec": 0.5, "error": "" if out else "down", "timeout": False}

    def rows(self):
        return ledger.read(self.root / ".local_llm")

    def test_ledger_times_and_privacy(self):
        self.run_command(tool.cmd_seal)

        def model(*args, **kwargs):
            if self.rows():
                self.write("P0.txt", "ok")
            return self.reply("secret words")

        with mock.patch.object(tool, "call_model", model):
            _, out = self.run_command(tool.cmd_work)
        rows = self.rows()
        self.assertEqual([(r["attempt"], r["result"]) for r in rows], [(1, "fail"), (2, "pass")])
        self.assertTrue(all(r["start"] <= r["end"] and r["sec"] > 0 for r in rows))
        self.assertIn("P0.1", out)
        shared = (Path(self.config["ledger_dir"]) / "ledger.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("secret words", shared)
        self.assertNotIn(self.root.name, shared)
        self.assertEqual(len(ledger.proposals(rows)), 1)

    def test_dead_connection_is_not_an_attempt(self):
        self.run_command(tool.cmd_seal)
        with mock.patch.object(tool, "call_model", lambda *a, **k: self.reply(out=0)):
            with self.assertRaises(tool.SetupError):
                self.run_command(tool.cmd_work)
        self.assertEqual(self.rows(), [])

    def test_guidance_order(self):
        self.config["max_attempts"] = 4
        self.write("playbook.json", json.dumps({"tasks": {"P0.1": {
            "fixes": [{"when": "FileNotFound", "check": "c", "fix": "make it"}], "fallback": "plan B"}}}))
        plan = tool.Plan(self.root)

        def stage(output, count, repeated):
            return tool.guidance(self.config, plan, "P0.1", output, count, repeated)[0]

        self.assertEqual(stage("FileNotFoundError", 1, False), "playbook")
        self.assertEqual(stage("other", 1, False), "self")
        self.assertEqual(stage("FileNotFoundError", 2, True), "fallback")
        self.assertEqual(stage("other", 3, False), "fallback")

    def test_playbook_and_direction_are_checked(self):
        self.write("playbook.json", '{"tasks": {"P9.9": {}}, "common": [{"when": "(", "check": "a", "fix": "b"}]}')
        errors = " ".join(check_plan.check(self.root)[1])
        self.assertIn("P9.9 is not in the plan", errors)
        self.assertIn("pattern", errors)

    def test_forbidden_change_blocks(self):
        self.write("steps/P0.md", STEP.format(phase="P0").replace("ตรวจ:", "แก้ไขได้: `P0.txt`\n\nตรวจ:"))
        self.write("input.txt", "original")
        self.run_command(tool.cmd_seal)

        def model(*args, **kwargs):
            self.write("P0.txt", "ok")
            self.write("input.txt", "damaged!")
            return self.reply()

        with mock.patch.object(tool, "call_model", model), self.assertRaises(tool.Blocked):
            self.run_command(tool.cmd_work)
        self.assertEqual(self.rows()[-1]["result"], "violation")
        with self.assertRaises(tool.SetupError):
            self.run_command(tool.cmd_unblock, task="P0.1")
        self.run_command(tool.cmd_unblock, task="P0.1", approved=True)

    def test_repairs_are_limited(self):
        self.config.update({"max_attempts": 1, "max_repairs": 1})
        self.run_command(tool.cmd_seal)
        for allowed in (True, False):
            self.run_command(tool.cmd_next)
            with self.assertRaises(tool.Blocked):
                self.run_command(tool.cmd_done, task="P0.1")
            if allowed:
                self.run_command(tool.cmd_unblock, task="P0.1")
        with self.assertRaises(tool.SetupError):
            self.run_command(tool.cmd_unblock, task="P0.1")

    def test_guard_patterns(self):
        before = {"a.txt": [1, 1], "out/x": [1, 1]}
        after = {"a.txt": [1, 1], "out/x": [2, 2], "stray": [1, 1]}
        self.assertEqual(guard.compare(before, after, ["out/*"]), ([], ["stray"]))
        self.assertEqual(guard.compare(before, {}, ["OUT\\*"]), (["a.txt"], []))

    DIRECTION = {"brief": "b", "locked": ["fixed point"], "banned": ["neon"],
                 "options": {"layout": {"diagonal": 2, "centered": 1}},
                 "rules": [{"if": {"layout": "diagonal"}, "then": "three colours"},
                           {"if": {"layout": "centered"}, "then": "two colours"}],
                 "default": {"idea": "plain", "layout": "centered"}, "refine": "tidy"}

    def test_creative_choice(self):
        data = self.DIRECTION
        self.assertEqual(creative.problems(data), [])
        self.assertTrue(creative.problems({**data, "default": {"idea": "neon", "layout": "centered"}}))
        ideas = [{"idea": "a", "layout": "centered"}, {"idea": "NEON", "layout": "diagonal"},
                 {"idea": "c", "layout": "diagonal"}, {"idea": "d", "layout": "other"}]
        chosen, notes = creative.choose(data, {"ideas": ideas})
        self.assertEqual((chosen["idea"], len(notes)), ("c", 2))
        self.assertEqual(creative.choose(data, {})[0]["idea"], "plain")
        text = creative.brief_for_work(data, chosen)
        self.assertIn("three colours", text)
        self.assertNotIn("two colours", text)
        self.assertIn("flowchart", creative.diagram(data))

    def test_creative_task_rolls_back_bad_refinement_and_waits(self):
        step = STEP.format(phase="P0").replace("ตรวจ:", "ชนิด: creative\nแก้ไขได้: `P0.txt`\n\nตรวจ:")
        self.write("steps/P0.md", step)
        self.write("steps/P0.1.creative.json", json.dumps(self.DIRECTION))
        self.assertEqual(check_plan.check(self.root)[1], [])
        self.run_command(tool.cmd_seal)
        roles = []

        def model(config, name, role, message, cwd, attachment=None, **_):
            roles.append(role)
            if role == "idea":
                return self.reply('{"ideas": [{"idea": "wave", "layout": "diagonal"}]}')
            self.assertIn("wave", attachment)
            self.write("P0.txt", "broken" if "Already done" in attachment else "ok")
            return self.reply()

        with mock.patch.object(tool, "call_model", model):
            self.run_command(tool.cmd_work)
        self.assertEqual(roles, ["idea", "work", "work"])
        self.assertEqual((self.root / "P0.txt").read_text(encoding="utf-8"), "ok")
        self.assertEqual(dict(tool.Plan(self.root).rows)["P0.1"], "~")
        self.run_command(tool.cmd_review, task="P0.1", verdict="redo", note="bigger")
        self.assertEqual(tool.Plan(self.root).next_task(), "P0.1")

    def test_bench_picks_fast_variant_and_drops_bad_one(self):
        step = STEP.format(phase="P0").replace("ตรวจ:", "แก้ไขได้: `P0.txt`\n\nตรวจ:")
        self.write("steps/P0.md", step)
        section = step[step.index("## P0.1"):]
        with tempfile.TemporaryDirectory() as folder:
            for name in ("slow", "fast", "bad"):
                (Path(folder) / f"{name}.md").write_text(section + f"\n{name}\n", encoding="utf-8")

            def model(config, name, role, message, cwd, attachment=None, **_):
                if role == "work":
                    self.assertFalse((Path(cwd) / "STATE.md").exists())
                    (Path(cwd) / "P0.txt").write_text("no" if "bad" in attachment else "ok", encoding="utf-8")
                    slow = "slow" in attachment
                    # Total time is the same: only the time between check-in and check-out may decide.
                    return {**self.reply(out=90 if slow else 10), "sec": 50.0, "work_sec": 40.0 if slow else 5.0}
                return self.reply("READY")

            with mock.patch.object(tool, "call_model", model):
                code, out = self.run_command(tool.cmd_bench, task="P0.1", variants=folder, runs=3)
        self.assertEqual(code, 0)
        self.assertIn("BEST fast", out)
        self.assertEqual(sum(r["style"] == "bad" for r in self.rows()), 1)
        self.assertFalse((self.root / "P0.txt").exists())
        advice = " ".join(ledger.lessons(self.rows(), 3))
        self.assertIn("fast", advice)
        self.assertIn("failed at least once with bad", advice)

    def test_lessons_need_evidence(self):
        row = {"plan": "p", "task": "P0.1", "kind": "code", "model": "m", "mode": "work", "attempt": 1,
               "start": "a", "end": "b", "sec": 500, "work_sec": 60, "result": "pass", "estimate": 20}
        rows = [{**row, "run": str(n)} for n in range(3)]
        self.assertEqual(ledger.lessons(rows[:2], 3), [])
        self.assertIn("3.0x the estimate", " ".join(ledger.lessons(rows, 3)))

    def test_agent_file_is_verified(self):
        home, project = self.root / "home", self.root / "project"
        text = "---\nmode: subagent\n---\nbody\n"
        (home / "agents").mkdir(parents=True)
        project.mkdir()
        with self.assertRaisesRegex(tool.SetupError, "not installed"):
            tool.verify_agent("local-worker", project, home)
        tool.save_json(home / "skills/llm-worker/agents.lock.json", {"local-worker": tool.agent_hash(text)})
        agent = home / "agents/local-worker.md"
        agent.write_bytes(text.replace("\n", "\r\n").encode())  # line endings do not matter
        tool.verify_agent("local-worker", project, home)
        agent.write_text(text + "more", encoding="utf-8")
        with self.assertRaisesRegex(tool.SetupError, "edited"):
            tool.verify_agent("local-worker", project, home)
        agent.write_text(text, encoding="utf-8")
        (project / "opencode.json").write_text('{"agents": {"local-worker": {}}}', encoding="utf-8")
        with self.assertRaisesRegex(tool.SetupError, "changes agent"):
            tool.verify_agent("local-worker", project, home)
        (project / "opencode.json").unlink()
        override = project / ".opencode/agents/local-worker.md"
        override.parent.mkdir(parents=True)
        override.write_text(text, encoding="utf-8")
        with self.assertRaisesRegex(tool.SetupError, "overrides"):
            tool.verify_agent("local-worker", project, home)

    def test_preflight_blocks_before_the_model(self):
        step = STEP.format(phase="P0").replace(
            "ตรวจ:", 'เช็กก่อน:\n```text\npython -c "open(\'none.txt\')"\n```\n\nตรวจ:')
        self.write("steps/P0.md", step)
        self.assertEqual(check_plan.check(self.root)[1], [])
        self.assertNotIn("none.txt", tool.Plan(self.root).packet("P0.1"))
        self.run_command(tool.cmd_seal)
        with mock.patch.object(tool, "call_model", side_effect=AssertionError("called")):
            with self.assertRaises(tool.Blocked):
                self.run_command(tool.cmd_work)
        self.run_command(tool.cmd_unblock, task="P0.1")
        self.write("none.txt", "")
        tool.preflight(self.config, tool.Plan(self.root), "P0.1")

    def test_timeout_moves_to_the_fallback(self):
        self.config["max_attempts"] = 4
        self.write("playbook.json", '{"tasks": {"P0.1": {"fallback": "plan B"}}}')
        self.run_command(tool.cmd_seal)
        packets = []

        def model(config, name, role, message, cwd, attachment=None, **_):
            packets.append(attachment)
            if len(packets) == 2:
                self.write("P0.txt", "ok")
                return self.reply()
            return {**self.reply(), "timeout": True, "stopped": True}

        with mock.patch.object(tool, "call_model", model):
            self.run_command(tool.cmd_work)
        self.assertIn("plan B", packets[1])
        self.assertEqual([(r["stage"], r["error_type"]) for r in self.rows()], [("plan", "timeout"), ("fallback", "")])

    def fake_call(self, run_process):
        with mock.patch.object(tool, "run_process", run_process), \
                mock.patch.object(tool, "verify_agent"), mock.patch.object(tool.shutil, "which", lambda n: n):
            return tool.call_model(self.config, "test/m", "exam", "hi", self.root)

    def test_every_unfinished_session_is_stopped(self):
        running = Path(self.config["ledger_dir"]) / "running"
        tool.save_json(running / "ses_old.json", {"pid": 999999999})
        stopped = []

        def timeout(cmd, *_):
            if cmd[1] == "api":
                stopped.append(cmd[3])
                return 0, "", ""
            return None, "", ""

        with contextlib.redirect_stdout(io.StringIO()):
            reply = self.fake_call(timeout)
        self.assertTrue(reply["timeout"] and reply["stopped"])
        self.assertIn("ses_old", stopped[0])
        self.assertEqual((len(stopped), list(running.iterdir())), (2, []))

        def interrupted(cmd, *_):
            if cmd[1] == "api":
                stopped.append(cmd[3])
                return 0, "", ""
            raise KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            self.fake_call(interrupted)
        self.assertEqual((len(stopped), list(running.iterdir())), (3, []))

    def test_work_time_is_check_in_to_check_out(self):
        events = [{"type": "step_start", "timestamp": 100000}, {"type": "text", "timestamp": 100400, "part": {"text": "hi"}},
                  {"type": "step_finish", "timestamp": 102500, "part": {"tokens": {"input": 7, "output": 3}}}]
        with contextlib.redirect_stdout(io.StringIO()):
            reply = self.fake_call(lambda *_: (0, "\n".join(map(json.dumps, events)), ""))
        self.assertEqual((reply["work_sec"], reply["in"], reply["out"], reply["text"]), (2.5, 7, 3, "hi"))

    def test_old_rows_do_not_mix_with_new_timing(self):
        row = {"plan": "p", "task": "P0.1", "kind": "code", "model": "m", "mode": "work", "attempt": 1,
               "start": "a" * 25, "end": "b" * 25, "sec": 60, "result": "pass", "estimate": 20}
        rows = [{**row, "run": str(n)} for n in range(5)]
        self.assertEqual(ledger.lessons(rows, 3), [])
        self.assertIn("P0.1", ledger.report(rows, True))

    def test_quick_stress_is_one_round_and_can_seal(self):
        questions = [{"id": kind, "type": kind, "task": "P0.1", "bank": "reserve"} for kind in tool.TYPES]
        rounds = []

        def exam(config, model, plan, questions, repeat, *_, **__):
            rounds.append(repeat)
            return True, 100, []

        with mock.patch.object(tool, "load_exam", return_value=questions), mock.patch.object(tool, "run_exam", exam):
            for quick in (False, True):
                self.run_command(tool.cmd_stress, exam="x", final=True, repeat=None, quick=quick)
        self.assertEqual(rounds, [self.config["exam"]["stress_repeat"], 1])
        code, out = self.run_command(tool.cmd_seal, untested=False)
        self.assertEqual(code, 0)
        self.assertIn("rounds: 1", out)

    def test_time_limit(self):
        plan = tool.Plan(self.root)
        self.assertEqual(tool.time_limit(self.config, plan, "P0.1"), 600)
        plan.tasks["P0.1"] += "\nเวลาคาด: 60\n"
        self.assertEqual(tool.time_limit(self.config, plan, "P0.1"), 240)
        plan.tasks["P0.1"] += "\nStyle: script\n"
        self.assertEqual(tool.time_limit(self.config, plan, "P0.1"), 180)
        delta = plan.packet("P0.1", continued=True)
        self.assertIn("Reminder: follow the Rules", delta)
        self.assertNotIn("## Rules", delta)

    def test_model_gate(self):
        with self.assertRaises(tool.SetupError):
            tool.pick_model(self.config, "claude-agent/opus")

    def test_timeout_ends_child_processes(self):
        child = "import subprocess,sys; subprocess.run([sys.executable,'-c','import time; time.sleep(30)'])"
        start = time.time()
        code, _, _ = tool.run_process([sys.executable, "-c", child], self.root, 1)
        self.assertIsNone(code)
        self.assertLess(time.time() - start, 15)

    def test_session_parsing_and_meta_stripping(self):
        self.assertEqual(check_plan.parse_session("fresh"), (None, ""))
        self.assertEqual(check_plan.parse_session("continue P2.1"), ("P2.1", ""))
        self.assertTrue(check_plan.parse_session("contineu P2")[1])
        self.assertTrue(check_plan.parse_session("continue bad key")[1])
        p0 = (self.root / "steps" / "P0.md").read_text(encoding="utf-8")
        p0 = re.sub(r"^(## P0\.1[^\n]*\n)", r"\1session: continue P0\n", p0, count=1, flags=re.M)
        self.write("steps/P0.md", p0)
        _, errors, warns = check_plan.check(self.root)
        self.assertEqual(errors, [])
        self.assertTrue(any("only one task" in w for w in warns))
        packet = tool.Plan(self.root).packet("P0.1")
        self.assertNotIn("session:", packet)

    def test_session_continue_and_auto_reset(self):
        p0 = (self.root / "steps" / "P0.md").read_text(encoding="utf-8")
        p0 = re.sub(r"^(## P0\.1[^\n]*\n)", r"\1session: continue P0\n", p0, count=1, flags=re.M)
        self.write("steps/P0.md", p0)
        self.run_command(tool.cmd_seal)
        plan = tool.Plan(self.root)
        tool.save_session(plan, "P0", "ses_keep", "P0.1", 500)
        self.assertEqual(tool.load_sessions(plan)["P0"]["id"], "ses_keep")
        tool.drop_session(plan, "P0")
        self.assertNotIn("P0", tool.load_sessions(plan))
        seen = []

        def model(config, name, role, message, cwd, attachment=None, session_id=None, **_):
            seen.append(session_id)
            self.write("P0.txt", "ok")
            return {"text": "", "in": self.config["budget"]["work_warn_tokens"] + 1, "out": 1,
                    "sec": 0, "work_sec": 0, "error": "", "timeout": False,
                    "session": session_id or "ses_new", "resumed": bool(session_id)}

        with mock.patch.object(tool, "call_model", model):
            code, out = self.run_command(tool.cmd_work, task="P0.1")
        self.assertEqual((code, seen), (0, [None]))
        self.assertIn("reset session 'P0'", out)
        self.assertNotIn("P0", tool.load_sessions(plan))

    def test_breakdown_status_and_next_task(self):
        plan = tool.Plan(self.root)
        plan.record("P0.1", "?", "BREAKDOWN", "reason drifted")
        _, errors, _ = check_plan.check(self.root)
        self.assertEqual(errors, [])
        with self.assertRaises(tool.Blocked) as ctx:
            plan.next_task()
        self.assertIn("BREAKDOWN", str(ctx.exception))
        with self.assertRaises(tool.Blocked):
            self.run_command(tool.cmd_status)

    def test_summarize_event_and_cause_effect_type(self):
        self.assertIn("cause_effect", tool.TYPES)
        ev_tool = json.dumps({"type": "tool_use", "part": {"type": "tool", "tool": "bash", "state": {"input": {"command": "echo hi"}}}})
        ev_text = json.dumps({"type": "text", "part": {"text": "hello  world"}})
        self.assertEqual(tool.summarize_event(ev_tool), "🔧 calling: bash echo hi")
        self.assertEqual(tool.summarize_event(ev_text), "💬 replying: hello world")

    def test_lessons_recurring_error_and_style_comparison(self):
        base = {"plan": "p", "kind": "code", "model": "m", "mode": "work", "attempt": 1,
                "start": "2027-01-01T00:00:00", "end": "2027-01-01T00:00:10",
                "sec": 10, "work_sec": 8, "wait_sec": 2, "in": 1000, "out": 100, "timing_ok": True}
        rows = [
            {**base, "run": "r1", "task": "P0.1", "style": "script", "result": "pass", "error_type": ""},
            {**base, "run": "r2", "task": "P0.2", "style": "script", "result": "pass", "error_type": ""},
            {**base, "run": "r3", "task": "P0.3", "style": "steps", "result": "fail", "error_type": "timeout"},
            {**base, "run": "r4", "task": "P0.4", "style": "steps", "result": "fail", "error_type": "timeout"},
        ]
        advice = ledger.lessons(rows, 2)
        self.assertTrue(any("Recurring error 'timeout': 2 times" in line for line in advice))
        self.assertTrue(any("Style comparison for code on m" in line for line in advice))

    def test_on_fail_rewind_validation(self):
        p1 = (self.root / "steps" / "P1.md").read_text(encoding="utf-8")
        p1 = re.sub(r"^(## P1\.1[^\n]*\n)", r"\1on_fail_rewind: P0.1\n", p1, count=1, flags=re.M)
        self.write("steps/P1.md", p1)
        _, errors, _ = check_plan.check(self.root)
        self.assertEqual(errors, [])
        self.assertEqual(check_plan.task_info(tool.Plan(self.root).tasks["P1.1"])["rewind"], "P0.1")
        self.assertNotIn("on_fail_rewind", tool.Plan(self.root).packet("P1.1"))
        p1_bad = re.sub(r"on_fail_rewind: P0\.1", "on_fail_rewind: P9.9", p1)
        self.write("steps/P1.md", p1_bad)
        _, errors, _ = check_plan.check(self.root)
        self.assertTrue(any("P9.9" in e for e in errors))

    def test_exam_gap_diagnosis(self):
        self.assertEqual(tool.exam_gap({"answer": "right"}, "NOT_IN_PLAN"), "missing_in_plan")
        self.assertEqual(tool.exam_gap({"answer": "NOT_IN_PLAN"}, "right"), "guessed_when_missing")
        self.assertEqual(tool.exam_gap({"answer": "right"}, "left"), "wrong_logic")


if __name__ == "__main__":
    unittest.main()
