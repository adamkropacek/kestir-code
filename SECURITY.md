# Security and privacy

Start a new chat in **Read-only** and choose a folder you trust. Your chat history stays in a local database, but sending a message can share your prompt, earlier turns, attachments and files the assistant reads with the selected provider. The provider's retention and billing terms apply.

## Before opening the app

[Check the ZIP's SHA-256](INSTALL.md#check-the-download) against the release. This detects a mismatched download. Someone who could replace both the ZIP and its checksum could also make them match. The Mac app is ad hoc signed without Apple notarization. The Windows executable is unsigned.

## Accounts and permissions

- **Install** downloads the selected provider's tool and checks its SHA-256 against a value in [provider_setup.py](provider_setup.py) before placing it in the app's `Providers` folder. A compatible user installation takes priority.
- **Sign in** opens the provider's login flow. Enter credentials only in the provider's own flow. The guide checks the local tool's sign-in status without submitting a model prompt. It does not display raw account details or authentication output.
- **Read-only** is for inspection. **Workspace write** allows changes in the selected folder. **Bypass permission** can run commands and modify files outside that folder without asking. Enforcement depends on the provider, operating system and destination.
- Review instructions in unfamiliar repositories, documents and websites before acting on them. Check the destination, folder and permission of an existing chat before resuming it. Pause scheduled tasks you no longer want to run.

## What stays on your computer

The [data folder](INSTALL.md#upgrade-restore-or-uninstall) can contain chat history, drafts, settings, attachments, usage measurements, scheduled work and subagent results. The app does not separately encrypt its database. Protect your operating system account, storage and backups. Removing the app leaves this folder and your project files in place.

The desktop interface connects to a service bound to the local computer on a random port. A private session credential grants access. Never share that credential or expose the desktop service through a tunnel or port forward.

## Optional connections

- **Working files** shows recent file activity reported by the assistant inside the open folder. This list stays in memory and clears when the app restarts. A conversation or reply may still mention a file.
- **[Phone access](MOBILE.md)** is available on Mac. Before pairing, click the title of any conversation you want to keep off the phone and clear **Allow phone control**. Chats are shared by default. Remote Sessions uses Tailscale Funnel to expose a public pairing page. Approve only a matching number you requested. A paired phone can control shared chats under their saved permissions, including Bypass and remote destinations. In builds from source the approved phone can also start new chats on configured computers. The picker sends folder names and temporary identifiers. It accepts no arbitrary path from the phone. New chats default to Read-only. A higher permission must already be shared for that computer, folder and assistant. Hiding a chat restricts access to its conversation history. It does not isolate its files from other chats with access to the same project. A remembered pairing can reconnect after restart. Use **Disable access** to revoke access.
- **[Other computers](REMOTES.md)** use SSH from the Mac. Check the remote account and host key. Prompts, relevant history and attachments travel to the selected host, where the provider runs. Changing that destination can affect existing chats and scheduled work.
- **[Source updates](DEVELOPMENT.md#optional-updates-from-git)** are opt-in. Applying one builds and runs code from the linked checkout. Review upstream changes and keep the checkout under your control.

## Report a security issue

Use the repository's private vulnerability reporting option under **Security** if available. Keep sensitive details out of public issues. Share a small synthetic example and the affected app version. Omit real prompts, raw logs, databases, cookies, account identifiers, pairing codes, local paths and hostnames.
