# Install KESTIR CODE

For Apple silicon, you can use the [packaged Mac build](#macos-13-or-later). For other platforms, build on the computer where you plan to use the app. Download and extract the source from [the community repository](https://github.com/adamkropacek/kestir-code-community), or clone it with Git. Run the commands below from the extracted folder or the root of your clone.

```sh
git clone https://github.com/adamkropacek/kestir-code-community.git
cd kestir-code-community
```

Install and sign in to at least one provider, [Codex CLI](https://developers.openai.com/codex/cli/) or [Claude Code](https://code.claude.com/docs/en/setup), under the same user account as the app. Run `codex` or `claude` in a terminal to complete sign-in. Provider usage is billed under your own account. The desktop builds do not include provider credentials.

**Upgrading an existing installation?** Back up the [data folder](#upgrade-restore-or-uninstall) first. KESTIR CODE and earlier Local builds share storage. Chats, permission choices, scheduled work and a remembered phone pairing can carry over. Disable any unwanted access in the old app before switching.

## macOS 13 or later

The [Apple silicon ZIP](https://github.com/adamkropacek/kestir-code-community/releases/download/v1.0.29/KESTIR-CODE-mac-arm64-1.0.29.zip) includes the native app and usage meter. Install Python 3.11 or later with SQLite and SSL from [python.org](https://www.python.org/downloads/macos/) or Homebrew and at least one signed-in provider CLI. Keep Python installed.

1. Save the ZIP and the accompanying checksum file from [the release](https://github.com/adamkropacek/kestir-code-community/releases/tag/v1.0.29) to the same folder. From that folder run `shasum -a 256 -c SHA256SUMS.txt`. Continue only if it reports OK.
2. Extract the archive and move **KESTIR CODE.app** to Applications. Quit any earlier copy first.
3. Open the app. The build is ad hoc signed and has no Apple notarization. If your Mac requires notarized software, use the local source build or an approved installation method.

## Build from source on macOS

Install Apple's Command Line Tools with `xcode-select --install` if you do not already have a Swift toolchain. Wait for installation to finish. You also need Python 3.11 or later with SQLite and SSL, and Rust with Cargo for the usage meter. With Homebrew, run the following commands.

```sh
brew install python rust
bash macos/build.sh --install
```

You can also use Python from python.org and Rust from rustup. The first build may download locked Rust dependencies. Keep Python installed. The app searches standard Homebrew, python.org, user-local, uv and Command Line Tools locations each time it starts.

Open **KESTIR CODE** from Applications. The build uses a local ad hoc signature and has no Apple notarization. The installer needs write access to `/Applications` and a checkout on the same volume. If you lack access, run `bash macos/build.sh`, extract `.build/release/KESTIR-CODE-mac-<version>.zip` and move the app to your own Applications folder. This ZIP targets the Mac architecture that built it. Avoid keeping two copies open.

## Windows x64

Use a local NTFS folder and 64-bit Windows PowerShell. Install the [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/) if missing. The build uses the .NET Framework 4.x C# compiler and Windows `tar.exe`. It downloads embedded Python and the WebView2 SDK, checks their SHA-256 hashes, and runs an offline desktop self-test with a temporary chat database.

```powershell
powershell.exe -NoProfile -File .\windows\build.ps1 -Verify
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
$zip = Get-ChildItem .\.build\release\KESTIR-CODE-windows-x64-*.zip |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
powershell.exe -NoProfile -File .\windows\install.ps1 -Archive $zip.FullName
```

Open **KESTIR CODE** from Start. The installer stores each build in a separate folder under `%LOCALAPPDATA%\Programs\KESTIR CODE`. No separate Python installation is needed. The executable is unsigned. This release was built and tested on macOS. The Windows build still needs native verification. If local policy blocks a downloaded script, review its contents and use an approved local build process.

## First launch and troubleshooting

- Choose the provider you signed in to and a project folder you trust. Start in read-only mode. Sending a prompt can share selected files and conversation context with the provider.
- If the provider is missing, verify that it runs in your terminal. On macOS use a standard Homebrew or user-local installation. On Windows the launcher checks `%USERPROFILE%\.local\bin` for native executables and the default global npm directory with Node.js in Program Files or `%LOCALAPPDATA%\Programs\node`. Restart the app after installing a CLI.
- On macOS, run `bash macos/python.sh --version` to check the interpreter used by the app. If dictation fails, check on-device US English speech support and allow microphone and speech recognition access in System Settings.
- On Windows, a failed dependency hash check stops the build. Move the affected ZIP out of `.build\windows-cache` and retry. If verification fails again, stop and check the source and download. For a failed desktop test, inspect `.build\win-*/desktop-smoke.log`.

## Upgrade, restore or uninstall

Finish queued work, save drafts and quit the app. Back up the entire data folder before upgrading. It can contain chats, files, scheduled tasks and private settings.

| Platform | Data folder |
| --- | --- |
| macOS | `~/Library/Application Support/KESTIR Core` |
| Windows | `%LOCALAPPDATA%\KESTIR Core\Local` |

For a manual upgrade, obtain the newer source and repeat the install commands. Keep the previous ZIP or backup. The following options restore the application only. If an older version needs an older database, quit first and preserve a separate copy of the newer data before restoring your backup.

- **macOS**. The installer prints a saved path under `release/.rollback.noindex` when replacing an app. From that same checkout run `bash macos/build.sh --restore "path-to-backup.saved"` with the printed path. For a manually extracted app, replace it with your previous copy.
- **Windows**. Run `powershell.exe -NoProfile -File .\windows\install.ps1 -Restore` to restore the previous Start shortcut. If there is no backup this disables the shortcut.

In-app updates are off by default. To opt in, use a dedicated, trusted Git clone and install with `bash macos/build.sh --install --updates` or append `-Source (Get-Location).Path` to the Windows install command. Keep the checkout and build tools available. Windows needs Git for Windows. The app checks the community repository every 15 minutes on a clean `main` branch tracking `origin/main`. Clicking **Update** builds code from that branch. Keep local edits elsewhere. Reinstall without the extra option to disable checks.

To uninstall, quit and remove the app from Applications on macOS, or remove the Start shortcut and the program folder on Windows. The data folder stays in place. Review its Workspace and any other saved files before deciding whether to remove it. Provider installations and sign-ins are separate.
