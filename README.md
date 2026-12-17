# KESTIR CODE

A desktop workspace for **Codex** and **Claude Code** on macOS and Windows. Keep project conversations together, run independent tasks in parallel, inspect what each agent delivered and see which models used your tokens.

[Install on macOS or Windows](INSTALL.md) · [Releases](https://github.com/adamkropacek/kestir-code-community/releases) · [Connect a remote computer](REMOTES.md) · [Pair a phone](MOBILE.md)

![Token use by day, provider and model in KESTIR CODE, with sample data](docs/analytics.png)

## What you can do today

- **Work across projects.** Pick a folder, provider, model and permission level. New chats start in Read-only. Attach screenshots, queue another request, branch a conversation or start an independent parallel chat.
- **Find a conversation again.** KESTIR CODE names chats locally from the first meaningful request. Click the title to edit it or choose **Auto-name** to use recent messages. Pin chats, group them by project and drag related conversations under a parent.
- **Follow work as it happens.** See the current plan, file reads, edits and line counts. Open a background process to inspect its status. The sidebar shows subagents with status dots and elapsed time. Select one to read the public result when its provider returns one.
- **Inspect model usage.** Compare prompt counts and input, output or total tokens over seven days, thirty days or your full history. Select a bar to see the models and conversations for that period. The account panel shows available quota information.
- **Keep outputs with the chat.** Preview files, zoom into images and create Markdown pages, Word documents, presentations, spreadsheets and local HTML sites. Use scheduled tasks for recurring work.
- **Work from another device.** On macOS, connect an optional Windows PC or Linux server over SSH with host key verification. A separate pairing flow gives a phone access to shared chats. No remote destination is included.

## Getting started

Install and sign in to [Codex CLI](https://developers.openai.com/codex/cli/) or [Claude Code](https://code.claude.com/docs/en/setup). You supply your own account. KESTIR CODE runs the installed CLI and stores conversation history in a local SQLite database. Provider requests still leave your computer.

| Platform | Installation |
| --- | --- |
| macOS 13 or later, Apple silicon | [Download the Mac build](https://github.com/adamkropacek/kestir-code-community/releases/download/v1.0.29/KESTIR-CODE-mac-arm64-1.0.29.zip) and follow the [Python and first-launch instructions](INSTALL.md#macos-13-or-later). |
| macOS 13 or later, Intel or Apple silicon | [Build locally with Swift, Python and Rust](INSTALL.md#build-from-source-on-macos). |
| Windows x64 | [Build and install with PowerShell](INSTALL.md#windows-x64). The build downloads and verifies embedded Python and the WebView2 SDK. |

An earlier installation may share the same data folder. Back it up and review phone access, pending work and scheduled tasks before switching builds. See [security and data handling](SECURITY.md).

## How to read Analytics

The chart counts user messages once, including follow-ups. A single model run can answer several messages. Input and output totals use the usage reported by the provider for that run. Cached tokens already included by a provider are counted once. Inherited branch history is excluded from duplicate counts.

A hatched mark means a day has prompts but no reported token usage. A measured zero appears as **0**. Imported conversations and older runs can have missing measurements. The table shows **N/A** where no measurement exists. Totals reflect measured runs only. The context indicator shows the size of the current context, which can differ from cumulative usage.

## In development

- **More remote destinations.** Save and identify several server connections, verify each destination and keep workspaces separate. The current Mac build has one optional Windows destination and one optional Linux destination.
- **Manual account switching.** Choose among your own authorized profiles for Claude Code, Codex and other supported providers. Current sign-in and account changes happen in the provider CLI.
- **Optional automatic switching.** Choose an ordered list of eligible profiles. When a provider reports a usage limit, allow a switch to the next authorized account where the provider supports it. The design calls for an explicit opt-in, a visible account change and no silent replay of a partially completed task.

These account controls are planned. This release does not switch accounts automatically.

## Project files

[Installation, updates and rollback](INSTALL.md) · [History import](HISTORY.md) · [Architecture and tests](DEVELOPMENT.md) · [Third-party notices](THIRD_PARTY_NOTICES.txt)

The source is public. No project-wide open-source license has been selected for the original KESTIR CODE code. Third-party components retain their own licenses. This is an independent project. Product names belong to their respective owners.
