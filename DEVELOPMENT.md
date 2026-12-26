# Develop and build KESTIR CODE

To use the app, [install a release ZIP](INSTALL.md). To change it, clone the repository and run the commands below from the checkout root. Keep production conversations, provider credentials and private account details out of test fixtures and logs.

## Find the relevant code

| Area | Source |
| --- | --- |
| First launch, assistant installation and sign-in | `starter.js`, `provider_setup.py`, `providers.py`, `win_provider.py` |
| Conversations, queue, permissions and SQLite | `core.py`, `live_run.py`, `sources.py` |
| Provider events, agent results and analytics | `events.py`, `extensions.py`, `insights.js` |
| Desktop interface and file previews | `index.html`, `extras.js`, `overview.js`, `markdown.js`, `viewer.js` |
| File creation and output previews | `outputs.py`, `output_formats.py`, `output_preview.py` |
| SSH setup and remote execution | `connections.py`, `server_host.py`, `pc.py`, `server_worker.py` |
| Phone pairing and access | `mobile.py`, `remote_sessions.py`, `bridge.py`, `funnel.py` |
| Native shells and packaging | `macos/`, `windows/`, [Windows workflow](.github/workflows/windows.yml) |
| Account usage | `usage-meter.rs`, `meter/`, `windows/usage.py` |

If you add a runtime file, check the package lists in [macos/assemble.sh](macos/assemble.sh) and [windows/build.ps1](windows/build.ps1). Platform-specific modules may belong in only one package. Keep provider downloads and their SHA-256 values together in [provider_setup.py](provider_setup.py).

## Test on macOS

Use a disposable checkout and the [Mac build prerequisites](INSTALL.md#build-from-source-on-macos). The desktop backend uses the Python standard library. The test tools and [optional phone transcription dependencies](MOBILE.md) are separate.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install playwright python-docx python-pptx openpyxl
.venv/bin/python -m playwright install chromium webkit
.venv/bin/python -B -m unittest -v test_starter test_provider_setup test_connections test_macos_runtime
.venv/bin/python -B -m unittest discover
cargo test --locked --manifest-path meter/Cargo.toml
```

The first-launch tests use synthetic conversations, temporary databases and provider substitutes. Platform-specific or optional integration checks may skip. Review the skipped cases before claiming coverage for a platform.

## Package the Mac app

- Run `bash macos/build.sh` to package for the build Mac's architecture using an installed Python interpreter.
- On Apple silicon, run `bash macos/build.sh --standalone` for the release ZIP with a bundled interpreter. See [RUNTIME.md](RUNTIME.md) for the pinned runtime, notices and verification steps.
- The builder writes to `.build/release/`, extracts the archive and checks the app signature and file hashes. The standalone build also checks the relocated interpreter, SQLite and HTTPS trust settings. Both builds use ad hoc signing without Apple notarization.
- To regenerate the application icon, run `swift tools/Brand.swift`.

## Build and test Windows x64

Use a local NTFS checkout, 64-bit Windows PowerShell, the .NET Framework 4.x C# compiler, Windows `tar.exe` and the [WebView2 Runtime](https://developer.microsoft.com/en-us/microsoft-edge/webview2/).

```powershell
powershell.exe -NoProfile -File .\windows\build.ps1 -Verify
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
```

The build downloads embedded Python and the WebView2 SDK, checks their SHA-256 values and runs an offline desktop self-test with a temporary database. Look in `.build\win-*\desktop-smoke.log` if verification fails. A dependency hash mismatch stops the build. Check the source and cached archive in `.build\windows-cache` before retrying.

The unsigned ZIP in `.build\release` is portable. [Extract the complete folder](INSTALL.md#windows-x64) before starting the executable. To install the verified build in a versioned directory with a Start menu shortcut instead, run these commands from the same checkout.

```powershell
$zip = Get-ChildItem .\.build\release\KESTIR-CODE-windows-x64-*.zip |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
powershell.exe -NoProfile -File .\windows\install.ps1 -Archive $zip.FullName
```

The installer keeps builds under `%LOCALAPPDATA%\Programs\KESTIR CODE`. Run `powershell.exe -NoProfile -File .\windows\install.ps1 -Restore` to restore the previous shortcut. If there is no backup, the installer disables the current shortcut. It leaves application data in place.

### Run the Windows workflow

In GitHub Actions, choose **Build and verify Windows > Run workflow** and select the revision to test. The [manual workflow](.github/workflows/windows.yml) builds on `windows-2025` with `-Verify`, extracts the ZIP into a clean folder and runs the packaged executable with `--self-test`. It checks the exit code and the `ui-message-ok` and `clean-exit` log entries. The `windows-x64` artifact is retained for two days. Publishing a release is a separate step.

## Optional updates from Git

Source updates are off by default. To opt in, use a dedicated, trusted Git clone on a clean `main` branch tracking the public repository's `origin/main`.

- On macOS, install with `bash macos/build.sh --install --updates`.
- On Windows, add `-Source (Get-Location).Path` to the `install.ps1 -Archive` command above. Keep Git for Windows installed.

Keep the checkout and build tools available. The app checks for updates every 15 minutes. The download icon and **Update** appear next to the logo in the sidebar. The desktop app asks for permission to restart before it builds from that checkout. Cancel to leave the app running. After confirmation, the Mac restarts as soon as the build is ready and text drafts are saved. Local text tasks continue from saved history when their settings still match. Remote tasks, images and uncertain deliveries require review. Send or remove unsent attachments before confirming. Windows opens the new version from its Start menu shortcut after a safe close. If work prevents closing, choose **Restart** when ready. Review upstream changes first and keep unrelated work in a separate clone. Reinstall without the source-link option to turn these checks off.

## Source notices

- [Happier](https://github.com/happier-dev/happier/tree/8b2df2ce7f9ba571dea6c2797a99d7530f258490) contributed patterns for short conversation titles and transient error detection.
- [Cloudroom](https://github.com/davidondrej/cloudroom/tree/5ba1c8ec300a972a90f68ebb7de1d2a04e68477f) contributed patterns for titles, retries and the context indicator.
- The Rust meter dependencies are pinned in [Cargo.lock](meter/Cargo.lock). Their notices are included in [the third-party license texts](THIRD_PARTY_NOTICES.txt). Both packaging scripts include those notices. Open **More > About KESTIR CODE** to read them in the app.

## Desktop releases

Every push to main runs [Release desktop](https://github.com/adamkropacek/kestir-code/actions/workflows/release.yml). It compares the application with the last published tag. Changes limited to documentation, tests or release tooling do not create a new download. Set the version and build in `macos/Info.plist` for a planned release. If the version has not advanced, CI increments the last published patch version in both build directories.

Mac and Windows build the same revision. The publishing job checks the extracted packages and the SHA-256 digests on the draft before making it the latest release. Download links use stable asset names. The ZIP builds have no link to a local development checkout.

If a build fails, fix the failure on main or rerun **Release desktop** on main. The previous release stays available. A draft can resume if its commit and any uploaded files match exactly. Inspect conflicting drafts or existing tags before retrying. To roll back downloads, mark the previous verified release as latest and pause the workflow while the regression is investigated. Ship the fix under a higher version.
