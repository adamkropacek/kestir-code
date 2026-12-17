"""Build a Mac ZIP or install KESTIR CODE. Cargo may download locked dependencies."""
import argparse
import ctypes
import fcntl
import hashlib
import os
from pathlib import Path
import plistlib
import re
import subprocess
import tempfile
import uuid
import sys
import time
import json

CORE = Path(__file__).resolve().parents[1]
APP = Path("/Applications/KESTIR CODE.app")
LEGACY_NAME = "KESTIR CODE Local.app"
BACKUPS = CORE / "release/.rollback.noindex"
REGISTER = "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister"
BUNDLE = "local.kestir.code.local"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def installed_app():
    legacy = APP.with_name(LEGACY_NAME)
    require(not APP.is_symlink() and not legacy.is_symlink(), "Unexpected installation link")
    require(not (APP.exists() and legacy.exists()), "Both KESTIR CODE applications exist")
    return legacy if legacy.exists() else APP


def bundle_info(app):
    return plistlib.loads((app / "Contents/Info.plist").read_bytes())


def inspect(app):
    require(app.resolve(strict=True) == app, "Unexpected bundle path")
    info = bundle_info(app)
    require(info["CFBundleIdentifier"] == BUNDLE and info["CFBundleExecutable"] in {"KESTIR CODE", "KestirLocal"}
            and info["CFBundlePackageType"] == "APPL", "Expected KESTIR CODE")
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", app], check=True)
    h = hashlib.sha256()
    for f in sorted(app.rglob("*")):
        require(not f.is_symlink(), "Unexpected link in bundle")
        if f.is_file():
            h.update(os.fsencode(f.relative_to(app)) + b"\0" + hashlib.sha256(f.read_bytes()).digest())
    return int(info["CFBundleVersion"]), h.hexdigest()


def package(app, output, *, standalone=False):
    """Keep the build output as a single ZIP, even for an explicit QA directory."""
    expected = inspect(app)
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    version = bundle_info(app)["CFBundleShortVersionString"]
    require(re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,2}", version), "Invalid bundle version")
    platform = "mac-arm64" if standalone else "mac"
    target = output / f"KESTIR-CODE-{platform}-{version}.zip"
    require(not target.is_symlink(), "Unexpected ZIP link")
    with tempfile.TemporaryDirectory(prefix=".package-", dir=output) as temp:
        temp = Path(temp)
        candidate = temp / "candidate.zip"
        subprocess.run(["/usr/bin/ditto", "-c", "-k", "--norsrc", "--keepParent", app, candidate], check=True)
        subprocess.run(["/usr/bin/ditto", "-x", "-k", candidate, temp], check=True)
        require(inspect(temp / APP.name) == expected, "ZIP verification failed")
        if standalone:
            from standalone import check_runtime
            check_runtime(temp / APP.name / "Contents/Resources", temp)
        os.replace(candidate, target)
    return target


def rename(src, dst, flags):
    # APFS renamex_np: RENAME_SWAP for replacement, RENAME_EXCL for first install.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renamex_np(os.fsencode(src), os.fsencode(dst), flags):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def check_idle():
    result = subprocess.run(["/usr/bin/pgrep", "-ax", "(KESTIR CODE|KestirLocal)"], stdout=subprocess.DEVNULL)
    require(result.returncode == 1, "KESTIR CODE is open. Finish the queue and quit before updating.")


def install(source, *, restore=False, expected=None):
    """Exchange on one volume. Keep the displaced bundle intact without the .app extension."""
    require(BACKUPS.resolve() == BACKUPS, "Unexpected backup path")
    if restore:
        require(source.is_relative_to(BACKUPS) and source.suffix == ".saved", "Use a saved local backup")
    new = inspect(source)
    target = APP
    if restore and bundle_info(source).get("CFBundleName") == Path(LEGACY_NAME).stem:
        target = APP.with_name(LEGACY_NAME)
    BACKUPS.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (BACKUPS / ".update.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = installed_app()
        old = inspect(current) if current.exists() else None
        require(expected is None or expected == (current, old, new), "Update changed")
        if new == old and current == target:
            return "Already installed"
        if old and new != old and not restore:
            require(new[0] > old[0], "Increase CFBundleVersion before installing changed code")
        check_idle()
        require(BACKUPS.stat().st_dev == APP.parent.stat().st_dev, "Update needs a single volume")
        # No temp cleanup can discard a real backup, even if power is lost after the swap.
        displaced = BACKUPS / f"build-{old[0] if old else 0}-{uuid.uuid4().hex}.saved"
        subprocess.run(["/usr/bin/ditto", source, displaced], check=True)
        require(inspect(displaced) == new, "Staging verification failed")
        check_idle()
        require(installed_app() == current and (inspect(current) if current.exists() else None) == old,
                "Installed application changed")
        # Swap at the known path, then move exclusively so no second icon or overwrite is possible.
        active = current if old else target
        rename(displaced, active, 2 if old else 4)
        try:
            if active != target:
                rename(active, target, 4)
                active = target
            require(inspect(target) == new, "Installed verification failed")
            subprocess.run([REGISTER, "-f", target], check=True)
        except BaseException:
            if old:
                rename(displaced, active, 2)
                if active != current:
                    rename(active, current, 4)
                subprocess.run([REGISTER, "-f", current], check=False)
            else:
                rename(active, displaced, 4)
            raise
        return f"Updated {target}. Backup {displaced}" if old else f"Installed {target}"


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--prepare", action="store_true")
    action.add_argument("--install", action="store_true")
    action.add_argument("--restore", type=Path)
    action.add_argument("--package", type=Path)
    parser.add_argument("--updates", action="store_true", help="Link this checkout for in-app updates with --install")
    parser.add_argument("--standalone", action="store_true", help="Bundle Python in an Apple silicon ZIP")
    args = parser.parse_args()
    if args.standalone and (not args.package or os.uname().machine != "arm64"):
        parser.error("--standalone requires --package on Apple silicon")
    if args.updates and not args.install:
        parser.error("--updates requires --install")
    if args.restore:
        print(install(args.restore.absolute(), restore=True))
        return
    build = CORE / ".build"
    build.mkdir(mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".assemble-", dir=build) as work:
        source = Path(work) / APP.name
        sys.path.insert(0, str(CORE / 'macos'))
        from update import fingerprint
        before = fingerprint(CORE)
        env = dict(os.environ, KESTIR_PYTHON=sys.executable)
        env.pop('KESTIR_LOCAL_SOURCE', None)
        env.pop('KESTIR_BUILD_NUMBER', None)
        if args.install or args.prepare:
            if args.updates or args.prepare:
                env['KESTIR_LOCAL_SOURCE'] = str(CORE)
            current = installed_app()
            require(not args.prepare or current.exists(), "No installed application to update")
            old = inspect(current) if current.exists() else None
            if old:
                manifest = current / 'Contents/Resources/source.json'
                if (current == APP and manifest.exists()
                        and json.loads(manifest.read_text()) == dict(root=env.get('KESTIR_LOCAL_SOURCE'), hash=before)):
                    print("Already installed")
                    return
                info = plistlib.loads((CORE / 'macos/Info.plist').read_bytes())
                env['KESTIR_BUILD_NUMBER'] = str(max(old[0]+1, int(info['CFBundleVersion'])))
        options = ["--standalone"] if args.standalone else []
        subprocess.run(["/bin/bash", CORE / "macos/assemble.sh", source, *options], check=True,
                       stdout=sys.stderr, env=env)
        require(fingerprint(CORE) == before, "Sources changed while building. Retry.")
        new = inspect(source)
        if args.prepare:
            print('prepared', flush=True)
            if sys.stdin.readline() != 'install\n':
                return
            reopen, verified = current, old
            try:
                for _ in range(120):
                    try:
                        check_idle()
                        break
                    except ValueError:
                        time.sleep(.25)
                require(fingerprint(CORE) == before, "Update changed")
                install(source, expected=(current, old, new))
                reopen, verified = APP, new
            finally:
                if reopen.exists() and inspect(reopen) == verified:
                    subprocess.run(['/usr/bin/open', '-g', reopen], check=True)
        elif args.install:
            print(install(source, expected=(current, old, new)))
        else:
            print(package(source, args.package.resolve(), standalone=args.standalone))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as err:
        raise SystemExit(str(err))
