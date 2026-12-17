# Python in the Apple silicon ZIP

The release ZIP contains its own CPython interpreter, SQLite, OpenSSL and CA certificates. Moving the app keeps them together. The launcher runs Python in isolated mode with bytecode writes disabled. It resolves the interpreter and certificate file relative to the app. No Python installation or first-run download is needed. Provider tools and accounts remain separate.

## Build and verify

On an Apple silicon Mac, install the [source build prerequisites](INSTALL.md#build-from-source-on-macos) and run the following command at the repository root.

```sh
bash macos/build.sh --standalone
```

The build produces `.build/release/KESTIR-CODE-mac-arm64-<version>.zip`. Pass an output directory after `--standalone` to change the destination. The regular `bash macos/build.sh` and source installs use the Mac's Python and skip the runtime download.

The builder checks the SHA-256 digest before opening the archive. It copies selected regular files into `Contents/Resources/python-runtime`, strips temporary upstream build paths from Python configuration data and signs each native module and the interpreter before signing the app. The signatures are ad hoc. The ZIP has no Apple notarization.

The build extracts the ZIP, verifies the app signature and file hashes, then checks the relocated interpreter, SQLite and default HTTPS trust settings with an empty executable search path. To print the installed runtime version, run the following command.

```sh
/bin/bash "/Applications/KESTIR CODE.app/Contents/Resources/python.sh" --version
```

## Updating the runtime

[macos/standalone.py](macos/standalone.py) pins the [Astral release of 15 December 2026](https://github.com/astral-sh/python-build-standalone/releases/tag/20261215) for CPython 3.13.18. The archive includes certifi 2026.10.23 under pip's vendored dependencies. Only its unchanged CA bundle is used. Runtime and trust store updates ship with new app releases.

When upgrading, verify the release asset digest, update the download and version checks, and review the interpreter paths in [macos/python.sh](macos/python.sh). Refresh [the notices](macos/PYTHON_NOTICES.txt) from the matching full distribution and certifi's LICENSE. For this release the full archive is `cpython-3.13.18+20261215-aarch64-apple-darwin-pgo+lto-full.tar.zst` with SHA-256 `6ad47cac88184b0b23167ac7554c3a11f73f455c0df8420f4c32ec18a992759a`. Its `python/PYTHON.json` lists the interpreter license and license paths for linked extensions. The runtime excludes Tk. The builder appends these texts to the app's third-party notices, available in About.
