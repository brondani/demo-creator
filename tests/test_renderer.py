import io
import json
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
    def test_recording_actions_are_bounded_and_end_in_an_assertion(self):
        cli = runpy.run_path(str(Path(renderer.__file__).with_name("demo")))
        check = {"expect": {"label": "History"}, "options": ["First", "Second"]}
        start = {"command": "demo.open", "narration": "Open.", "actions": [check]}
        scene = {"narration": "Choose.", "webview": {"title": "Search"}, "actions": [
            {"select": {"label": "History"}, "value": "Second"}, check]}
        script = {"version": 1, "scenes": [start, scene]}
        self.assertEqual(cli["validate_recording"](script), script)
        for actions in ([], [check] * 25, [{"click": {"text": "Click"}}], [{"js": "code"}, check],
                        [{"expect": {"css": "*"}}], [{"fill": {"label": "Search"}, "value": "x\ny"}, check],
                        [{"setting": "bad name", "value": True}, check], [{"escape": 1}, check]):
            with self.subTest(actions=actions), self.assertRaises(cli["DemoError"]):
                cli["validate_recording"]({**script, "scenes": [start, {**scene, "actions": actions}]})
        with self.assertRaises(cli["DemoError"]):
            cli["validate_recording"]({**script, "scenes": [scene]})

    def test_settings_are_limited_to_contributions_and_preserve_defaults(self):
        manifest = {"contributes": {"configuration": [{"properties": {"demo.limit": {}, "update.mode": {}}}]}}
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            renderer.write_settings(root)
            script = {"settings": {"demo.limit": 3}, "scenes": []}
            renderer.recording_profile(manifest, script, root, root)
            settings = json.loads((root / "profile/User/settings.json").read_text())
            self.assertEqual(settings["demo.limit"], 3)
            self.assertEqual(settings["update.mode"], "none")
            for name in ("other.setting", "update.mode"):
                with self.assertRaisesRegex(ValueError, "contributed"):
                    renderer.recording_profile(manifest, {"scenes": [{"actions": [{"setting": name}]}]}, root, root)

    def test_pronunciations_replace_whole_words_in_narration(self):
        text = "CMSIS-Dev uses CMSIS and OTHERCMSIS."
        self.assertEqual(renderer.spoken_narration(text, {"CMSIS": "see am sees"}),
                         "see am sees-Dev uses see am sees and OTHERCMSIS.")
        self.assertEqual(renderer.spoken_narration(text, None), text)

    def test_recording_only_accepts_commands_and_views_from_the_extension(self):
        manifest = {"contributes": {"commands": [{"command": "demo.open", "category": "Demo", "title": "Open"}],
                                    "viewsContainers": {"activitybar": [{"id": "demo", "title": "Demo"}]},
                                    "views": {"demo": [{"id": "demo.items", "name": "Items"}]}}}
        self.assertEqual(renderer.recording_commands(manifest),
                         {"demo.open": "Demo: Open", "workbench.view.extension.demo": "View: Show Demo",
                          "demo.items.focus": "Focus on Items View"})

    @patch("renderer.time.sleep")
    @patch("renderer.key")
    def test_select_navigates_the_open_menu(self, key, sleep):
        target, pointer = Mock(), Mock()
        target.evaluate.return_value = ["Choose", "First", "Second"]
        renderer.select_option(target, pointer, "Second")
        pointer.click.assert_called_once_with(target)
        self.assertEqual([call.args[1] for call in key.call_args_list], ["Home", "Down", "Down", "Return"])
        for options in ([], ["Second", "Second"]):
            target.evaluate.return_value = options
            with self.assertRaisesRegex(ValueError, "one enabled option"):
                renderer.select_option(target, pointer, "Second")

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
        workspace = Path("workspace")
        pointer = Mock(env=env)
        renderer.action({"type": "find_text", "path": "example.py", "text": "needle"}, env, page, pointer, workspace)
        pointer.click.assert_called_once()
        self.assertEqual(page.wait_for_function.call_args.kwargs["arg"], str(workspace / "example.py"))
        page.locator.return_value.first.wait_for.assert_called_once_with(state="visible", timeout=5000)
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
        self.assertEqual(target.evaluate.call_args.args[1], [40, 16])
        target.click.assert_called_once_with(trial=True, timeout=15000)
        commands = [call.args[0] for call in run.call_args_list]
        self.assertGreater(len(commands), 10)
        self.assertEqual(commands[-2:], [["xdotool", "mousemove", "550", "220"], ["xdotool", "click", "1"]])
        self.assertIn("#ff4d56", page.evaluate.call_args.args[0])
        self.assertEqual(page.evaluate.call_args.args[1]["click"], (440, 176))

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
