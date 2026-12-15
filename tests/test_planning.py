import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest


CLI = Path(__file__).resolve().parents[1] / "demo"


class PlanningTests(unittest.TestCase):
    def test_binary_only_commit_has_no_walkthrough(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)
            (repo / "data.bin").write_bytes(b"data\0bytes")
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "add", "data.bin"], cwd=repo, check=True)
            subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                            "commit", "-qm", "Binary only"], cwd=repo, check=True)
            result = subprocess.run([sys.executable, str(CLI), "plan", "--commit", "HEAD", "--prepare"],
                                    cwd=repo, text=True, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("no changed text files", result.stderr)
            self.assertEqual(result.stdout, "")

    def test_invalid_source_version_and_untypable_searches_fail_before_git(self):
        cli = runpy.run_path(str(CLI))
        action = {"type": "find_text", "path": "example.py", "text": "example"}
        draft = {"version": True, "revision": {"head": "a" * 40, "base": "b" * 40, "kind": "commit",
                                                "files": ["example.py"]},
                 "scenes": [{"kind": "source_walkthrough", "narration": "Find the function.",
                             "expected": "Function shown.", "evidence": {"path": "example.py", "symbol": ""},
                             "action": action}]}
        with self.assertRaisesRegex(cli["DemoError"], "version 1"):
            cli["validate"](draft)
        draft["version"] = 1
        for text in ("  ", "text\r", "a\tb", "\0"):
            with self.subTest(text=text), self.assertRaisesRegex(cli["DemoError"], "invalid find text"):
                action["text"] = text
                cli["validate"](draft)

    def test_prepare_and_finish_validate_against_the_original_revision(self):
        with tempfile.TemporaryDirectory() as temp:
            repo = Path(temp)

            def git(*args):
                return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

            def demo(*args, input=None):
                return subprocess.run([sys.executable, str(CLI), *args], cwd=repo,
                                      input=input, text=True, capture_output=True)

            git("init", "-q")
            git("config", "user.name", "Planning Test")
            git("config", "user.email", "test@example.invalid")
            source = repo / "greeting.txt"
            source.write_text("Pinned greeting\n", encoding="utf-8")
            (repo / "data.bin").write_bytes(b"data\0bytes")
            git("add", source.name, "data.bin")
            git("commit", "-qm", "Add original greeting")
            original_head = git("rev-parse", "HEAD")

            prepared = demo("plan", "--commit", "HEAD", "--prepare")
            self.assertEqual(prepared.returncode, 0, prepared.stderr)
            request = json.loads(prepared.stdout)
            self.assertEqual(request["revision"]["head"], original_head)
            self.assertEqual(request["revision"]["files"], [source.name])
            self.assertIn("+Pinned greeting", request["prompt"])
            self.assertEqual(request["schema"]["required"], ["scenes"])

            source.write_text("Current greeting\n", encoding="utf-8")
            git("commit", "-qam", "Change greeting after preparing the model request")
            action = {"type": "find_text", "path": source.name, "text": "Current greeting"}
            scene = {"kind": "source_walkthrough", "narration": "The original commit adds a greeting.",
                     "evidence": {"path": source.name, "symbol": ""}, "action": action,
                     "expected": "The greeting is visible in the editor."}
            response = {"revision": request["revision"], "scenes": [scene]}
            draft = repo / "draft.json"

            rejected = demo("finish-plan", "--out", str(draft), input=json.dumps(response))
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("find text does not occur", rejected.stderr)
            self.assertFalse(draft.exists())

            action["text"] = "Pinned greeting"
            finished = demo("finish-plan", "--out", str(draft), input=json.dumps(response))
            self.assertEqual(finished.returncode, 0, finished.stderr)
            self.assertEqual(json.loads(draft.read_text(encoding="utf-8")), {"version": 1, **response})
