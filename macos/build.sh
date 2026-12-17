#!/bin/bash
# Package by default. Only --install and --restore change /Applications.
set -euo pipefail
umask 077
here=$(cd "$(dirname "$0")" && pwd -P)
case "${1-}" in
    --install|--restore|--help) ;;
    -*) echo "Usage: build.sh [output-directory | --install [--updates] | --restore saved-path]" >&2; exit 2 ;;
    *) [[ $# -le 1 ]] || exit 2
       set -- --package "${1:-$here/../.build/release}" ;;
esac
exec /bin/bash "$here/python.sh" "$here/deploy.py" "$@"
