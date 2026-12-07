"""Offline desktop renderer. The storyboard is data; it never becomes code."""
from contextlib import contextmanager
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import textwrap
import time
import zipfile


def run(args, **kw):
    return subprocess.run(args, check=True, **kw)


def seconds(path):
    result = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                      "-of", "default=noprint_wrappers=1:nokey=1", str(path)], text=True)
    return float(result.strip())


def synthesize_narration(text, wav, env=None):
    assets = Path("/opt/pocket-tts")
    run([str(assets / "pocket-tts"), "generate", "--config", str(assets / "english.yaml"),
         "--voice", str(assets / "alba.safetensors"), "--text", "-", "--output-path", str(wav)],
        input=text, encoding="utf-8", env=env)
    return seconds(wav)


def spoken_narration(text, pronunciations):
    if not pronunciations:
        return text
    words = "|".join(re.escape(word) for word in pronunciations)
    return re.sub(rf"\b(?:{words})\b", lambda match: pronunciations[match[0]], text)


def key(env, *keys):
    run(["xdotool", "key", "--clearmodifiers", *keys], env=env)


def pointer(env):
    for x in range(80, 620, 24):
        run(["xdotool", "mousemove", str(x), str(190 + x // 12)], env=env,
            stdout=subprocess.DEVNULL)
        time.sleep(0.028)


def action(item, env):
    pointer(env)
    key(env, "ctrl+p")
    time.sleep(0.3)
    run(["xdotool", "type", "--clearmodifiers", "--delay", "6", "--", item["path"]], env=env)
    time.sleep(0.5)
    key(env, "Return")
    time.sleep(0.6)
    if item["type"] == "find_text":
        key(env, "ctrl+f")
        run(["xdotool", "type", "--clearmodifiers", "--delay", "6", "--", item["text"]], env=env)
        time.sleep(0.4)
        key(env, "Escape")
    elif item["type"] == "goto_line":
        key(env, "ctrl+g")
        run(["xdotool", "type", "--", str(item["line"])], env=env)
        key(env, "Return")
    elif item["type"] == "scroll_down":
        key(env, "Page_Down")


@contextmanager
def desktop(editor_dir, binary, flags, workspace, scratch):
    from playwright.sync_api import Error, sync_playwright

    env = {**os.environ, "DISPLAY": ":88"}
    with (scratch / "editor.log").open("w+b") as log:
        xvfb = subprocess.Popen(["Xvfb", ":88", "-screen", "0", "1280x720x24", "-nolisten", "tcp"],
                                env=env, stdout=log, stderr=log)
        processes = [xvfb]
        try:
            for _ in range(50):
                if subprocess.run(["xdotool", "getdisplaygeometry"], env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError("Xvfb did not start")
            processes.append(subprocess.Popen(["openbox", "--sm-disable"], env=env, stdout=log, stderr=log))
            editor = subprocess.Popen(
                [str(editor_dir / binary), *flags, "--disable-gpu", "--disable-dev-shm-usage",
                 "--skip-welcome", "--skip-release-notes", "--new-window",
                 "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=9222", str(workspace)],
                env=env, stdout=log, stderr=log)
            processes.append(editor)
            with sync_playwright() as playwright:
                deadline = time.monotonic() + 180
                while editor.poll() is None and time.monotonic() < deadline:
                    try:
                        browser = playwright.chromium.connect_over_cdp("http://127.0.0.1:9222", timeout=5000)
                    except Error:
                        time.sleep(0.3)
                        continue
                    pages = [page for context in browser.contexts for page in context.pages]
                    for page in pages:
                        try:
                            page.locator(".monaco-workbench").wait_for(state="visible", timeout=3000)
                        except Error:
                            continue
                        yield env, page
                        return
                    browser.close()
                    time.sleep(0.3)
            log.seek(max(0, log.tell() - 4096))
            raise RuntimeError(f"editor desktop did not become ready:\n{log.read().decode('utf-8', 'replace')}")
        finally:
            for process in reversed(processes):
                process.terminate()
                try:
                    process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


def vsix_identity(path):
    with zipfile.ZipFile(path) as archive:
        manifest = archive.getinfo("extension/package.json")
        if manifest.file_size > 1024 * 1024:
            raise ValueError(f"{path.name}: VSIX manifest exceeds 1 MiB")
        data = json.loads(archive.read(manifest))
    for field in ("publisher", "name", "version"):
        if not isinstance(data.get(field), str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.+-]{0,127}", data[field]):
            raise ValueError(f"{path.name}: invalid VSIX {field}")
    return f"{data['publisher']}.{data['name']}".lower(), data["version"]


def configure_probe(scratch, flags, identifier, version, scenes):
    probe = scratch / "recording-probe"
    probe.mkdir()
    shutil.copyfile(Path(__file__).with_name("recording-probe.js"), probe / "probe.js")
    (probe / "package.json").write_text(json.dumps({
        "name": "recording-probe", "publisher": "demo-creator", "version": "0.0.1",
        "engines": {"vscode": "^1.80.0"},
    }))
    (probe / "target.json").write_text(json.dumps({"id": identifier, "version": version, "scenes": scenes}))
    flags.extend((f"--extensionDevelopmentPath={probe}", f"--extensionTestsPath={probe / 'probe.js'}"))
    return probe


def verify_activation(editor_dir, flags, identifier, version, scratch):
    probe = configure_probe(scratch, flags, identifier, version, [])
    result = subprocess.run(
        ["xvfb-run", "-a", str(editor_dir / "code"), *flags, "--disable-gpu",
         "--disable-dev-shm-usage", "--skip-welcome", "--skip-release-notes"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=90)
    if result.returncode or not (probe / "ready.json").is_file():
        raise RuntimeError(f"no activation result for {identifier} from VS Code:\n{result.stdout[-4096:]}")
    wait_probe(probe / "ready.json", f"activation of {identifier}@{version}")


def install_vsix(editor_dir, artifacts, scratch):
    flags = ["--no-sandbox", f"--user-data-dir={scratch / 'profile'}", f"--extensions-dir={scratch / 'extensions'}",
             "--disable-updates", "--disable-telemetry", "--disable-workspace-trust"]
    write_settings(scratch)
    cli = [str(editor_dir / "bin/code"), *flags]
    editor_version, _, arch = subprocess.check_output([*cli, "--version"], text=True, timeout=15).splitlines()
    if arch.strip() != "x64":
        raise RuntimeError(f"expected a Linux x64 VS Code build, got {arch}")
    primary = artifacts / "primary.vsix"
    packages = sorted(artifacts.glob("dependency-*.vsix")) + [primary]
    installed = {}
    for path in packages:
        identifier, version = vsix_identity(path)
        if identifier in installed:
            raise ValueError(f"multiple VSIX files provide {identifier}")
        installed[identifier] = version
        result = subprocess.run([*cli, "--install-extension", str(path), "--do-not-include-pack-dependencies"],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=45)
        if result.returncode:
            raise RuntimeError(f"cannot install {identifier}@{version} in VS Code {editor_version}:\n{result.stdout}")
    listed = subprocess.check_output([*cli, "--list-extensions", "--show-versions"], text=True, timeout=15)
    listed_versions = set(listed.lower().splitlines())
    if any(f"{name}@{v}".lower() not in listed_versions for name, v in installed.items()):
        raise RuntimeError(f"VS Code did not list all selected extension versions:\n{listed}")
    return flags, editor_version, identifier, version


def write_settings(scratch):
    settings = scratch / "profile/User/settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({
        "security.workspace.trust.enabled": False, "workbench.startupEditor": "none",
        "editor.minimap.enabled": False, "extensions.autoUpdate": False,
        "extensions.autoCheckUpdates": False, "extensions.ignoreRecommendations": True,
        "update.mode": "none", "telemetry.telemetryLevel": "off",
    }))


def archive_path(root, name):
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\\" in name:
        raise ValueError(f"unsafe archive path: {name}")
    return root.joinpath(*path.parts)


def extract_archive(archive, root):
    # Populate regular files before creating links, so extraction never writes through a symlink.
    hardlinks, symlinks = [], []
    for member in archive:
        path = archive_path(root, member.name)
        if member.isdir():
            path.mkdir(parents=True, exist_ok=True)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        if member.isfile():
            with archive.extractfile(member) as source, path.open("xb") as destination:
                shutil.copyfileobj(source, destination)
            path.chmod(0o755 if member.mode & 0o111 else 0o644)
        elif member.islnk():
            hardlinks.append((path, archive_path(root, member.linkname)))
        elif member.issym() and not PurePosixPath(member.linkname).is_absolute():
            symlinks.append((path, member.linkname))
        else:
            raise ValueError(f"unsupported archive entry: {member.name}")
    for path, target in hardlinks:
        os.link(target, path)
    for path, target in symlinks:
        path.symlink_to(target)
    for path, _ in symlinks:
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError(f"archive link escapes its tree: {path.name}")


def editor_input(inputs, scratch):
    editor = inputs / "vscode"
    archive = inputs / "vscode.tar.gz"
    if archive.is_file():
        unpacked = scratch / "editor"
        unpacked.mkdir()
        with tarfile.open(archive) as package:
            extract_archive(package, unpacked)
        roots = list(unpacked.iterdir())
        editor = roots[0] if len(roots) == 1 else unpacked
        archive.unlink()
    if not all((editor / name).is_file() for name in ("bin/code", "code", "resources/app/product.json")):
        raise ValueError("expected a complete Linux x64 Microsoft VS Code distribution")
    if (editor / "data").exists():
        raise ValueError("VS Code portable data directory is unsupported")
    return editor


def workspace_input(inputs, scratch):
    workspace = scratch / "workspace"
    workspace.mkdir()
    archive = inputs / "workspace.tar"
    if archive.exists():
        with tarfile.open(archive) as tree:
            extract_archive(tree, workspace)
        archive.unlink()
    return workspace


def prepare_tool(artifacts):
    executable = artifacts / "tool"
    executable.chmod(0o700)
    result = subprocess.check_output([str(executable), "--version"], text=True, timeout=30).strip()
    if not result:
        raise RuntimeError("tool --version returned no version output")
    print(f"Tool version check: {result}")


def wait_capture(recorder, progress):
    deadline = time.monotonic() + 45
    while recorder.poll() is None and time.monotonic() < deadline:
        if progress.is_file() and re.search(r"^frame=[1-9][0-9]*$", progress.read_text(), re.MULTILINE):
            return
        time.sleep(0.1)
    raise RuntimeError("screen capture did not produce a frame")


def walkthrough_opening(scratch, title):
    title = " ".join(title.split())
    if not any(character.isalnum() for character in title):
        title = "Source changes"
    if len(title) > 104:
        title = f"{title[:103].rstrip()}…"
    (scratch / "opening-title.txt").write_text(textwrap.fill(title, width=30), encoding="utf-8")
    wav = scratch / "opening.wav"
    narration_duration = synthesize_narration(title, wav)
    duration = max(5, narration_duration + 0.35 + 2)
    opening = scratch / "opening.webm"
    filters = (
        "drawbox=x=64:y=96:w=1152:h=528:color=0x14243B:t=fill,"
        "drawbox=x=64:y=96:w=5:h=528:color=0x5EEAD4:t=fill,"
        "drawtext=font=monospace:text=SOURCE WALKTHROUGH:fontsize=25:fontcolor=0x5EEAD4:x=122:y=150,"
        "drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf:"
        "textfile=opening-title.txt:expansion=none:fontsize=56:line_spacing=12:"
        "fontcolor=0xF1F5F9:x=120:y=(h-text_h)/2"
    )
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
         "-i", "color=c=0x0B1526:s=1280x720:r=15", "-i", str(wav),
         "-vf", filters, "-af", "adelay=350:all=1,apad", "-t", f"{duration:.3f}",
         "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "6", "-threads", "2",
         "-c:a", "libopus", "-b:a", "64k", str(opening)], cwd=scratch)
    return opening


def record_scenes(scenes, env, scratch, output, perform, opening=None, after_capture=None, pronunciations=None):
    tmp = scratch / "scenes"
    tmp.mkdir()
    parts = [opening] if opening else []
    for i, scene in enumerate(scenes):
        wav = tmp / f"{i}.wav"
        narration = spoken_narration(scene["narration"], pronunciations)
        audio_duration = synthesize_narration(narration, wav, env)
        pause_after = scene.get("pauseAfter", 0.9)
        raw = tmp / f"{i}-video.webm"
        progress = tmp / f"{i}-capture.txt"
        ff = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "x11grab",
                               "-draw_mouse", "1", "-framerate", "15", "-video_size", "1280x720",
                               "-i", ":88", "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "6",
                               "-threads", "2", "-progress", str(progress),
                               "-an", str(raw)], env=env, stdin=subprocess.PIPE)
        try:
            wait_capture(ff, progress)
            start = time.monotonic()
            time.sleep(0.25)
            perform(i, scene)
            remaining = audio_duration + pause_after - (time.monotonic() - start)
            time.sleep(max(0.8, remaining))
        finally:
            try:
                ff.communicate(input=b"q", timeout=20)
            except subprocess.TimeoutExpired:
                ff.kill()
                ff.communicate()
                raise
        if ff.returncode:
            raise RuntimeError(f"screen capture failed for scene {i + 1}")
        if after_capture:
            after_capture(i, scene)
        length = seconds(raw)
        duration = max(length, audio_duration + scene.get("pauseAfter", 0.25))
        video_options = ["-c:v", "copy"]
        if duration > length:
            padding = duration - length
            video_options = ["-vf", f"tpad=stop_mode=clone:stop_duration={padding:.3f}",
                             "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "6", "-threads", "2"]
        part = tmp / f"{i}.webm"
        run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(raw), "-i", str(wav),
             "-filter_complex", f"[1:a]apad,atrim=duration={duration:.3f}[a]", "-map", "0:v:0", "-map", "[a]",
             *video_options, "-c:a", "libopus", "-b:a", "64k", "-t", f"{duration:.3f}", str(part)], env=env)
        parts.append(part)
    listing = tmp / "concat.txt"
    listing.write_text("".join(f"file '{p}'\n" for p in parts))
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
         "-i", str(listing), "-c", "copy", output], env=env)


def workspace_file(workspace, value):
    path = (workspace / value).resolve()
    if not path.is_relative_to(workspace) or not path.is_file():
        raise ValueError(f"not a file in the isolated workspace: {value}")
    return path


def walkthrough(scratch, workspace, script, output):
    scenes = script["scenes"]
    for scene in scenes:
        if scene["action"]["type"] not in ("open_file", "find_text", "goto_line", "scroll_down"):
            raise ValueError("unsupported source walkthrough action")
        workspace_file(workspace, scene["action"]["path"])
    write_settings(scratch)
    opening = walkthrough_opening(scratch, script.get("title", ""))
    flags = ["--no-sandbox", "--disable-updates", "--disable-extensions",
             f"--user-data-dir={scratch / 'profile'}", f"--extensions-dir={scratch / 'extensions'}"]
    with desktop(Path("/opt/codium"), "codium", flags, workspace, scratch) as (env, page):
        record_scenes(scenes, env, scratch, output, lambda _, scene: action(scene["action"], env), opening=opening)


def wait_probe(path, description, timeout=30, *, while_pending=None):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            response = json.loads(path.read_text(encoding="utf-8"))
            if not response["ok"]:
                raise RuntimeError(f"{description}: {response['error']}")
            return
        if while_pending and while_pending():
            return
        time.sleep(0.1)
    raise RuntimeError(f"{description}: no response from the VS Code extension host")


def recording_commands(manifest):
    contributes = manifest.get("contributes") or {}
    commands = contributes.get("commands") or []
    commands = [commands] if isinstance(commands, dict) else commands
    allowed = {entry["command"] for entry in commands}
    for containers in (contributes.get("viewsContainers") or {}).values():
        allowed.update(f"workbench.view.extension.{entry['id']}" for entry in containers)
    for views in (contributes.get("views") or {}).values():
        allowed.update(f"{entry['id']}.focus" for entry in views)
    return allowed


def record_extension(inputs, scratch, workspace, script, output):
    from playwright.sync_api import expect

    editor = editor_input(inputs, scratch)
    artifacts = inputs / "artifacts"
    flags, editor_version, identifier, version = install_vsix(editor, artifacts, scratch)
    with zipfile.ZipFile(artifacts / "primary.vsix") as archive:
        manifest = json.loads(archive.read("extension/package.json"))
    declared = recording_commands(manifest)
    scenes = script["scenes"]
    for scene in scenes:
        if scene["command"] not in declared:
            raise ValueError(f"{identifier} does not contribute command or view {scene['command']}")
        if "file" in scene:
            scene["file"] = str(workspace_file(workspace, scene["file"]))

    probe = configure_probe(scratch, flags, identifier, version, scenes)
    print(f"Recording {identifier}@{version} in Microsoft VS Code {editor_version}", flush=True)
    with desktop(editor, "code", flags, workspace, scratch) as (env, page):
        wait_probe(probe / "ready.json", f"activation of {identifier}@{version}", timeout=90)
        quick_input = page.locator(".quick-input-widget").filter(visible=True)
        quick_list = quick_input.locator(".quick-input-list").filter(visible=True)

        def command_description(index, scene):
            return f"scene {index + 1} command {scene['command']}"

        def picker_contains_expected(scene):
            return quick_input.get_by_text(scene["expected"], exact=True).filter(visible=True).first.is_visible()

        def reveal_picker_label(scene):
            if picker_contains_expected(scene):
                return True
            # VS Code virtualizes long Quick Picks, so lower rows only exist in
            # the DOM once the list has been scrolled toward them.
            if quick_list.count():
                bounds = quick_list.first.bounding_box(timeout=100)
                if bounds:
                    page.mouse.move(bounds["x"] + bounds["width"] / 2, bounds["y"] + bounds["height"] / 2)
                    page.mouse.wheel(0, int(bounds["height"] / 2))
            return False

        def perform(index, scene):
            (probe / f"focus-{index}").touch()
            wait_probe(probe / f"focused-{index}.json", f"scene {index + 1} workspace file")
            expected = page.get_by_text(scene["expected"], exact=True).filter(visible=True)
            if expected.count():
                raise RuntimeError(f"scene {index + 1}: expected text was already visible before the command")
            pointer(env)
            (probe / f"run-{index}").touch()
            for label in scene.get("clicks", []):
                page.get_by_text(label, exact=True).filter(visible=True).click(timeout=15000)
            wait_probe(probe / f"done-{index}.json", command_description(index, scene),
                       while_pending=lambda: reveal_picker_label(scene))
            try:
                expect(expected.first).to_be_in_viewport(timeout=15000)
            except AssertionError as exc:
                raise RuntimeError(f"scene {index + 1}: expected visible text {scene['expected']!r}") from exc

        def finish_command(index, scene):
            done = probe / f"done-{index}.json"
            # A command can await a Quick Pick or Input Box. Keep it open for the
            # recording, then dismiss it and collect the command's actual result.
            if not done.is_file() and picker_contains_expected(scene):
                key(env, "Escape")
            wait_probe(done, command_description(index, scene))

        record_scenes(scenes, env, scratch, output, perform, after_capture=finish_command,
                      pronunciations=script.get("pronunciations"))
        (probe / "finished").touch()


def main(operation):
    for directory in (Path(os.environ["HOME"]), Path(os.environ["XDG_RUNTIME_DIR"])):
        directory.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix="demo-job-") as temp:
        scratch = Path(temp)
        inputs = scratch / "input"
        inputs.mkdir()
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as payload:
            extract_archive(payload, inputs)
        if operation == "prepare-tool":
            prepare_tool(inputs / "artifacts")
        elif operation == "prepare-vsix":
            editor = editor_input(inputs, scratch)
            flags, editor_version, identifier, version = install_vsix(editor, inputs / "artifacts", scratch)
            verify_activation(editor, flags, identifier, version, scratch)
            print(f"Activated {identifier}@{version} in isolated VS Code {editor_version}")
        elif operation in ("walkthrough", "record"):
            workspace = workspace_input(inputs, scratch)
            script = json.loads((inputs / "script.json").read_text())
            output = scratch / "demo.webm"
            # Reserve the engine's stdout for binary video. Child-process logs go to stderr.
            with os.fdopen(os.dup(sys.stdout.fileno()), "wb") as video:
                os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
                if operation == "record":
                    record_extension(inputs, scratch, workspace, script, str(output))
                else:
                    walkthrough(scratch, workspace, script, str(output))
                with output.open("rb") as source:
                    shutil.copyfileobj(source, video)
        else:
            raise ValueError(f"unknown renderer operation: {operation}")


if __name__ == "__main__":
    main(sys.argv[1])
