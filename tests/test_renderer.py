import io
import os
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import renderer


class RendererInputTests(unittest.TestCase):
    def test_pronunciations_replace_whole_words_in_narration(self):
        text = "CMSIS-Dev uses CMSIS and OTHERCMSIS."
        self.assertEqual(renderer.spoken_narration(text, {"CMSIS": "see am sees"}),
                         "see am sees-Dev uses see am sees and OTHERCMSIS.")
        self.assertEqual(renderer.spoken_narration(text, None), text)

    def test_recording_only_accepts_commands_and_views_from_the_extension(self):
        manifest = {"contributes": {"commands": [{"command": "demo.open"}],
                                    "viewsContainers": {"activitybar": [{"id": "demo"}]},
                                    "views": {"demo": [{"id": "demo.items"}]}}}
        self.assertEqual(renderer.recording_commands(manifest),
                         {"demo.open", "workbench.view.extension.demo", "demo.items.focus"})

    @patch("renderer.run")
    @patch("renderer.synthesize_narration", return_value=4.5)
    def test_walkthrough_opening_holds_after_spoken_title(self, synthesize, run):
        with tempfile.TemporaryDirectory() as temp:
            scratch = Path(temp)
            title = "Make  the storyboard review clearer"
            self.assertEqual(renderer.walkthrough_opening(scratch, title), scratch / "opening.webm")
            synthesize.assert_called_once_with("Make the storyboard review clearer", scratch / "opening.wav")
            rendered_title = (scratch / "opening-title.txt").read_text(encoding="utf-8")
            self.assertEqual(rendered_title, "Make the storyboard review\nclearer")
            command = run.call_args.args[0]
            self.assertEqual(command[command.index("-t") + 1], "6.850")
            self.assertIn("textfile=opening-title.txt:expansion=none", command[command.index("-vf") + 1])

    @patch("renderer.time.sleep")
    @patch("renderer.run")
    def test_editor_input_uses_private_display(self, run, sleep):
        env = {**os.environ, "DISPLAY": ":88"}
        renderer.action({"type": "find_text", "path": "example.py", "text": "needle"}, env)
        self.assertTrue(run.called)
        self.assertTrue(all(call.kwargs.get("env") is env for call in run.call_args_list))

    def test_archive_rejects_paths_outside_the_workspace(self):
        data = io.BytesIO()
        with tarfile.open(fileobj=data, mode="w") as archive:
            member = tarfile.TarInfo("../escape")
            archive.addfile(member)
        data.seek(0)
        with tempfile.TemporaryDirectory() as temp, tarfile.open(fileobj=data, mode="r|") as archive:
            with self.assertRaisesRegex(ValueError, "unsafe archive path"):
                renderer.extract_archive(archive, Path(temp))


if __name__ == "__main__":
    unittest.main()
