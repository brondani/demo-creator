"""Offline desktop renderer. The storyboard is data; it never becomes code."""
from contextlib import contextmanager
import json
import math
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


WIDTH, HEIGHT, FPS = 1920, 1080, 30
VIDEO_OPTIONS = ["-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "6", "-row-mt", "1",
                 "-threads", "4", "-lag-in-frames", "0", "-b:v", "0", "-crf", "22", "-g", "60",
                 "-pix_fmt", "yuv420p"]
AUDIO_OPTIONS = ["-c:a", "libopus", "-b:a", "96k", "-ar", "48000", "-ac", "1"]
NARRATION_LEAD = 0.35
NARRATION_TARGET_LUFS = -16.0
NARRATION_PEAK_DB = -2.0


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


def type_text(text, env):
    # Brief pauses at natural breaks keep a path or a search term readable as it appears.
    chunks = re.findall(r".{1,14}?(?:[/_.\- ]|$)|.{1,14}", text, flags=re.DOTALL)
    for index, chunk in enumerate(chunks):
        run(["xdotool", "type", "--clearmodifiers", "--delay", str((49, 64, 42)[index % 3]),
             "--", chunk], env=env)
        if index + 1 < len(chunks):
            time.sleep(0.065)


class DesktopPointer:
    def __init__(self, env, page):
        self.env = env
        self.page = page
        self.position = (round(WIDTH * 0.73), round(HEIGHT * 0.74))
        self.place(*self.position)

    def place(self, x, y):
        run(["xdotool", "mousemove", str(x), str(y)], env=self.env)
        self.position = (x, y)

    def move(self, bounds):
        scale = self.page.evaluate("window.devicePixelRatio")
        x = (max(0, bounds["x"]) + min(WIDTH / scale, bounds["x"] + bounds["width"])) / 2
        y = (max(0, bounds["y"]) + min(HEIGHT / scale, bounds["y"] + bounds["height"])) / 2
        end_x, end_y = round(x * scale), round(y * scale)
        start_x, start_y = self.position
        dx, dy = end_x - start_x, end_y - start_y
        distance = math.hypot(dx, dy)
        if distance < 2:
            return x, y
        duration = min(0.72, 0.20 + distance / 1900)
        steps = math.ceil(duration * 55)
        bend = min(32, distance * 0.1)
        start = time.monotonic()
        for step in range(1, steps + 1):
            fraction = step / steps
            ease = fraction * fraction * (3 - 2 * fraction)
            arc = bend * math.sin(math.pi * ease) / distance
            self.place(round(start_x + dx * ease - dy * arc), round(start_y + dy * ease + dx * arc))
            time.sleep(max(0, start + duration * fraction - time.monotonic()))
        return x, y

    def click(self, target):
        # Playwright resolves and scrolls the target. The click itself comes from X11.
        target.click(trial=True, timeout=15000)
        bounds = target.bounding_box(timeout=1500)
        if not bounds:
            raise RuntimeError("click target disappeared before it could be clicked")
        x, y = self.move(bounds)
        if target.bounding_box(timeout=1500) != bounds or not target.evaluate("""(element, [dx, dy]) => {
            const rect = element.getBoundingClientRect();
            return element.contains(document.elementFromPoint(rect.left + dx, rect.top + dy));
        }""", [x - bounds["x"], y - bounds["y"]]):
            raise RuntimeError("click target moved or was obscured before it could be clicked")
        emphasize(self.page, bounds, click=(x, y))
        time.sleep(0.14)
        run(["xdotool", "click", "1"], env=self.env)
        time.sleep(0.32)


def emphasize(page, bounds, click=None):
    page.evaluate("""({x, y, width, height, click}) => {
        const outline = document.createElement('div');
        outline.setAttribute('aria-hidden', 'true');
        const left = Math.max(2, x - 5);
        const top = Math.max(2, y - 4);
        Object.assign(outline.style, {
            position: 'fixed', pointerEvents: 'none', zIndex: '2147483647', boxSizing: 'border-box',
            left: `${left}px`, top: `${top}px`, width: `${Math.min(innerWidth - left - 2, width + 10)}px`,
            height: `${Math.min(innerHeight - top - 2, height + 8)}px`,
            border: '2px solid #ff4d56', borderRadius: '6px',
            boxShadow: '0 0 0 1px #321217, 0 0 9px #ff4d5680'
        });
        document.documentElement.append(outline);
        outline.animate([{opacity: 1}, {opacity: 1, offset: 0.63}, {opacity: 0}],
                        {duration: 950, easing: 'ease-out'}).finished.then(() => outline.remove());
        if (click) {
            const pulse = outline.cloneNode();
            Object.assign(pulse.style, {
                left: `${click[0] - 20}px`, top: `${click[1] - 20}px`,
                width: '40px', height: '40px', borderRadius: '50%', borderWidth: '4px'
            });
            document.documentElement.append(pulse);
            pulse.animate([{transform: 'scale(.35)'}, {transform: 'scale(1)', offset: .35},
                           {transform: 'scale(1.4)', opacity: 0}], {duration: 650})
                .finished.then(() => pulse.remove());
        }
    }""", {**bounds, "click": click})


def quick_pick(page, pointer, shortcut, query, label=None, *, view=False):
    key(pointer.env, shortcut)
    widget = page.locator(".quick-input-widget").filter(visible=True)
    widget.locator("input:focus").wait_for(timeout=10000)
    type_text(query, pointer.env)
    choices = widget.locator(".quick-input-list .monaco-list-row .label-name").filter(visible=True)
    prefix = r"^(?:.*: )?" if view else "^"
    choice = choices.filter(has_text=re.compile(prefix + re.escape(label) + "$")) if label else choices.first
    choice.wait_for(timeout=10000)
    time.sleep(0.4)
    pointer.click(choice)


def open_file(path, page, pointer, workspace):
    quick_pick(page, pointer, "ctrl+p", path)
    page.wait_for_function("""path => Array.from(document.querySelectorAll(
        '.editor-group-container.active .monaco-editor[data-uri]')).some(editor =>
            editor.getClientRects().length && decodeURIComponent(editor.dataset.uri) === 'file://' + path)
    """, arg=str(workspace / path), timeout=10000)


def action(item, env, page, pointer, workspace):
    open_file(item["path"], page, pointer, workspace)
    focus = page.locator(".editor-group-container.active .tab.active").first
    if item["type"] == "find_text":
        key(env, "ctrl+f")
        time.sleep(0.24)
        type_text(item["text"], env)
        focus = page.locator(".editor-group-container.active .currentFindMatch").first
        focus.wait_for(state="visible", timeout=5000)
    elif item["type"] == "goto_line":
        key(env, "ctrl+g")
        time.sleep(0.24)
        type_text(str(item["line"]), env)
        time.sleep(0.22)
        key(env, "Return")
        focus = page.locator(".editor-group-container.active .view-overlays .current-line").first
    elif item["type"] == "scroll_down":
        editor = page.locator(".editor-group-container.active .monaco-editor").first
        if editor.is_visible() and (bounds := editor.bounding_box()):
            pointer.move(bounds)
        key(env, "Page_Down")
        return
    time.sleep(0.22)
    if focus.is_visible() and (bounds := focus.bounding_box()) and bounds["width"] > 1:
        pointer.move(bounds)
        emphasize(page, bounds)
    if item["type"] == "find_text":
        time.sleep(0.35)
        key(env, "Escape")


def fullscreen_editor(page, env, pid):
    # Match the editor's X11 window by PID and ask Openbox to remove its borders and
    # fill the capture. The workbench then maps CSS pixels to X11 with devicePixelRatio.
    window = None
    for _ in range(50):
        if window is None:
            windows = subprocess.check_output(["wmctrl", "-lp"], env=env, text=True)
            for entry in windows.splitlines():
                window_id, _, owner, _ = entry.split(maxsplit=3)
                if owner == str(pid):
                    window = window_id
                    run(["wmctrl", "-i", "-r", window, "-b", "add,fullscreen"], env=env)
                    run(["wmctrl", "-i", "-a", window], env=env)
                    break
        width, height, scale = page.evaluate("[innerWidth, innerHeight, devicePixelRatio]")
        if window and abs(width * scale - WIDTH) <= 2 and abs(height * scale - HEIGHT) <= 2:
            return
        time.sleep(0.1)
    raise RuntimeError(f"editor did not fill the capture (viewport {width}x{height} at {scale:g}, X11 window {window})")


@contextmanager
def desktop(editor_dir, flags, workspace, scratch, *, editor_env=None):
    from playwright.sync_api import Error, sync_playwright

    env = {**os.environ, "DISPLAY": ":88", "XCURSOR_SIZE": "32"}
    with (scratch / "editor.log").open("w+b") as log:
        xvfb = subprocess.Popen(["Xvfb", env["DISPLAY"], "-screen", "0", f"{WIDTH}x{HEIGHT}x24", "-nolisten", "tcp"],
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
                [str(editor_dir / "code"), *flags, "--disable-gpu", "--disable-dev-shm-usage",
                 "--skip-welcome", "--skip-release-notes", "--new-window",
                 "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=9222", str(workspace)],
                env={**env, **(editor_env or {})}, stdout=log, stderr=log)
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
                        fullscreen_editor(page, env, editor.pid)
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


def configure_probe(scratch, flags, identifier, version, *, recording=False):
    probe = scratch / "recording-probe"
    probe.mkdir()
    shutil.copyfile(Path(__file__).with_name("recording-probe.js"), probe / "probe.js")
    (probe / "package.json").write_text(json.dumps({
        "name": "recording-probe", "publisher": "demo-creator", "version": "0.0.1",
        "engines": {"vscode": "^1.80.0"},
    }))
    (probe / "target.json").write_text(json.dumps({"id": identifier, "version": version, "recording": recording}))
    flags.extend((f"--extensionDevelopmentPath={probe}", f"--extensionTestsPath={probe / 'probe.js'}"))
    return probe


def verify_activation(editor_dir, flags, identifier, version, scratch):
    probe = configure_probe(scratch, flags, identifier, version)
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
        "editor.minimap.enabled": False, "editor.fontSize": 16, "window.zoomLevel": 1,
        "extensions.autoUpdate": False,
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
    product = json.loads((editor / "resources/app/product.json").read_text())
    if product.get("applicationName") != "code" or product.get("nameLong") != "Visual Studio Code":
        raise ValueError("expected Microsoft Visual Studio Code, not an alternative distribution")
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


def narration_filter(wav, duration, env=None):
    # Measure the speech before the lead and hold are added. The single-pass
    # loudnorm output can unexpectedly attenuate clips shorter than three seconds.
    measurement = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(wav), "-vn", "-af",
                       "aformat=channel_layouts=mono,apad=whole_dur=0.5,loudnorm=print_format=json",
                       "-f", "null", "-"], capture_output=True, text=True, env=env)
    stats = re.search(r'\{\s*"input_i".*?\}', measurement.stderr, re.DOTALL)
    if not stats:
        raise RuntimeError(f"could not measure narration loudness in {wav.name}")
    loudness = float(json.loads(stats.group())["input_i"])
    gain = NARRATION_TARGET_LUFS - loudness if math.isfinite(loudness) else 0
    peak = 10 ** (NARRATION_PEAK_DB / 20)
    delay_ms = round(NARRATION_LEAD * 1000)
    return (f"aformat=channel_layouts=mono,volume={gain:.2f}dB,aresample=192000,"
            f"alimiter=limit={peak:.6f}:attack=5:release=50:level=false:latency=true,aresample=48000,"
            f"adelay={delay_ms}:all=1,apad,atrim=duration={duration:.3f}")


def opening_card(scratch, title, caption, pronunciations=None):
    title = " ".join(title.split())
    if not any(character.isalnum() for character in title):
        title = "Demo"
    if len(title) > 104:
        title = f"{title[:103].rstrip()}…"
    (scratch / "opening-title.txt").write_text(textwrap.fill(title, width=30), encoding="utf-8")
    wav = scratch / "opening.wav"
    narration_duration = synthesize_narration(spoken_narration(title, pronunciations), wav)
    duration = max(5, narration_duration + NARRATION_LEAD + 2)
    opening = scratch / "opening.webm"
    filters = (
        "drawbox=x=108:y=142:w=1704:h=796:color=0x14243B:t=fill,"
        "drawbox=x=108:y=142:w=7:h=796:color=0x5EEAD4:t=fill,"
        f"drawtext=font=monospace:text={caption}:fontsize=32:fontcolor=0x5EEAD4:x=185:y=226,"
        "drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf:"
        "textfile=opening-title.txt:expansion=none:fontsize=74:line_spacing=16:"
        "fontcolor=0xF1F5F9:x=180:y=(h-text_h)/2"
    )
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
         "-i", f"color=c=0x0B1526:s={WIDTH}x{HEIGHT}:r={FPS}", "-i", str(wav),
         "-vf", filters, "-af", narration_filter(wav, duration), "-t", f"{duration:.3f}",
         *VIDEO_OPTIONS, *AUDIO_OPTIONS, str(opening)], cwd=scratch)
    return opening


def closing_pullback(raw, scratch):
    frame = scratch / "closing-frame.png"
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-sseof", "-0.4", "-i", str(raw),
         "-vf", "reverse", "-frames:v", "1", "-threads", "1", "-update", "1", str(frame)])
    closing = scratch / "closing.webm"
    frames = 72
    # Pad the still before zooming so the entire desktop pulls back into the frame.
    progress = "min(on/48,1)"
    filters = (f"pad={WIDTH * 5 // 4}:{HEIGHT * 5 // 4}:(ow-iw)/2:(oh-ih)/2:color=0x0B1526,"
               f"zoompan=z='1.25-0.125*(1-cos(PI*{progress}))':x='(iw-iw/zoom)/2':"
               f"y='(ih-ih/zoom)/2':d={frames}:s={WIDTH}x{HEIGHT}:fps={FPS},fade=t=out:s=58:n=13")
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(frame),
         "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-vf", filters, "-t", f"{frames / FPS:.3f}",
         *VIDEO_OPTIONS, *AUDIO_OPTIONS, str(closing)])
    return closing


def record_scenes(scenes, env, scratch, output, perform, opening, after_capture=None, pronunciations=None):
    tmp = scratch / "scenes"
    tmp.mkdir()
    parts = [opening]
    for i, scene in enumerate(scenes):
        wav = tmp / f"{i}.wav"
        narration = spoken_narration(scene["narration"], pronunciations)
        audio_duration = synthesize_narration(narration, wav, env)
        pause_after = scene.get("pauseAfter", 0.9)
        raw = tmp / f"{i}-video.webm"
        progress = tmp / f"{i}-capture.txt"
        ff = subprocess.Popen(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "x11grab",
                               "-draw_mouse", "1", "-framerate", str(FPS), "-video_size", f"{WIDTH}x{HEIGHT}",
                               "-i", env["DISPLAY"], *VIDEO_OPTIONS, "-stats_period", "0.1", "-progress", str(progress),
                               "-an", str(raw)], env=env, stdin=subprocess.PIPE)
        try:
            wait_capture(ff, progress)
            start = time.monotonic()
            time.sleep(0.25)
            perform(i, scene)
            remaining = NARRATION_LEAD + audio_duration + pause_after - (time.monotonic() - start)
            time.sleep(max(1, remaining))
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
        duration = max(length, NARRATION_LEAD + audio_duration + pause_after)
        video_options = ["-c:v", "copy"]
        if duration > length:
            padding = duration - length
            video_options = ["-vf", f"tpad=stop_mode=clone:stop_duration={padding:.3f}", *VIDEO_OPTIONS]
        part = tmp / f"{i}.webm"
        run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(raw), "-i", str(wav),
             "-map", "0:v:0", "-map", "1:a:0", "-af", narration_filter(wav, duration, env),
             *video_options, *AUDIO_OPTIONS, "-t", f"{duration:.3f}", str(part)], env=env)
        parts.append(part)
    parts.append(closing_pullback(raw, scratch))
    listing = tmp / "concat.txt"
    listing.write_text("".join(f"file '{p}'\n" for p in parts))
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0",
         "-i", str(listing), "-c", "copy", output], env=env)


def workspace_file(workspace, value):
    path = (workspace / value).resolve()
    if not path.is_relative_to(workspace) or not path.is_file():
        raise ValueError(f"not a file in the isolated workspace: {value}")
    return path


def walkthrough(inputs, scratch, workspace, script, output):
    editor = editor_input(inputs, scratch)
    scenes = script["scenes"]
    for scene in scenes:
        if scene["action"]["type"] not in ("open_file", "find_text", "goto_line", "scroll_down"):
            raise ValueError("unsupported source walkthrough action")
        workspace_file(workspace, scene["action"]["path"])
    write_settings(scratch)
    opening = opening_card(scratch, script.get("title") or "Source changes", "SOURCE WALKTHROUGH")
    flags = ["--no-sandbox", "--disable-updates", "--disable-extensions",
             f"--user-data-dir={scratch / 'profile'}", f"--extensions-dir={scratch / 'extensions'}"]
    with desktop(editor, flags, workspace, scratch) as (env, page):
        pointer = DesktopPointer(env, page)
        record_scenes(scenes, env, scratch, output,
                      lambda _, scene: action(scene["action"], env, page, pointer, workspace), opening)


def wait_probe(path, description, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.is_file():
            response = json.loads(path.read_text(encoding="utf-8"))
            if not response["ok"]:
                raise RuntimeError(f"{description}: {response['error']}")
            return response
        time.sleep(0.1)
    raise RuntimeError(f"{description}: no response from the VS Code extension host")


def recording_commands(manifest):
    def localized(value):
        return value["value"] if isinstance(value, dict) else value

    contributes = manifest.get("contributes") or {}
    commands = contributes.get("commands") or []
    commands = [commands] if isinstance(commands, dict) else commands
    allowed = {entry["command"]: ": ".join(map(localized, filter(None, (entry.get("category"), entry["title"]))))
               for entry in commands}
    for location, containers in (contributes.get("viewsContainers") or {}).items():
        verb = "Toggle" if location == "panel" else "Show"
        allowed.update({f"workbench.view.extension.{entry['id']}": f"View: {verb} {entry['title']}" for entry in containers})
    for views in (contributes.get("views") or {}).values():
        allowed.update({f"{entry['id']}.focus": f"Focus on {entry['name']} View" for entry in views})
    return allowed


def recording_profile(manifest, script, inputs, scratch):
    configuration = (manifest.get("contributes") or {}).get("configuration") or []
    sections = [configuration] if isinstance(configuration, dict) else configuration
    declared = {name for section in sections for name in section.get("properties", {})}
    settings = script.get("settings", {})
    requested = set(settings) | {step["setting"] for scene in script["scenes"]
                                 for step in scene.get("actions", []) if "setting" in step}
    path = scratch / "profile/User/settings.json"
    defaults = json.loads(path.read_text())
    unsupported = requested - declared | requested.intersection(defaults)
    if unsupported:
        raise ValueError(f"expected settings contributed by the extension: {sorted(unsupported)}")
    path.write_text(json.dumps({**defaults, **settings}))
    if "fixtureRoot" not in script:
        return {}
    fixture = inputs / "fixture"
    for entry in fixture.rglob("*"):
        entry.chmod(0o555 if entry.is_dir() else 0o444)
    fixture.chmod(0o555)
    return {script["fixtureRoot"]: str(fixture)}


def ui_target(scope, target):
    kind, name = next(iter(target.items()))
    if kind == "button":
        match = scope.get_by_role("button", name=name, exact=True)
    else:
        locate = {"title": scope.get_by_title, "label": scope.get_by_label,
                  "text": scope.get_by_text, "placeholder": scope.get_by_placeholder}
        match = locate[kind](name, exact=True)
    return match.filter(visible=True)


def webview_frame(page, anchor):
    from playwright.sync_api import Error

    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        matches = []
        for frame in page.frames:
            if frame == page.main_frame or frame.is_detached():
                continue
            try:
                if ui_target(frame, anchor).count() and frame.frame_element().is_visible():
                    matches.append(frame)
            except Error:
                if not frame.is_detached():
                    raise
        if len(matches) > 1:
            raise RuntimeError(f"multiple visible webviews match {anchor}")
        if matches:
            return matches[0]
        page.wait_for_timeout(150)
    raise RuntimeError(f"no visible webview matches {anchor}")


def show_setting(page, pointer, name, value):
    from playwright.sync_api import expect

    key(pointer.env, "ctrl+comma")
    settings = page.locator(".settings-editor").filter(visible=True)
    settings.wait_for(timeout=10000)
    key(pointer.env, "ctrl+f", "ctrl+a")
    type_text(f"@id:{name}", pointer.env)
    row = settings.locator(f'[data-key="{name}"]').filter(visible=True)
    row.wait_for(timeout=10000)
    page.wait_for_timeout(600)
    if type(value) is bool:
        toggle = row.get_by_role("checkbox")
        if toggle.get_attribute("aria-checked") != str(value).lower():
            pointer.click(toggle)
        expect(toggle).to_have_attribute("aria-checked", str(value).lower())
    else:
        field = row.locator("input").filter(visible=True)
        pointer.click(field)
        key(pointer.env, "ctrl+a")
        type_text(str(value), pointer.env)
        key(pointer.env, "Tab")
        expect(field).to_have_value(str(value))
    page.wait_for_timeout(1100)
    key(pointer.env, "ctrl+w")
    settings.wait_for(state="hidden", timeout=10000)


def select_option(target, pointer, label):
    options = target.evaluate("""select => Array.from(select.options)
        .filter(option => !option.matches(':disabled') && !option.hidden && getComputedStyle(option).display !== 'none')
        .map(option => option.label)""")
    if options.count(label) != 1:
        raise ValueError(f"expected one enabled option named {label!r}, found {options}")
    pointer.click(target)
    time.sleep(0.65)
    key(pointer.env, "Home")
    for _ in range(options.index(label)):
        time.sleep(0.18)
        key(pointer.env, "Down")
    time.sleep(0.55)
    key(pointer.env, "Return")


def perform_actions(page, pointer, scene, index):
    from playwright.sync_api import expect

    for number, step in enumerate(scene["actions"], 1):
        try:
            if "setting" in step:
                show_setting(page, pointer, step["setting"], step["value"])
                continue
            if "escape" in step:
                key(pointer.env, "Escape")
                page.wait_for_timeout(300)
                continue
            scope = webview_frame(page, scene["webview"]) if "webview" in scene else page
            operation = next(name for name in ("click", "fill", "select", "expect") if name in step)
            target = ui_target(scope, step[operation])
            if operation == "expect":
                if step.get("hidden"):
                    expect(target).to_have_count(0, timeout=15000)
                    continue
                expect(target).to_be_in_viewport(timeout=15000)
                if "text" in step:
                    expect(target).to_have_text(step["text"], timeout=15000)
                if "options" in step:
                    expect(target.locator("option:not([hidden])")).to_have_text(step["options"], timeout=15000)
                bounds = target.bounding_box(timeout=1500)
                if bounds:
                    pointer.move(bounds)
                    emphasize(page, bounds)
            elif operation == "select":
                select_option(target, pointer, step["value"])
            else:
                pointer.click(target)
                if operation == "fill":
                    key(pointer.env, "ctrl+a")
                    type_text(step["value"], pointer.env)
                    expect(target).to_have_value(step["value"], timeout=10000)
        except Exception as exc:
            raise RuntimeError(f"scene {index + 1}, action {number} {step}: {exc}") from exc


def record_extension(inputs, scratch, workspace, script, output):
    from playwright.sync_api import expect

    editor = editor_input(inputs, scratch)
    artifacts = inputs / "artifacts"
    flags, editor_version, identifier, version = install_vsix(editor, artifacts, scratch)
    with zipfile.ZipFile(artifacts / "primary.vsix") as archive:
        manifest = json.loads(archive.read("extension/package.json"))
    editor_env = recording_profile(manifest, script, inputs, scratch)
    scenes = script["scenes"]
    for scene in scenes:
        if "file" in scene:
            workspace_file(workspace, scene["file"])

    probe = configure_probe(scratch, flags, identifier, version, recording=True)
    pronunciations = script.get("pronunciations")
    display_name = manifest.get("displayName")
    if not isinstance(display_name, str) or not display_name.strip():
        display_name = manifest["name"]
    opening = opening_card(scratch, script.get("title") or display_name, "VS CODE EXTENSION DEMO", pronunciations)
    print(f"Recording {identifier}@{version} in Microsoft VS Code {editor_version}", flush=True)
    with desktop(editor, flags, workspace, scratch, editor_env=editor_env) as (env, page):
        ready = wait_probe(probe / "ready.json", f"activation of {identifier}@{version}", timeout=90)
        declared = recording_commands(ready["manifest"])
        for scene in scenes:
            if "command" in scene and scene["command"] not in declared:
                raise ValueError(f"{identifier} does not contribute command or view {scene['command']}")
        pointer = DesktopPointer(env, page)
        quick_input = page.locator(".quick-input-widget").filter(visible=True)
        quick_list = quick_input.locator(".quick-input-list").filter(visible=True)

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
                    pointer.move(bounds)
                    run(["xdotool", "click", "5"], env=env)
            return False

        def perform(index, scene):
            if "file" in scene:
                open_file(scene["file"], page, pointer, workspace)
            if "expected" in scene:
                expected = page.get_by_text(scene["expected"], exact=True).filter(visible=True)
                if expected.count():
                    raise RuntimeError(f"scene {index + 1}: expected text was already visible before the command")
            if "command" in scene:
                label = declared[scene["command"]]
                quick_pick(page, pointer, "ctrl+shift+p", label.rstrip(".\u2026"), label,
                           view=scene["command"].endswith(".focus"))
            if "actions" in scene:
                perform_actions(page, pointer, scene, index)
                return
            if entry := scene.get("input"):
                field = quick_input.locator("input[type=text], input:not([type])").filter(visible=True).first
                pointer.click(field)
                key(env, "ctrl+a")
                type_text(entry["text"], env)
                time.sleep(0.35)
                if entry.get("submit"):
                    key(env, "Return")
            for label in scene.get("clicks", []):
                pointer.click(page.get_by_text(label, exact=True).filter(visible=True))
            deadline = time.monotonic() + 10
            while quick_list.count() and time.monotonic() < deadline and not reveal_picker_label(scene):
                time.sleep(0.15)
            try:
                expect(expected.first).to_be_in_viewport(timeout=15000)
            except AssertionError as exc:
                raise RuntimeError(f"scene {index + 1}: expected visible text {scene['expected']!r}") from exc
            if bounds := expected.first.bounding_box(timeout=1500):
                pointer.move(bounds)
                emphasize(page, bounds)

        def finish_command(index, scene):
            if "expected" in scene and picker_contains_expected(scene):
                key(env, "Escape")

        record_scenes(scenes, env, scratch, output, perform, opening, after_capture=finish_command,
                      pronunciations=pronunciations)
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
                    walkthrough(inputs, scratch, workspace, script, str(output))
                with output.open("rb") as source:
                    shutil.copyfileobj(source, video)
        else:
            raise ValueError(f"unknown renderer operation: {operation}")


if __name__ == "__main__":
    main(sys.argv[1])
