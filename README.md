# KESTIR CODE

A desktop workspace for **Codex** and **Claude Code** on macOS and Windows. Keep project conversations together, run independent tasks in parallel, inspect what each agent delivered and see which models used your tokens.

**[Download for Mac](https://github.com/adamkropacek/kestir-code/releases/latest/download/KESTIR-CODE-mac-arm64.zip)** · **[Download for Windows](https://github.com/adamkropacek/kestir-code/releases/latest/download/KESTIR-CODE-windows-x64.zip)** · **[Follow the illustrated tutorial](GETTING_STARTED.md)**

## Start with one account

1. **Open the app.** On an Apple silicon Mac with macOS 13 or later, unzip and drag KESTIR CODE to Applications. On Windows x64, choose **Extract All** and open **KESTIR CODE.exe**. Both downloads include Python and start the local service for you.
2. **Choose Codex or Claude Code.** Click **Install** if needed, then **Sign in**. Follow the provider’s instructions and return to KESTIR CODE.
3. **Start a chat.** Choose **Use Codex** or **Use Claude**, then **Try this prompt**. Review the read-only draft and press Enter to send it.

You can reopen the walkthrough from **More > Getting started**. Your provider’s pricing and account limits apply. Chats are stored locally. Requests go to the provider you select.

[Installation and security warnings](INSTALL.md) · [Checksums and releases](https://github.com/adamkropacek/kestir-code/releases) · [Connect a phone](MOBILE.md) · [Add a remote computer](REMOTES.md)

The Mac app is ad hoc signed without Apple notarization. The Windows app is unsigned and needs WebView2. For upgrades, [back up your data](INSTALL.md#upgrade-restore-or-uninstall) and check existing phone access and scheduled work.

## Follow a run

The current action appears next to the timer. Use the arrow to inspect it. Open the activity summary above the response to review previous actions in the order they happened. Consecutive actions of the same kind, such as commands or reads and searches, share one row that opens in place. A failed action stays in its place and is marked **Failed**. When the command provides an exit code, it appears below its details.

## Find a conversation

If a command is still running when Codex replies, **Waiting for tool results** appears while the app waits up to one minute for the command to finish. Other tools have a two-second grace period. **Tool failed after the reply** indicates a confirmed failure. **Tool result unconfirmed** means the final status is unknown. Check the outcome before repeating the action. The app does not retry it.

The sidebar shows up to three **Environments** above **Pinned**. Open **More environments** to see additional environments or restore a folder or environment you hid with the × button. Hiding an entry keeps its chats and files intact.

The chat list under **More environments** stays visible even when the menu is closed. It includes unassigned chats and chats from collapsed or hidden environments. Expand an environment to move its conversations under its name. Collapse it to return them to the list.

## What you can do today

### Conversations and memory

A folder sets the working directory. Codex and Claude Code use their own sessions where the selected profile and permissions allow it. A new chat starts separately. The app does not search for related notes, choose a client from the message, or supply another agent’s rules. Previous grants for file sharing are inactive.

API and Ollama conversations send messages, replies and saved attachments from this chat to the selected endpoint. Changing accounts, models or folders separates these conversations. Use /private for one message without prior messages. The transcript remains visible locally.

### Chats and projects

- **Work across projects.** Choose the folder, provider and access level. New chats start in Read-only. Switching between Codex and Claude Code in an existing Mac chat keeps its access level. Agent default leaves model and reasoning effort to the agent.
- **Find a conversation again.** A local title appears as soon as you send a request. For Codex and Claude chats on this computer, one short extra request to the same account then replaces it with a name for the topic. Manual names stay in place, even if you rename a chat while it is running. Remote runs and API models keep the local title. Click the title to edit it or choose **Auto-name** to use recent messages. Pin chats, group them by project and drag related conversations under a parent.
- **Follow work as it happens.** See the current plan, file reads, edits and line counts. Open a background process to inspect its status. The sidebar shows subagents with status dots and elapsed time. Select one to read the public result when its provider returns one.
- **Inspect model usage.** Compare prompt counts and input, output or total tokens over seven days, thirty days or your full history. Select a bar to see the models and conversations for that period. The account panel shows available quota information.
- **Keep outputs with the chat.** Preview files, zoom into images and create Markdown pages, Word documents, presentations, spreadsheets and local HTML sites. Use scheduled tasks for recurring work.
- **Work from another device.** On macOS, connect an optional Windows PC or Linux server over SSH with host key verification. A separate pairing flow gives a phone access to shared chats. No remote destination is included.

## How to read Analytics

![Token use by day, provider and model with sample data](docs/analytics.png)

The chart counts user messages once, including follow-ups. A single model run can answer several messages. Input and output totals use the usage reported by the provider for that run. Cached tokens already included by a provider are counted once. Inherited branch history is excluded from duplicate counts.

A hatched mark means a day has prompts but no reported token usage. A measured zero appears as **0**. Imported conversations and older runs can have missing measurements. The table shows **N/A** where no measurement exists. Totals reflect measured runs only. The context indicator shows the size of the current context, which can differ from cumulative usage.

## Working with KESTIR CODE

The download links always point to the latest published release. See [Development](DEVELOPMENT.md) to build from source.

- **Run local models.** Install [Ollama](https://ollama.com/download) on the computer with the model. Download a chat model there using Ollama. In the desktop provider menu choose **Ollama… > This computer** on macOS or Windows. Choose **Start Ollama** if it is stopped and select a model. Use **Refresh** after adding or replacing models. This list excludes cloud models, requires no API key and does not download weights.
- **Run Ollama on a Windows PC from a Mac.** [Pair the PC](REMOTES.md) and choose **Ollama… > Windows PC**. The app uses SSH to the PC’s loopback port 11434. Allow that destination for SSH if necessary. Keep Ollama bound to loopback. Your message, conversation history and attached images go to the selected computer. If the connection or model changes, check the selection again. There is no automatic cloud fallback or workspace access.
- **Connect Kimi or another chat model.** Choose **Connect** in Getting started or **Accounts > Manage accounts > Add account**. Pick Kimi or Custom API, enter the base URL, model ID and key, then select **New chat**. The app adds the Chat Completions, Responses or Messages route to the base URL. Use HTTPS for a hosted service. A local loopback server can use HTTP without a key. Keys stay in macOS Keychain or Windows Credential Manager.
- **Check the destination before sending.** The selected API receives your message, scoped conversation history, current image attachments and any files you allow for this connection. API chat has no workspace or tool access. It runs from the desktop only. The existing Codex and Claude Code integrations retain their tools and permission controls.
- **Use multiple accounts.** Choose **Sign in and use** and complete sign-in in the new window. Keep the dialog open until the new account shows **Selected**. Use **Check now** to check immediately. If you leave early, return to **Accounts** and choose **Use this account** after signing in. For API models use **Add key**. Only enable accounts authorized for the same work. Select **Use this account** to choose a profile for new messages. Queued messages keep the profile selected when you sent them. API accounts must also match the base URL, format and model ID. **Disable** pauses a profile. **Remove** disconnects an added profile and removes its API key, leaving CLI sign-in files on the computer.
- **Check account usage.** The app displays session, weekly and other limits reported by each provider. A quota refusal ends the request. The app never resends it to another account. Remote computers keep their own sign-ins.
- **Stop and continue.** When Codex confirms that a local turn stopped, the conversation can resume from that point. After an error in a local Codex turn that Codex had accepted, or after a question from Codex, your next message tries to continue in the same thread. Nothing is resent automatically. Cancelling an unsent message keeps the previous exchange. Check the computer, folder and permissions before sending your next message, and check the result of an action before repeating it.
- **Resume a local Codex thread.** Ordinary local text chats with Bypass permission use Codex's own configuration, trusted hooks and conversation history. The default remains Read-only. Codex stores a separate local record that may contain tool activity. Deleting a chat here does not delete Codex's copy. Open **Run details** to inspect continuation and hook status.
- **Choose a computer and project.** Use the controls above a new message. In an existing chat, click its title for the computer, project folder, phone controls and conversation actions. The small panel icon opens the tools.
- **Keep sessions separate.** The app never converts old chat transcripts into new agent prompts. Earlier messages remain visible. Review the selected folder and account before sending.
- **Check how a run ended.** Open **Run details** to inspect provider activity and the amount of history included. The app displays the provider’s reply without grading it or checking linked files. If an update interrupts a running task, review its progress before continuing.
- **Continue in the same workspace.** Earlier messages keep their user and assistant roles. History from other computers or folders is excluded. Long conversations can be shortened, so restate any essential instructions when switching workspaces.
- **Follow a subagent.** Select its name in the sidebar or choose **Subagents > Follow live**. See the parent message, available plan, progress notes, file activity and result. Press Escape to return to your draft. After the parent run ends, **View details** shows up to 120 recent messages and actions per agent, plus the latest plan and available result. Older runs have no step history. The desktop stores filtered messages and action summaries locally. The level of detail depends on what the provider reports.
- **Branch a conversation.** Select **Branch** under a completed reply to copy the chat up to that point. Both conversations use the same files. Choose **New subsession** to start a separate task with an empty history.
- **Start a chat from your phone.** Connect it to KESTIR CODE on a Mac and [add an app icon](MOBILE.md#use-it-like-an-app) on iPhone or Android. In [Remote Sessions](MOBILE.md#start-a-chat-on-another-computer), tap **New chat** and choose a Mac, connected PC or server and a project folder. Follow the response, queue another message or stop a run.
- **Keep running chats in view.** A collapsed folder shows running chats with elapsed time and finished main chats with a green dot until you open the reply. Selecting a chat while it is running does not mark its next reply as read. Expand it to see the rest of the group and its agents.
- **Check connected computers.** Open **More > Analytics > Machines** to see CPU, memory, disk, uptime and network activity. Select a computer to see its running and queued chats. A disk or memory warning opens the matching chart. [How machine monitoring works](REMOTES.md#check-connected-computers)
- **Review a plan before acting.** Start your request with `/plan` and read the proposed steps. Select **Run plan** to continue with the selected permissions. Use `/plan-run` to plan and start work in a single request. The selected action appears in the message history.
- **Show in Finder.** On Mac, click the folder icon next to a local link in a reply to select the file or open the linked folder. Labels ending in “in Finder” do this directly. Click a video with a play icon to start playback in **Files**. If playback is blocked, use the player controls. Other file names keep their usual preview.
- **Browse the project.** Open **Files > Working files** to see recent reads and edits reported by the assistant in the current local chat. Select a file to preview it, expand the project tree or inspect changes in **Git**. When you open a subfolder, Git can find the repository above it.
- **Edit a conversation.** Use the three dots beside the chat title to change its name, group or color. Find **Activity** in **Settings**.

## In development

- **More remote destinations.** Save and identify several server connections, verify each destination and keep workspaces separate. The current Mac build has one optional Windows destination and one optional Linux destination.

## Project files

[Installation, updates and rollback](INSTALL.md) · [History import](HISTORY.md) · [Architecture and tests](DEVELOPMENT.md) · [Third-party notices](THIRD_PARTY_NOTICES.txt)

The source is public. No project-wide open-source license has been selected for the original KESTIR CODE code. Third-party components retain their own licenses. This is an independent project. Product names belong to their respective owners.

### Optional native Claude history on macOS

Set the local file `claude-native-history` beside `chat.sqlite3` to `on` to let Claude Code keep and resume its own transcripts for default-account desktop text chats in the default folder with Bypass permission. Set it to `off` to stop. Changing accounts, folders, permissions or providers, or a missing or changed transcript, starts a fresh session with scoped chat history. Deleting the chat does not delete the separate Claude Code transcript.
