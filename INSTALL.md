# Install KESTIR CODE 1.0.30

Choose the ZIP for your computer. Both downloads include Python. You need one account for Codex or Claude Code. You can install the assistant and sign in from the app. A server and a phone are optional.

| Your computer | Download |
| --- | --- |
| Mac with Apple silicon, macOS 13 or later | [KESTIR-CODE-mac-arm64-1.0.30.zip](https://github.com/adamkropacek/kestir-code-community/releases/download/v1.0.30/KESTIR-CODE-mac-arm64-1.0.30.zip) |
| Windows x64 | [KESTIR-CODE-windows-x64-1.0.30.zip](https://github.com/adamkropacek/kestir-code-community/releases/download/v1.0.30/KESTIR-CODE-windows-x64-1.0.30.zip) |
| Intel Mac, macOS 13 or later | [Build from source](#build-from-source-on-macos) |

**Already using KESTIR CODE or KESTIR CODE Local?** Finish queued work, quit the app and [back up your data](#upgrade-restore-or-uninstall) first. Check saved schedules and phone pairings before switching versions.

## Check the download

Open [release 1.0.30](https://github.com/adamkropacek/kestir-code-community/releases/tag/v1.0.30) and find `SHA256SUMS.txt`. Run the command for your ZIP from the folder where you saved it. Compare the full result with the line for that filename. Uppercase and lowercase letters are equivalent. If the values differ, stop and download the file again.

**Mac Terminal**

```sh
shasum -a 256 KESTIR-CODE-mac-arm64-1.0.30.zip
```

**Windows PowerShell**

```powershell
(Get-FileHash -Algorithm SHA256 -LiteralPath .\KESTIR-CODE-windows-x64-1.0.30.zip).Hash
```

A matching checksum confirms that the file matches the release. Review the [security notes](SECURITY.md) before opening it.

## macOS 13 or later

1. On an Apple silicon Mac, double-click the verified ZIP in Finder.
2. Drag **KESTIR CODE.app** to **Applications**. If your account cannot write there, use the Applications folder in your home directory.
3. Open **KESTIR CODE** and [choose an assistant](#choose-an-assistant).

This build has an ad hoc signature and no Apple notarization. If macOS blocks it, review [Apple's guidance on opening apps](https://support.apple.com/en-us/102445) or use a local source build. Follow your organization's security policy.

## Windows x64

1. Right-click the verified ZIP, choose **Extract All** and select a permanent local folder.
2. Open the extracted **KESTIR CODE** folder and double-click **KESTIR CODE.exe**. Keep the executable, `app`, `python` and the other files together. Running from inside the ZIP or moving only the executable can prevent startup.
3. If Windows reports a missing web runtime, install the [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/en-us/microsoft-edge/webview2/) and reopen the app.

The executable is unsigned. If your security policy blocks unsigned programs, use an approved installation method. The portable ZIP does not add a Start menu entry. You can create a shortcut to the extracted executable.

## Choose an assistant

1. In **Choose your assistant**, pick **Codex** for your ChatGPT account or **Claude Code** for your Claude account. If the guide is closed, open **More > Getting started**.
2. Click **Install** if offered. Keep the app open while it downloads and verifies the provider's command-line tool. If the tool is already installed, you can skip this step.
3. Click **Sign in** if prompted. Follow the provider's instructions in the new window and browser, then return to the app. Choose **Check again** if the status has not refreshed.
4. Choose **Use Codex** or **Use Claude**. **Try this prompt** opens a read-only draft. Review it before pressing Enter. Your provider's usage limits and pricing apply.

The [first chat guide](GETTING_STARTED.md) covers folders, permissions and the optional phone connection.

### If setup stalls

- **Install fails.** Check free space and internet access, then try again. A failed verification stops installation. You can also follow the official [Codex CLI](https://developers.openai.com/codex/cli/) or [Claude Code](https://code.claude.com/docs/en/setup) instructions and choose **Check again**.
- **Sign-in not confirmed.** Finish signing in under the same operating system account. If you installed the tool separately, check its status with `codex login status` or `claude auth status`. Keep the output private.
- **An existing installation is missing.** On macOS the app checks `~/.local/node/bin`, `~/.local/bin`, `/opt/homebrew/bin` and `/usr/local/bin`. On Windows it looks for native tools in `%USERPROFILE%\.local\bin` and standard global npm packages with Node.js in Program Files or `%LOCALAPPDATA%\Programs\node`. Both platforms also check the app's own `Providers` folder.

## Upgrade, restore or uninstall

Back up the whole folder below while the app is closed. Earlier Local builds share storage with KESTIR CODE.

| Platform | Folder to back up |
| --- | --- |
| Mac | `~/Library/Application Support/KESTIR Core` |
| Windows | `%LOCALAPPDATA%\KESTIR Core` |

On Windows, `Local` holds the conversation database. The default `Workspace` and app-installed `Providers` folders sit alongside it. Back up any project folders elsewhere separately.

- **Upgrade** by checking the new ZIP and repeating the steps above. On Windows, extract each version into a fresh folder and update your shortcut. Keep the previous ZIP.
- **Restore** by quitting the app and reopening the previous build. Replacing the app leaves your data in place. If an older build needs an earlier database, preserve a copy of the newer data before restoring your backup.
- **Uninstall** by quitting and removing the app on Mac or the extracted program folder and shortcuts on Windows. The data folder, provider accounts and project files remain. Review the contents before removing anything else.

## Build from source on macOS

Use the [community source](https://github.com/adamkropacek/kestir-code-community) and run commands from the repository root. Install Apple's Command Line Tools with `xcode-select --install` if needed. You also need Python 3.11 or later with SQLite and SSL, plus Rust and Cargo. With Homebrew, run the following commands.

```sh
brew install python rust
bash macos/python.sh --version
bash macos/build.sh
```

Extract `.build/release/KESTIR-CODE-mac-1.0.30.zip` and move the app to Applications. This build targets your Mac's architecture and uses your installed Python. Keep Python available. On Apple silicon, use `bash macos/build.sh --standalone` for the [self-contained runtime](RUNTIME.md).

For a direct source install, `bash macos/build.sh --install` requires write access to `/Applications` and a checkout on the same volume. When replacing a build, the installer prints a saved path under `release/.rollback.noindex`. Restore it from the same checkout with `bash macos/build.sh --restore "path-to-backup.saved"`.

See [Development](DEVELOPMENT.md) for Windows builds, optional Start menu installation, tests and opt-in updates from Git.
