# Your first chat in KESTIR CODE

Start with one computer and one account. KESTIR CODE starts its own local service when you open the app. You can connect a phone or another computer later.

[Get the app](#1-open-the-app) · [Sign in](#2-choose-an-assistant) · [Try a prompt](#3-send-your-first-message) · [Work with files](#4-ask-about-a-folder) · [Find a chat](#5-come-back-to-your-work) · [Pair a phone](#6-connect-a-phone-to-your-mac)

## 1. Open the app

- **[Download for Mac](https://github.com/adamkropacek/kestir-code/releases/latest/download/KESTIR-CODE-mac-arm64.zip)** on Apple silicon with macOS 13 or later. Open the ZIP, drag **KESTIR CODE** to Applications and open it there.
- **[Download for Windows x64](https://github.com/adamkropacek/kestir-code/releases/latest/download/KESTIR-CODE-windows-x64.zip)**. Right-click the ZIP, choose **Extract All** and open **KESTIR CODE.exe** inside the extracted folder. Keep the files together.

The Mac download has no Apple notarization. The Windows executable is unsigned and needs Microsoft Edge WebView2. If your system blocks the app, see [installation help and checksums](INSTALL.md). That guide also covers Intel Macs and upgrades.

## 2. Choose an assistant

![First launch with the Install buttons for Codex and Claude Code](docs/launch.png)

1. Choose **Codex** if you use ChatGPT, or **Claude Code** if you use Claude. Only one is needed. Your account needs access to that assistant.
2. Select **Install** beside your choice. Keep the app open while it downloads and verifies the assistant. Already signed in? Skip to step 4.
3. Choose **Sign in**. Follow the instructions in the window that opens, including any browser confirmation. Return to KESTIR CODE. If the button still says **Sign in**, choose **Check again**.
4. Choose **Use Codex** or **Use Claude**. This opens a short guide. You can reopen it from **More > Getting started** in the left sidebar.

You sign in with your provider. Its usage limits and pricing apply. KESTIR CODE saves chats on this computer. When you send a request, your provider may receive messages, attachments and project content.

## 3. Send your first message

![The first chat guide with an editable example and the Try this prompt button](docs/first-chat.png)

Select **Try this prompt**. A new draft opens in **Read-only** mode with this example.

> Make a checklist for this week. Draft on Monday, review on Wednesday, publish on Friday. Reply in chat only.

Edit the draft if you like. Press **Enter** or click the up arrow to send. **Shift+Enter** adds a line. You should see a checklist in the conversation. Try a follow-up like “Move the review to Thursday.” Select **New chat** for an unrelated task.

## 4. Ask about a folder

1. Open a new chat. Click **Workspace** below the message box and choose a project folder you trust. Check the computer name next to it.
2. Keep **Read-only** selected and ask “What’s in this folder? Summarize the main files and suggest where to start.” Review the answer before allowing changes.
3. For an edit, choose **Workspace write** and describe the exact change. For example, ask “Create a draft checklist in checklist.md.” Review the file in **Files**. **Bypass permission** can run commands and change files without asking.

Use **+** to attach images or create a document from a reply. You can also paste or drop images, up to 100 per message. Choose PNG, JPEG, WebP or, on supported devices, HEIC or HEIF. The app prepares PNG copies locally and resizes them when needed. Check the count above the previews before sending. Your originals stay unchanged. The selected model may have its own limits. Select an image to zoom, drag or view it full screen. Click outside the image to close it. **Escape** closes the current view one layer at a time and leaves in-app dictation running.

### Check computers and preview files

Open **More > Analytics > Machines** to check this computer and any [connected computers](REMOTES.md). Select a machine to see its charts and open a running or queued chat. Use **Usage** to return to prompt and token counts.

In **Files**, expand a folder and select a file to preview it. On a wide screen the panel expands. Drag its edge to set a separate preview width. Select the back arrow next to the file name to return to the folder. On Mac, use the arrows next to the page count to read a PDF. Click an image or PDF page to zoom, then click outside the image or press **Escape** to close the enlarged view. This keeps built-in dictation running.

**Open folder…** changes the project for your next message. Use **Git** to check the branch and changed files. Press **Escape** or select the arrow on the panel edge to close it.

To get a read-only proposal, send `/plan Find the sections of the README that need clearer examples.` Check the steps, workspace and permissions, then select **Run plan**. If **Edit plan** appears during a run, change the remaining steps and select **Send changes**. The assistant will receive the revision while it works.

## 5. Come back to your work

| I want to… | What to do |
| --- | --- |
| Find a conversation | Look under **Today** or use search in the sidebar. Work that runs past midnight stays in Today even after it finishes. |
| Change a title | Click the title at the top, type a name and press Enter. **Auto-name** suggests a short title from your messages. A manual title stays in place. |
| Organize chats | Hover over a chat to pin it or open the three-dot menu. Use **New group** beside **Latest chats** and drag chats into it. Drop one chat on another to nest it. |
| Follow a task | Open **Agents** or select an agent under its parent chat to see status, elapsed time and any available result. **Stop** interrupts work in the active chat. |
| Check usage | Open **More > Analytics** to compare models, prompts and reported token counts. |

## 6. Connect a phone to your Mac

This step is optional and needs KESTIR CODE on a Mac. The Windows app does not offer phone access. Leave KESTIR CODE open on the Mac and keep it awake.

![Click the chat title to find Connect phone and Allow phone control.](docs/connect-phone.png)

1. Click the chat title at the top and choose **Connect phone**. If asked, install or open **Tailscale** on the Mac, sign in, connect and select **Check again**.
2. Review sharing first. Chats are shared by default. To keep a conversation off the phone, click its title and clear **Allow phone control**. The approved phone can use each shared chat’s current permissions.
3. Choose **Start Remote Sessions** if you want to reach the Mac from a phone browser. This makes the pairing page public through Tailscale Funnel. Confirm on the Mac. Complete any Tailscale permission step shown.
4. Scan the QR code with the phone camera. **Want an app icon?** Add the page to your Home Screen now and continue in the new icon. [See the steps for iPhone and Android](MOBILE.md#use-it-like-an-app). In the browser, the one-time code is filled in for you. If the field is empty, type the eight digits shown on the Mac. Tap **Connect**.
5. Check that the same six digits appear on both devices. Only then select **Approve phone** on the Mac. When **Phone connected** appears, open a chat on your phone.

Tap **New chat** on the phone and tap the row above the message. Choose a computer, select a folder and confirm with **Use PC** or the matching button. Check the destination, keep **Read-only** selected and send a short request. [See how the phone picks a computer](MOBILE.md#start-a-chat-on-another-computer).

Choose **Disable access** on the Mac to disconnect. For a private connection, a replacement phone or an expired code, see the [phone guide](MOBILE.md).

## Already have a Windows PC or Linux server?

On a Mac, open **More > Getting started > Quick guide > Advanced connections > Add computer**. Enter the computer name, username and port, then select **Test and save**. The app checks an existing SSH connection. Quit and reopen the app after the check succeeds. [Prepare an SSH connection](REMOTES.md) if this is your first time using that computer.

The screenshots use an empty profile and a sample draft. Sign-in and phone availability are simulated for the walkthrough.
