"""Build a Mac ZIP or install KESTIR CODE. Cargo may download locked dependencies."""
import argparse
import ctypes
import fcntl
import shutil
import sqlite3
import contextlib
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


def version(info):
    text = info["CFBundleShortVersionString"]
    require(isinstance(text, str) and re.fullmatch(r"[0-9]+(?:[.][0-9]+){0,2}", text), "Invalid version")
    parts = tuple(map(int, text.split(".")))
    return parts + (0,) * (3 - len(parts))


def guard_version(candidate, current):
    require(version(candidate) >= version(bundle_info(current)), "Source is older than the installed version")


STATE = Path.home() / "Library/Application Support/KESTIR Core"


def schema():
    path = STATE / "chat.sqlite3"
    if not path.exists():
        return None
    with contextlib.closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=4)) as db:
        db.execute("PRAGMA query_only=ON")
        require(db.execute("PRAGMA quick_check").fetchall() == [("ok",)], "Database check failed")
        tables = {name: tuple(db.execute("SELECT name,type,[notnull],dflt_value,pk FROM pragma_table_info(?)", (name,)))
                  for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return db.execute("PRAGMA user_version").fetchone()[0], tables


def compatible(before, after):
    if before is None or after is None:
        return before == after
    if before[0] != after[0]:
        return False
    for name, old in before[1].items():
        cols = after[1].get(name)
        if cols is None or cols[:len(old)] != old:
            return False
        if any(pk or (required and default is None) for _, _, required, default, pk in cols[len(old):]):
            return False
    return True


def service_ready(marker, fingerprint, since):
    try:
        if marker.is_symlink() or marker.stat().st_mtime_ns < since:
            return False
        info = json.loads(marker.read_text())
        pid, parent = info["pid"], info["parent"]
        if (info["hash"] != fingerprint or type(pid) is not int or type(parent) is not int
                or min(pid, parent) < 2):
            return False
        child = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "ppid="], capture_output=True, timeout=2)
        hosts = subprocess.run(["/usr/bin/pgrep", "-ax", "(KESTIR CODE|KestirLocal)"],
                               capture_output=True, timeout=2)
        return (child.returncode == hosts.returncode == 0 and int(child.stdout) == parent
                and str(parent).encode() in hosts.stdout.split())
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        return False


def open_verified(app, fingerprint, timeout=45):
    since = time.time_ns()
    subprocess.run(["/usr/bin/open", "-g", app], check=True, timeout=15)
    end = time.monotonic() + timeout
    marker = STATE / "service-ready.json"
    while time.monotonic() < end:
        if service_ready(marker, fingerprint, since):
            time.sleep(.5)
            if service_ready(marker, fingerprint, since):
                schema()
                return
        time.sleep(.25)
    raise ValueError("The new local service did not confirm startup")


def start_or_restore(app, new, backup, old, fingerprint, before):
    try:
        open_verified(app, fingerprint)
    except (ValueError, OSError, subprocess.SubprocessError, sqlite3.Error) as failure:
        # Never kill a potentially busy session or roll a changed database back.
        try:
            check_idle()
            require(compatible(before, schema()), "Database changed incompatibly")
            install(backup, restore=True, expected=(app, new, old))
        except (ValueError, OSError, subprocess.SubprocessError, sqlite3.Error) as blocked:
            raise ValueError(f"Startup unconfirmed. Saved build at {backup}. Restore blocked: {blocked}") from failure
        previous = installed_app()
        require(inspect(previous) == old, "Restore verification failed")
        subprocess.run(["/usr/bin/open", "-g", previous], check=True, timeout=15)
        raise ValueError("Startup failed. Previous application restored.") from failure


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
            guard_version(bundle_info(source), current)
            require(new[0] > old[0], "Increase CFBundleVersion before installing changed code")
        check_idle()
        require(BACKUPS.stat().st_dev == APP.parent.stat().st_dev, "Update needs a single volume")
        # No temp cleanup can discard a real backup, even if power is lost after the swap.
        key = uuid.uuid4().hex
        displaced = BACKUPS / f"exchange-{key}.pending"
        saved = BACKUPS / f"build-{old[0] if old else 0}-{key}.saved"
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
            if old:
                require(inspect(displaced) == old, "Backup verification failed")
                rename(displaced, saved, 4)
        except BaseException:
            if old:
                rename(displaced, active, 2)
                if active != current:
                    rename(active, current, 4)
                subprocess.run([REGISTER, "-f", current], check=False)
            else:
                rename(active, displaced, 4)
            raise
        return f"Updated {target}. Backup {saved}" if old else f"Installed {target}"


def save_source(root, digest, directory):
    """Keep only build inputs, never a checkout, profile, logs or credentials."""
    from update import fingerprint, source_files
    require(directory.resolve() == directory, "Unexpected source archive path")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    target = directory / digest
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            stage = Path(tmp) / 'source'
            for path in source_files(root):
                require(path.resolve(strict=True) == path, "Unexpected build input link")
                out = stage / path.relative_to(root)
                out.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, out)
            require(fingerprint(stage) == digest, "Source archive mismatch")
            try:
                rename(stage, target, 4)
            except FileExistsError:
                pass
    require(target.resolve(strict=True) == target and fingerprint(target) == digest,
            "Saved build inputs do not match")
    return target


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
        if args.prepare:
            require(os.getenv('KESTIR_EXPECTED_SOURCE', before) == before, "Update changed before build")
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
                guard_version(info, current)
                env['KESTIR_BUILD_NUMBER'] = str(max(old[0]+1, int(info['CFBundleVersion'])))
        options = ["--standalone"] if args.standalone else []
        subprocess.run(["/bin/bash", CORE / "macos/assemble.sh", source, *options], check=True,
                       stdout=sys.stderr, env=env)
        require(fingerprint(CORE) == before, "Sources changed while building. Retry.")
        new = inspect(source)
        if args.prepare or args.install:
            save_source(CORE, before, BACKUPS.parent / '.sources.noindex')
        if args.prepare:
            print('prepared', flush=True)
            if sys.stdin.readline() != 'install\n':
                return
            installed = False
            try:
                for _ in range(120):
                    try:
                        check_idle()
                        break
                    except ValueError:
                        time.sleep(.25)
                require(fingerprint(CORE) == before, "Update changed")
                before_db = schema()
                result = install(source, expected=(current, old, new))
                installed = True
            finally:
                if not installed and current.exists() and inspect(current) == old:
                    subprocess.run(['/usr/bin/open', '-g', current], check=True)
            if result == "Already installed":
                open_verified(APP, before)
            else:
                start_or_restore(APP, new, Path(result.split('. Backup ', 1)[1]), old, before, before_db)
        elif args.install:
            print(install(source, expected=(current, old, new)))
        else:
            print(package(source, args.package.resolve(), standalone=args.standalone))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError, sqlite3.Error) as err:
        raise SystemExit(str(err))
