import io
import os
from pathlib import Path
import runpy
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch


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
    @patch("renderer.narration_filter", return_value="fixture-audio-filter")
    @patch("renderer.synthesize_narration", return_value=4.5)
    def test_walkthrough_opening_holds_after_spoken_title(self, synthesize, narration_filter, run):
        with tempfile.TemporaryDirectory() as temp:
            scratch = Path(temp)
            title = "Make  the storyboard review clearer"
            self.assertEqual(renderer.opening_card(scratch, title, "SOURCE WALKTHROUGH"), scratch / "opening.webm")
            synthesize.assert_called_once_with("Make the storyboard review clearer", scratch / "opening.wav")
            narration_filter.assert_called_once_with(scratch / "opening.wav", 6.85)
            rendered_title = (scratch / "opening-title.txt").read_text(encoding="utf-8")
            self.assertEqual(rendered_title, "Make the storyboard review\nclearer")
            command = run.call_args.args[0]
            self.assertEqual(command[command.index("-t") + 1], "6.850")
            self.assertIn("textfile=opening-title.txt:expansion=none", command[command.index("-vf") + 1])

    @patch("renderer.run")
    def test_narration_applies_gain_from_input_loudness(self, run):
        run.return_value.stderr = 'ffmpeg output\n{"input_i": "-21.31", "output_i": "-30.95"}\n'
        wav = Path("title.wav")
        filters = renderer.narration_filter(wav, 5)
        self.assertIn("volume=5.31dB", filters)
        self.assertIn("alimiter=limit=0.794328", filters)
        self.assertIn("latency=true", filters)
        self.assertTrue(filters.endswith("adelay=350:all=1,apad,atrim=duration=5.000"))
        self.assertIn("loudnorm=print_format=json", " ".join(run.call_args.args[0]))

    @patch("renderer.run")
    def test_silent_narration_uses_neutral_gain(self, run):
        run.return_value.stderr = '{"input_i": "-inf"}'
        self.assertIn("volume=0.00dB", renderer.narration_filter(Path("silence.wav"), 5))

    @patch("renderer.time.sleep")
    @patch("renderer.run")
    def test_editor_input_uses_private_display(self, run, sleep):
        env = {**os.environ, "DISPLAY": ":88"}
        page = Mock()
        page.locator.return_value.first.is_visible.return_value = False
        renderer.action({"type": "find_text", "path": "example.py", "text": "needle"}, env, page, Mock())
        self.assertTrue(run.called)
        self.assertTrue(all(call.kwargs.get("env") is env for call in run.call_args_list))
        typed = [call.args[0] for call in run.call_args_list if call.args[0][1] == "type"]
        self.assertEqual("".join(command[-1] for command in typed), "example.pyneedle")
        self.assertTrue(all(int(command[4]) >= 40 for command in typed))

    @patch("renderer.time.sleep")
    @patch("renderer.run")
    def test_native_click_moves_to_the_scaled_target(self, run, sleep):
        page, target = Mock(), Mock()
        page.evaluate.side_effect = [1.25, None]
        target.bounding_box.return_value = {"x": 400, "y": 160, "width": 80, "height": 32}
        pointer = renderer.DesktopPointer({"DISPLAY": ":88"}, page)
        pointer.click(target)
        target.click.assert_called_once_with(trial=True, timeout=15000)
        commands = [call.args[0] for call in run.call_args_list]
        self.assertGreater(len(commands), 10)
        self.assertEqual(commands[-2:], [["xdotool", "mousemove", "550", "220"], ["xdotool", "click", "1"]])
        self.assertIn("#ff4d56", page.evaluate.call_args.args[0])

    def test_recording_input_cannot_encode_control_keys(self):
        cli = runpy.run_path(str(Path(renderer.__file__).with_name("demo")))
        scenario = {"version": 1, "title": "Greeting demo", "scenes": [{
            "command": "demo.open", "expected": "Greeting", "narration": "Open the greeting.",
            "input": {"text": "greeting", "submit": True},
        }]}
        self.assertEqual(cli["validate_recording"](scenario), scenario)
        scenario["scenes"][0]["input"]["text"] = "greeting\n"
        with self.assertRaisesRegex(cli["DemoError"], "single-line text"):
            cli["validate_recording"](scenario)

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
