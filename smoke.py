#!/usr/bin/env python3
"""Small end-to-end fixture; planning uses a deterministic Codex stub."""
import argparse
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tarfile
import tempfile
import zipfile

def cmd(args, **kw):
    result = subprocess.run(args, text=True, capture_output=True, **kw)
    if result.returncode:
        raise RuntimeError(f"{' '.join(map(str, args))}: {result.stderr.strip()}")
    return result


def fixture_vsix(vsix):
    with zipfile.ZipFile(vsix, "w") as archive:
        archive.writestr("[Content_Types].xml", """\
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="json" ContentType="application/json"/>
  <Default Extension="js" ContentType="application/javascript"/>
  <Default Extension="vsixmanifest" ContentType="text/xml"/>
</Types>""")
        archive.writestr("extension.vsixmanifest", """\
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">
  <Metadata><Identity Id="fixture" Version="1.2.3" Publisher="demotest"/>
  <DisplayName>Demo fixture</DisplayName><Description xml:space="preserve">Smoke test.</Description></Metadata>
  <Installation><InstallationTarget Id="Microsoft.VisualStudio.Code"/></Installation>
  <Assets><Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true"/></Assets>
</PackageManifest>""")
        archive.writestr("extension/package.json", json.dumps({
            "publisher": "demotest", "name": "fixture", "version": "1.2.3",
            "engines": {"vscode": "^1.109.0"}, "main": "./main.js",
            "contributes": {
                "commands": [{"command": "demotest.showGreeting", "title": "Show Greeting"},
                             {"command": "demotest.open", "title": "Show History"}],
                "configuration": {"title": "Demo fixture", "properties": {
                    "demotest.enabled": {"type": "boolean", "default": False, "description": "Enable history."},
                    "demotest.limit": {"type": "number", "default": 10, "description": "History limit."},
                }},
            },
        }))
        archive.writestr("extension/main.js", """
const vscode = require('vscode');
exports.activate = context => {
    context.subscriptions.push(vscode.commands.registerCommand('demotest.open', () => {
        const config = vscode.workspace.getConfiguration('demotest');
        if (!config.get('enabled')) throw new Error('Missing initial setting');
        const name = require('fs').readFileSync(process.env.DEMO_DATA_ROOT + '/name.txt', 'utf8').trim();
        const panel = vscode.window.createWebviewPanel('demo', 'History', vscode.ViewColumn.One,
            {enableScripts: true, retainContextWhenHidden: true});
        panel.webview.html = `<h2>Recent targets</h2>
            <input placeholder="Search"><select aria-label="History"><option>First</option><option>${name}</option></select>
            <button>Apply</button><p>Waiting</p><output></output>
            <script>
            document.querySelector('button').onclick = () => {
                document.querySelector('p').textContent = document.querySelector('input').value + ': ' + document.querySelector('select').value;
                vscode.postMessage('check');
            };
            const vscode = acquireVsCodeApi();
            window.onmessage = event => document.querySelector('output').textContent = event.data;
            </script>`;
        panel.webview.onDidReceiveMessage(() => {
            const config = vscode.workspace.getConfiguration('demotest');
            void panel.webview.postMessage(`Enabled: ${config.get('enabled')}, limit: ${config.get('limit')}`);
        });
    }));
    context.subscriptions.push(vscode.commands.registerCommand('demotest.showGreeting', async () => {
        const choice = await vscode.window.showQuickPick(['Show the committed greeting']);
        if (choice) {
            const editor = vscode.window.activeTextEditor;
            const greeting = editor.document.getText().trim();
            void vscode.window.showInformationMessage('The demo fixture worked for ' + greeting + '.');
        }
    }));
};
""")


def smoke_artifact(demo, root, repo, vscode):
    tool = root / "version-tool"
    tool.write_bytes(b'#!/bin/sh\n[ "$1" = --version ] && printf "fixture-tool 1.2.3\\n"\n')
    result = cmd([str(demo), "prepare", "--kind", "tool", "--source", str(tool)])
    assert "Tool version check: fixture-tool 1.2.3" in result.stdout, result.stdout

    vsix = root / "fixture.vsix"
    fixture_vsix(vsix)
    args = ["--vscode", str(vscode.resolve()), "--source", str(vsix)] if vscode else ["--source", str(vsix)]
    result = cmd([str(demo), "prepare", *args])
    assert "Activated demotest.fixture@1.2.3 in isolated VS Code " in result.stdout, result.stdout
    storyboard = root / "record.json"
    fixture = root / "offline-data"
    fixture.mkdir()
    (fixture / "name.txt").write_text("Second")
    args.extend(["--fixture", "DEMO_DATA_ROOT", str(fixture)])
    storyboard.write_text(json.dumps({"version": 1, "title": "Demo", "settings": {"demotest.enabled": True}, "scenes": [{
        "file": "greeting.txt", "command": "demotest.showGreeting",
        "narration": "The extension first offers to show the greeting.",
        "expected": "Show the committed greeting",
    }, {
        "file": "greeting.txt", "command": "demotest.showGreeting",
        "input": {"text": "committed"},
        "clicks": ["Show the committed greeting"],
        "narration": "The extension reads the committed text and displays the greeting.",
        "expected": "The demo fixture worked for the committed workspace.",
    }, {
        "command": "demotest.open", "webview": {"text": "Recent targets"},
        "narration": "The webview lists two targets. Choose the second one from the offline fixture.",
        "actions": [{"fill": {"placeholder": "Search"}, "value": "Board"},
                    {"expect": {"label": "History"}, "options": ["First", "Second"]},
                    {"select": {"label": "History"}, "value": "Second"},
                    {"click": {"button": "Apply"}}, {"expect": {"text": "Waiting"}, "hidden": True},
                    {"expect": {"text": "Board: Second"}}],
    }, {
        "webview": {"text": "Recent targets"},
        "narration": "Change the history settings, then check the same panel again.",
        "actions": [{"setting": "demotest.limit", "value": 2}, {"setting": "demotest.enabled", "value": False},
                    {"click": {"button": "Apply"}}, {"expect": {"text": "Board: Second"}},
                    {"expect": {"text": "Enabled: false, limit: 2"}}],
    }]}))
    (repo / "demo-fixture" / "greeting.txt").write_text("THE LIVE CHECKOUT MUST NOT BE USED")
    output = root / "record.webm"
    cmd([str(demo), "record", *args, "--script", str(storyboard), "--workspace", "demo-fixture",
         "--out", str(output)], cwd=repo)
    video = output.read_bytes()
    assert video.startswith(b"\x1a\x45\xdf\xa3")
    bad = json.loads(storyboard.read_text())
    bad["scenes"] = bad["scenes"][:2]
    bad["scenes"][-1]["expected"] = "A result that the extension never displays"
    storyboard.write_text(json.dumps(bad))
    rejected = subprocess.run([str(demo), "record", *args, "--script", str(storyboard), "--workspace", "demo-fixture",
                               "--out", str(output)], cwd=repo, capture_output=True, text=True)
    assert rejected.returncode and "expected visible text" in rejected.stderr, rejected.stderr
    assert output.read_bytes() == video, "failed recording replaced a successful video"
    print("PASS: Quick Pick, committed workspace, offline fixture, webview continuation and settings")
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cli", type=Path, default=Path(__file__).resolve().with_name("demo"))
    parser.add_argument("--plan-only", action="store_true", help="skip container and media checks")
    parser.add_argument("--vscode", type=Path, help="reuse this Linux x64 VS Code archive for both recording modes")
    args = parser.parse_args()
    demo = args.cli.resolve()
    cli = runpy.run_path(str(demo))
    image = cli["IMAGE"]
    with tempfile.TemporaryDirectory(prefix="demo-smoke-") as tmp:
        root = Path(tmp)
        repo = root / "fixture"
        repo.mkdir()
        cmd(["git", "init", "-q", str(repo)])
        for name, value in (("user.name", "Smoke"), ("user.email", "smoke@example.invalid")):
            cmd(["git", "-C", str(repo), "config", name, value])
        source = repo / "hello.py"
        source.write_text("def greeting():\n    return 'hello'\n")
        (repo / "link.py").symlink_to("hello.py")
        (repo / "demo-fixture").mkdir()
        (repo / "demo-fixture" / "greeting.txt").write_text("the committed workspace\n")
        cmd(["git", "-C", str(repo), "add", "-A"])
        cmd(["git", "-C", str(repo), "commit", "-qm", "initial"])
        source.write_text("def greeting():\n    return 'hello from the revised function'\n")
        cmd(["git", "-C", str(repo), "commit", "-qam", "revise greeting"])
        stub_dir = root / "bin"
        stub_dir.mkdir()
        stub = stub_dir / "codex"
        stub.write_text("""#!/usr/bin/env python3
import json,sys
args=sys.argv
out=args[args.index('--output-last-message')+1]
prompt=sys.stdin.read()
action=({'type':'find_text','path':'hello.py','text':'hello from the revised function'}
        if 'hello from the revised function' in prompt else {'type':'open_file','path':'hello.py'})
data={'scenes':[{'kind':'source_walkthrough','narration':'The greeting function now returns the revised text.',
 'evidence':{'path':'hello.py','symbol':'greeting'},
 'action':action,
 'expected':'The revised greeting string is visible in the editor.'}]}
open(out,'w').write(json.dumps(data))
""")
        stub.chmod(0o755)
        env = os.environ.copy()
        env["PATH"] = f"{stub_dir}:{env['PATH']}"
        draft = root / "draft.json"
        cmd([str(demo), "plan", "--commit", "HEAD", "--out", str(draft)], cwd=repo, env=env)
        data = json.loads(draft.read_text())
        assert data["version"] == 1 and len(data["scenes"]) == 1
        assert not list(root.glob("*.webm")), "planning unexpectedly rendered a video"
        root_draft = root / "root.json"
        cmd([str(demo), "plan", "--commit", "HEAD^", "--out", str(root_draft)], cwd=repo, env=env)
        root_data = json.loads(root_draft.read_text())
        assert root_data["revision"]["kind"] == "commit"
        assert root_data["revision"]["base"] != root_data["revision"]["head"]
        pr_draft = root / "pr.json"
        cmd([str(demo), "plan", "--base", "HEAD^", "--head", "HEAD", "--out", str(pr_draft)], cwd=repo, env=env)
        pr_data = json.loads(pr_draft.read_text())
        assert pr_data["revision"]["kind"] == "pr"
        assert pr_data["revision"]["base"] == root_data["revision"]["head"]
        source.write_text("UNCOMMITTED LIVE CHECKOUT CONTENT\n")
        isolated = root / "isolated.tar"
        previous = Path.cwd()
        try:
            os.chdir(repo)
            cli["export_tree"](data["revision"]["head"], isolated)
        finally:
            os.chdir(previous)
        with tarfile.open(isolated) as archive:
            content = archive.extractfile("hello.py").read()
            assert b"revised function" in content and b"UNCOMMITTED" not in content
            assert archive.getmember("link.py").issym()
        edited = ("The reviewer changed this exact spoken line for the smoke test. "
                  "This longer narration describes the revised greeting text, and the video must stay visible "
                  "until the final spoken word finishes.")
        data["scenes"][0]["narration"] = edited
        draft.write_text(json.dumps(data))
        invalid = root / "invalid.json"
        bad_data = json.loads(draft.read_text())
        bad_data["scenes"][0]["action"]["type"] = "shell"
        invalid.write_text(json.dumps(bad_data))
        rejected = subprocess.run([str(demo), "render", "--script", str(invalid), "--out", str(root / "bad.webm")],
                                  cwd=repo, capture_output=True, text=True)
        assert rejected.returncode != 0 and "invalid editor action" in rejected.stderr
        print("PASS: plan produced a valid draft and stopped before rendering")
        if args.plan_only:
            return 0
        engine = cli["container_engine"]()
        output = root / "demo.webm"
        editor = ["--vscode", str(args.vscode.resolve())] if args.vscode else []
        cmd([str(demo), "render", *editor, "--script", str(draft), "--out", str(output)], cwd=repo)
        behavior = smoke_artifact(demo, root, repo, args.vscode)
        # Analyze both videos inside the same image without mounting host paths.
        container = [engine, "run", "--rm", "--pull=never", "--network=none", "--platform=linux/amd64"]
        def media(*options, binary=False, video=output):
            with video.open("rb") as source:
                return subprocess.run([*container, "-i", image, *options], stdin=source,
                                      check=True, capture_output=True, text=not binary)
        for video in (output, behavior):
            mask = media("ffmpeg", "-v", "error", "-i", "-", "-ss", "5", "-t", "8", "-vf",
                         "fps=10,crop=1000:400:460:0,format=rgba,colorkey=0xff4d56:0.18:0,alphaextract",
                         "-f", "rawvideo", "-", binary=True, video=video).stdout
            red = [mask[start:start + 400000].count(0) for start in range(0, len(mask), 400000)]
            assert sum(count > 100 for count in red) >= 2 and min(red) < 100, f"missing red click cue: {video}"
            info = json.loads(media("ffprobe", "-v", "error", "-show_streams", "-of", "json", "-",
                                    video=video).stdout)
            streams = {stream["codec_type"]: stream for stream in info["streams"]}
            video_stream, audio_stream = streams["video"], streams["audio"]
            assert (video_stream["codec_name"], video_stream["width"], video_stream["height"],
                    video_stream["r_frame_rate"]) == ("vp9", 1920, 1080, "30/1"), video_stream
            assert (audio_stream["codec_name"], audio_stream["sample_rate"]) == ("opus", "48000"), audio_stream
        pcm = media("ffmpeg", "-v", "error", "-i", "-", "-vn", "-f", "s16le", "-ac", "1", "-", binary=True).stdout
        assert any(pcm[i:i+2] != b"\0\0" for i in range(0, len(pcm), 2)), "audio is silent"

        def narration_loudness(start, end):
            filters = f"atrim=start={start}:end={end},asetpts=PTS-STARTPTS,loudnorm=print_format=json"
            measured = media("ffmpeg", "-hide_banner", "-nostats", "-i", "-", "-vn", "-af",
                             filters, "-f", "null", "-", video=behavior).stderr
            return float(json.loads(re.search(r'\{\s*"input_i".*?\}', measured, re.DOTALL).group())["input_i"])

        title_loudness, scene_loudness = narration_loudness(0, 5), narration_loudness(5, 9.5)
        assert abs(title_loudness + 16) < 2 and abs(title_loudness - scene_loudness) < 2, (
            f"short title at {title_loudness:.1f} LUFS differs from scene narration at {scene_loudness:.1f} LUFS"
        )
        def sample_frame(at, video=output):
            return media("ffmpeg", "-v", "error", "-i", "-", "-ss", at, "-frames:v", "1",
                         "-vf", "scale=160:90,format=gray", "-f", "rawvideo", "-", binary=True, video=video).stdout
        first_frame = sample_frame("0.2")
        last_title_frame = sample_frame("4.8")
        assert len(first_frame) == len(last_title_frame) == 160 * 90
        average_change = sum(abs(a - b) for a, b in zip(first_frame, last_title_frame)) / len(first_frame)
        assert average_change < 1, "title card did not hold"
        frames = media("ffmpeg", "-v", "error", "-i", "-", "-ss", "5", "-t", "6",
                       "-vf", "scale=480:270,format=gray", "-f", "rawvideo", "-", binary=True).stdout
        frame_size = 480 * 270
        images = [frames[i:i+frame_size] for i in range(0, len(frames), frame_size) if len(frames[i:i+frame_size]) == frame_size]
        assert len(images) >= 3 and len(set(images)) >= 3, "cursor motion was not visible in recorded frames"
        # The manually edited narration must determine scene duration.
        duration_args = ["-v", "error", "-show_entries", "format=duration",
                         "-of", "default=noprint_wrappers=1:nokey=1"]
        expected_duration = float(cmd([*container, "-w", "/opt/demo", image, "python3", "-c",
            "from pathlib import Path; import sys; from renderer import synthesize_narration; "
            "print(synthesize_narration(sys.argv[1], Path('/tmp/edited.wav')))", edited]).stdout)
        duration = float(media("ffprobe", *duration_args, "-").stdout)
        behavior_duration = float(media("ffprobe", *duration_args, "-", video=behavior).stdout)
        end_frame = sample_frame(str(behavior_duration - 0.06), behavior)
        assert len(end_frame) == 160 * 90 and sum(end_frame) / len(end_frame) < 14, "ending did not fade out"
        leftovers = cmd([engine, "ps", "-aq", "--filter", "label=org.demo-creator.temporary=true"]).stdout
        assert not leftovers.strip(), f"temporary demo job containers remain: {leftovers}"
        # Pocket TTS samples its output, so a second synthesis can vary in duration.
        assert duration >= 0.9 * expected_duration, "reviewed narration appears to have been cut off"
        print(f"PASS: 1080p30 capture, title at {title_loudness:.1f} LUFS and scene at {scene_loudness:.1f} LUFS, closing fade")
    return 0


if __name__ == "__main__":
    sys.exit(main())
