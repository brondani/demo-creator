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
