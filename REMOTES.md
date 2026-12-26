# Connect another computer

The Mac app can run chats on one Windows PC and one Linux server over SSH. Skip this setup to work on your Mac or [connect a phone](MOBILE.md). The Windows app runs chats locally.

## Before you connect

Use a computer you trust and a standard account with access to the project. The other computer needs an SSH server. Sign in to the selected CLI on that computer for agent work. Local Ollama chat requires only Ollama and a downloaded model. Your Mac needs a working SSH key and a verified host key for that computer. If someone else manages it, ask them for the full hostname, username, port and host key fingerprint.

| Destination | What the other computer needs |
| --- | --- |
| Windows PC | OpenSSH Server, Windows PowerShell and `codex.exe` or `claude.exe` in `%USERPROFILE%\.local\bin`. |
| Linux server | `/usr/bin/python3` and `codex` or `claude` in `~/.local/bin`, `/usr/local/bin` or `/usr/bin`. For Codex, open the CLI once after signing in to populate the model list. |

Installing an assistant on your Mac only sets it up on that Mac. A Windows assistant installed in the desktop app's private `Providers` folder is also separate from the tools the Mac can reach over SSH.

## Add a computer on your Mac

1. Open **More > Getting started > Quick guide**. Expand **Advanced connections** and choose **Add computer**. You can also select **PC** or **Server** below the message box and click **Set up**.
2. Select **Windows PC** or **Linux server**. Enter the full hostname or IPv4 address, SSH username and port. The default port is 22.
3. Choose **Test and save**. The app checks SSH access before saving the connection. This check does not send a prompt or sign in to a provider.
4. Quit and reopen KESTIR CODE. Choose **PC** or **Server** below the message box, check the destination, then select your assistant and folder. For Codex on Linux, select an available model.

Start in **Read-only**. The Linux Claude connection also supports **Workspace write**. When you send a message, the app transfers the prompt, relevant history, attachments and folder selection over SSH. The provider runs on that computer with the remote account's access. Its changes stay on that computer. A failed connection stops the request without sending it elsewhere.

## Check connected computers

In the desktop app, open **More > Analytics > Machines**. The first card is this computer. The Mac app also shows the Windows PC and Linux server you configured. Use **Add computer** to set up a missing destination. Restart the app after saving a connection.

Select a card to inspect CPU, memory, system disk and network history for the last hour, day, week or 30 days. Choose a running or queued conversation to open it. A warning at the top links to the affected machine and resource. **Offline** means the app could not get a reading over SSH. Check the connection and use **Refresh** to retry.

While Machines is visible, the app checks each computer independently every 30 seconds. It uses the existing SSH connection settings and reads operating system counters without starting an assistant or installing a service. Network rates need two readings. Missing samples leave gaps. History starts when you first open Machines.

The local chat database stores numeric samples under a device identifier. The app prunes samples older than 30 days when you use this view. The sample table contains no SSH addresses, credentials or conversation text. The paired phone has no access to this view.

## If the connection fails

- **Test and save fails.** Verify that the host is reachable and that SSH works without a password prompt. Check the [SSH settings](#check-ssh-in-terminal) below. The app cannot accept a new host key on your behalf.
- **Offline.** Check the network and SSH service, then click the status below the message box to retry.
- **Signed out or Unavailable.** Check the provider installation and sign-in on the destination. For a missing Linux model list, open Codex there, then retry from the Mac.
- **Folder rejected.** Choose an existing absolute path on the destination. Avoid symbolic links, Windows junctions and network drives.

## Ollama on Windows

After pairing the PC, choose **Ollama… > Windows PC** on the Mac. Install the Windows version of Ollama and a chat model under the paired account. Use **Start Ollama** if it is stopped. If you have a custom installation path, open Ollama on Windows and choose **Refresh** on the Mac.

The Mac uses an SSH connection to the PC's loopback address through a direct TCP channel (`ssh -W 127.0.0.1:11434`). No listening port on the Mac or incoming Ollama firewall rule is needed. The SSH server must permit this destination. If forwarding is disabled by policy, use **This computer** on Windows. Local chat is independent of the remote CLI and project folder checks.

## Check SSH in Terminal

For an unfamiliar machine, compare its host key fingerprint with one obtained from the owner through a trusted channel before accepting it. If an existing key changes unexpectedly, stop and check with the owner.

The Mac uses standard OpenSSH identity files and known hosts. It ignores SSH configuration aliases and proxies, disables agent and X11 forwarding and connection sharing, and requires noninteractive authentication. To check a previously verified connection, replace the example values below with the same host, username and port used in the app.

```sh
/usr/bin/ssh -F /dev/null -T -a -x -S none \
  -o BatchMode=yes -o StrictHostKeyChecking=yes -o ClearAllForwardings=yes \
  -p 22 -l developer linux.example.invalid 'exit 0'
```

A successful check exits with status 0 and may print nothing. The app rejects the usernames `root` and `Administrator`. The Linux worker also refuses to run as UID 0.

## Change or remove a saved destination

Finish queued work, review schedules and quit the app first. Existing chats refer to **PC** or **Server** by type. Replacing a host changes where those chats run on the next launch.

The app saves connections in `~/.config/kestir-code/remotes.json`. The form adds a missing destination. To replace or remove one, back up this file and edit the relevant entry. Use `{}` to disable all connections. Reopen the app to load the new settings.

```json
{
  "pc": {"host": "windows.example.invalid", "user": "developer"},
  "server": {"host": "linux.example.invalid", "user": "developer", "port": 22}
}
```

Use a regular file owned by your account with permissions `600`. If creating the file yourself, use a private directory with permissions `700`. Keep passwords and private keys out of this file. Unknown fields, duplicate keys, invalid entries or unsafe file permissions disable the configuration.

## Optional read-only timers

If your Tailscale network already has a compatible timer service, add a top-level `"loops_host": "timers.example.invalid"` entry to the same file. The Mac app requests `/server-loops/status` over HTTPS on port 443, checks the certificate and accepts only Tailscale addresses. It sends no credentials and follows no redirects. The service must return JSON with a millisecond `generatedAt` timestamp and a `loops` array matching `parse_server_loops` in [loops.py](loops.py). The app does not install a timer service.
