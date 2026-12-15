# Demo Creator

Make a narrated WebM on a private Linux desktop. Choose the workflow that matches what you want to show:

| Goal | Commands | What is verified |
| --- | --- | --- |
| Show a VS Code extension in action | `demo prepare` (optional), then `demo record` | The selected VSIX activates in Microsoft VS Code and the expected workbench text appears after each command. |
| Explain a Git change | `demo plan`, review the JSON, then `demo render` | The evidence exists in the pinned revision and Microsoft VS Code opens the requested source file. This does not test runtime behavior. |

**Demonstrate, don't simulate.** Both workflows capture a real Microsoft Visual Studio Code window. The recorder types into Quick Open and the Command Palette, moves the desktop pointer to the result and clicks it with a red pulse. The extension API handles activation and metadata, never a demonstrated command. There is no mock editor or fallback distribution.

Only `plan --out` calls Codex. Review both the diff you send and the proposed narration. Rendering and recording use local speech synthesis, not a model service.

Both modes produce 1920 × 1080 video at 30 fps with Opus narration. The renderer measures the spoken title and each scene separately, targets −16 LUFS for each, and limits peaks before adding the pauses. Recordings open with a spoken title and close by pulling back from the final screen before fading out. The cursor moves to visible targets, brief red outlines mark clicks and results, and typed text appears at a readable pace.

## Start on Linux, macOS, or Windows

Install Git and Python 3.10 or later. Use rootless Podman or Docker on Linux. On macOS and Windows, start Docker Desktop in Linux container mode. Run the CLI from your usual terminal. The renderer and all VSIX binaries run as Linux amd64. On Apple Silicon, use Docker Desktop's Apple Virtualization framework with Rosetta for amd64 containers. [Docker Desktop settings](https://docs.docker.com/desktop/settings-and-maintenance/settings/)

The renderer's Pocket TTS binary requires AVX2 in the Linux container. It generates English narration on the CPU using the bundled Alba preset. The model, tokenizer, and voice are fetched when the renderer image is built. The recording container runs offline. The host still needs network access for any inputs not supplied locally, including the default VS Code download.

### Install a release

1. Download `demo-creator-0.0.1.tar.gz` and `SHA256SUMS` from [v0.0.1](https://github.com/brondani/demo-creator/releases/tag/v0.0.1). Compare the archive's hash with its entry using `shasum -a 256` or PowerShell's `Get-FileHash -Algorithm SHA256`.
2. Run `tar -xzf demo-creator-0.0.1.tar.gz`, then `cd demo-creator-0.0.1`.
3. Run `./demo install` or `.\demo.cmd install`. Add `~/.local/bin` on Linux/macOS or `%LOCALAPPDATA%\demo-creator\bin` on Windows to your PATH. Alternatively, use the extracted launcher directly.
4. Run `demo setup` to pull and check the pinned renderer and cache Microsoft VS Code for both workflows.

### Build from source instead

Clone this repository, then build the renderer from the checkout.

```sh
git clone https://github.com/brondani/demo-creator.git
cd demo-creator
```

On Linux and macOS:

```sh
# On Linux with rootless Podman, use podman for the build and omit the export.
export DEMO_ENGINE=docker
docker build --platform linux/amd64 -t localhost/demo-creator:2 -f Containerfile .
./demo setup
```

In Windows PowerShell, with Docker Desktop running:

```powershell
docker build --platform linux/amd64 -t localhost/demo-creator:2 -f Containerfile .
.\demo.cmd setup
```

For the remaining examples, replace `demo` with the absolute path to the checkout's `demo` (Windows: `demo.cmd`) when using a source build. Run Git-based commands in the repository you want to demonstrate, not the Demo Creator checkout.

On Linux, `demo` selects Podman when installed. Set `DEMO_ENGINE=docker` to choose Docker. Run `demo preflight` if you need to check the engine before building. The Docker job runs as a non-root user even when the Docker daemon is system-managed. Linux container execution is covered by CI. macOS and Windows CI cover the host package and launcher.

If Docker reports access denied, run `docker info --format '{{.OSType}}'` in your ordinary terminal. If it prints `linux` there but fails in an agent session, run the recording from that terminal or a Linux CI runner with engine access. Rebuilding the image won't fix host permissions. If both fail, check Docker Desktop is running, the active context is correct and Linux containers are selected. Don't expose the daemon socket to the renderer. Run `demo setup` to fetch a missing released image.

## Record a PR or nightly build

Create a reviewed scenario JSON. Use command or view IDs from the primary extension's `package.json` and the exact visible labels and result for your scenario. This example assumes the extension exposes `example.showSummary` and reads the active file.

```json
{
  "version": 1,
  "title": "Summarize an active file",
  "scenes": [
    {
      "file": "sample.txt",
      "command": "example.showSummary",
      "clicks": ["Summarize"],
      "expected": "Summary ready",
      "narration": "Choose Summarize to generate the summary for the active file."
    }
  ]
}
```

A basic scene runs one command with no arguments. Use a contributed command ID, `workbench.view.extension.<container-id>` to open a contributed view container, or `<view-id>.focus` to focus a contributed view. A scene can open a workspace file first and click up to five uniquely visible text labels in order. The recorder requires the expected text to become visible in the VS Code workbench after the command. Use one to six scenes. Choose distinct results when consecutive scenes keep previous text on screen. Workbench notifications, Quick Picks, and dialogs work with these actions. For webviews use the action format below. Terminals, custom canvases and native file pickers are not supported.

The opening title defaults to the extension's display name. Set the optional `title` to a single line of up to 104 characters to describe the task. If the command opens a VS Code Quick Pick or Input Box, add `"input": {"text": "summary"}` to type into it before the scene's clicks. Add `"submit": true` inside `input` to press Enter after typing. Use fixture text because it appears on screen.

Set `pauseAfter` on a scene to hold its view for up to 15 seconds after the narration. A top-level `pronunciations` object maps case-sensitive whole words to spoken spellings, for example `{"CMSIS": "see am sees"}`. The renderer applies these spellings when synthesizing narration.

From the target repository, after checking out the commit:

```sh
# Local nightly VSIX or a direct HTTPS URL to the VSIX.
demo record --source /path/to/nightly-linux-x64.vsix --workspace demo-fixture --script scenario.json --out demo.webm

# GitHub Actions artifact ID, not the workflow run ID.
gh api repos/OWNER/REPO/actions/runs/RUN_ID/artifacts --jq '.artifacts[] | [.id,.name] | @tsv'
demo record --pr-artifact OWNER/REPO ARTIFACT_ID --workspace demo-fixture --script scenario.json --out demo.webm
```

Use `--workspace .` to export the whole tracked tree or omit it for an empty workspace. The CLI exports the workspace from `HEAD` or `--commit REV`; scene file paths are relative to that exported directory. For Actions artifacts, authenticate `gh` with Actions read access. The CLI checks that the artifact's workflow head matches the selected commit. Set the producing workflow's checkout to the same revision so the built content matches. A ZIP with multiple VSIX entries requires `--member PATH/TO/FILE.vsix`. For a file or URL, `--sha256` verifies the selected bytes against a digest you supply.

### Editor and artifact inputs

`demo setup` or first use downloads Microsoft VS Code 1.109.5 for Linux x64 into `~/.cache/demo-creator`. The launcher checks the pinned SHA-256 before caching the download and again on every reuse. If verification fails, remove the named corrupt entry and rerun setup. Profiles and extension state are never cached. The editor is not in the public image.

Use commands with a unique, visible Command Palette label in the current context. The recorder checks the requested UI result, not a command's return value. An explicitly supplied VSIX for a demo needs no second trust prompt. Confirm independently discovered inputs and resolve ambiguity first; stop on identity or digest mismatches. Review and approve the storyboard separately.

For offline use or a different version, pass `--vscode /path/to/VSCode-linux-x64.tar.gz` or a complete extracted Microsoft VS Code Linux x64 directory to **each** of `setup`, `prepare` (VSIX), `record` and `render` that you run. This bypasses the default download; verify your own distribution. Setup does not remember overrides. Pass required companion VSIX files with repeatable `--dependency FILE_OR_URL`. The target build must work offline with its supplied dependencies and fixture. To check activation or a self-contained Linux tool before recording, use `demo prepare --source FILE_OR_URL` or `demo prepare --kind tool --source FILE_OR_URL`.

The CLI acquires inputs on the host, then streams them into an offline, non-root container with a read-only root filesystem and disposable scratch space. It sends no host mounts, credentials, Docker socket, display, or hardware into the job. Run builds you trust. Each job removes its container and staging files on completion or handled interruption. The renderer image stays cached, and the WebM is published only on success. If the host or daemon was hard-stopped, inspect leftovers with `docker ps -a --filter label=org.demo-creator.temporary=true` and remove the stopped job by name when the daemon is available. The same commands work with Podman.

### Webviews and multi-step recordings

Use `actions` instead of `clicks`, `input` and `expected` for a multi-step scene. The first scene needs a command. Later action scenes can omit it to continue in the same window. Commands must finish by the end of their scene. This example uses the test extension in [smoke.py](./smoke.py) and a fixture containing `name.txt` with the word `Second`:

```json
{
  "version": 1,
  "settings": {"demotest.enabled": true},
  "scenes": [
    {
      "command": "demotest.open",
      "webview": {"text": "Recent targets"},
      "narration": "The list includes a target from the offline catalog.",
      "actions": [
        {"fill": {"placeholder": "Search"}, "value": "Board"},
        {"expect": {"label": "History"}, "options": ["First", "Second"]}
      ]
    },
    {
      "webview": {"text": "Recent targets"},
      "narration": "Choose the second target and apply the selection.",
      "actions": [
        {"select": {"label": "History"}, "value": "Second"},
        {"click": {"button": "Apply"}},
        {"expect": {"text": "Board: Second"}}
      ]
    }
  ]
}
```

`webview` identifies a visible frame by a persistent element **inside** it, not by tab title. The recorder searches nested frames again after each change. Omit `webview` for workbench controls. Choose a unique exact `text`, `button` (accessible name), `label`, `placeholder` or `title`. Avoid duplicate matches and use an anchor that remains visible even when checking that another control disappeared.

Each scene accepts 1 to 24 ordered actions and ends with `expect`. `click` moves the desktop pointer and clicks. `fill` clicks, selects the old text, types and verifies the value. `select` clicks a native dropdown, navigates by keyboard to the unique enabled label and presses Enter. `{"escape": true}` dismisses a picker. `expect` waits for a visible target in the viewport; add `text` for its exact content, `options` for the ordered non-hidden option texts, or `hidden: true` for no visible match. Check the resulting UI, not just the control you clicked. No script code, arbitrary shortcuts or shell commands are accepted.

Top-level `settings` initialize the disposable profile before activation (up to 32 boolean, integer or short string values). To show a change on screen, use `{"setting": "demotest.limit", "value": 2}` for a numeric input or boolean checkbox. The recorder opens User Settings, filters by ID, edits the control and returns. Only settings contributed by the primary VSIX are supported. Assert the effect in the next step.

Add `--fixture DEMO_DATA_ROOT ./offline-data` to `demo record` to copy a dedicated data directory into disposable storage. VS Code receives the copy's path as the named environment variable (uppercase, ending in `_ROOT`). The copy starts with read-only file permissions; the host directory is never mounted. Supply only trusted sample files, no credentials, links or `.git` metadata. Unlike `--workspace`, this reads local files including untracked files, up to 512 MiB. The composite action accepts `fixture` and `fixture-root` for the same purpose.

## Independent GitHub Actions workflow

Add a separate workflow to the target repository. Check out the artifact's commit, call the composite action at an immutable demo-creator commit, and upload the video. This workflow can run after the producing workflow finishes and needs only read access. Replace `DEMO_CREATOR_COMMIT_SHA` and the example paths. For an artifact from another repository, pass `artifact-repository` and provide a `GH_TOKEN` with read access to its Actions artifacts. For a nightly URL, replace `artifact-id` with `source` and optionally specify `sha256`. [GitHub Actions artifact permissions](https://docs.github.com/en/rest/actions/artifacts)

```yaml
name: Record extension demo

on:
  workflow_dispatch:
    inputs:
      commit:
        description: Commit SHA built by the producing workflow
        required: true
      artifact_id:
        description: Actions artifact ID containing the Linux x64 VSIX
        required: true

permissions:
  contents: read
  actions: read

jobs:
  record:
    runs-on: ubuntu-24.04
    timeout-minutes: 30
    steps:
      - uses: actions/checkout@08c6903cd8c0fde910a37f88322edcfb5dd907a8 # v5.0.0
        with:
          ref: ${{ inputs.commit }}
          persist-credentials: false
      - uses: brondani/demo-creator@DEMO_CREATOR_COMMIT_SHA
        with:
          artifact-id: ${{ inputs.artifact_id }}
          script: .github/demos/scenario.json
          workspace: demo-fixture
      - uses: actions/upload-artifact@ea165f8d65b6e75b540449e92b4886f43607fa02 # v4.6.2
        with:
          name: extension-demo
          path: demo.webm
          if-no-files-found: error
```

This workflow builds the renderer from the pinned action revision and runs independently of the extension build job. Review the selected scenario and artifact before dispatch. No model service is called.

## Source walkthroughs

From the target Git repository, use an authenticated Codex CLI to draft a walkthrough for review. Git refs and objects must be available locally. A commit is compared with its first parent (the empty tree for a root commit); a PR is compared with its merge base. Planning sends up to 100,000 bytes of diff to Codex and excludes deleted files and Git-detected binaries from the evidence list.

```sh
demo plan --commit HEAD --out draft.json
# For a PR, use demo plan --base origin/main --head my-pr --out draft.json
# Stop here. Review the draft and edit it before rendering.
demo render --script draft.json --out walkthrough.webm
```

Review and edit the draft between commands. `render` checks the recorded Git revision and its evidence, then opens with a narrated title card using the head commit's subject. The card stays on screen for at least five seconds, including at least two seconds after the narration. The walkthrough then captures Microsoft VS Code with extensions disabled. The actions are `open_file`, `find_text`, `goto_line`, and `scroll_down`. The `demo-plan` and `demo-render` agent skills cover this workflow. Install them with `demo install-skills --for all` or choose `codex` or `vscode`.

Keep `revision` intact. For each of the one to six scenes, check that `evidence.path` points to a changed regular UTF-8 file, `action.path` matches it, and the optional symbol (use `""` for none) occurs in that file. Use a printable, single-line `text` for `find_text` or a one-based `line` for `goto_line`. Rendering stops if the requested editor or search match does not appear. Unlike a VSIX recording, `expected` is a review note, not a workbench text assertion. Check the visuals and narration yourself before sharing.

Integrations that already have a language model can use `demo plan --commit HEAD --prepare` to read the pinned `revision`, `prompt`, and scene `schema` as JSON on stdout. Send the prompt and schema through the integration's model, then pass the pinned `revision` and the returned `scenes` as a JSON object on stdin to `demo finish-plan --out draft.json` from the same Git repository. Demo Creator validates the scenes against the recorded revision before saving the storyboard.

## Development and releases

Run the unit tests on any supported host. The smoke tests run on Linux; `--plan-only` uses a stub instead of contacting Codex. The optional `extensions` input on the CI workflow checks activation of two checksum-pinned CMSIS extensions.

```sh
python3 -m unittest discover -s tests -v
./smoke.py --plan-only
./smoke.py --vscode /path/to/VSCode-linux-x64.tar.gz
```

Run the last command after building the renderer. It checks the media streams, opening and ending, a standalone tool, and real keyboard and click input against a VSIX that reads the exported fixture and displays an observable result. Omit `--vscode` to let the CLI acquire the editor. The release workflow uses a matching version tag, tests the renderer and packaged CLI, publishes the digest-pinned renderer, and ships corresponding Debian sources separately. Microsoft VS Code is downloaded separately and is not redistributed with demo creator.

## License

The project source is licensed under [Apache-2.0](LICENSE). The renderer image combines separately licensed components; see below before redistributing it.

## Version and license notes

The image uses Debian `12.12-slim` with packages selected from the dated `20260101T000000Z` Debian archive and Playwright Python `1.56.0` with pinned, hash-checked Python dependencies. Debian package versions are frozen by the archive date. The image is a collection of components with separate licenses:

| Component | License | Source |
| --- | --- | --- |
| Playwright | Apache-2.0 | [Playwright license](https://github.com/microsoft/playwright/blob/main/LICENSE) |
| pyee | MIT | [pyee license](https://github.com/jfhbrook/pyee/blob/main/LICENSE) |
| greenlet | MIT; PSF license for Stackless-derived files | [greenlet licenses](https://github.com/python-greenlet/greenlet/blob/master/LICENSE) |
| typing-extensions | PSF-2.0 | [typing-extensions license](https://github.com/python/typing_extensions/blob/main/LICENSE) |
| xdotool input driver | BSD-3-Clause | [xdotool copyright](https://github.com/jordansissel/xdotool/blob/main/COPYRIGHT) |
| Pocket TTS standalone runtime | MIT | [Kyutai Pocket TTS v4.0.0](https://github.com/kyutai-labs/pocket-tts/releases/tag/v4.0.0) |
| Pocket TTS English model and Alba preset | CC BY 4.0. Model by Kyutai, voice by Alba MacKenna. Attribution is included in `/opt/pocket-tts/NOTICE`. | [Model and tokenizer](https://huggingface.co/kyutai/pocket-tts-without-voice-cloning), [Alba voice license](https://huggingface.co/kyutai/tts-voices#alba-mackenna) |
| FFmpeg recorder/muxer | LGPL-2.1-or-later in its base configuration; Debian's build may enable GPL components | [FFmpeg license](https://github.com/FFmpeg/FFmpeg/blob/master/LICENSE.md) |
| libvpx VP9 codec | BSD-3-Clause | [libvpx](https://github.com/webmproject/libvpx) |
| libopus Opus codec | BSD-style | [Opus license](https://github.com/xiph/opus/blob/main/LICENSE_PLEASE_READ.txt) |

FFmpeg is the principal non-permissive runtime dependency. Debian's X11, GTK, Electron, and other system libraries also carry their own licenses; no single license is claimed for the image. Inspect the built image's `/usr/share/doc/*/copyright` and `ffmpeg -buildconf` before redistributing it.
