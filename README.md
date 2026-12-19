# KESTIR CODE

A desktop workspace for **Codex** and **Claude Code** on macOS and Windows. Keep project conversations together, run independent tasks in parallel, inspect what each agent delivered and see which models used your tokens.

**[Download for Mac](https://github.com/adamkropacek/kestir-code/releases/download/v1.0.30/KESTIR-CODE-mac-arm64-1.0.30.zip)** · **[Download for Windows](https://github.com/adamkropacek/kestir-code/releases/download/v1.0.30/KESTIR-CODE-windows-x64-1.0.30.zip)** · **[Follow the illustrated tutorial](GETTING_STARTED.md)**

## Start with one account

1. **Open the app.** On an Apple silicon Mac with macOS 13 or later, unzip and drag KESTIR CODE to Applications. On Windows x64, choose **Extract All** and open **KESTIR CODE.exe**. Both downloads include Python and start the local service for you.
2. **Choose Codex or Claude Code.** Click **Install** if needed, then **Sign in**. Follow the provider’s instructions and return to KESTIR CODE.
3. **Start a chat.** Choose **Use Codex** or **Use Claude**, then **Try this prompt**. Review the read-only draft and press Enter to send it.

You can reopen the walkthrough from **More > Getting started**. Your provider’s pricing and account limits apply. Chats are stored locally. Requests go to the provider you select.

[Installation and security warnings](INSTALL.md) · [Checksums and releases](https://github.com/adamkropacek/kestir-code/releases) · [Connect a phone](MOBILE.md) · [Add a remote computer](REMOTES.md)

The Mac app is ad hoc signed without Apple notarization. The Windows app is unsigned and needs WebView2. For upgrades, [back up your data](INSTALL.md#upgrade-restore-or-uninstall) and check existing phone access and scheduled work.

## What you can do today

- **Work across projects.** Pick a folder, provider, model and permission level. New chats start in Read-only. Attach screenshots, queue another request, branch a conversation or start an independent parallel chat.
- **Find a conversation again.** A local title appears as soon as you send a request. Claude can refine it from the first meaningful task during the same local run, without an extra model call. Manual names stay in place, even if you rename a chat while it is running. Remote runs keep the local title. Click the title to edit it or choose **Auto-name** to use recent messages. Pin chats, group them by project and drag related conversations under a parent.
- **Follow work as it happens.** See the current plan, file reads, edits and line counts. Open a background process to inspect its status. The sidebar shows subagents with status dots and elapsed time. Select one to read the public result when its provider returns one.
- **Inspect model usage.** Compare prompt counts and input, output or total tokens over seven days, thirty days or your full history. Select a bar to see the models and conversations for that period. The account panel shows available quota information.
- **Keep outputs with the chat.** Preview files, zoom into images and create Markdown pages, Word documents, presentations, spreadsheets and local HTML sites. Use scheduled tasks for recurring work.
- **Work from another device.** On macOS, connect an optional Windows PC or Linux server over SSH with host key verification. A separate pairing flow gives a phone access to shared chats. No remote destination is included.

## How to read Analytics

![Token use by day, provider and model with sample data](docs/analytics.png)

The chart counts user messages once, including follow-ups. A single model run can answer several messages. Input and output totals use the usage reported by the provider for that run. Cached tokens already included by a provider are counted once. Inherited branch history is excluded from duplicate counts.

A hatched mark means a day has prompts but no reported token usage. A measured zero appears as **0**. Imported conversations and older runs can have missing measurements. The table shows **N/A** where no measurement exists. Totals reflect measured runs only. The context indicator shows the size of the current context, which can differ from cumulative usage.

## From the latest source

The ZIP downloads above contain 1.0.30. [Build from source](DEVELOPMENT.md) to try these changes before the next packaged release.

- **Resume a local Codex thread.** Ordinary local text chats with Bypass permission use Codex's own configuration, trusted hooks and conversation history. The default remains Read-only. Codex stores a separate local record that may contain tool activity. Deleting a chat here does not delete Codex's copy. Open **Run details** to inspect continuation and hook status.
- **Keep sessions separate.** A branch, interrupted run, workspace or provider change, or unavailable thread starts a new session with scoped chat history (up to 96 exchanges and 64,000 characters). Attachments use temporary sessions. “Without memory” disables hooks and memory for the request and keeps sessions temporary while that request is in the handoff. The chat text stays in the app. Restricted runs, plans, phone requests, scheduled work and remote computers do not inherit a desktop thread.
- **Check how a run ended.** A reply can be marked **Waiting for your input** or **Not completed**. Read the reason before continuing. On desktop, expand **Run details** to see how much earlier conversation was included and which local checks ran. A file check confirms that a linked file exists inside the workspace. A local port check cannot confirm what a page displays.
- **Continue in the same workspace.** Earlier messages keep their user and assistant roles. History from other computers or folders is excluded. Long conversations can be shortened, so restate any essential instructions when switching workspaces.
- **Follow a subagent.** Select its name in the sidebar or choose **Subagents > Follow live**. See the parent message, available plan, progress notes, file activity and result. Press Escape to return to your draft. After the parent run ends, **View details** shows up to 120 recent messages and actions per agent, plus the latest plan and available result. Older runs have no step history. The desktop stores filtered messages and action summaries locally. The level of detail depends on what the provider reports.
- **Branch a conversation.** Select **Branch** under a completed reply to copy the chat up to that point. Both conversations use the same files. Choose **New subsession** to start a separate task with an empty history.
- **Start a chat from your phone.** In [Remote Sessions](MOBILE.md#start-a-chat-on-another-computer), tap **New chat** and choose a Mac, connected PC or server and a project folder. Follow the response, queue another message or stop a run.
- **Keep running chats in view.** Collapse a sidebar folder to see just its running conversations with elapsed time. Expand it to see the rest of the group and its agents.
- **Check connected computers.** Open **More > Analytics > Machines** to see CPU, memory, disk, uptime and network activity. Select a computer to see its running and queued chats. A disk or memory warning opens the matching chart. [How machine monitoring works](REMOTES.md#check-connected-computers)
- **Review a plan before acting.** Type a request, choose **Create plan** and read the proposed steps. Select **Run plan** to continue with the selected permissions. Use **Plan & run** when you want the assistant to proceed without a separate review.
- **Show in Finder.** On Mac, click the folder icon next to a local link in a reply to select the file or open the linked folder. Labels ending in “in Finder” do this directly. Click a video with a play icon to start playback in **Files**. If playback is blocked, use the player controls. Other file names keep their usual preview.
- **Browse the project.** Open **Files > Working files** to see recent reads and edits reported by the assistant in the current local chat. Select a file to preview it, expand the project tree or inspect changes in **Git**. When you open a subfolder, Git can find the repository above it.
- **Edit a conversation.** Use the three dots beside the chat title to change its name, group or color. Find **Activity** in **Settings**.

## In development

- **More remote destinations.** Save and identify several server connections, verify each destination and keep workspaces separate. The current Mac build has one optional Windows destination and one optional Linux destination.
- **Manual account switching.** Choose among your own authorized profiles for Claude Code, Codex and other supported providers. Current sign-in and account changes happen in the provider CLI.
- **Optional automatic switching.** Choose an ordered list of eligible profiles. When a provider reports a usage limit, allow a switch to the next authorized account where the provider supports it. The design calls for an explicit opt-in, a visible account change and no silent replay of a partially completed task.

These account controls are planned. This release does not switch accounts automatically.

## Project files

[Installation, updates and rollback](INSTALL.md) · [History import](HISTORY.md) · [Architecture and tests](DEVELOPMENT.md) · [Third-party notices](THIRD_PARTY_NOTICES.txt)

The source is public. No project-wide open-source license has been selected for the original KESTIR CODE code. Third-party components retain their own licenses. This is an independent project. Product names belong to their respective owners.
