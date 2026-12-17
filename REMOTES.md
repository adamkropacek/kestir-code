# Optional remote connections

The Mac app uses local tools by default. It has no built-in PC, Linux server or timer service. Each connection is independent. The Windows app runs chats locally.

## Connect a machine

1. Use a standard account on a computer you trust. Install and sign in to each provider CLI on that computer.
2. Set up OpenSSH public-key authentication. Verify the host key fingerprint with the computer owner and save it in your Mac account's OpenSSH known-hosts file. Check that the connection works without prompts using the same account, host and port. The app uses the default identity files, ignores SSH configuration aliases and proxies, and disables agent forwarding and connection sharing.
3. Create a private directory at `~/.config/kestir-code`. Save only the entries you need in `remotes.json` inside it. Replace the reserved example names with your own fully qualified DNS names or IPv4 addresses.

```json
{
  "pc": {"host": "windows.example.invalid", "user": "developer"},
  "server": {"host": "linux.example.invalid", "user": "developer", "port": 22}
}
```

4. Run `chmod 600 ~/.config/kestir-code/remotes.json` and restart the app. Select **PC** or **Server** and check its identity before sending.

The file must belong to you and be a regular file with no group or public access. Keep passwords and private keys out of it. An invalid entry, unknown field or duplicate key disables all connections. The default SSH port is 22. The app rejects the account names `root` and `Administrator`. The Linux worker also refuses to run as UID 0.

The PC needs Windows OpenSSH and Windows PowerShell. Install `codex.exe` or `claude.exe` in the account's `.local\bin` directory. The Linux server needs `/usr/bin/python3` and the CLI in `~/.local/bin`, `/usr/local/bin` or `/usr/bin`. Run Codex once to populate its model cache. Claude on the server supports Read-only and Workspace write.

Selecting a remote chat can trigger status checks. Sending a turn transfers the prompt, relevant chat history, attachments and selected folder over SSH. The CLI runs with the remote account's access and the selected permission mode. Files stay on the selected machine. A failed connection does not reroute the turn.

## Optional read-only timers

The packaged Mac app can display timers from an existing service on your Tailscale network. Add a top-level `"loops_host": "timers.example.invalid"` field with your service's DNS name. The app checks the HTTPS certificate and requests `/server-loops/status` on port 443 without credentials or redirects. Only Tailscale addresses are accepted. The JSON response must contain a millisecond `generatedAt` timestamp and a `loops` array matching `parse_server_loops` in `loops.py`. This repository does not install a timer service.

## Disable or change a connection

Finish outstanding turns and review scheduled work before changing destinations. Saved chats reference a machine type, so changing its host affects existing chats after restart. Remove the corresponding entry or replace the file contents with `{}` to disable all connections. Restart the app to apply the change.
