# Phone access from a Mac

The Mac runs the session. Keep it awake, connected and signed in to Tailscale. Install the Tailscale macOS app in Applications. Its command-line program must be available at `/Applications/Tailscale.app/Contents/MacOS/Tailscale`. Open **More** in KESTIR CODE.

## Choose a connection

- **Enable private access** uses [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) on port 9443. Connect the phone to the same private network and follow the displayed link.
- **Start Remote Sessions** uses [Tailscale Funnel](https://tailscale.com/docs/features/tailscale-funnel) on port 10000. It puts a pairing page on the public internet. The phone needs no Tailscale client. Review the Funnel prerequisites and your network policy before enabling it.

Leave the service disabled if the selected port or network policy is unfamiliar. Do not expose the desktop server through a proxy.

## Pair and revoke

1. Review the phone control beside each chat's computer name. Existing and new chats can be shared by default. Hide any chat that must stay on the desktop **before** pairing. Check its provider, permissions and remote destination.
2. Scan the QR code or open the displayed address on your phone. Enter the short-lived pairing code. Keep the link and code private.
3. For Remote Sessions, compare the number displayed on both devices. Approve only a match you initiated. A remembered pairing can reconnect and resume public access when the app reopens. Leave that option off on shared devices.
4. Use **Disable access** to revoke access. **New code** disconnects the previous phone. Check your Tailscale settings if a different service already uses the selected port.

A paired phone can see shared history and control shared chats under their current settings. Bypass can run commands and modify files without prompting. A shared remote conversation can carry the same authority on its configured host.

## Optional offline phone dictation

Text input works without a speech model. To enable the microphone on a paired phone, install the following optional dependencies on the Mac. Use the same Python version as the app. In the source folder run `bash macos/python.sh --version` to identify it.

```sh
root="$HOME/.local/share/kestir-code/dictation"
mkdir -p "$root"
bash macos/python.sh -m pip install --target "$root/lib" numpy sherpa-onnx
```

Review the model's terms and download the [Parakeet transducer model from sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8.tar.bz2). Extract the model folder under `$root`. The directory `sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8` must contain `encoder.int8.onnx`, `decoder.int8.onnx`, `joiner.int8.onnx` and `tokens.txt`.

Allow microphone access in the phone browser. Recorded audio travels to the paired Mac for local transcription. Review the resulting draft before sending. Desktop dictation uses macOS speech recognition separately.
