# Phone access from a Mac

On your Mac, click the chat title at the top of KESTIR CODE and choose **Connect phone**. You can also open **Settings** or **More** and look for **Remote Sessions**. Keep KESTIR CODE open and the Mac awake and online. You do not need a separate server.

Phone access needs KESTIR CODE on a Mac. The Windows app does not offer it.

[Prepare the Mac](#prepare-the-mac) · [Connect](#connect-over-the-internet) · [Use it like an app](#use-it-like-an-app) · [Start a chat](#start-a-chat-on-another-computer) · [Fix a problem](#reconnect-or-revoke-access)

**Check which chats you want to share before pairing.** Chats are shared by default. To hide a conversation and its history, click its title and clear **Allow phone control**. A checkmark controls visibility even when no phone is connected.

## Prepare the Mac

1. If prompted, select [Download Tailscale for Mac](https://tailscale.com/download/mac) and install the app in Applications. If it is already installed, select **Open Tailscale**.
2. Sign in to Tailscale and connect from the Mac menu bar. If you see **Approve this Mac**, ask your Tailscale administrator to approve the device. Return to KESTIR CODE and select **Check again**.
3. Choose one connection below. To change modes later, select **Disable access** first. To send messages, also make sure your chosen assistant is signed in on the computer that runs the chat. On the Mac, open **Settings > Getting started** to check.

## Connect over the internet

**Start Remote Sessions** uses [Tailscale Funnel](https://tailscale.com/docs/features/tailscale-funnel) on port 10000. Anyone with the address can reach the pairing page. Opening chats still requires a valid code and your approval on the Mac. The phone needs only a browser.

1. Select **Start Remote Sessions** and confirm only if you want to make the pairing page public. If you see **Review Funnel permissions**, open it and review the network changes. If you agree, enable Funnel in Tailscale, return to the Mac app and select **Start Remote Sessions** again.
2. Scan the QR code with the phone camera. If you want an app icon, [add it now](#use-it-like-an-app), before you connect. The QR code includes an eight-digit, single-use code. Keep both private. If the field is empty or no QR code appears, open the displayed address on your phone and type the eight digits. The code expires after 15 minutes or five incorrect attempts.
3. Leave **Remember this phone until disconnected** checked only on a trusted, locked device. This lets the Mac restore public access when KESTIR CODE reopens. Clear it for a temporary session of up to 12 hours. Tap **Connect**.
4. Compare the six digits on both screens. If you started the request and both numbers match, select **Approve phone** on the Mac within two minutes. Otherwise select **Deny and turn off**. The Mac shows **Phone connected** after approval.

The approved phone can control shared chats with their current permissions. **Bypass** can run commands and modify files without asking, including on a connected PC or server. The Mac forwards requests to the saved destination, which must also be online.

## Use it like an app

You can open KESTIR CODE from an icon on your phone, full screen and without browser bars. It is a web app served by your Mac, so there is nothing to download from the App Store or Google Play. The Mac must be awake and online. The app does not work offline or send notifications.

**Add the icon before you tap Connect.** On iPhone the icon keeps its own storage. If you pair the browser tab first, the icon asks for a new code.

![Three phone screens. Type the code and tap Connect, compare the number with the Mac, then open your chats.](docs/phone-app.png)

The screens use sample chats and made-up codes.

### iPhone

1. On the Mac, start the connection and scan the QR code. Open the page in **Safari** and do not tap **Connect** yet.
2. Tap **Share**. If you don't see it, open the menu next to the address first. Scroll down and tap **Add to Home Screen**. If **Open as Web App** appears, keep it on. Tap **Add**.
3. Open the new **KESTIR CODE** icon. Type the eight digits shown on the Mac and tap **Connect**.
4. Compare the six digits on both screens and select **Approve phone** on the Mac.

### Android

1. On the Mac, start the connection and scan the QR code. Open the page in **Chrome** and do not tap **Connect** yet.
2. Tap **⋮** and choose **Install and create shortcut**, then **Install**. Some versions call it **Install app** or **Add to Home screen**.
3. Open the new **KESTIR CODE** icon. If it asks for a code, type the eight digits shown on the Mac and tap **Connect**.
4. Compare the six digits on both screens and select **Approve phone** on the Mac.

Next time, just open the icon. With **Remember this phone until disconnected** checked, it reconnects without a code until you disable access or issue a new code. New versions arrive with the Mac app, so there is nothing to update on the phone.

**Already connected in the browser?** Add the icon and open it. If it asks for a code, select **New code** in **Connect phone** on the Mac and type the new digits into the icon. This disconnects the browser tab.

**To remove the app,** select **Disable access** on the Mac, then delete the icon.

## Start a chat on another computer

Use the computer picker in **Remote Sessions** to choose where a new phone chat runs.

1. Tap **+** or **New chat**. The row above the message shows the computer, folder and permission. You can send immediately to the default Mac workspace in **Read-only**.
2. Tap that row to choose a different computer. **PC** and **Server** appear after you [connect them on the Mac](REMOTES.md). Pick a folder under **Environment**. To add a Mac project, choose it on the desktop first. Remote choices include folders the computer suggests and folders from shared chats.
3. Check **Permission**. New chats start in **Read-only**. If your choice of Codex or Claude Code is unavailable, the button names the available option. Other modes require a shared chat with that permission for the same computer, folder and provider. Claude on the server does not offer **Bypass**.
4. Tap the button for the selected computer, such as **Use PC**. Choose Codex or Claude Code and a model below your draft. Check the destination and permission above the message before sending.

Keep the Mac awake with KESTIR CODE running. If the selected computer is offline, check its connection and tap **Try again**. The app keeps the draft on your phone and never sends it to a different computer automatically. After a reload, **Select again** means you need to confirm the draft's destination.

In the sidebar, **Folders** shows your shared chats with the nesting you set on the Mac. Tap a folder to collapse it. Running chats stay visible until they finish.

On an approved Remote Sessions phone, **Mac accounts** in the sidebar and **Settings** show Codex and Claude usage on the connected Mac. **Session** and **Weekly** show how much of each limit has been used. Tap a provider for reset times. On short screens, tap **Mac accounts** for both providers. A dash or **Unavailable** means there is no current reading. The summary stays on the Mac's accounts even when you choose a different computer for a chat. The phone receives only percentages and observation and reset times. Account usage is unavailable in private network mode.

Open **Settings** to change the text size or dark mode. On short screens the archive button appears beside **Settings**.

To continue a shared chat, open it in the sidebar. Follow its progress, send a follow-up, cancel a queued message or tap **Stop**. The chat keeps its saved computer, folder and permissions. If someone changes these on the Mac, reload the chat before sending.

In an open chat, tap **Codex** or **Claude** below the draft, then tap the model name. You can switch while a reply is running. Your choice applies to the next message and stays with the draft when you leave and return. Only providers already allowed for the same computer, folder and permission are available. The selected provider receives your message, recent history and attachments.

## Connect over a private network

Connect both devices to Tailscale with the same account. Select **Enable private access** on the Mac and confirm. [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) serves the pairing page inside your private network on port 9443.

Here the QR code contains only the address. Scan it, enter the eight digits from the Mac and tap **Connect**. For an app icon, [add it before you connect](#use-it-like-an-app). The code lasts five minutes and allows five attempts. No second number is required. Pairing lasts up to 12 hours. You can read shared chats and send messages in **Read-only** chats in the default Mac folder. Other chats are view-only.

## Reconnect or revoke access

- **Page will not open.** Check that the Mac is awake and connected to Tailscale. The first public address can take several minutes to work. Check Funnel permissions and whether another service uses the selected port. Use the address for the current mode. Never forward the desktop server through a proxy.
- **Code expired or phone changed.** In **Connect phone**, select **New code** if available, or start the connection again. A new code revokes the previous pairing. If the Home Screen icon asks for a code although the browser is connected, see [Use it like an app](#use-it-like-an-app).
- **Disconnect.** Select **Disable access** on the Mac to revoke pairing and stop the phone service. On the phone, open the sidebar and tap **Settings > Disconnect** to revoke that phone. If the phone is lost or offline, use the Mac. Closing the Mac window leaves the app running. Quitting alone does not forget a remembered phone.
- **Work already submitted.** Revoking access cannot erase previously viewed information or stop accepted tasks. Stop running tasks and cancel queued messages separately on the Mac.

## Optional local phone dictation

Typing works without a speech model. The [Apple silicon ZIP](RUNTIME.md) bundles Python 3.13 without pip. To install the optional speech libraries, use a separate Apple silicon Python 3.13 with pip, such as a [Python.org macOS installation](https://www.python.org/downloads/macos/). Keep these files outside the app bundle.

```sh
root="$HOME/.local/share/kestir-code/dictation"
mkdir -p "$root"
python3.13 -m pip install --target "$root/lib" numpy sherpa-onnx
```

For a source build, run `bash macos/python.sh --version` from the repository root. If the version differs, substitute an external Python with the same major and minor version and CPU architecture as the app.

Review the model's terms and download the [Parakeet transducer model from sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2). Extract the model folder under `$root`. The directory `sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8` must contain `encoder.int8.onnx`, `decoder.int8.onnx`, `joiner.int8.onnx` and `tokens.txt`.

Tap the microphone in a writable chat and allow microphone access in the phone browser. Tap again to stop, or hold and release to record. A recording ends after three minutes. Audio travels to the paired Mac for local transcription. Review the draft before sending. Desktop dictation uses macOS speech recognition separately.
