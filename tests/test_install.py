"""Tests for install.py with an empty folder and a fake opencode. No model is called.

Usage: python -X utf8 -m unittest discover tests
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent


class InstallTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.target, self.statistics, programs = root / "opencode", root / "statistics", root / "bin"
        programs.mkdir()
        if os.name == "nt":
            (programs / "opencode.cmd").write_text(
                '@if "%1"=="models" (echo acme/small& echo cloud/big) else (echo opencode v2.7.0)\n')
        else:
            fake = programs / "opencode"
            fake.write_text('#!/bin/sh\n[ "$1" = models ] && printf "acme/small\\ncloud/big\\n" || echo v2.7.0\n')
            fake.chmod(0o755)
        # A temporary home keeps the tests away from the real statistics and running plans.
        self.env = {**os.environ, "HOME": str(root), "USERPROFILE": str(root), "PATH": f"{programs}{os.pathsep}{os.environ['PATH']}"}

    def run_install(self, *words, ok=True):
        run = subprocess.run([sys.executable, "-X", "utf8", str(KIT / "install.py"), "--json", "--target",
                              str(self.target), *words], capture_output=True, env=self.env)
        result = json.loads(run.stdout.decode("utf-8"))
        self.assertEqual((run.returncode == 0, result["ok"]), (ok, ok), result)
        return result

    def read(self, name):
        return (self.target / name).read_text(encoding="utf-8")

    def install_with_own_statistics(self):
        self.run_install("--model", "acme/small")
        config = json.loads(self.read("skills/llm-worker/config.json"))
        config["ledger_dir"] = str(self.statistics)
        self.write("skills/llm-worker/config.json", json.dumps(config))

    def write(self, name, text):
        path = self.target / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def tree(self):
        return {path.relative_to(self.target).as_posix(): path.read_bytes() for path in self.target.rglob("*")
                if path.is_file() and "backups" not in path.parts}

    def test_model_must_be_chosen_and_real(self):
        self.assertEqual(self.run_install("--list-models")["models"], ["acme/small", "cloud/big"])
        self.assertIn("no model chosen", self.run_install(ok=False)["error"])
        self.assertIn("not in", self.run_install("--model", "acme/typo", ok=False)["error"])
        self.assertFalse(self.target.exists())

    def test_dry_run_changes_nothing(self):
        self.assertTrue(self.run_install("--model", "acme/small", "--dry-run")["add"])
        self.assertFalse(self.target.exists())

    def test_update_keeps_settings_and_repairs_agents(self):
        self.assertFalse(self.run_install("--status")["installed"])
        self.run_install("--model", "acme/small#low")
        self.assertTrue(self.run_install("--status")["healthy"])
        self.assertIn("model: acme/small#low", self.read("agents/local-worker.md"))
        self.assertFalse(self.run_install()["changed"])
        config = json.loads(self.read("skills/llm-worker/config.json"))
        self.assertEqual(config["allowed_models"], ["acme/*"])
        config["max_attempts"] = 5
        self.write("skills/llm-worker/config.json", json.dumps(config))
        self.write("agents/local-worker.md", "edited")
        self.assertEqual(self.run_install("--status")["edited"], ["agents/local-worker.md"])
        backup = Path(self.run_install()["backup"])
        self.assertEqual((backup / "agents/local-worker.md").read_text(encoding="utf-8"), "edited")
        self.assertEqual(json.loads(self.read("skills/llm-worker/config.json"))["max_attempts"], 5)
        self.assertTrue(self.run_install("--status")["healthy"])

    def test_update_from_0_4_0_keeps_settings_and_adds_the_new_ones(self):
        self.run_install("--model", "acme/small")
        config = json.loads(self.read("skills/llm-worker/config.json"))
        del config["mix"]  # 0.4.0 did not have it
        config["time_limit"]["factor"] = 7
        self.write("skills/llm-worker/config.json", json.dumps(config))
        self.run_install()
        config = json.loads(self.read("skills/llm-worker/config.json"))
        self.assertEqual((config["mix"], config["time_limit"]["factor"]), ({"level": "agentic", "target": ""}, 7))

    def test_installed_settings_tool_works(self):
        self.install_with_own_statistics()
        tool = str(self.target / "skills/llm-worker/scripts/local_llm.py")
        project = self.target.parent / "work"
        project.mkdir()

        def run(*words):
            done = subprocess.run([sys.executable, "-B", "-X", "utf8", tool, *words], capture_output=True, cwd=project, env=self.env)
            return done.returncode, done.stdout.decode("utf-8")

        self.assertEqual(run("mix", "set", "auto", "--scope", "project")[0], 0)
        code, out = run("mix", "show")
        self.assertEqual(code, 0)
        self.assertIn("level auto  target run:guide:solve 80:20:0  from project", out)
        self.assertIn('mix.level = "auto"  [project]', run("config", "list")[1])
        self.assertEqual(run("config", "set", "allowed_models", '["*"]', "--scope", "project")[0], 2)
        self.assertTrue(self.run_install("--status")["healthy"])

    def test_readme_tells_the_real_defaults(self):
        sys.path.insert(0, str(KIT / "skills/llm-worker/scripts"))
        self.addCleanup(sys.path.pop, 0)
        sys.dont_write_bytecode = True
        import mix
        readme = (KIT / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"**ค่าเริ่มต้น: `{mix.DEFAULT_LEVEL}` = {mix.format_ratio(mix.LEVELS[mix.DEFAULT_LEVEL])}**", readme)
        for text in (readme, (KIT / "skills/llm-help/SKILL.md").read_text(encoding="utf-8")):
            for name, share in mix.LEVELS.items():
                row = next(line for line in text.splitlines() if line.startswith(f"| `{name}`"))
                self.assertIn(mix.format_ratio(share), row)

    def test_change_model(self):
        self.run_install("--model", "acme/small")
        result = self.run_install("--model", "cloud/big")
        self.assertEqual((result["model"], result["allowed_models"]), ("cloud/big", ["cloud/*"]))
        self.assertIn("model: cloud/big", self.read("agents/local-runner.md"))

    def test_update_removes_files_of_an_old_version(self):
        self.run_install("--model", "acme/small")
        manifest = json.loads(self.read("skills/llm-worker/install.json"))
        manifest["files"]["skills/llm-worker/old.py"] = "x"
        self.write("skills/llm-worker/install.json", json.dumps(manifest))
        self.write("skills/llm-worker/old.py", "old")
        self.assertEqual(self.run_install()["remove"], ["skills/llm-worker/old.py"])
        self.assertFalse((self.target / "skills/llm-worker/old.py").exists())

    def make_old_install(self, manifest):
        """Turn a fresh install into one from before the skills were renamed."""
        self.install_with_own_statistics()
        for new, old in (("llm-manager", "plan-for-local"), ("llm-worker", "run-local-plan")):
            (self.target / "skills" / new).rename(self.target / "skills" / old)
        for name in ("llm-manager", "llm-worker"):
            (self.target / f"commands/{name}.md").unlink()
        path = self.target / "skills/run-local-plan/install.json"
        if not manifest:
            path.unlink()
            return
        text = path.read_text(encoding="utf-8")
        data = json.loads(text.replace("llm-manager", "plan-for-local").replace("llm-worker", "run-local-plan"))
        data["files"] = {name: value for name, value in data["files"].items() if not name.startswith("commands/")}
        path.write_text(json.dumps({**data, "version": "0.1.0"}), encoding="utf-8")

    def test_update_from_the_old_names(self):
        for manifest in (True, False):
            with self.subTest(manifest=manifest):
                self.make_old_install(manifest)
                self.assertTrue(self.run_install("--status")["installed"])
                self.write("skills/plan-for-local/mine.md", "mine")
                result = self.run_install()
                self.assertEqual(result["previous_version"], "0.1.0" if manifest else None)
                config = json.loads(self.read("skills/llm-worker/config.json"))
                self.assertEqual((config["model"], config["ledger_dir"]), ("acme/small", str(self.statistics)))
                self.assertFalse((self.target / "skills/run-local-plan").exists())
                self.assertEqual([p.name for p in (self.target / "skills/plan-for-local").iterdir()], ["mine.md"])
                self.assertTrue((Path(result["backup"]) / "skills/run-local-plan/config.json").is_file())
                self.assertTrue(self.run_install("--status")["healthy"])
                (self.target / "skills/plan-for-local/mine.md").unlink()
                (self.target / "skills/plan-for-local").rmdir()
                self.run_install("--uninstall")
                self.assertEqual(self.tree(), {})

    def test_other_skill_with_an_old_name_is_not_touched(self):
        self.write("skills/plan-for-local/SKILL.md", "someone else's")
        self.run_install("--model", "acme/small")
        self.assertEqual(self.read("skills/plan-for-local/SKILL.md"), "someone else's")

    def test_skills_start_only_by_hand(self):
        self.run_install("--model", "acme/small")
        for name in ("llm-manager", "llm-worker", "llm-setting", "llm-help"):
            self.assertIn("opencode/autoinvoke: false", self.read(f"skills/{name}/SKILL.md"))
            self.assertIn(f"`{name}`", self.read(f"commands/{name}.md"))
        for path in (self.target / "agents").glob("*.md"):
            self.assertIn("hidden: true", path.read_text(encoding="utf-8"))

    def test_failure_puts_everything_back(self):
        self.write("agents/mine.md", "mine")
        self.write("agents/local-exam.md", "someone else's file")
        (self.target / "skills/llm-worker/scripts/local_llm.py").mkdir(parents=True)  # cannot be replaced
        before = self.tree()
        self.assertIn("put back", self.run_install("--model", "acme/small", ok=False)["error"])
        self.assertEqual(self.tree(), before)

    def test_manifest_cannot_point_outside(self):
        self.run_install("--model", "acme/small")
        outside = self.target.parent / "precious.txt"
        outside.write_text("keep", encoding="utf-8")
        self.write("skills/llm-worker/install.json", '{"files": {"../precious.txt": "x"}}')
        self.run_install("--uninstall", ok=False)
        self.assertTrue(outside.is_file())

    def test_uninstall_leaves_other_files(self):
        self.write("agents/mine.md", "mine")
        self.write("opencode.jsonc", "{}")
        before = self.tree()
        self.install_with_own_statistics()
        self.statistics.mkdir()
        (self.statistics / "ledger.jsonl").write_text("{}\n", encoding="utf-8")
        result = self.run_install("--uninstall")
        self.assertEqual(self.tree(), before)
        self.assertIn(str(self.statistics), result["left"])
        self.assertFalse(self.run_install("--status")["installed"])
        self.assertFalse(self.run_install("--uninstall")["changed"])

    def test_purge(self):
        self.install_with_own_statistics()
        self.statistics.mkdir()
        for name in ("ledger.jsonl", "lessons.md", "probes.jsonl", "kb.md", "users-own.txt"):
            (self.statistics / name).write_text("x", encoding="utf-8")
        (self.statistics / "active_prep").mkdir()
        (self.statistics / "active_prep" / "default.json").write_text("{}", encoding="utf-8")
        (self.statistics / "snippets" / "maya").mkdir(parents=True)
        (self.statistics / "snippets" / "maya" / "probe.py").write_text("print(1)\n", encoding="utf-8")
        self.run_install("--uninstall", "--purge")
        self.assertEqual([path.name for path in self.statistics.iterdir()], ["users-own.txt"])
        self.assertEqual(list(self.target.glob("backups/*")), [])

    def test_refuses_while_a_plan_runs(self):
        self.install_with_own_statistics()
        marker = self.statistics / "running" / "ses_x.json"
        marker.parent.mkdir(parents=True)
        marker.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
        for words in ((), ("--uninstall",)):
            self.assertIn("running", self.run_install(*words, ok=False)["error"])

    def test_installed_agents_pass_the_check(self):
        self.run_install("--model", "acme/small")
        scripts = self.target / "skills/llm-worker/scripts"
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import local_llm as t\n"
                "for n in ('exam','idea','worker','runner'): t.verify_agent('local-' + n, sys.argv[1])")
        run = subprocess.run([sys.executable, "-B", "-c", code, str(scripts)], capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)

    def test_no_private_names(self):
        for path in KIT.rglob("*"):
            if path.is_file() and ".git" not in path.parts and "__pycache__" not in path.parts:
                self.assertNotRegex(path.read_text(encoding="utf-8"),
                                    r"apiKey\W+\w{8}|https?://[^/\s]*ollama[^/\s]*\.com")


if __name__ == "__main__":
    unittest.main()
