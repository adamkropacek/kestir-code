#!/bin/bash
# Finder and the builder use the same interpreter search, independent of shell startup files.
set -eu
for python in /opt/homebrew/bin/python3 /usr/local/bin/python3 \
    /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
    /opt/homebrew/opt/python@3.*/libexec/bin/python3 /usr/local/opt/python@3.*/libexec/bin/python3 \
    "$HOME"/.local/bin/python3 "$HOME"/.local/share/uv/python/cpython-3.*-macos-*/bin/python3 \
    /Library/Developer/CommandLineTools/usr/bin/python3; do
    if [[ -x "$python" ]] && "$python" -I -B -c 'import sqlite3, ssl, sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
        exec "$python" -I -B -u "$@"
    fi
done
echo 'Install Python 3.11 or later from python.org or Homebrew, then try again.' >&2
exit 69
