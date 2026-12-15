import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile


ROOT = Path(__file__).resolve().parent.parent
IMAGE = "ghcr.io/brondani/demo-creator@sha256:" + "a" * 64
CLI = runpy.run_path(str(ROOT / "demo"))
VERSION = CLI["VERSION"].removesuffix("+dev")


class DistributionTests(unittest.TestCase):
    @patch.dict(os.environ, {"DEMO_ENGINE": "docker"})
    @patch("shutil.which", return_value="docker")
    @patch("subprocess.run")
    def test_docker_diagnostics(self, run, which):
        for detail, expected in [("Access is denied.", "authorized terminal"),
                                 ("permission denied", "authorized terminal"),
                                 ("connection refused", "Start Docker")]:
            run.side_effect = subprocess.CalledProcessError(1, "docker", stderr=detail)
            with self.assertRaisesRegex(CLI["DemoError"], expected):
                CLI["container_engine"]()
        run.side_effect = None
        run.return_value.stdout = "windows"
        with self.assertRaisesRegex(CLI["DemoError"], "Linux containers"):
            CLI["container_engine"]()

    def test_fixture_keeps_relative_paths_and_rejects_git_metadata(self):
        directory = self.root / "data"
        (directory / "catalog").mkdir(parents=True)
        (directory / "catalog/entry").write_text("sample")
        with tarfile.open(fileobj=io.BytesIO(), mode="w") as archive:
            CLI["add_fixture"](archive, directory)
            self.assertEqual(archive.getnames(), ["fixture/catalog/entry"])
            (directory / ".git").mkdir()
            with self.assertRaisesRegex(CLI["DemoError"], "Git metadata"):
                CLI["add_fixture"](archive, directory)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="demo-distribution-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.out = self.root / "dist"
        result = self.package(VERSION, IMAGE, self.out)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.archive = self.out / f"demo-creator-{VERSION}.tar.gz"
        with tarfile.open(self.archive) as tar:
            if sys.version_info >= (3, 12):
                tar.extractall(self.root, filter="data")
            else:
                tar.extractall(self.root)
        self.cli = self.root / f"demo-creator-{VERSION}" / "demo"
        self.env = os.environ.copy()
        self.env["HOME"] = str(self.root / "home")
        self.env["USERPROFILE"] = self.env["HOME"]
        self.env["DEMO_ENGINE"] = "podman"
        Path(self.env["HOME"]).mkdir()

    def package(self, version, image, output):
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "package_release.py"), "--version", version,
             "--image", image, "--output", str(output)],
            text=True, capture_output=True,
        )

    def call(self, *args):
        return subprocess.run([sys.executable, str(self.cli), *args], env=self.env, text=True, capture_output=True)

    def fake_podman(self):
        bindir = self.root / "bin"
        bindir.mkdir()
        podman = bindir / "podman"
        podman.write_text("""#!/usr/bin/python3
import json, os, pathlib, sys
args = sys.argv[1:]
with open(os.environ["PODMAN_LOG"], "a") as output:
    output.write(json.dumps(args) + "\\n")
if args[0] == "info":
    print(os.environ.get("PODMAN_ROOTLESS", "true"))
elif args[:2] == ["image", "exists"]:
    if os.environ.get("PODMAN_STORAGE_ERROR"):
        print("storage unavailable", file=sys.stderr)
        sys.exit(125)
    sys.exit(0 if pathlib.Path(os.environ["PODMAN_IMAGE"]).exists() else 1)
elif args[0] == "pull":
    pathlib.Path(os.environ["PODMAN_IMAGE"]).touch()
""")
        podman.chmod(0o755)
        self.env["PATH"] = str(bindir) + os.pathsep + self.env.get("PATH", "")
        self.env["PODMAN_LOG"] = str(self.root / "podman.log")
        self.env["PODMAN_IMAGE"] = str(self.root / "image-present")

    def calls(self):
        return [json.loads(line) for line in Path(self.env["PODMAN_LOG"]).read_text().splitlines()]

    def test_release_is_reproducible_and_pins_image(self):
        other = self.root / "other"
        self.assertEqual(self.package(VERSION, IMAGE, other).returncode, 0)
        self.assertEqual(self.archive.read_bytes(), (other / self.archive.name).read_bytes())
        self.assertEqual(self.call("--version").stdout.strip(), f"demo {VERSION}")
        self.assertIn(f'IMAGE = "{IMAGE}"', self.cli.read_text())
        self.assertTrue((self.cli.parent / "skills" / "demo-plan" / "SKILL.md").is_file())
        self.assertTrue((self.cli.parent / "demo.cmd").is_file())

    def test_release_rejects_unpinned_image_and_mismatched_version(self):
        result = self.package(VERSION, "ghcr.io/brondani/demo-creator:latest", self.root / "bad")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("pinned", result.stderr)
        result = self.package("999.999.999", IMAGE, self.root / "bad")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not match", result.stderr)

    def test_user_install_is_repeatable_and_refuses_existing_command(self):
        prefix = self.root / "prefix"
        result = self.call("install", "--prefix", str(prefix))
        self.assertEqual(result.returncode, 0, result.stderr)
        windows = os.name == "nt"
        launcher = "demo.cmd" if windows else "demo"
        link = prefix / "bin" / launcher
        self.assertTrue(link.is_file())
        if not windows:
            self.assertTrue(link.is_symlink())
        result = subprocess.run([str(link), "--version"], env=self.env, text=True, capture_output=True)
        self.assertEqual(result.stdout.strip(), f"demo {VERSION}")
        self.assertEqual(self.call("install", "--prefix", str(prefix)).returncode, 0)

        previous = prefix / "share" / "demo-creator" / "0.0.9" / "demo"
        previous.parent.mkdir(parents=True)
        previous.write_text("previous installed version")
        if windows:
            link.write_bytes(CLI["windows_launcher"]("0.0.9").encode())
        else:
            link.unlink()
            link.symlink_to(previous)
        self.assertEqual(self.call("install", "--prefix", str(prefix)).returncode, 0)
        if windows:
            self.assertEqual(link.read_bytes(), CLI["windows_launcher"](VERSION).encode())
        else:
            self.assertEqual(link.resolve(), (prefix / "share" / "demo-creator" / VERSION / "demo"))
        self.assertEqual(previous.read_text(), "previous installed version")

        other = self.root / "other-prefix"
        (other / "bin").mkdir(parents=True)
        existing = other / "bin" / launcher
        existing.write_text("existing command")
        result = self.call("install", "--prefix", str(other))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("refusing to replace", result.stderr)
        self.assertEqual(existing.read_text(), "existing command")

    def test_skill_install_refuses_conflicts_without_partial_copy(self):
        conflict = Path(self.env["HOME"]) / ".copilot" / "skills" / "demo-render"
        conflict.mkdir(parents=True)
        (conflict / "SKILL.md").write_text("my customized skill")
        result = self.call("install-skills", "--for", "all")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already exists and differs", result.stderr)
        self.assertEqual((conflict / "SKILL.md").read_text(), "my customized skill")
        self.assertFalse((Path(self.env["HOME"]) / ".agents" / "skills" / "demo-plan").exists())

    @unittest.skipUnless(sys.platform == "linux" and os.geteuid() != 0, "requires a non-root Linux test user")
    def test_setup_checks_rootless_before_pulling_and_reuses_image(self):
        self.fake_podman()
        result = self.call("setup", "--skills", "all", "--vscode", str(self.archive))
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        pull = next(i for i, command in enumerate(calls) if command[0] == "pull")
        self.assertIn(["unshare", "true"], calls[:pull])
        self.assertEqual(calls[pull], ["pull", "--platform=linux/amd64", IMAGE])
        self.assertTrue(any(command[0] == "run" and "--network=none" in command
                            and "--pull=never" in command and IMAGE in command for command in calls[pull + 1:]))
        skill = Path(self.env["HOME"]) / ".agents" / "skills" / "demo-plan" / "SKILL.md"
        self.assertTrue(skill.is_file())

        Path(self.env["PODMAN_LOG"]).unlink()
        result = self.call("setup", "--skills", "all", "--vscode", str(self.archive))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any(command[0] == "pull" for command in self.calls()))
        self.assertFalse(any(any(arg.startswith("docker.io/library/busybox@sha256:") for arg in command)
                             for command in self.calls()))

    @unittest.skipUnless(sys.platform == "linux" and os.geteuid() != 0, "requires a non-root Linux test user")
    def test_setup_reports_rootless_and_storage_failures(self):
        self.fake_podman()
        self.env["PODMAN_ROOTLESS"] = "false"
        result = self.call("setup")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("not running rootless", result.stderr)
        self.assertFalse(any(command[0] == "pull" for command in self.calls()))

        self.env["PODMAN_ROOTLESS"] = "true"
        self.env["PODMAN_STORAGE_ERROR"] = "1"
        result = self.call("setup")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("storage unavailable", result.stderr)

    def test_editor_cache_verifies_download_and_every_reuse(self):
        resolve = CLI["vscode_input"]
        content = b"editor archive"
        digest = hashlib.sha256(content).hexdigest()

        def download(url, destination):
            destination.write_bytes(content)
            return digest

        with (patch.object(Path, "home", return_value=self.root),
              patch.dict(resolve.__globals__, {"VSCODE_SHA256": digest}),
              patch.dict(resolve.__globals__, {"stage_input": download})):
            archive = resolve(None)["vscode.tar.gz"]
            self.assertIn(digest, archive.name)
            with patch.dict(resolve.__globals__, {"stage_input": lambda *_: self.fail("downloaded twice")}):
                self.assertEqual(resolve(None)["vscode.tar.gz"], archive)
                archive.write_bytes(b"corrupt")
                with self.assertRaisesRegex(CLI["DemoError"], "cached VS Code"):
                    resolve(None)
                self.assertEqual(resolve(str(self.archive))["vscode.tar.gz"], self.archive)
            with patch.dict(resolve.__globals__, {"VSCODE_SHA256": "0" * 64}):
                with self.assertRaisesRegex(CLI["DemoError"], "downloaded VS Code"):
                    resolve(None)
                self.assertEqual(list(archive.parent.iterdir()), [archive])

    def test_prepare_checks_digest_before_executing_tool(self):
        source = self.root / "tool"
        source.write_bytes(b"fixture executable")
        prepare = CLI["prepare"]
        argv = ["demo", "prepare", "--kind", "tool", "--source", str(source), "--sha256", "0" * 64]
        with (patch.object(sys, "argv", argv), patch("sys.stderr", new_callable=io.StringIO) as stderr,
              patch.dict(prepare.__globals__, {"require_renderer": lambda: None,
                                               "isolated_renderer": lambda *a, **k: self.fail("executed tool")})):
            self.assertEqual(CLI["main"](), 1)
            self.assertIn("does not match --sha256", stderr.getvalue())

    def test_renderer_cleans_up_by_name_on_timeout(self):
        isolated = CLI["isolated_renderer"]
        stage = self.root / "stage"
        stage.mkdir()
        source = self.root / "input"
        source.write_text("hello")
        timeout = subprocess.TimeoutExpired("docker", 1)
        removed = subprocess.CompletedProcess("docker", 0)
        with patch("subprocess.run", side_effect=[timeout, removed]) as run:
            with self.assertRaises(subprocess.TimeoutExpired):
                isolated("docker", stage, {"input": source}, "record", timeout=1)
        started, cleanup = [call.args[0] for call in run.call_args_list]
        name = next(arg.removeprefix("--name=") for arg in started if arg.startswith("--name="))
        self.assertEqual(cleanup, ["docker", "rm", "--force", name])
        self.assertIn("--network=none", started)
        self.assertIn("--read-only", started)
        self.assertNotIn("--mount", started)

    def test_recording_failed_output_does_not_replace_existing_video(self):
        output = self.root / "existing.webm"
        output.write_bytes(b"existing video")
        render_video = CLI["render_video"]

        def failed_render(*args, output, **kwargs):
            output.write_bytes(b"partial output")
            raise CLI["DemoError"]("fixture rendering failed")

        with patch.dict(render_video.__globals__, {"isolated_renderer": failed_render}):
            with self.assertRaisesRegex(CLI["DemoError"], "fixture rendering failed"):
                render_video("docker", self.root, {}, {}, "record", output)
        self.assertEqual(output.read_bytes(), b"existing video")
        self.assertFalse(list(self.root.glob(".demo-output-*")))

    def test_pr_artifact_is_not_downloaded_for_a_different_workflow_head(self):
        verify = CLI["verified_actions_artifact"]
        metadata = {"workflow_run": {"head_sha": "a" * 40}, "size_in_bytes": 100}
        with (patch("shutil.which", return_value="/usr/bin/gh"),
              patch.dict(verify.__globals__, {"run": lambda *a, **k: json.dumps(metadata)}),
              patch("subprocess.run") as download):
            with self.assertRaisesRegex(CLI["DemoError"], "does not match"):
                verify("org/repo", "123", "b" * 40, self.root / "download.zip")
        download.assert_not_called()

    def test_actions_zip_requires_explicit_selection_for_multiple_vsixes(self):
        archive = self.root / "archive.zip"
        with zipfile.ZipFile(archive, "w") as package:
            package.writestr("linux/fixture.vsix", b"linux")
            package.writestr("windows/fixture.vsix", b"windows")
        selected = self.root / "primary.vsix"
        stage = CLI["stage_actions_member"]
        with self.assertRaisesRegex(CLI["DemoError"], "exactly one"):
            stage(archive, None, "vsix", selected)
        stage(archive, "linux/fixture.vsix", "vsix", selected)
        self.assertEqual(selected.read_bytes(), b"linux")

    def test_actions_selects_raw_or_wrapped_vsix(self):
        vsix = io.BytesIO()
        with zipfile.ZipFile(vsix, "w") as package:
            package.writestr("[Content_Types].xml", "fixture")
            package.writestr("extension.vsixmanifest", "fixture")
            package.writestr("extension/package.json", "{}")
        payload = vsix.getvalue()
        archive = self.root / "archive.zip"
        selected = self.root / "primary.vsix"
        stage = CLI["stage_actions_member"]
        archive.write_bytes(payload)
        digest = stage(archive, None, "vsix", selected)
        self.assertEqual(digest, hashlib.sha256(payload).hexdigest())
        self.assertEqual(selected.read_bytes(), payload)

        selected.unlink()
        with zipfile.ZipFile(archive, "w") as package:
            package.writestr("linux/fixture.vsix", payload)
        self.assertEqual(stage(archive, None, "vsix", selected), digest)
        self.assertEqual(selected.read_bytes(), payload)


if __name__ == "__main__":
    unittest.main()
