# Demo creator

Record a reviewed, narrated WebM of a VSIX running in Microsoft VS Code. The renderer installs the selected build in a fresh profile, activates it, and records its actual UI on a private Linux desktop. Git-based source walkthroughs are available through `plan` and `render`.

Both modes produce 1920 × 1080 video at 30 fps with Opus narration. The renderer measures the spoken title and each scene separately, targets −16 LUFS for each, and limits peaks before adding the pauses. Recordings open with a spoken title and close by pulling back from the final screen before fading out. The cursor moves to visible targets, brief red outlines mark clicks and results, and typed text appears at a readable pace.

## Start on Linux, macOS, or Windows

Install Git and Python 3.10 or later. Use rootless Podman or Docker on Linux. On macOS and Windows, start Docker Desktop in Linux container mode. Run the CLI from your usual terminal. The renderer and all VSIX binaries run as Linux amd64. On Apple Silicon, use Docker Desktop's Apple Virtualization framework with Rosetta for amd64 containers. [Docker Desktop settings](https://docs.docker.com/desktop/settings-and-maintenance/settings/)

The renderer's Pocket TTS binary requires AVX2 in the Linux container. It generates English narration on the CPU using the bundled Alba preset. The model, tokenizer, and voice are fetched when the renderer image is built. Recording works offline without a Hugging Face account.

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

For a release with VSIX recording support, download its `demo-creator-VERSION.tar.gz` and `SHA256SUMS` from [GitHub Releases](https://github.com/brondani/demo-creator/releases). Compare the archive's hash with its entry using `shasum -a 256` or PowerShell's `Get-FileHash -Algorithm SHA256`. Extract with `tar -xzf`. Run `./demo install` or `.\demo.cmd install` from the extracted directory. Add `~/.local/bin` on Linux/macOS or `%LOCALAPPDATA%\demo-creator\bin` on Windows to your PATH, then run `demo setup` to pull the pinned renderer. You can also call the extracted launcher directly.

On Linux, `demo` selects Podman when installed. Set `DEMO_ENGINE=docker` to choose Docker. Run `demo preflight` if you need to check the engine before building. The Docker job runs as a non-root user even when the Docker daemon is system-managed. Linux container execution is covered by CI. macOS and Windows CI cover the host package and launcher.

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

A scene runs one command with no arguments. Use a contributed command ID, `workbench.view.extension.<container-id>` to open a contributed view container, or `<view-id>.focus` to focus a contributed view. A scene can open a workspace file first and click up to five uniquely visible text labels in order. The recorder requires the expected text to become visible in the VS Code workbench after the command. Use one to six scenes. Choose distinct results when consecutive scenes keep previous text on screen. Workbench notifications, Quick Picks, and dialogs work with these actions. Features whose output is inside a webview, terminal, custom canvas, or native file picker may require a different scenario.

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

The CLI downloads a checksum-pinned Microsoft VS Code 1.109.5 Linux x64 archive by default. Use `--vscode /path/to/VSCode-linux-x64.tar.gz` or a complete extracted Linux x64 distribution when the VSIX requires a different version. Pass required companion VSIX files with repeatable `--dependency FILE_OR_URL`. The target build must work offline with its supplied dependencies and fixture. To check activation or a self-contained Linux tool before recording, use `demo prepare --source FILE_OR_URL` or `demo prepare --kind tool --source FILE_OR_URL`.

The CLI acquires inputs on the host, then streams them into an offline, non-root container with a read-only root filesystem and disposable scratch space. It sends no host mounts, credentials, Docker socket, display, or hardware into the job. Run builds you trust. Each job removes its container and staging files on completion or handled interruption. The renderer image stays cached, and the WebM is published only on success. If the host or daemon was hard-stopped, inspect leftovers with `docker ps -a --filter label=org.demo-creator.temporary=true` and remove the stopped job by name when the daemon is available. The same commands work with Podman.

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

From the target Git repository, use an authenticated Codex CLI to draft a walkthrough for review. Git refs and objects must be available locally.

```sh
demo plan --commit HEAD --out draft.json
# For a PR, use demo plan --base origin/main --head my-pr --out draft.json
demo render --script draft.json --out walkthrough.webm
```

Review and edit the draft between commands. `render` checks the recorded Git revision and its evidence, then opens with a narrated title card using the head commit's subject. The card stays on screen for at least five seconds, including at least two seconds after the narration. The walkthrough then captures the editor actions in VSCodium. The actions are `open_file`, `find_text`, `goto_line`, and `scroll_down`. The `demo-plan` and `demo-render` agent skills cover this workflow. Install them with `demo install-skills --for all` or choose `codex` or `vscode`.

Integrations that already have a language model can use `demo plan --commit HEAD --prepare` to read the pinned `revision`, `prompt`, and scene `schema` as JSON on stdout. Send the prompt and schema through the integration's model, then pass the pinned `revision` and the returned `scenes` as a JSON object on stdin to `demo finish-plan --out draft.json` from the same Git repository. Demo Creator validates the scenes against the recorded revision before saving the storyboard.

## Development and releases

```sh
python3 -m unittest discover -s tests -v
./smoke.py --plan-only
./smoke.py --vscode /path/to/VSCode-linux-x64.tar.gz
```

Run the last command after building the renderer. It checks the media streams, opening and ending, a standalone tool, and real keyboard and click input against a VSIX that reads the exported fixture and displays an observable result. Omit `--vscode` to let the CLI acquire the editor. The release workflow uses a matching version tag, tests the renderer and packaged CLI, publishes the digest-pinned renderer, and ships corresponding Debian sources separately. Microsoft VS Code is downloaded separately and is not redistributed with demo creator.

## License

The project source is licensed under [Apache-2.0](LICENSE). The renderer image combines separately licensed components; see below before redistributing it.

## Version and license notes

The image uses Debian `12.12-slim` with packages selected from the dated `20260101T000000Z` Debian archive, VSCodium `1.105.17075` with a checked SHA-256 digest, and Playwright Python `1.56.0` with pinned, hash-checked Python dependencies. Debian package versions are frozen by the archive date. The image is a collection of components with separate licenses:

| Component | License | Source |
| --- | --- | --- |
| VSCodium / Code - OSS | MIT | [VSCodium](https://github.com/VSCodium/vscodium) |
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
