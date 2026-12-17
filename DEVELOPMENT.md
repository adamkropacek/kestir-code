# Development

Start with the [installation guide](INSTALL.md). Run build commands from the checkout root. The application uses local provider processes and the Python standard library. The test tools and optional phone transcription dependencies are separate.

## Where to make changes

| Area | Source |
| --- | --- |
| Conversations, queue, permissions and SQLite | `core.py`, `providers.py`, `live_run.py`, `sources.py` |
| Provider events, public agent results and analytics | `events.py`, `extensions.py`, `insights.js` |
| Desktop interface and file previews | `index.html`, `extras.js`, `overview.js`, `markdown.js`, `viewer.js` |
| Local file creation | `outputs.py`, `output_formats.py`, `output_preview.py` |
| SSH and the Linux worker | `server_host.py`, `pc.py`, `server_worker.py` |
| Phone pairing and access | `mobile.py`, `remote_sessions.py`, `bridge.py`, `funnel.py` |
| Native shells and packaging | `macos/`, `windows/` |
| Account usage | `usage-meter.rs`, `meter/`, `windows/usage.py` |

## Run checks on macOS

Use a disposable checkout for browser tests. Tests use synthetic conversations, temporary databases and provider substitutes. Platform-specific and optional integration checks may skip. Keep credentials and production conversations out of fixtures.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install playwright python-docx python-pptx openpyxl
.venv/bin/python -m playwright install chromium webkit
.venv/bin/python -B -m unittest -v test_project_titles test_automatic_naming test_saved_reports test_usage_ui
.venv/bin/python -B -m unittest discover
cargo test --locked --manifest-path meter/Cargo.toml
bash macos/build.sh
```

On Windows use the PowerShell build with `-Verify` in [INSTALL.md](INSTALL.md#windows-x64). This performs a desktop smoke test without using a real provider.

To regenerate the community app's K icon on macOS, run `swift tools/Brand.swift`. The app uses generic terminal and sparkle symbols to distinguish providers.

## Source notices

- [Happier](https://github.com/happier-dev/happier/tree/8b2df2ce7f9ba571dea6c2797a99d7530f258490) contributed patterns for short conversation titles and transient error detection.
- [Cloudroom](https://github.com/davidondrej/cloudroom/tree/5ba1c8ec300a972a90f68ebb7de1d2a04e68477f) contributed patterns for titles, retries and the context indicator.
- The Rust meter dependencies are pinned in [Cargo.lock](meter/Cargo.lock). Their notices are included with the [third-party license texts](THIRD_PARTY_NOTICES.txt). Both packaging scripts include the notices. The desktop app makes them available in **More > About KESTIR CODE**.
