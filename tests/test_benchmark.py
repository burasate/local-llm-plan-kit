"""Tests for examples/benchmark. No model is called."""
import contextlib
import csv
import io
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree

KIT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KIT / "examples/benchmark"))
import report  # noqa: E402
import rounds  # noqa: E402
import run  # noqa: E402


def solve(folder):
    """Follow RULES.md, written without looking at how the rows are made."""
    def clean(name):
        return " ".join(name.split()).rstrip(".").strip()

    known = {}
    for row in csv.DictReader(io.StringIO((folder / "people.csv").read_text(encoding="utf-8"))):
        for name in [row["official"], *row["aliases"].split("|")]:
            known[clean(name).casefold()] = row["official"]
    columns = {"shot": "shot", "ช็อต": "shot", "artist": "who", "name": "who", "ผู้ทำ": "who", "frames": "much",
               "amount": "much", "จำนวน": "much", "status": "state", "สถานะ": "state"}
    totals, skipped = {}, 0
    for path in sorted((folder / "incoming").iterdir()):
        data = path.read_bytes()
        if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            text = data.decode("utf-16")
        else:
            try:
                text = data.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = data.decode("cp874")
        head = text.splitlines()[0]
        rows = list(csv.reader(io.StringIO(text), delimiter=max(",;|\t", key=head.count)))
        names, before = [columns[cell.strip().lower()] for cell in rows[0]], None
        for cells in rows[1:]:
            if cells == before:
                continue
            before, row = cells, dict(zip(names, cells))
            if row["state"].strip().lower() == "omit":
                continue
            much = row["much"].strip().lower()
            if much in ("", "-", "n/a"):
                skipped += 1
                continue
            if ":" in much:
                minutes, seconds = much.split(":")
                frames = (int(minutes) * 60 + int(seconds)) * 24
            elif found := re.fullmatch(r"([\d.]+)\s*(?:s|sec)", much):
                frames = round(float(found[1]) * 24)
            else:
                frames = round(float(much.removesuffix("f").strip().replace(",", "")))
            name = clean(row["who"])
            name = known.get(name.casefold()) or " ".join(word.capitalize() for word in name.split())
            totals[name] = totals.get(name, 0) + frames
    return {"totals": totals, "skipped": skipped}


class RoundsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def save(self, answer):
        (self.root / "out").mkdir(exist_ok=True)
        (self.root / "out/totals.json").write_text(json.dumps(answer), encoding="utf-8")

    def test_rules_lead_to_the_answer(self):
        """Every round can be solved from RULES.md alone, for more sets than the benchmark uses."""
        for series in range(1, 31):
            for number in rounds.ROUNDS:
                answer = rounds.write_round(self.root, number, series)
                self.assertEqual(solve(self.root), answer, (series, number))
                self.save(answer)
                self.assertTrue(rounds.judge(self.root, number, series)["ok"])

    def test_rounds_are_different_and_repeatable(self):
        answers = [json.dumps(rounds.make_round(number, series)[1]) for number in rounds.ROUNDS for series in (1, 2, 3)]
        self.assertEqual(len(set(answers)), 15)
        self.assertEqual(rounds.make_round(5, 2), rounds.make_round(5, 2))

    def test_judge_finds_mistakes(self):
        answer = rounds.write_round(self.root, 4)
        self.assertIn("no readable", rounds.judge(self.root, 4)["problem"])
        name = next(iter(answer["totals"]))
        for change in ({name: answer["totals"][name] + 1}, {name: float(answer["totals"][name])}, {"Nobody": 1}):
            self.save({**answer, "totals": {**answer["totals"], **change}})
            self.assertFalse(rounds.judge(self.root, 4)["ok"], change)
        self.save(answer)
        (self.root / "people.csv").write_text("x", encoding="utf-8")
        self.assertIn("changed people.csv", rounds.judge(self.root, 4)["problem"])


class RunTest(unittest.TestCase):
    def test_messages_survive_cmd(self):
        """opencode.cmd cuts an argument at a line break, and cmd reads the other characters itself."""
        for message in (run.JOB, run.LEARN, run.HAND_OVER):
            self.assertNotRegex(message, r'[\r\n"%^&|<>!]')
        self.assertIn(run.JOB, run.LEARN)
        self.assertIn(run.JOB, run.HAND_OVER)

    def test_received_finds_what_the_user_said(self):
        data = {"messages": [{"type": "user", "text": "a"}, {"info": {"role": "assistant"}}, {"type": "assistant", "text": "b"}]}
        self.assertEqual(run.received(data), ["a"])

    def test_broken_job_stops_the_run(self):
        def bad():
            raise run.Broken("x")

        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertFalse(run.Bench.together(None, (bad,), (int,)))
            self.assertTrue(run.Bench.together(None, (int,)))
        self.assertIn("STOP Broken: x", out.getvalue())


def made_up(learn, solo=100_000, sets=2):
    """Results where `coach` uses `learn` tokens in rounds 1 and 2 together and none later."""
    def usage(amount):
        return {"calls": 1, "fresh": amount, "write": 0, "read": 0, "out": 0}

    rows = []
    for series in range(1, sets + 1):
        for number in range(1, 6):
            for arm in report.ARMS:
                big = solo if arm == "solo" else learn // 2 if arm == "coach" and number < 3 else 0
                rows.append({"set": series, "arm": arm, "round": number, "ok": arm != "alone", "right": 1, "of": 2, "problem": "x",
                             "sec": {"solo": 30, "coach": 20, "alone": 60}[arm], "big": usage(big),
                             "small": usage(0 if arm == "solo" else 5000)})
    return {"big": "big", "small": "small", "kit": "0", "opencode": "0", "date": "2027-01-01", "sets": sets}, rows


class ReportTest(unittest.TestCase):
    def test_break_even_is_the_first_round_that_is_not_more_expensive(self):
        for learn, want in ((1_000_000, 10), (1_010_000, 11), (200_000, 3)):
            found = report.Report(*made_up(learn))
            self.assertEqual(found.break_even(lambda row: report.tokens(row, "big")), [want, want])

    def test_words_follow_the_numbers(self):
        words = "\n".join(report.Report(*made_up(1_000_000)).verdict())
        self.assertIn("B ใช้ 2.0 เท่าของ A · คุ้มทุนราวรอบที่ **10**", words)
        self.assertIn("เร็วเป็น 1.5 เท่า", words)
        self.assertIn("B ใช้ 0.5 เท่าของ A", "\n".join(report.Report(*made_up(250_000)).verdict()))

    def test_stopped_session_is_a_minimum(self):
        about, rows = made_up(1_000_000)
        row = next(row for row in rows if row["arm"] == "alone" and row["round"] == 3)
        row.update(problem="timeout; wrong", sec=1800)
        table = report.Report(about, rows).alone()
        self.assertIn("| 1/3 | 30:00 หมดเวลา ❌ | 0:20 ✅ | ≥ 90 เท่า |", table[2])
        self.assertIn("| 1/4 | 1:00 ❌ | 0:20 ✅ | 3.0 เท่า |", table[3])

    def test_unfinished_set_is_left_out(self):
        about, rows = made_up(1_000_000, sets=3)
        unfinished = [row for row in rows if (row["set"], row["arm"], row["round"]) != (3, "coach", 5)]
        self.assertEqual(report.Report(about, unfinished).sets, [1, 2])
        with self.assertRaises(SystemExit):
            report.Report(about, rows[:5])

    def test_missing_rounds_alone_are_shown_as_missing(self):
        about, rows = made_up(1_000_000)
        rows = [row for row in rows if row["arm"] != "alone" or (row["set"] == 1 and row["round"] < 5)]
        found = report.Report(about, rows)
        self.assertEqual(found.sets, [1, 2])
        self.assertIn("วัดได้ 4 รอบจาก 1 ชุด", "\n".join(found.small_alone()))
        none = report.Report(about, [row for row in rows if row["arm"] != "alone"])
        self.assertEqual(none.small_alone(), [])
        ElementTree.fromstring(none.chart())

    def test_shortcut_is_compared_with_the_same_sets(self):
        about, rows = made_up(1_000_000)
        self.assertEqual(report.Report(about, rows).shortcut_part(), [])
        again = [{**next(row for row in rows if (row["set"], row["arm"], row["round"]) == (1, "coach", 2)), "arm": "light",
                  "big": {"calls": 1, "fresh": 100_000, "write": 0, "read": 0, "out": 0}}]
        again += [{**again[0], "set": 9}]  # a set that was not compared
        words = "\n".join(report.Report(about, rows, again).shortcut_part())
        self.assertIn("| **Token โมเดลใหญ่** | 500K | 100K |", words)
        self.assertIn("ค่ากลางจาก 1 ชุด", words)
        self.assertIn("เป็นรอบที่ 6 ", words)

    def test_chart_is_valid(self):
        ElementTree.fromstring(report.Report(*made_up(1_000_000)).chart())

    def test_published_files_match_the_results(self):
        found = report.Report(*report.load(report.SAVED), report.load_shortcut(report.SAVED))
        self.assertEqual((report.HERE / "RESULTS.md").read_text(encoding="utf-8"), found.page())
        self.assertEqual((report.HERE / "chart.svg").read_text(encoding="utf-8"), found.chart())
        self.assertIn(found.block(), report.README.read_text(encoding="utf-8"))

    def test_published_results_are_judged_and_private(self):
        text = "".join((report.SAVED / name).read_text(encoding="utf-8") for name in ("results.jsonl", "shortcut.jsonl")) + (report.SAVED / "about.json").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"[A-Za-z]:[\\/]|Users|dgx")


if __name__ == "__main__":
    unittest.main()
