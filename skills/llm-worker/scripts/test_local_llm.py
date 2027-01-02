"""Offline tests for local_llm.py. No model is called.

Usage: python -X utf8 -m unittest test_local_llm
"""
import argparse
import contextlib
import io
import json
import os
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
import kb
import ledger
import local_llm as tool
import mix
import settings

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
        self.config["manager_session_export"] = False
        shared = tempfile.TemporaryDirectory()
        self.addCleanup(shared.cleanup)
        self.config["ledger_dir"] = shared.name

    def write(self, name, text):
        (self.root / name).write_text(text, encoding="utf-8", newline="\n")

    def run_command(self, function, **values):
        defaults = {"plan": self.root, "model": None, "project": None, "untested": True,
                    "all": False, "task": None, "note": None, "fixture": None, "runs": None,
                    "approved": False, "manager_model": None}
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
            (r"re:^OK \d+$", "a\nOK 12\n", True), (r"re:^OK \d+$", "a\r\nOK 12\r\n", True), ("ok", "", False)]:
            self.assertEqual(tool.matches(expected, output), want, (expected, output))

    def test_answers(self):
        for want, got, ok in [(517, "517", True), (30721, "30,721", True), ("D:\\out", "D:\\\\out", True),
                              (["B", "A"], ["A", "B"], False), ("no", "No", True), ("yes", False, False)]:
            self.assertEqual(tool.is_correct({"answer": want}, got), ok, (want, got))
        self.assertEqual(tool.parse_reply('```json\n{"q1": 1}\n```'), {"q1": 1})
        self.assertEqual(tool.parse_reply("no json"), {})

    def test_exam_reply_forgives_extra_braces_only(self):
        keys = {"q1", "q2", "start_code", "end_code"}
        want = {"q1": {"answer": "no", "why": 'see {"q2": 1}, R4'}, "q2": {"answer": ["B", "A"], "why": "x"},
                "start_code": "aa", "end_code": "bb"}
        q1, q2 = json.dumps(want["q1"]), json.dumps(want["q2"])
        codes = '"start_code": "aa", "end_code": "bb"'
        for text in (json.dumps(want),
                     f'{{"q1": {q1}, {{"q2": {q2}, {codes}}}',               # opened before each answer
                     f'{{"q1": {q1}, {{"q2": {q2}}}, {codes}}}',             # opened and closed
                     f'```json\n{{"q1": {q1}}}, "q2": {q2}, {codes}}}}}\n```'):  # closed too early and twice
            self.assertEqual(tool.parse_exam_reply(text, keys), want, text)
        for text in ("", "no json", "{}", "}{", '{"q1": 1',
                     '{"q1": 1}, {"q1": 2}',                 # repeated: which one counts?
                     '{"q1": 1}, {"q9": 2}',                 # not asked
                     '{"q1": 1} {"q2": 2}',                  # no comma
                     '{"q1": 1}, {"q2" 2}', '{"q1": 1}, {"q2": }',
                     '{"q1": {"answer": "a"}, q2": null, "q2b": null}'):    # seen in a real exam
            self.assertEqual(tool.parse_exam_reply(text, keys), {}, text)

    def exam(self, *replies):
        """Run a one-question exam. Each reply is a function of the start and end code of its sheet."""
        sent = []

        def model(config, name, role, message, cwd, attachment=None, **_):
            codes = re.findall(r"^(?:start|end) code: (\w+)$", attachment, re.M)
            sent.append(codes)
            reply = replies[len(sent) - 1](*codes)
            return reply if isinstance(reply, dict) else self.reply(reply)

        question = {"id": "one", "task": "P0.1", "type": "recall", "ask": "?", "answer": "yes"}
        out = io.StringIO()
        with mock.patch.object(tool, "call_model", model), contextlib.redirect_stdout(out):
            result = tool.run_exam(self.config, "test/model", tool.Plan(self.root), [question], 1)
        return result, sent, out.getvalue()

    def test_exam_asks_again_only_without_proof_that_the_file_was_read(self):
        def full(start, end, answer="yes"):
            return json.dumps({"q1": {"answer": answer, "why": "w"}, "start_code": start, "end_code": end})

        def no_codes(start, end):
            return '{"q1": {"answer": "yes", "why": "w"}}'

        result, sent, out = self.exam(no_codes, full)
        self.assertEqual((result[0], result[2], len(sent)), (True, [], 2))
        self.assertNotEqual(sent[0], sent[1])  # new codes, so an old reply can not pass
        self.assertIn("asked again", out)

        result, sent, _ = self.exam(no_codes, no_codes)  # never more than one extra session
        self.assertEqual((result[0], result[2], len(sent)), (False, ["end code", "start code"], 2))

        for reply in (lambda s, e: full(s, e, "wrong"),                          # a wrong answer stays wrong
                      lambda s, e: json.dumps({"q1": "yes", "start_code": s}),   # the end was cut off
                      lambda s, e: self.reply(out=0)):                           # the connection is down
            result, sent, out = self.exam(reply)
            self.assertEqual((result[0], len(sent)), (False, 1))
            self.assertNotIn("asked again", out)

    def test_exam_budget_counts_the_reply_that_was_dropped(self):
        huge = {**self.reply("I see no file"), "in": 10 ** 9}
        result, _, _ = self.exam(lambda s, e: huge,
                                 lambda s, e: json.dumps({"q1": "yes", "start_code": s, "end_code": e}))
        self.assertEqual(result, (False, 10 ** 9, ["token budget"]))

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

    def test_usage_log_counts_every_step(self):
        """The ledger keeps the largest context. The usage log keeps the sum, with the cache."""
        steps = [{"input": 7, "output": 3, "reasoning": 2, "cache": {"read": 10, "write": 5}}, {"input": 1, "output": 4}]
        events = [{"type": "step_finish", "part": {"tokens": tokens}} for tokens in steps]
        self.fake_call(lambda *_: (0, "\n".join(map(json.dumps, events)), ""))
        row = json.loads((Path(self.config["ledger_dir"]) / "usage.jsonl").read_text(encoding="utf-8"))
        self.assertEqual([row[key] for key in ("calls", "fresh", "write", "read", "out")], [2, 8, 5, 10, 9])
        self.assertTrue(row["session"].startswith("ses_llm"))

    def test_repeat_a_finished_plan_with_new_data(self):
        self.run_command(tool.cmd_seal)
        sealed = (self.root / ".local_llm/plan.lock.json").read_bytes()

        def model(config, name, role, message, cwd, attachment=None, **_):
            self.write("P0.txt", "ok")
            self.write("P1.txt", "ok")
            return self.reply()

        with self.assertRaisesRegex(tool.SetupError, "P0.1, P1.1 not finished"):
            self.run_command(tool.cmd_repeat, restart=False)
        with mock.patch.object(tool, "call_model", model):
            for _ in range(2):  # the example plan stops after every phase
                self.run_command(tool.cmd_work, all=True)
            self.assertIsNone(tool.Plan(self.root).next_task())
            out = self.run_command(tool.cmd_repeat, restart=False)[1]
            self.assertIn("REOPENED 2 tasks", out)
            plan = tool.Plan(self.root)
            self.assertEqual(plan.next_task(), "P0.1")
            self.assertIn("**TASK ถัดไป:** P0.1", plan.state)
            self.assertNotIn("| 20", plan.section(5))  # the old log moved to the history
            self.assertIn("| 20", next((self.root / ".local_llm/history").glob("STATE-*.md")).read_text(encoding="utf-8"))
            for _ in range(2):
                self.assertEqual(self.run_command(tool.cmd_work, all=True)[0], 0)
        self.assertEqual((self.root / ".local_llm/plan.lock.json").read_bytes(), sealed)
        self.assertEqual([row["result"] for row in self.rows()].count("pass"), 4)

    def test_restart_after_blocked(self):
        self.config["max_attempts"] = 1
        self.run_command(tool.cmd_seal)
        with mock.patch.object(tool, "call_model", lambda *a, **k: self.reply()), self.assertRaises(tool.Blocked):
            self.run_command(tool.cmd_work)
        with self.assertRaises(tool.SetupError):
            self.run_command(tool.cmd_repeat, restart=False)
        self.run_command(tool.cmd_repeat, restart=True)
        self.assertFalse((self.root / "BLOCKED.md").exists())
        self.assertEqual(tool.attempt_state(tool.Plan(self.root), "P0.1")["count"], 0)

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

    def test_multiline_check_fails_fast_and_allows_stderr_on_zero_exit(self):
        fail_step = (
            "# P0\n\n## P0.1 check\n\nตรวจ:\n```text\n"
            "python -c \"import sys; sys.exit(2)\"\n"
            "python -c \"print('ok')\"\n```\n\nต้องได้: `ok`\n\nถ้าไม่ผ่าน:\n1. stop\n"
        )
        self.write("steps/P0.md", fail_step)
        plan = tool.Plan(self.root)
        res_fail = tool.run_check(self.config, plan, "P0.1")
        self.assertFalse(res_fail["passed"])

        warn_step = (
            "# P0\n\n## P0.1 check\n\nตรวจ:\n```text\n"
            "python -c \"import sys; sys.stderr.write('benign warning\\\\n')\"\n"
            "python -c \"print('ok')\"\n```\n\nต้องได้: `ok`\n\nถ้าไม่ผ่าน:\n1. stop\n"
        )
        self.write("steps/P0.md", warn_step)
        plan = tool.Plan(self.root)
        res_ok = tool.run_check(self.config, plan, "P0.1")
        self.assertTrue(res_ok["passed"], res_ok["report"])

    def test_stale_output_rejected_and_same_size_rewrite_detected(self):
        step = (
            "# P0\n\n## P0.1 write result\n\nKind: code\nStyle: steps\nMay change: `out/result.txt`\n\n"
            "ตรวจ:\n```text\npython -c \"print(open('out/result.txt').read().strip())\"\n```\n\n"
            "ต้องได้: `re:^o[kx]$`\n\nถ้าไม่ผ่าน:\n1. rewrite out/result.txt\n"
        )
        self.write("steps/P0.md", step)
        (self.root / "out").mkdir()
        target = self.root / "out" / "result.txt"
        target.write_bytes(b"ox")
        orig_stat = target.stat()
        self.run_command(tool.cmd_seal)

        calls = []

        def model(config, name, role, message, cwd, attachment=None, **_):
            calls.append(len(calls) + 1)
            if len(calls) == 2:
                # Overwrite with identical byte size and identical mtime_ns; SHA-1 must detect the update.
                target.write_bytes(b"ok")
                os.utime(target, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))
            return {"text": "done", "in": 10, "out": 5, "sec": 0.1, "work_sec": 0.1,
                    "error": "", "timeout": False, "session": "s1"}

        with mock.patch.object(tool, "call_model", model):
            code, _ = self.run_command(tool.cmd_work, task="P0.1")
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 2)
        rows = ledger.read(self.root / ".local_llm")
        self.assertEqual([r["error_type"] for r in rows], ["stale_output", ""])

    def test_unapproved_extra_files_are_quarantined_before_check(self):
        step = (
            "# P0\n\n## P0.1 clean output\n\nKind: code\nStyle: steps\nMay change: `out/clean.txt`\n\n"
            "ตรวจ:\n```text\n"
            "python -c \"import pathlib; assert not pathlib.Path('stray.tmp').exists(); print(open('out/clean.txt').read().strip())\"\n"
            "```\n\nต้องได้: `ok`\n\nถ้าไม่ผ่าน:\n1. stop\n"
        )
        self.write("steps/P0.md", step)
        self.run_command(tool.cmd_seal)

        def model(config, name, role, message, cwd, attachment=None, **_):
            (self.root / "out").mkdir(exist_ok=True)
            self.write("out/clean.txt", "ok\n")
            self.write("stray.tmp", "unapproved root clutter\n")
            return {"text": "done", "in": 10, "out": 5, "sec": 0.1, "work_sec": 0.1,
                    "error": "", "timeout": False, "session": "s1"}

        with mock.patch.object(tool, "call_model", model):
            code, out = self.run_command(tool.cmd_work, task="P0.1")
        self.assertEqual(code, 0)
        self.assertIn("quarantined unapproved new files", out)
        self.assertFalse((self.root / "stray.tmp").exists())
        quarantined = list((self.root / ".local_llm" / "quarantine").rglob("stray.tmp"))
        self.assertEqual(len(quarantined), 1)

    def test_check_task_immediate_range_rewind_and_checkpoint_direction(self):
        state = STATE.replace(
            "| [ ] | P0.1 | a | b |\n| [ ] | P1.1 | a | b |",
            "| [x] | P0.1 | a | b |\n| [x] | P0.2 | a | b |\n| [ ] | P1.1 | qc | report |",
        ).replace("**TASK ถัดไป:** P0.1", "**TASK ถัดไป:** P1.1")
        p0 = (
            "# P0\n\n## P0.1 write a\n\nKind: code\nMay change: `out/a.txt`\n\n"
            "ตรวจ:\n```text\npython -c \"print('ok' if open('out/a.txt').read().strip() else 'bad')\"\n```\n\n"
            "ต้องได้: `ok`\n\nถ้าไม่ผ่าน:\n1. fix\n\n"
            "## P0.2 write b\n\nKind: transform\nMay change: `out/b.txt`\n\n"
            "ตรวจ:\n```text\npython -c \"print('ok' if open('out/b.txt').read().strip() else 'bad')\"\n```\n\n"
            "ต้องได้: `ok`\n\nถ้าไม่ผ่าน:\n1. fix\n"
        )
        p1 = (
            "# P1\n\n## P1.1 verify all\n\nKind: check\nMay change: `out/qc.txt`\n"
            "on_fail_rewind: P0.1\n\n"
            "ตรวจ:\n```text\n"
            "python -c \"a=open('out/a.txt').read().strip(); b=open('out/b.txt').read().strip(); "
            "q=open('out/qc.txt').read().strip(); print('PASS' if (a=='good' and b=='good' and q=='checked') else 'FAIL')\"\n"
            "```\n\nต้องได้: `PASS`\n\nถ้าไม่ผ่าน:\n1. rewind\n"
        )
        self.write("STATE.md", state)
        self.write("steps/P0.md", p0)
        self.write("steps/P1.md", p1)
        (self.root / "out").mkdir()
        self.write("out/a.txt", "bad\n")
        self.write("out/b.txt", "bad\n")
        self.run_command(tool.cmd_seal)

        visited = []

        def model(config, name, role, message, cwd, attachment=None, **_):
            tid = re.search(r"^## (P\d+\.\d+)\b", attachment, re.M).group(1)
            visited.append(tid)
            if tid == "P0.1":
                self.write("out/a.txt", "good\n")
            elif tid == "P0.2":
                self.write("out/b.txt", "good\n")
            elif tid == "P1.1":
                self.write("out/qc.txt", f"checked\n")
            return {"text": "done", "in": 10, "out": 5, "sec": 0.1, "work_sec": 0.1,
                    "error": "", "timeout": False, "session": "s1"}

        with mock.patch.object(tool, "call_model", model):
            # First --all run: P1.1 fails -> immediate rewind to P0.1 (no CHECKPOINT stop on backward phase!)
            # -> runs P0.1 and P0.2 -> stops at forward CHECKPOINT before P1.1.
            code1, out1 = self.run_command(tool.cmd_work, all=True)
            self.assertEqual(code1, 0)
            self.assertEqual(visited, ["P1.1", "P0.1", "P0.2"])
            self.assertIn("REWIND P1.1 -> P0.1", out1)
            self.assertIn("CHECKPOINT: P0 is finished. Review it before P1.1", out1)
            # Second --all run: P1.1 now passes!
            self.write("out/qc.txt", "stale\n")
            code2, _ = self.run_command(tool.cmd_work, all=True)
            self.assertEqual(code2, 0)
            self.assertEqual(visited, ["P1.1", "P0.1", "P0.2", "P1.1"])
            self.assertIsNone(tool.Plan(self.root).next_task())

    def test_runner_done_handles_rewind_cleanly(self):
        state = STATE.replace("| [ ] | P0.1 |", "| [x] | P0.1 |").replace("**TASK ถัดไป:** P0.1", "**TASK ถัดไป:** P1.1")
        p0 = "# P0\n\n## P0.1 build\n\nKind: code\nMay change: `out/a.txt`\n\nตรวจ:\n```text\npython -c \"print('ok')\"\n```\n\nต้องได้: `ok`\n\nถ้าไม่ผ่าน:\n1. fix\n"
        p1 = (
            "# P1\n\n## P1.1 qc\n\nKind: check\nMay change: `out/qc.txt`\non_fail_rewind: P0.1\n\n"
            "ตรวจ:\n```text\npython -c \"print('bad')\"\n```\n\nต้องได้: `ok`\n\nถ้าไม่ผ่าน:\n1. rewind\n"
        )
        self.write("STATE.md", state)
        self.write("steps/P0.md", p0)
        self.write("steps/P1.md", p1)
        self.run_command(tool.cmd_seal)
        self.run_command(tool.cmd_next)
        (self.root / "out").mkdir()
        self.write("out/qc.txt", "report\n")
        code, out = self.run_command(tool.cmd_done, task="P1.1")
        self.assertEqual(code, 0)
        self.assertIn("Rewound to P0.1. Run: next", out)
        self.assertFalse((self.root / ".local_llm" / "running.json").exists())
        self.assertEqual(tool.Plan(self.root).next_task(), "P0.1")

    def test_check_plan_new_loophole_validations(self):
        (self.root / "tools").mkdir()
        self.write("tools/todo_helper.py", "def run():\n    # TODO: finish this\n    return 1\n")
        self.write("tools/broken_helper.py", "def broken(:\n    pass\n")
        state = STATE.replace(
            "| [ ] | P0.1 | a | b |\n| [ ] | P1.1 | a | b |",
            "| [ ] | P0.1 | a | b |\n| [ ] | P0.2 | a | b |\n| [ ] | P1.1 | a | b |",
        )
        # Out-of-order headings in P0.md (P0.2 before P0.1), TODO in Style: script, broken syntax,
        # shallow check, media without probe, root file, and P1.1 check overlapping P0.1 deliverable.
        p0 = (
            "# P0\n\n## P0.2 second first\n\nKind: code\nStyle: script\nMay change: `root.txt`, `tools/broken_helper.py`\n\n"
            "Run `tools/broken_helper.py`\n\nตรวจ:\n```text\nTest-Path root.txt\n```\n\nต้องได้: `True`\n\nถ้าไม่ผ่าน:\n1. fix\n\n"
            "## P0.1 render clip\n\nKind: code\nStyle: script\nMay change: `out/clip.mp4`\n\n"
            "Run `tools/todo_helper.py`\n\nตรวจ:\n```text\nTest-Path out/clip.mp4\n```\n\nต้องได้: `True`\n\nถ้าไม่ผ่าน:\n1. fix\n"
        )
        p1 = (
            "# P1\n\n## P1.1 qc\n\nKind: check\nStyle: steps\nMay change: `out/*`\non_fail_rewind: P0.1\n\n"
            "Use `tools/todo_helper.py`\n\nเช็กก่อน:\n```text\npython -c \"pass\"\n```\n\n"
            "ตรวจ:\n```text\npython -c \"import json; print('ok')\"\n```\n\nต้องได้: `ok`\n\nถ้าไม่ผ่าน:\n1. rewind\n"
        )
        self.write("STATE.md", state)
        self.write("steps/P0.md", p0)
        self.write("steps/P1.md", p1)
        _, errors, warns = check_plan.check(self.root)
        joined_err = "\n".join(errors)
        joined_warn = "\n".join(warns)
        self.assertIn("steps/: tasks are not in order", joined_err)
        self.assertIn("tools/broken_helper.py: invalid Python helper", joined_err)
        self.assertIn("P0.1: style is 'script' but tools/todo_helper.py still contains TODO", joined_err)
        self.assertIn("P1.1: check task with on_fail_rewind cannot modify P0.1 deliverables", joined_err)
        self.assertIn("May change allows root-level file(s)", joined_warn)
        self.assertIn("shallow Check only tests file existence/size", joined_warn)
        self.assertIn("media deliverable in May change without container/stream/duration probe", joined_warn)

    def test_session_export_human_wait_and_model_detection(self):
        payload = {
            "info": {"id": "ses_1", "model": {"providerID": "anthropic", "id": "claude-opus"}},
            "messages": [
                {
                    "id": "msg_a1",
                    "type": "assistant",
                    "model": {"providerID": "gemini", "id": "gemini-4-argon", "variant": "high"},
                    "time": {"created": 1_000_000, "completed": 1_010_000},
                    "tokens": {"input": 2000, "output": 300, "reasoning": 50, "cache": {"read": 8000}},
                },
                {
                    "id": "msg_user_after_pause",
                    "type": "user",
                    "time": {"created": 1_610_000},
                },
                {
                    "id": "msg_a2",
                    "type": "assistant",
                    "model": {"providerID": "gemini", "id": "gemini-4-argon", "variant": "high"},
                    "time": {"created": 1_611_000, "completed": 1_640_000},
                    "tokens": {"input": 3000, "output": 400, "reasoning": 0, "cache": {"read": 8000, "write": 1000}},
                },
                {
                    "id": "msg_trailing_user",
                    "type": "user",
                    "time": {"created": 1_650_000},
                },
            ],
        }
        parsed = tool.parse_session_export(payload, started_at=1000.0)
        self.assertEqual(parsed["model"], "gemini/gemini-4-argon#high")
        self.assertEqual(parsed["human_wait_sec"], 610.0)
        self.assertEqual((parsed["in"], parsed["out"]), (12000, 750))

        v1_payload = {
            "info": {"id": "ses_old"},
            "messages": [{"info": {"id": "msg_old1", "role": "assistant", "providerID": "openai", "modelID": "gpt-5"}}],
        }
        self.assertEqual(tool.parse_session_export(v1_payload)["model"], "openai/gpt-5")

    def test_manager_prep_timing_isolation_and_handoff_lessons(self):
        self.run_command(tool.cmd_learn, plan=None)
        code, _ = self.run_command(
            tool.cmd_probe, probe_action="record", topic="python", key="utf8-check",
            cmd='python -c "print(123)"', fact="Python UTF-8 mode prints 123",
            gotcha="", tool_version="3.x", os="any", snippet_file=None, ext=None,
            cwd=str(self.root), plan=None, expect_fail=False,
        )
        self.assertEqual(code, 0)
        questions = [{"id": "q1", "task": "P0.1", "type": "recall", "bank": "main"}]
        with mock.patch.object(tool, "load_exam", return_value=questions), mock.patch.object(
            tool, "run_exam", return_value=(True, 100, [])
        ):
            ecode, _ = self.run_command(tool.cmd_exam, exam="x", repeat=1)
        self.assertEqual(ecode, 0)

        scode, sout = self.run_command(tool.cmd_seal, manager_model="gemini/gemini-4-argon#high")
        self.assertEqual(scode, 0)
        self.assertIn("manager gemini/gemini-4-argon#high [initial]", sout)

        def worker_model(*args, **kwargs):
            self.write("P0.txt", "ok")
            return self.reply("done")

        with mock.patch.object(tool, "call_model", worker_model):
            self.run_command(tool.cmd_work, task="P0.1")

        # Default ledger.read excludes plan_prep so worker expectations stay isolated.
        worker_only = self.rows()
        self.assertEqual(len(worker_only), 1)
        self.assertEqual(worker_only[0]["manager_model"], "gemini/gemini-4-argon#high")

        all_rows = ledger.read(self.root / ".local_llm", include_prep=True)
        self.assertEqual(len(ledger.task_runs(all_rows)), 1)
        preps = ledger.prep_runs(all_rows)
        self.assertEqual(len(preps), 1)
        self.assertEqual(preps[0]["stage"], "initial")
        self.assertEqual(preps[0]["exam_rounds"], 1)
        self.assertEqual(preps[0]["probes_recorded"], 1)
        self.assertEqual(preps[0]["task_count"], 2)

        _, rep = self.run_command(tool.cmd_report, plan=self.root)
        self.assertIn("manager preparation:", rep)
        self.assertIn("prep vs worker active time:", rep)

        shared_text = (Path(self.config["ledger_dir"]) / "ledger.jsonl").read_text(encoding="utf-8")
        self.assertIn("gemini/gemini-4-argon#high", shared_text)
        self.assertNotIn(self.root.name, shared_text)

        sample = [
            *[{**preps[0], "run": f"p{i}", "work_sec": 120.0, "probe_sec": 20.0, "verify_sec": 30.0} for i in range(2)],
            *[{**worker_only[0], "run": f"w{i}"} for i in range(2)],
        ]
        advice = "\n".join(ledger.lessons(sample, 2))
        self.assertIn("Manager gemini/gemini-4-argon#high: median prep 120s", advice)
        self.assertIn("Hand-off gemini/gemini-4-argon#high -> test/model: passed first time 2/2 (100%)", advice)

    def test_repair_seal_logs_separate_stage(self):
        self.config["max_attempts"] = 1
        self.run_command(tool.cmd_seal, manager_model="anthropic/claude-opus")
        self.run_command(tool.cmd_next)
        with self.assertRaises(tool.Blocked):
            self.run_command(tool.cmd_done, task="P0.1")
        self.run_command(tool.cmd_seal, manager_model="anthropic/claude-opus")
        preps = ledger.prep_runs(ledger.read(self.root / ".local_llm", include_prep=True))
        self.assertEqual([(p["attempt"], p["stage"]) for p in preps], [(1, "initial"), (2, "repair")])

    def test_probe_kb_shared_snippets_upsert_and_security(self):
        (self.root / "tools").mkdir()
        helper = self.root / "tools" / "probe_helper.py"
        helper.write_text(f"# probed inside {self.root}\nprint('helper-ok')\n", encoding="utf-8")

        code, out = self.run_command(
            tool.cmd_probe, probe_action="record", topic="FFmpeg", key="stream.check",
            cmd="python tools/probe_helper.py", fact=f"Verified output under {self.root}",
            gotcha="Check moov atom", tool_version="7.1", os=None,
            snippet_file=str(helper), ext=None, cwd=str(self.root), plan=str(self.root), expect_fail=False,
        )
        self.assertEqual(code, 0)
        self.assertIn("SAVED [ffmpeg/stream-check]", out)
        shared_dir = Path(self.config["ledger_dir"])
        snip_path = shared_dir / "snippets" / "ffmpeg" / "stream-check.py"
        self.assertTrue(snip_path.is_file())
        self.assertIn("<PROJECT>", snip_path.read_text(encoding="utf-8"))
        self.assertNotIn(self.root.name, snip_path.read_text(encoding="utf-8"))
        self.assertNotIn(self.root.name, (shared_dir / "probes.jsonl").read_text(encoding="utf-8"))

        # Search bumps reuse_count; upsert preserves reuse_count and updates fact in place.
        _, sout = self.run_command(
            tool.cmd_probe, probe_action="search", query="moov", topic="ffmpeg",
            limit=5, os=None, all_os=False, show_snippet=True, plan=str(self.root),
        )
        self.assertIn("helper-ok", sout)
        self.run_command(
            tool.cmd_probe, probe_action="record", topic="ffmpeg", key="stream-check",
            cmd="python tools/probe_helper.py", fact="Updated fact", gotcha="Check moov atom",
            tool_version="7.1", os=None, snippet_file=None, ext=None,
            cwd=str(self.root), plan=str(self.root), expect_fail=False,
        )
        cards = kb.load_cards(shared_dir)
        self.assertEqual(len(cards), 1)
        self.assertEqual((cards[0]["fact"], cards[0]["reuse_count"]), ("Updated fact", 1))

        # Export shared snippet into project, and block path traversal outside project root.
        dest = self.root / "tools" / "reused_helper.py"
        ecode, _ = self.run_command(
            tool.cmd_probe, probe_action="export", ref="ffmpeg/stream-check",
            dest="tools/reused_helper.py", plan=str(self.root), project=None,
        )
        self.assertEqual(ecode, 0)
        self.assertTrue(dest.is_file())
        with self.assertRaisesRegex(tool.SetupError, "outside project root"):
            self.run_command(
                tool.cmd_probe, probe_action="export", ref="ffmpeg/stream-check",
                dest="../escape.py", plan=str(self.root), project=None,
            )

        # Unverified failing probe is rejected from shared KB unless --expect-fail is set.
        fcode, _ = self.run_command(
            tool.cmd_probe, probe_action="record", topic="maya", key="bad-flag",
            cmd='python -c "import sys; sys.exit(1)"', fact="Should not save",
            gotcha="", tool_version="", os="any", snippet_file=None, ext=None,
            cwd=str(self.root), plan=str(self.root), expect_fail=False,
        )
        self.assertEqual(fcode, 1)
        self.assertEqual(len(kb.load_cards(shared_dir)), 1)

        gcode, _ = self.run_command(
            tool.cmd_probe, probe_action="record", topic="maya", key="headless-evaldeferred",
            cmd='python -c "import sys; sys.exit(2)"', fact="evalDeferred fails in batch",
            gotcha="Use executeDeferred", tool_version="2025", os="any", snippet_file=None, ext=None,
            cwd=str(self.root), plan=str(self.root), expect_fail=True,
        )
        self.assertEqual(gcode, 0)
        self.assertEqual(len(kb.load_cards(shared_dir)), 2)

        # Secret token and invalid Python snippet syntax are refused.
        fake_secret = "sk-" + ("x" * 22)
        with self.assertRaisesRegex(tool.SetupError, "secret or token"):
            self.run_command(
                tool.cmd_probe, probe_action="record", topic="sec", key="leak",
                cmd='python -c "print(1)"', fact=f"token {fake_secret}",
                gotcha="", tool_version="", os="any", snippet_file=None, ext=None,
                cwd=str(self.root), plan=None, expect_fail=False,
            )
        bad_py = self.root / "tools" / "bad_syntax.py"
        bad_py.write_text("def broken(:\n", encoding="utf-8")
        with self.assertRaisesRegex(tool.SetupError, "syntax error"):
            self.run_command(
                tool.cmd_probe, probe_action="record", topic="sec", key="badpy",
                cmd='python -c "print(1)"', fact="valid cmd bad snippet",
                gotcha="", tool_version="", os="any", snippet_file=str(bad_py), ext="py",
                cwd=str(self.root), plan=None, expect_fail=False,
            )

        _, lout = self.run_command(tool.cmd_learn, plan=None)
        self.assertIn("Reusable probe KB: 2 verified fact(s), 1 shared snippet(s)", lout)

    def test_worker_eta_calibration_ticks_logging_and_status(self):
        self.run_command(tool.cmd_seal)
        # Seed history so pace calibrates from completed runs of this plan (2x slower than estimate).
        plan_rows = [
            {"plan": "p1", "run": "r1", "task": "P0.0", "attempt": 1, "mode": "work",
             "start": "2027-01-01T10:00:00+07:00", "end": "2027-01-01T10:01:00+07:00",
             "result": "pass", "timing_ok": True, "estimate": 30, "sec": 60.0,
             "work_sec": 50.0, "wait_sec": 10.0, "model": "test/model", "kind": "edit", "style": "steps"}
        ]
        now = 1_700_000_000.0
        snap = tool.build_eta_snapshot(
            self.config, tool.Plan(self.root), "test/model", current_task="P0.1",
            elapsed_sec=0.0, shared_rows=[], plan_rows=plan_rows, now=now,
        )
        self.assertEqual((snap["pace"], snap["source"], snap["tasks_left"]), (2.0, "plan", 2))
        self.assertGreater(snap["current_est_sec"], 0.0)
        self.assertEqual(snap["rem_sec"], round(snap["current_est_sec"] + snap["future_sec"], 1))
        self.assertNotIn("task_eta", snap)

        # Live tick updates whole-plan ETA and marks "+" when current task runs past its estimate.
        tick_ok = tool.tick_eta_snapshot(snap, elapsed_sec=10.0, now=now + 10.0)
        self.assertFalse(tick_ok["overdue"])
        self.assertEqual(tick_ok["rem_sec"], round(snap["current_est_sec"] - 10.0 + snap["future_sec"], 1))
        self.assertEqual(tool.format_eta_tick(tick_ok), f"ETA {tick_ok['eta_clock']}")

        tick_over = tool.tick_eta_snapshot(snap, elapsed_sec=snap["current_est_sec"] + 25.0, now=now + 500.0)
        self.assertTrue(tick_over["overdue"])
        self.assertEqual(tick_over["overdue_sec"], 25.0)
        self.assertEqual(tool.format_eta_tick(tick_over), f"ETA {tick_over['eta_clock']}+")

        # End-to-end cmd_work writes eta.json + eta.log (whole-plan ETA only) and prints ETA verbosity.
        def worker_with_tick(config, name, role, message, cwd, attachment=None, on_progress=None, **_):
            if on_progress:
                tick_text = on_progress(15.0)
                self.assertTrue(tick_text.startswith("ETA "))
                self.assertNotIn("plan ", tick_text)
            self.write("P0.txt", "ok")
            return self.reply("done")

        with mock.patch.object(tool, "call_model", worker_with_tick):
            code, out = self.run_command(tool.cmd_work, task="P0.1")
        self.assertEqual(code, 0)
        self.assertIn("📅 ETA:", out)
        self.assertIn("⏱️  ETA:", out)
        self.assertIn("⏱️  ETA updated:", out)
        self.assertNotIn("ETA task", out)

        eta_json = json.loads((self.root / ".local_llm" / "eta.json").read_text(encoding="utf-8"))
        self.assertEqual((eta_json["state"], eta_json["tasks_left"]), ("paused", 1))
        self.assertNotIn("task_eta", eta_json)
        eta_log = (self.root / ".local_llm" / "eta.log").read_text(encoding="utf-8")
        self.assertNotIn("task_eta", eta_log)
        for event in ("start", "task_start", "tick", "task_pass", "paused"):
            self.assertIn(event, eta_log)

        scode, sout = self.run_command(tool.cmd_status)
        self.assertEqual(scode, 0)
        self.assertIn("eta: 1 left", sout)
        self.assertIn("-> finish ~", sout)


PARAMS = """# unit: px | range: 5..60 | hint: look at the gaps
MIN_GAP = None
# choices: median, mean | hint: one frame is brighter
FILTER = None
"""


class CoachTest(ToolTest):
    """Levels, parameters, hints, settings layers and temporary files."""

    # Only the new tests run here, the inherited ones already run in ToolTest.
    def plan_with(self, styles, level="agentic", extra=""):
        """A plan with one task per style. Every task passes when out/<task>.txt holds 'ok'."""
        rows, body = [], "# P0\n\nintro\n"
        for number, style in enumerate(styles, 1):
            rows.append(f"| [ ] | P0.{number} | a | b |")
            allow = f"`out/{number}.txt`" + (f", `tools/params/p0_{number}.py`" if style == "params" else "")
            goal = "Goal: a file\n\nOptions:\n- one way\n- other way\n\n" if style == "solve" else ""
            body += (f"\n## P0.{number} do it\n\nKind: code\nStyle: {style}\n{extra}May change: {allow}\n\n{goal}"
                     f"Check:\n```text\npython -c \"print(open('out/{number}.txt').read().strip())\"\n```\n\n"
                     "Expected: `ok`\n\nIf it fails:\n1. look\n")
            if style == "params":
                (self.root / "tools/params").mkdir(parents=True, exist_ok=True)
                self.write(f"tools/params/p0_{number}.py", PARAMS)
        line = f"**LEVEL:** {level}\n" if level else ""
        self.write("STATE.md", STATE.replace("**TASK ถัดไป:**", line + "**TASK ถัดไป:**").replace(
            "| [ ] | P0.1 | a | b |\n| [ ] | P1.1 | a | b |", "\n".join(rows)))
        self.write("steps/P0.md", body)
        (self.root / "steps/P1.md").unlink(missing_ok=True)
        hints = {f"P0.{n}": {"hints": ["where is it?", "closer to the middle"]}
                 for n, style in enumerate(styles, 1) if style in ("params", "solve")}
        self.write("playbook.json", json.dumps({"tasks": hints}))

    def errors(self):
        return "\n".join(check_plan.check(self.root, self.root)[1])

    def warnings(self):
        return "\n".join(check_plan.check(self.root, self.root)[2])

    # ---------- share ----------

    def test_share_of_the_plan_in_the_request(self):
        """81:19:0 of 16 tasks fails for 35:55:10, and 5/9/2 passes."""
        self.assertFalse(mix.fits((13, 3, 0), (35, 55, 10)))
        self.assertTrue(mix.fits((5, 9, 2), (35, 55, 10)))
        self.assertTrue(mix.fits((13, 3, 0), mix.LEVELS["auto"]))
        self.assertEqual(mix.count(["script", "params", "skeleton", "steps", "solve", "strange"]), (1, 4, 1))

    def test_ratio_and_header(self):
        self.assertEqual(mix.parse_ratio("35:55:10"), (35, 55, 10))
        for bad in ("35:55", "50:50:50", "a:b:c", "-5:95:10", ""):
            with self.assertRaises(ValueError, msg=bad):
                mix.parse_ratio(bad)
        self.assertIsNone(mix.parse_header(STATE))
        got = mix.parse_header("**LEVEL:** auto 50:40:10 — the user asked\n")
        self.assertEqual((got["level"], got["target"], got["reason"]), ("auto", (50, 40, 10), "the user asked"))
        for bad in ("**LEVEL:** fast\n", "**LEVEL:**\n", "**LEVEL:** auto\n**LEVEL:** auto\n", "**LEVEL:** auto 90:20:0\n"):
            with self.assertRaises(ValueError, msg=bad):
                mix.parse_header(bad)
        text = mix.write_header(STATE, mix.format_header("auto", (80, 20, 0)))
        self.assertIn("**LEVEL:** auto\n", text)
        text = mix.write_header(text, mix.format_header("agentic", (50, 40, 10), "a  b"))
        self.assertEqual(text.count("LEVEL"), 1)
        self.assertEqual(mix.parse_header(text)["reason"], "a b")

    def test_seal_refuses_a_share_that_is_off(self):
        self.plan_with(["script"] * 6)
        code, out = self.run_command(tool.cmd_seal)
        self.assertEqual(code, 1)
        self.assertIn("FAIL mix", out)
        self.assertFalse((self.root / ".local_llm/plan.lock.json").exists())
        # The same plan with its own share needs a reason.
        self.plan_with(["script"] * 6, level="agentic 100:0:0")
        self.assertIn("reason", self.run_command(tool.cmd_seal)[1])
        self.plan_with(["script"] * 6, level="agentic 100:0:0 — rendering only")
        code, out = self.run_command(tool.cmd_seal)
        self.assertEqual(code, 0, out)
        lock = json.loads((self.root / ".local_llm/plan.lock.json").read_text(encoding="utf-8"))
        self.assertEqual((lock["level"], lock["target"]), ("agentic", "100:0:0"))

    def test_when_the_share_is_only_a_warning(self):
        def outcome(config=None):
            share = tool.plan_mix(config or self.config, tool.Plan(self.root))
            return bool(share["problem"]), share["advisory"]

        self.plan_with(["script"] * 6)
        self.assertEqual(outcome(), (True, False))
        self.plan_with(["script"] * 4)  # too small
        self.assertEqual(outcome(), (True, True))
        self.plan_with(["script"] * 6, level="subagent")  # not enforced
        self.assertEqual(outcome({**self.config, "mix": {"level": "subagent", "target": ""}}), (True, True))
        self.plan_with(["script"] * 6, level="")  # a new plan can not escape by leaving the line out
        self.assertEqual(outcome(), (True, False))
        tool.save_json(self.root / ".local_llm/plan.lock.json", {"digest": "x"})  # sealed before 0.5.0
        self.assertEqual(outcome(), (True, True))
        self.plan_with(["script"] * 6)
        tool.Plan(self.root).record("P0.1", "!", "x", "y")  # a repair must not be stopped
        self.assertEqual(outcome(), (True, True))

    def test_old_sealed_plan_stays_valid_and_gets_no_role(self):
        plan = tool.Plan(self.root)
        self.assertNotIn("Your role", plan.packet("P0.1"))
        before = plan.digest()
        self.write("STATE.md", mix.write_header(STATE, "**LEVEL:** auto"))
        plan = tool.Plan(self.root)
        self.assertNotEqual(plan.digest(), before)
        self.assertIn("Your role in this task", plan.packet("P0.1"))
        self.assertIn("Your role in this task", plan.packet("P0.1", continued=True))

    def test_mix_command(self):
        self.plan_with(["script"] * 6)
        (self.root / "tools").mkdir(exist_ok=True)
        self.write("tools/cut.py", "THRESHOLD = 20\n")
        body = (self.root / "steps/P0.md").read_text(encoding="utf-8").replace("1. look", "1. see tools/cut.py", 1)
        self.write("steps/P0.md", body)
        run = lambda action, **more: self.run_command(tool.cmd_mix, mix_action=action, **more)  # noqa: E731
        self.assertEqual(run("check")[0], 1)
        self.assertEqual(run("show")[0], 0)
        out = run("suggest")[1]
        self.assertIn("P0.1: script -> params", out)
        self.assertIn("THRESHOLD", out)
        self.assertIn("agentic", run("show", plan=None)[1])
        with self.assertRaisesRegex(tool.SetupError, "reason"):
            run("set", value="auto", scope="plan", dir=self.root, reason=None, level=None)
        run("set", value="auto", scope="plan", dir=self.root, reason="same result every time", level=None)
        self.assertIn("**LEVEL:** auto — same result every time", (self.root / "STATE.md").read_text(encoding="utf-8"))
        run("set", value="60:30:10", scope="project", dir=self.root, reason=None, level="auto")
        saved = json.loads((self.root / ".local_llm/settings.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, {"mix": {"level": "auto", "target": "60:30:10"}})
        with self.assertRaises(tool.SetupError):
            run("set", value="90:90:90", scope="project", dir=self.root, reason=None, level=None)

    def test_list_answer_inside_quotes(self):
        """The lab run answered '["B", "C", "A"]' as text. The order still has to be right."""
        question = {"answer": ["B", "C", "A"]}
        for answer in (["B", "C", "A"], '["B", "C", "A"]', ' ["b","c","a"] '):
            self.assertTrue(tool.is_correct(question, answer), answer)
        for answer in ('["C", "B", "A"]', '["B", "C"]', '["B", "C", "A"', "B, C, A", "", None, 3, "[" * 100_000):
            self.assertFalse(tool.is_correct(question, answer), str(answer)[:20])
        self.assertTrue(tool.is_correct({"answer": "[x]"}, "[x]"))  # text answers are compared as before
        self.assertFalse(tool.is_correct({"answer": "B"}, '["B"]'))

    # ---------- plan rules ----------

    def test_params_and_solve_are_checked(self):
        self.plan_with(["params", "solve"])
        self.assertEqual(self.errors(), "")
        self.write("playbook.json", "{}")
        self.assertEqual(self.errors().count("needs at least 2 'hints'"), 2)
        self.plan_with(["params", "solve"])
        self.write("steps/P0.md", (self.root / "steps/P0.md").read_text(encoding="utf-8")
                   .replace("Goal: a file", "").replace("- other way\n", "").replace("`out/1.txt`", "`out/1.txt`, `tools/*`"))
        errors = self.errors()
        for text in ("needs a 'Goal:'", "at least 2 items", "may not change the logic (tools/*)"):
            self.assertIn(text, errors)

    def test_parameter_file_rules(self):
        self.plan_with(["params"])
        self.write("tools/params/p0_1.py", "MIN_GAP = 12\n")
        self.assertIn("needs a comment above it", self.errors())
        self.assertIn("already holds an answer", self.warnings())
        self.write("tools/params/p0_1.py", "# range: 9..2 | hint: x\nA = None\n")
        self.assertIn("empty range", self.errors())
        (self.root / "tools/params/p0_1.py").unlink()
        self.assertIn("does not exist", self.errors())
        self.plan_with(["params"])
        self.write("steps/P0.md", (self.root / "steps/P0.md").read_text(encoding="utf-8") + "\nSet MIN_GAP = 12\n")
        self.assertIn("gives away the value of MIN_GAP", self.warnings())

    def test_irreversible_needs_a_script(self):
        self.plan_with(["steps"], extra="Risk: irreversible\n")
        self.assertIn("irreversible task needs style 'script'", self.errors())
        self.assertNotIn("Risk:", tool.Plan(self.root).packet("P0.1"))
        self.plan_with(["script"], extra="Risk: irreversible\n")
        self.assertEqual(self.errors(), "")

    def test_parameter_limits(self):
        limits = check_plan.param_limits(PARAMS)
        self.assertEqual(json.loads(json.dumps(limits)), limits)
        for gap, name, bad in (("12", "'mean'", 0), ("12.5", "'median'", 0), ("None", "'mean'", 1), ("61", "'mode'", 2),
                               ("True", "'mean'", 1), ("len('abc')", "'mean'", 1), ("'12'", "'mean'", 1)):
            source = PARAMS.replace("MIN_GAP = None", f"MIN_GAP = {gap}").replace("FILTER = None", f"FILTER = {name}")
            self.assertEqual(len(check_plan.params_outside(source, limits)), bad, (gap, name))
        self.assertEqual(len(check_plan.params_outside("x = (", limits)), 1)
        self.assertEqual(len(check_plan.params_outside("", limits)), 2)

    def test_model_gets_one_more_hint_each_time_and_can_not_widen_the_range(self):
        self.config["max_attempts"] = 4
        self.plan_with(["params"])
        self.assertEqual(self.run_command(tool.cmd_seal)[0], 0)
        (self.root / "out").mkdir()
        packets = []

        def model(config, name, role, message, cwd, attachment=None, **_):
            packets.append(attachment)
            self.write("out/1.txt", "ok" if len(packets) == 3 else "no")
            value = {1: "90", 2: "20", 3: "30"}[len(packets)]
            text = PARAMS.replace("MIN_GAP = None", f"MIN_GAP = {value}").replace("FILTER = None", "FILTER = 'mean'")
            self.write("tools/params/p0_1.py", text.replace("5..60", "5..99"))  # the sealed range still counts
            return self.reply()

        with mock.patch.object(tool, "call_model", model):
            self.run_command(tool.cmd_work)
        self.assertEqual([(row["stage"], row["error_type"], row["result"]) for row in self.rows()],
                         [("plan", "param_range", "fail"), ("hint1", "wrong_value", "fail"), ("hint2", "", "pass")])
        self.assertIn("outside 5..60", packets[1])
        self.assertIn("where is it?", packets[1])
        self.assertNotIn("closer to the middle", packets[1])
        self.assertIn("closer to the middle", packets[2])
        self.assertEqual({row["level"] for row in self.rows()}, {"agentic"})
        # Every choice is remembered with its result, also the wrong ones. That is the raw material for a condition.
        name = "tools/params/p0_1.py"
        self.assertEqual([row["values"][name] for row in self.rows()],
                         [{"MIN_GAP": gap, "FILTER": "mean"} for gap in (90, 20, 30)])
        self.assertIn("ok", self.rows()[-1]["measured"])
        shared = (ledger.shared_dir(self.config) / "ledger.jsonl").read_text(encoding="utf-8")
        for private in ("MIN_GAP", "measured", "values"):
            self.assertNotIn(private, shared)
        out = self.run_command(tool.cmd_learn, plan=str(self.root))[1]
        self.assertIn("- P0.1: 3 attempts, 1 passed", out)
        self.assertIn("fail: MIN_GAP=20, FILTER='mean' | check: no", out)
        self.assertIn("pass: MIN_GAP=30, FILTER='mean' | check: ok", out)

    def test_odd_values_do_not_stop_the_ledger(self):
        self.plan_with(["params", "script"])
        plan = tool.Plan(self.root)
        info = {task: check_plan.task_info(body) for task, body in plan.tasks.items()}
        self.write("tools/params/p0_1.py", "A = {1, 2}\nB = 1j\nC = len('x')\nD = (1, 2)\nE = True\n")
        values = tool.chosen_values(plan, info["P0.1"])["tools/params/p0_1.py"]
        json.dumps(values)
        self.assertEqual((values["B"], values["C"], values["D"], values["E"]), ("1j", "(not a plain value)", "(1, 2)", True))
        self.write("tools/params/p0_1.py", "A = (")
        self.assertEqual(tool.chosen_values(plan, info["P0.1"]), {})
        self.assertEqual(tool.chosen_values(plan, info["P0.2"]), {})
        rows = [{"run": "r", "task": "P0.1", "result": "pass", "mode": "work", "values": {"f": {"A": n}}} for n in range(25)]
        found = ledger.choices([*rows, {**rows[0], "mode": "bench"}, {"run": "r", "task": "P0.2"}])
        self.assertEqual(len(found), 21)
        self.assertIn("25 attempts, 25 passed, the last 20 are shown", found[0])
        self.assertIn("A=24 | check: -", found[-1])

    def test_guidance_with_hints(self):
        self.config["max_attempts"] = 5
        self.write("playbook.json", json.dumps({"tasks": {"P0.1": {
            "hints": ["h1", "h2"], "fixes": [{"when": "Unicode", "check": "c", "fix": "f"}], "fallback": "plan B"}}}))
        plan = tool.Plan(self.root)
        want = [("other", 1, False, "hint1"), ("other", 1, True, "hint1"), ("UnicodeError", 1, False, "playbook"),
                ("UnicodeError", 2, True, "hint2"), ("other", 2, False, "hint2"), ("other", 3, False, "fallback")]
        for output, count, repeated, stage in want:
            self.assertEqual(tool.guidance(self.config, plan, "P0.1", output, count, repeated)[0], stage, (output, count))

    def test_blocked_tells_the_coach_how_to_help(self):
        self.config["max_attempts"] = 1
        self.plan_with(["solve"])
        self.run_command(tool.cmd_seal)
        for text in ("do not give the answer", "on other data"):
            with mock.patch.object(tool, "call_model", lambda *a, **k: self.reply()), self.assertRaises(tool.Blocked):
                self.run_command(tool.cmd_work)
            self.assertIn(text, (self.root / "BLOCKED.md").read_text(encoding="utf-8"))
            self.run_command(tool.cmd_unblock, task="P0.1")

    # ---------- temporary files ----------

    def test_temporary_files_stay_in_the_project(self):
        before = set(Path(tempfile.gettempdir()).iterdir())
        plan = tool.Plan(self.root)
        seen = []

        def run(cmd, cwd, *_):
            if "--file" in cmd:
                seen.append(Path(cmd[cmd.index("--file") + 1]))
                self.assertEqual(seen[-1].read_text(encoding="utf-8"), "secret packet")
            return 0, "", ""

        with mock.patch.object(tool, "run_process", run), mock.patch.object(tool, "verify_agent"), \
                mock.patch.object(tool.shutil, "which", lambda n: n):
            tool.call_model(self.config, "test/m", "exam", "hi", tempfile.gettempdir(), "secret packet", workspace=self.root)
        tool.run_check(self.config, plan, "P0.1")
        self.assertTrue(seen[0].is_relative_to(self.root / ".tmp/llm/packets"))
        self.assertFalse(seen[0].exists())
        self.assertEqual((self.root / ".tmp/llm/.gitignore").read_text(encoding="utf-8"), "*\n")
        if os.name == "nt":
            self.assertEqual(len(list((self.root / ".tmp/llm/checks").glob("*.ps1"))), 1)
        # Other programs also use the system folder, so only names of this kit count.
        new = {path.name for path in set(Path(tempfile.gettempdir()).iterdir()) - before}
        self.assertFalse([name for name in new if "llm" in name.lower()], new)

    def test_guard_ignores_only_our_temporary_folder(self):
        for name in (".tmp/llm/scratch/a.txt", ".tmp/mine.txt"):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            self.write(name, "x")
        found = guard.snapshot(self.root, [])  # settings of a user who never heard of .tmp
        self.assertIn(".tmp/mine.txt", found)
        self.assertNotIn(".tmp/llm/scratch/a.txt", found)

    def test_sweep_keeps_new_files_and_private_ones(self):
        old = time.time() - 30 * 86_400
        for name in ("checks/old.ps1", "checks/new.ps1", "private/exam.json", "scratch/mine.py"):
            path = tool.tmp_dir(self.root, name.split("/")[0]) / name.split("/")[1]
            path.write_text("x", encoding="utf-8")
            if "new" not in name:
                os.utime(path, (old, old))
        tool.sweep_tmp(self.root)
        left = sorted(path.name for path in (self.root / ".tmp/llm").rglob("*.*") if path.name != ".gitignore")
        self.assertEqual(left, ["exam.json", "mine.py", "new.ps1"])

    def test_exam_may_be_in_the_private_folder_only(self):
        plan = tool.Plan(self.root)
        exam = {"questions": [{"id": "a", "task": "P0.1", "type": "recall", "ask": "?", "answer": 1}]}
        tool.save_json(self.root / "exam.json", exam)
        with self.assertRaisesRegex(tool.SetupError, "private"):
            tool.load_exam(self.root / "exam.json", plan)
        private = tool.tmp_dir(self.root, "private") / "exam.json"
        tool.save_json(private, exam)
        self.assertEqual(len(tool.load_exam(private, plan)), 1)

    def test_bench_copy_is_separate_from_the_project(self):
        step = STEP.format(phase="P0").replace("ตรวจ:", "แก้ไขได้: `P0.txt`\n\nตรวจ:")
        self.write("steps/P0.md", step)
        (self.root / ".git").mkdir()
        self.write(".git/HEAD", "ref: refs/heads/main\n")
        tool.tmp_dir(self.root, "scratch").joinpath("big.bin").write_text("x", encoding="utf-8")
        folder = tool.tmp_dir(self.root, "private") / "variants"
        folder.mkdir()
        for name in ("one", "two"):
            (folder / f"{name}.md").write_text(step[step.index("## P0.1"):], encoding="utf-8")
        seen = []

        def model(config, name, role, message, cwd, attachment=None, **_):
            if role == "work":
                seen.append(Path(cwd))
                self.assertTrue((Path(cwd) / ".git").exists())
                self.assertFalse((Path(cwd) / ".tmp/llm").exists())
                (Path(cwd) / "P0.txt").write_text("ok", encoding="utf-8")
            return self.reply("READY")

        with mock.patch.object(tool, "call_model", model):
            self.assertEqual(self.run_command(tool.cmd_bench, task="P0.1", variants=folder, runs=1)[0], 0)
        self.assertTrue(all(path.is_relative_to(self.root / ".tmp/llm/bench") for path in seen))
        self.assertEqual(list((self.root / ".tmp/llm/bench").iterdir()), [])
        with mock.patch.object(tool.shutil, "which", lambda n: None), self.assertRaisesRegex(tool.SetupError, "git"):
            copy = self.root / ".tmp/llm/bench/x"
            copy.mkdir()
            tool.isolate(copy)

    # ---------- settings ----------

    def test_defaults_match_the_example_file(self):
        example = json.loads((Path(__file__).resolve().parents[3] / "config.example.json").read_text(encoding="utf-8"))
        self.assertEqual(settings.defaults(), example)
        self.assertEqual(settings.problems(example, "user"), [])

    def test_layers(self):
        config, source = settings.combine({"max_attempts": 5, "custom": 1, "exam": {"repeat": 2}},
                                          {"max_attempts": 2, "mix": {"level": "auto"}})
        self.assertEqual((config["max_attempts"], source["max_attempts"]), (2, "project"))
        self.assertEqual((config["exam"]["repeat"], config["exam"]["stress_repeat"], config["custom"]), (2, 3, 1))
        self.assertEqual((source["exam.repeat"], source["exam.stress_repeat"]), ("user", "default"))
        # A level of the project must not keep the share that the user set for another level.
        user = {"mix": {"level": "agentic", "target": "50:40:10"}}
        self.assertEqual(settings.combine(user)[0]["mix"], {"level": "agentic", "target": "50:40:10"})
        self.assertEqual(settings.combine(user, {"mix": {"level": "auto"}})[0]["mix"], {"level": "auto", "target": "80:20:0"})
        self.assertEqual(settings.combine(user, {"mix": {"target": "20:60:20"}})[0]["mix"],
                         {"level": "agentic", "target": "20:60:20"})
        self.assertEqual(settings.combine({})[0]["mix"], {"level": "agentic", "target": "35:55:10"})

    def test_a_project_can_not_weaken_the_protection(self):
        for hostile in ({"allowed_models": ["*"]}, {"agents": {"work": "build"}}, {"ignore_dirs": ["data"]},
                        {"exam": {"pass_percent": 1}}, {"ledger_dir": "//server/share"}, {"max_attempts": 10 ** 6},
                        {"max_attempts": True}, {"unknown": 1}, {"mix": {"level": "chaos"}}, {"time_limit": 5}):
            with self.assertRaises(settings.SettingsError, msg=hostile):
                settings.combine({}, hostile)

    def test_config_command(self):
        user = self.root / "config.json"
        tool.save_json(user, {"model": "test/model", "allowed_models": ["test/*"], "max_attempts": 3})
        project = self.root / ".local_llm/settings.json"

        def run(action, key=None, value=None, scope=None):
            with mock.patch.object(tool, "CONFIG", user):
                return self.run_command(tool.cmd_config, config_action=action, key=key, value=value, scope=scope, dir=self.root)

        run("set", "time_limit.factor", "6", "project")
        self.assertIn("time_limit.factor = 6  [project]", run("get", "time_limit.factor")[1])
        self.assertIn("max_attempts = 3  [default]", run("list")[1])
        run("set", "max_attempts", "4", "user")
        self.assertEqual(json.loads(user.read_text(encoding="utf-8"))["max_attempts"], 4)
        run("set", "model", "test/other", "project")
        before = project.read_text(encoding="utf-8")
        for key, value, scope in (("model", "cloud/big", "project"), ("model", "test/x", "user"), ("max_attemps", "1", "user"),
                                  ("allowed_models", '["*"]', "project"), ("max_attempts", "many", "project")):
            with self.assertRaises(settings.SettingsError, msg=(key, scope)):
                run("set", key, value, scope)
        self.assertEqual(project.read_text(encoding="utf-8"), before)
        with mock.patch.object(tool, "CONFIG", user):
            config = tool.load_config(argparse.Namespace(plan=self.root))
        self.assertEqual((config["model"], config["time_limit"]["factor"], config["max_attempts"]), ("test/other", 6, 4))
        run("unset", "time_limit.factor", scope="project")
        self.assertIn("[default]", run("get", "time_limit.factor")[1])
        self.assertEqual(run("validate")[0], 0)
        project.write_text('{"allowed_models": ["*"]}', encoding="utf-8")
        self.assertEqual(run("validate")[0], 1)
        with mock.patch.object(tool, "CONFIG", user), self.assertRaises(tool.SetupError):
            tool.load_config(argparse.Namespace(plan=self.root))
        run("unset", "allowed_models", scope="project")  # a broken file can be repaired
        self.assertEqual(run("validate")[0], 0)

    # ---------- AGENTS.md ----------

    def test_agents_block(self):
        path = self.root / "AGENTS.md"

        def run(remove=False):
            return self.run_command(tool.cmd_agents, remove=remove)

        path.write_bytes("# Mine\r\n\r\nkeep this\r\n".encode())
        run()
        run()  # twice gives one block
        text = path.read_bytes().decode("utf-8")
        self.assertTrue(text.startswith("# Mine\r\n\r\nkeep this\r\n"))
        self.assertEqual((text.count(tool.AGENTS_START), text.count("{{")), (1, 0))
        self.assertIn("https://github.com/burasate/local-llm-plan-kit", text)
        self.assertLess(text.index("skip this block"), text.index("You are the **coach**"))
        run(remove=True)
        self.assertEqual(path.read_bytes().decode("utf-8"), "# Mine\r\n\r\nkeep this\r\n")
        path.unlink()
        run()
        run(remove=True)
        self.assertFalse(path.exists())
        path.write_text(f"{tool.AGENTS_START}\nno end\n", encoding="utf-8")
        with self.assertRaisesRegex(tool.SetupError, "markers"):
            run()


# CoachTest borrows setUp and the helpers. Its inherited tests would only run a second time.
for _name in [name for name in dir(ToolTest) if name.startswith("test_")]:
    setattr(CoachTest, _name, None)


if __name__ == "__main__":
    unittest.main()
