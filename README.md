# Maicer

Maicer is a Windows desktop voice-to-code assistant. Hold **Right Ctrl** while
you speak; release it to transcribe your speech locally and paste the result
into the active application. Maicer can generate code or terminal commands,
clean up ordinary dictation, and refactor text you selected before recording.

> **Project status:** The source and installer are implemented, but this
> repository does not yet have a Windows test matrix or an end-to-end Windows
> test report. Python syntax, project metadata, and mocked routing paths have
> been checked in the development environment. Microphone capture, Windows
> process detection, clipboard behavior, model inference, installation, and
> shortcut creation still need validation on Windows.

## Table of contents

- [Features](#features)
- [How Maicer works](#how-maicer-works)
- [Requirements and compatibility](#requirements-and-compatibility)
- [Install with one PowerShell command](#install-with-one-powershell-command)
- [What the installer does](#what-the-installer-does)
- [First launch and models](#first-launch-and-models)
- [Using Maicer](#using-maicer)
- [Microphone, clipboard, and app integration](#microphone-clipboard-and-app-integration)
- [Privacy and security](#privacy-and-security)
- [Test checklist and bug reports](#test-checklist-and-bug-reports)
- [Update, reinstall, and uninstall](#update-reinstall-and-uninstall)
- [Troubleshooting](#troubleshooting)
- [FAQ](#faq)

## Features

- Global **Right Ctrl push-to-talk** recording at 16 kHz, mono.
- Speech recognition using the English `base.en` Whisper model.
- Automatic code-vs-chat routing using the active process, window title, file
  extension, and a small set of spoken trigger phrases.
- Local Qwen2.5-Coder processing for code generation and cleanup of ordinary
  dictation.
- Voice-guided refactoring of text selected before recording.
- Clipboard paste into the active application.
- A system-tray menu for the models folder, smart/plain mode, and Exit.
- A small status dot: red while recording, amber while processing.
- A brief start/stop sound and a first-run model-download progress window.
- A `faster-whisper` speech-recognition fallback if `pywhispercpp` cannot be
  installed or initialized.

Maicer is not a general voice-controlled desktop assistant. It does not have
spoken commands for opening applications, changing settings, or exiting; use
the tray menu for those actions.

## How Maicer works

1. On Right Ctrl press, Maicer identifies the foreground Windows application
   and checks for selected text. Selection probing uses Ctrl+C and is skipped
   in terminal processes to avoid interrupting a running command.
2. While the key is held, `sounddevice` captures float audio at 16 kHz mono.
   Recordings shorter than 300 ms are discarded.
3. On release, Whisper produces an English transcript. Maicer checks the
   foreground application again and selects the processing mode:
   - A recognized editor or terminal uses the coder prompt.
   - A transcript beginning with a supported trigger phrase uses the coder
     prompt, even in a chat or document app.
   - Other apps use a punctuation/filler-word cleanup prompt.
   - If text was selected, the coder receives both that text and the spoken
     instruction.
4. Maicer checks the foreground window before pasting. If it changed during
   processing, Maicer refuses to paste rather than risk inserting text into a
   different window.

All speech recognition and language-model inference are local once the models
are downloaded.

## Requirements and compatibility

### Required

- A Windows desktop session. The app uses Windows APIs for foreground-window
  detection and relies on Windows keyboard, clipboard, audio, and tray
  integrations.
- Internet access for the initial installer, Python/package setup, and model
  downloads. After setup and successful model downloads, normal app launches
  use the existing environment without syncing packages.
- Windows PowerShell 5.1 or PowerShell 7 to run the installer. Git is not
  required for the one-command installation.
- A working microphone and permission for desktop apps to use it.
- Free disk space for the Python environment, dependencies, and AI models.
  The Qwen GGUF model and optional faster-whisper fallback can require
  substantial additional storage; exact sizes depend on the files returned by
  their model repositories.

### Python and Windows versions

The project metadata allows Python `>=3.10,<3.13`. The installer uses **Python
3.12**, managed by uv, so a separate Python installation is not normally
needed. Windows itself has no verified version matrix in this repository.
Windows 10 or 11 is the intended environment, but compatibility has not been
formally tested; Maicer is not supported on Linux or macOS.

The repository does not include a committed `uv.lock`; uv resolves compatible
dependency versions during installation and creates a lock file in the
installed checkout. A later clean installation may therefore resolve newer
compatible package versions.

The app is configured for CPU inference; a GPU is not required by the current
code. There is no measured minimum CPU or RAM requirement. As an unverified
practical recommendation, use a modern multi-core, 64-bit Windows PC with at
least 8 GB RAM and several GB of free disk space. Larger or longer selections
can require more memory.

## Install with one PowerShell command

1. Open **Windows PowerShell** or **PowerShell** as your normal user. Do not
   run as Administrator unless your organization requires it.
2. Copy and paste this **single line**, then press Enter:

```powershell
$ErrorActionPreference='Stop'; Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force; [Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; $installer=Join-Path $env:TEMP ('maicer-install-'+[guid]::NewGuid().ToString('N')+'.ps1'); try { Invoke-WebRequest -UseBasicParsing -Uri 'https://raw.githubusercontent.com/AIShivamRajput/Maicer-First-Version/main/install.ps1' -OutFile $installer; & $installer } finally { Remove-Item -LiteralPath $installer -Force -ErrorAction SilentlyContinue }
```

The command fetches `install.ps1` from the upstream `main` branch, so this
revision's installer must be published there before the command can be used.
For a fork, update the owner/repository in this command and the installer's
fallback repository slug.

The command downloads and runs the repository installer. The installer then
downloads the repository's `main` branch archive, prepares Python and
dependencies, creates a Desktop shortcut, and starts Maicer. On first app
startup, Maicer downloads its AI models and shows a progress window; model
downloads may take time depending on your connection.

### If you prefer to download Maicer manually

1. Open the project page:
   [github.com/AIShivamRajput/Maicer-First-Version](https://github.com/AIShivamRajput/Maicer-First-Version).
2. Select **Code → Download ZIP**, then extract the archive to a folder that
   is outside `%USERPROFILE%\VoxCode`, for example a new folder under
   `%USERPROFILE%\Downloads`. The installer uses `%USERPROFILE%\VoxCode` as
   its destination and will not install over its own source folder.
3. From PowerShell in that folder, run:

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install.ps1
   ```

The installer reads a GitHub `origin` from `.git/config` when available. When
run from the one-command download or from a ZIP without Git metadata, it uses
this repository's GitHub URL as a fallback.

## What the installer does

[`install.ps1`](./install.ps1) performs these actions:

1. Checks that `%USERPROFILE%\VoxCode` is not a non-empty directory. It will
   stop rather than overwrite existing files.
2. Downloads the `main` branch ZIP from GitHub into a temporary staging
   directory, verifies that expected project files are present, and extracts
   the repository contents directly into `%USERPROFILE%\VoxCode`.
3. Installs uv from Astral's official installer if `uv.exe` is not already on
   PATH, then adds the usual per-user uv install directory to the current
   PowerShell process PATH.
4. Uses uv to install Python 3.12 and sync the project dependencies. It first
   tries the optional `pywhispercpp` extra; if that sync fails, it retries
   without the extra so the app can use `faster-whisper`.
5. Creates `%USERPROFILE%\Desktop\VoxCode.lnk`, pointing to
   `Start_VoxCode.bat`.
6. Launches the batch file. Maicer downloads its AI models the first time it
   starts.

The installer is designed for a standard user account: it writes under your
profile, the Desktop, and the temporary folder. It does not intentionally
require administrator privileges or change the machine-wide execution policy.
The one-line command sets PowerShell's execution policy to Bypass for that
PowerShell process only. Network access is used for GitHub, Astral/uv, Python
packages, and Hugging Face model files.

If `%USERPROFILE%\VoxCode` already contains files, the installer stops. Move
those files somewhere safe or choose another install workflow before trying
again; do not delete the folder unless you have checked its contents.

## First launch and models

Maicer stores models in:

```text
%LOCALAPPDATA%\VoxCode\models
```

For example, this is commonly under
`C:\Users\<your-name>\AppData\Local\VoxCode\models`.

The app checks for these files on startup:

| Purpose | Repository / file | When used |
| --- | --- | --- |
| Speech recognition | `ggerganov/whisper.cpp` / `ggml-base.en.bin` | Primary Whisper backend |
| Code generation and cleanup | `Qwen/Qwen2.5-Coder-1.5B-Instruct-GGUF` / `qwen2.5-coder-1.5b-instruct-q4_k_m.gguf` | Loaded by Maicer for smart processing |
| Speech fallback | `Systran/faster-whisper-base.en` snapshot | Downloaded if `pywhispercpp` is unavailable or fails to initialize |

The Qwen model is downloaded and loaded even when you plan to use plain
dictation. If `pywhispercpp` cannot initialize, the fallback model is downloaded
on that startup. Model downloads require an internet connection; transcription
and text generation happen on-device after setup.

Model files are not included in the repository or installer ZIP. The models
are hosted by third parties; check their current terms and licenses if you
intend to redistribute them or use them commercially.

## Using Maicer

### Push-to-talk

After installation, launch Maicer from the **VoxCode** Desktop shortcut or by
opening `%USERPROFILE%\VoxCode\Start_VoxCode.bat`. The app runs in the tray;
there is no main application window. From a prepared command-line environment,
you can also run `uv run --no-sync pythonw main.py` in the install directory.

1. Focus the editor, terminal, browser, chat app, or document where you want
   text inserted.
2. **Hold Right Ctrl** and speak naturally.
3. Release **Right Ctrl** to stop recording and process the transcript.
4. Maicer pastes the result into the same active window if it is still active.

The microphone records at 16 kHz mono. Very short holds under 300 ms are
discarded. A short high-pitched click indicates recording start; a lower click
indicates stop. The status dot is red while recording and amber while Maicer is
processing. It hides when idle.

### Smart routing and voice triggers

By default, Maicer uses smart routing:

- The following process names use the coder prompt: `Code.exe`, `Cursor.exe`,
  `pycharm64.exe`, `WindowsTerminal.exe`, `powershell.exe`, `pwsh.exe`, and
  `cmd.exe`.
- In any application, a transcript whose **first words** match `code`,
  `function`, `write a`, or `command` uses the coder prompt.
- The coder prompt requests only raw code or a terminal command, without
  explanations or markdown fences; model output can still be imperfect.
- Other active applications use Qwen to clean punctuation, remove “um”/“uh”,
  and format technical terms while preserving the original meaning.

For example:

- In a file titled `hello.py - Visual Studio Code`, say “function greet that
  takes a name and returns hello name”. Maicer asks Qwen for Python code and
  pastes the output.
- In a chat app, say “um, can you check the API response tomorrow?” Maicer
  cleans up the sentence without answering it.
- In a document app, start with “code, write a SQL query to count orders by
  customer” to request code generation there.
- In a terminal, start with “command, list all Python files recursively” to
  request a terminal command.

The file extension is inferred from the active window title when one is
visible, for example `.py`, `.js`, `.ts`, `.rs`, or `.sql`. If no extension is
found, Qwen is asked to infer a suitable language from the spoken request.
These are prompt instructions to a small local model; output quality and
formatting are not guaranteed.

There are no additional spoken control phrases. The trigger words only affect
how the transcription is processed; they do not execute commands in a shell.

### Refactor selected text

1. Select the code or text you want to change.
2. Hold Right Ctrl, give an instruction such as “add error handling” or
   “convert this function to async”, and release the key.
3. If Maicer detects the selection and the same window remains active, it sends
   both the selection and instruction to Qwen and pastes the result over the
   selection.

Selection detection briefly simulates Ctrl+C and checks whether the clipboard
changed. It is intentionally skipped in `WindowsTerminal.exe`,
`powershell.exe`, `pwsh.exe`, and `cmd.exe`, because Ctrl+C without a selection
can interrupt a running command. Clipboard detection and replacement have not
been tested on every application.

### Tray menu

Find the Maicer icon in the system tray (including the hidden-icons menu),
then right-click it:

- **Open Models Folder** opens the local model directory.
- **Mode: Smart Code/Chat** switches to **Plain Dictation**.
- **Mode: Plain Dictation** switches back to smart routing.
- **Exit** stops the app.

Plain Dictation bypasses Qwen for ordinary speech. A detected selected-text
refactor still uses Qwen.

## Microphone, clipboard, and app integration

### Microphone

Maicer uses the Windows default input device through `sounddevice`; it does not
currently provide an in-app microphone selector.

- Set the desired microphone as the Windows default input device.
- In Windows microphone privacy settings, allow desktop applications to access
  the microphone.
- Test the microphone in Windows Sound settings before troubleshooting Maicer.
- If capture fails, Maicer shows a warning. A microphone or audio-driver error
  may prevent recording.

### Clipboard and paste

Maicer uses the clipboard to paste text with Ctrl+V. It saves and restores
clipboard **text** around the paste. Clipboard managers and apps with custom
clipboard formats can behave differently; preservation of rich or non-text
clipboard formats is not guaranteed. The selection probe also temporarily
copies selected text and restores the previous clipboard text.

Maicer refuses to paste if the active window's handle, process name, or title
changed while Qwen was working. Return focus to the intended window and record
again. Applications that block synthetic keyboard input, secure desktops, or
elevated applications may not accept the paste.

## Privacy and security

- Speech recognition and Qwen inference run locally; the app code does not
  upload recordings or transcripts to a hosted AI service.
- The installer, uv, package manager, and model downloader use the network
  during setup. First-run models come from Hugging Face; application files come
  from GitHub; Python and packages are obtained through uv and configured
  package indexes.
- Audio is held in memory during capture. With `pywhispercpp`, Maicer writes a
  temporary WAV under the system temporary directory for transcription and
  removes it when transcription finishes. The code does not save a recording
  library.
- Model files remain in `%LOCALAPPDATA%\VoxCode\models` until you remove them.
- Clipboard text is temporarily changed during selection detection and paste,
  then restored. As noted above, non-text clipboard formats are not guaranteed
  to be preserved.
- The installer executes the PowerShell installer downloaded from this
  repository's `main` branch and runs Astral's uv installer if needed. Review
  those scripts before running them if you want to inspect the installation
  steps.
- The repository source is licensed under the [MIT License](./LICENSE).
  Whisper and Qwen model files have separate upstream terms; review those
  before redistribution or commercial use.

## Test checklist and bug reports

Testers can use this checklist on a Windows machine:

1. Run the one-line install command on a clean user profile and verify the
   Desktop shortcut and first-run progress window.
2. Confirm that the primary model files appear in
   `%LOCALAPPDATA%\VoxCode\models`.
3. Hold Right Ctrl for less than 300 ms and verify no text is pasted; then
   dictate a longer sentence and verify recording, processing, and paste.
4. Try ordinary dictation in a browser or document app and confirm cleanup.
5. Try a code-editor process and each supported trigger phrase; inspect the
   generated text and file-extension behavior.
6. Select a small code block in an editor, dictate a refactor instruction, and
   verify that only the selection is replaced.
7. Verify the terminal path without an active command first. Selection probing
   is skipped in terminals by design.
8. Toggle Plain Dictation in the tray, verify raw transcription, then switch
   back to Smart Code/Chat.
9. Exit from the tray and confirm the hotkey listener and status dot stop.
10. If practical, test the `faster-whisper` fallback by using an environment
    where the optional `pywhispercpp` extra is unavailable.

Report bugs in the
[GitHub Issues](https://github.com/AIShivamRajput/Maicer-First-Version/issues)
page. Include Windows version, Python/uv versions, the active app and process,
the steps to reproduce, expected and actual behavior, and the exact error
message. This project currently does not write a diagnostic log file. Do not
attach private code, sensitive transcripts, or recordings unless you have
reviewed them and intentionally want to share them.

## Update, reinstall, and uninstall

### Update

The installer intentionally refuses to overwrite an existing non-empty
`%USERPROFILE%\VoxCode` folder. To update:

1. Exit Maicer from the tray.
2. In File Explorer, rename `%USERPROFILE%\VoxCode` to a backup name, such as
   `VoxCode-backup`.
3. Run the one-line install command again. It creates a fresh environment and
   shortcut. Your models in `%LOCALAPPDATA%\VoxCode\models` are separate and
   remain in place.
4. Test the new install. Remove the backup only after you no longer need its
   contents.

The installer does not migrate local source edits or the old virtual
environment.

### Reinstall

Follow the update steps above. If you only need to repair dependencies in an
existing checkout, open PowerShell in `%USERPROFILE%\VoxCode` and run:

```powershell
uv sync --python 3.12
```

To try installing the optional C++ speech backend again:

```powershell
uv sync --python 3.12 --extra cpp
```

Then launch `Start_VoxCode.bat`.

### Uninstall

1. Choose **Exit** from the tray menu.
2. Delete the `VoxCode.lnk` shortcut from your Desktop.
3. After checking for personal files, remove `%USERPROFILE%\VoxCode` using
   File Explorer. This removes the app checkout and its virtual environment.
4. Optionally remove `%LOCALAPPDATA%\VoxCode\models` if you also want to delete
   the downloaded models.

uv's own executable, managed Python, and package cache may remain in your user
profile. They can be used by other projects; Maicer's uninstaller does not
remove them.

## Troubleshooting

| Symptom | What to try |
| --- | --- |
| Installer says `VoxCode` is not empty | The installer will not overwrite data. Inspect the folder, back it up or rename it, then rerun the installer. |
| PowerShell blocks the script | Use the documented command, which sets Bypass only for that process. Follow your organization’s policy if it prevents this. |
| `uv` is not found after install | Close and reopen PowerShell. The installer refreshes its current PATH and adds uv's usual per-user directory. |
| Dependency sync fails | Confirm internet access and that Python 3.12 can be installed. The installer retries without `pywhispercpp`; errors in required packages still stop setup. If `%USERPROFILE%\VoxCode` was extracted, open PowerShell there and retry `uv sync --python 3.12`. |
| First-run download fails | Check access to GitHub, Astral, the package index, and Hugging Face. Rerun `Start_VoxCode.bat` after connectivity returns. |
| Maicer closes with a model error | Check the progress/error dialog, free disk space, and the files under `%LOCALAPPDATA%\VoxCode\models`. Retry while online. |
| Microphone does not start | Select and test a Windows default input device, enable desktop microphone access, and close apps that may hold the microphone exclusively. |
| Right Ctrl does nothing | Use the right-side Ctrl key, hold it longer than 300 ms, and make sure Maicer is running in the tray. Check whether another global-hotkey utility intercepts it. |
| No text appears | Keep the intended app focused until processing ends. Maicer aborts if the active window changes; verify that the target accepts Ctrl+V and is not running at a higher privilege level. |
| Output is chat cleanup instead of code | Use a listed editor/terminal process or begin the transcript with `code`, `function`, `write a`, or `command`. These triggers must be at the start of the transcript. |
| Refactor does not replace the selection | Select text before pressing Right Ctrl, keep the same window active, and try a small selection in a supported editor. Terminal probing is deliberately disabled. |
| Qwen output has the wrong language or formatting | Maicer uses the extension visible in the window title when available. Check the title, speak a more specific instruction, and remember that a 1.5B local model can make mistakes. |
| Tray icon is missing | Check the Windows hidden-icons area and confirm Maicer has not exited after a startup error. |
| Clipboard contents changed | Maicer restores clipboard text, but rich/non-text clipboard formats are not guaranteed to survive. Avoid using Maicer while relying on a non-text clipboard item. |

## FAQ

### Does Maicer send audio to the cloud?

No hosted speech or language-model API is used by this code. Audio is
transcribed locally. Network access is used to install software and download
models.

### Does it work offline?

After Python, dependencies, and all needed models have been installed,
recording, transcription, and Qwen processing are local. The first run of the
app needs a connection if model files are missing. If the C++ backend fails,
the faster-whisper fallback must also be downloaded before offline use.

### Does it support languages other than English?

The configured primary and fallback Whisper models are English (`base.en`).
Other languages are not a documented or tested use case.

### Is a GPU required?

No GPU is configured as a requirement. The faster-whisper path explicitly uses
CPU inference. Performance depends on your CPU and the length of the recording
or selected text.

### Can I choose another microphone, model, or hotkey?

There is no settings screen for these options. Maicer uses the Windows default
microphone, the model paths and names listed above, and Right Ctrl.

### Does it execute generated terminal commands?

No. In a terminal, Maicer can generate and paste a command, but it does not
press Enter or execute it. Review generated commands before running them.

### Why is selected-text refactoring unavailable in a terminal?

Sending Ctrl+C to a terminal without a selection can interrupt a running
command. Maicer therefore skips its selection probe for recognized terminal
processes.
