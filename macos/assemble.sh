#!/bin/bash
# Internal compiler. Only deploy.py owns the private staging directory.
set -euo pipefail
umask 077
here=$(cd "$(dirname "$0")" && pwd)
core=$(dirname "$here")
if [[ -z "${DEVELOPER_DIR:-}" && -x /Library/Developer/CommandLineTools/usr/bin/swiftc ]]; then
    export DEVELOPER_DIR=/Library/Developer/CommandLineTools
fi
export PATH="/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"
app="${1:?Use build.sh}"
[[ "$app" == "$core/.build/.assemble-"*"/KESTIR CODE.app" && ! -e "$app" && ! -L "$app" ]] || exit 2
resources="$app/Contents/Resources"
mkdir -p "$app/Contents/MacOS" "$resources"
cp "$here/Info.plist" "$app/Contents/"
/usr/bin/plutil -lint "$app/Contents/Info.plist"
if [[ -n "${KESTIR_BUILD_NUMBER:-}" ]]; then
    /usr/bin/plutil -replace CFBundleVersion -string "$KESTIR_BUILD_NUMBER" "$app/Contents/Info.plist"
fi
"$KESTIR_PYTHON" -I -B "$here/update.py" "$resources/source.json"
cp "$here/update.py" "$here/python.sh" "$here/serve.py" "$core/core.py" "$core/providers.py" "$core/index.html" "$resources/"
cp "$here/icon.icns" "$core/brand.png" "$core/brand@2x.png" "$resources/"
for module in completion.py result_checks.py run_history.py run_record.py ecosystem.py pc.py server_host.py server_worker.py extensions.py machines.py machine_local.py machines.js live_run.py schedules.py schedules.js permission.js queue.js favicon.ico workspace.py import_history.py extras.js insights.js loops.py controls.js markdown.js viewer.js \
              starter.js accounts.js accounts.py account_keys.py model_api.py ollama_local.py provider_setup.py connections.py overview.js outputs.py output_formats.py output_preview.py sources.py events.py mobile.py phone_targets.py phone_targets.js phone_mic.js phone_parakeet.py bridge.py remote_sessions.py funnel.py THIRD_PARTY_NOTICES.txt; do
    cp "$core/$module" "$resources/"
done
if [[ "${2:-}" == --standalone ]]; then
    "$KESTIR_PYTHON" -I -B "$here/standalone.py" "$resources"
fi
/usr/bin/nice -n 15 /usr/bin/swiftc -j 1 -num-threads 1 \
    -target "$(/usr/bin/uname -m)-apple-macosx13.0" -framework CoreImage \
    "$here/PhoneQR.swift" -o "$resources/phone-qr"
/usr/bin/codesign --force --sign - --timestamp=none "$resources/phone-qr"
/usr/bin/nice -n 15 /usr/bin/swiftc -j 1 -num-threads 1 \
    -target "$(/usr/bin/uname -m)-apple-macosx13.0" \
    "$here/PDFPage.swift" -o "$resources/pdf-page"
/usr/bin/codesign --force --sign - --timestamp=none "$resources/pdf-page"
meter="$core/.build/usage-meter"
if [[ ! -x "$meter" || "$core/meter/kestir_usage.rs" -nt "$meter" || "$core/usage-meter.rs" -nt "$meter" || "$core/meter/Cargo.toml" -nt "$meter" || "$core/build-meter.sh" -nt "$meter" || "$core/meter/Cargo.lock" -nt "$meter" ]]; then
    /bin/zsh "$core/build-meter.sh"
fi
/usr/bin/install -m 700 "$meter" "$resources/usage-meter"
/usr/bin/nice -n 15 /usr/bin/swiftc -j 1 -num-threads 1 -parse-as-library \
    -target "$(/usr/bin/uname -m)-apple-macosx13.0" -framework AppKit -framework WebKit \
    -framework Speech -framework AVFoundation \
    "$here/KestirLocal.swift" "$here/UpdateFlow.swift" "$here/FullScreen.swift" "$here/Dictation.swift" -o "$app/Contents/MacOS/KESTIR CODE"
/usr/bin/codesign --force --sign - --timestamp=none "$app"
/usr/bin/codesign --verify --deep --strict "$app"
