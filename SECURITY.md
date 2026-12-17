# Security and privacy

KESTIR CODE starts a loopback service on a random port and opens it in a native webview. A desktop session credential is passed privately to the native host. Do not share that credential or forward this service to the internet.

## Before your first prompt

- Install the provider CLI yourself and sign in under your own operating system account. A provider can receive your prompt, earlier turns, attachments and files its tools read. Its own retention and billing terms apply.
- Check the folder and permission selector. A fresh chat starts in **Read-only**. **Workspace write** can change files. **Bypass permission** can run commands and change files outside the selected folder without asking. Enforcement depends on the selected CLI, operating system and destination.
- Review commands suggested by untrusted repositories, documents or websites. Avoid opening sensitive projects under an account with unnecessary access. Review scheduled work and stop unused tasks.
- The [data folder](INSTALL.md#upgrade-restore-or-uninstall) stores local chat history, drafts, settings, usage measurements and public subagent results. The database can contain sensitive text. The app does not separately encrypt the database. Protect the operating system account, storage and backups. Removing the app leaves the data folder and files created in projects in place.

## Optional network features

[SSH destinations](REMOTES.md) start unconfigured. Adding a host allows checks and, when selected, requests to that computer. Review the destination, account and host key. Remote prompts can include history and attachments.

[Phone access](MOBILE.md) has its own limited interface. A paired phone can control shared chats under their saved permissions. The public connection option exposes a pairing page through Tailscale Funnel. Review visibility before enabling it. A remembered pairing can reconnect after restart.

Source updates are optional. An enabled source update builds the trusted Git checkout locally. Inspect upstream changes before applying them. The downloadable Mac build uses a local ad hoc signature and has no Apple notarization. Verify the archive checksum against the release.

## Reporting problems

Do not post real prompts, raw logs, database files, cookies, account identifiers, pairing codes, local paths or hostnames in public issues. Replace them with a minimal synthetic example. For a security defect, use GitHub's private vulnerability reporting option under **Security** if available. Keep sensitive details out of public discussions.
