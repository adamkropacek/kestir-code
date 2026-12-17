"""Build and smoke-test the optional Apple silicon runtime in a fresh staging directory."""
import hashlib
import io
from pathlib import Path
import re
import subprocess
import sys
import tarfile

URL = ("https://github.com/astral-sh/python-build-standalone/releases/download/20261215/"
       "cpython-3.13.18%2B20261215-aarch64-apple-darwin-install_only_stripped.tar.gz")
SHA256 = "d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8"
EXECUTABLE = "bin/python3.13"
LIB = "lib/python3.13/"
CERTS = LIB + "site-packages/pip/_vendor/certifi/cacert.pem"


def destination(name):
    """Select regular files only. No links, headers, package installers or Tcl/Tk."""
    if not name.startswith("python/") or ".." in name.split("/"):
        return None
    path = name.removeprefix("python/")
    if path == CERTS:
        return "cacert.pem"
    if path == EXECUTABLE:
        return path
    if not path.startswith(LIB) or not path.endswith((".py", ".so", "LICENSE.txt")):
        return None
    if path[len(LIB):].startswith(("config-", "site-packages/", "ensurepip/", "idlelib/",
                                   "tkinter/", "turtledemo/", "turtle.py", "lib-dynload/_tkinter.")):
        return None
    return path


def unpack(contents, runtime):
    if hashlib.sha256(contents).hexdigest() != SHA256:
        raise ValueError("Python archive SHA-256 mismatch")
    runtime.mkdir()
    with tarfile.open(fileobj=io.BytesIO(contents), mode="r:gz") as archive:
        for member in archive:
            relative = destination(member.name) if member.isfile() else None
            if not relative:
                continue
            path = runtime / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            data = archive.extractfile(member).read()
            if path.name.startswith("_sysconfigdata_"):
                data = re.sub(rb"(?:/private)?/var/folders/[^/]+/[^/]+/T/[^/]+/", b"/build/", data)
            with path.open("xb") as f:
                f.write(data)
            if relative == EXECUTABLE or path.suffix == ".so":
                path.chmod(0o755)
                subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", path],
                               check=True, stderr=subprocess.PIPE)
                subprocess.run(["/usr/bin/codesign", "--verify", "--strict", path], check=True)


def bundle(resources):
    contents = subprocess.check_output([
        "/usr/bin/curl", "-q", "--fail", "--silent", "--show-error", "--location",
        "--proto", "=https", "--retry", "2", "--max-time", "180", URL])
    unpack(contents, resources / "python-runtime")
    with (resources / "THIRD_PARTY_NOTICES.txt").open("ab") as notices:
        notices.write(b"\n\n" + Path(__file__).with_name("PYTHON_NOTICES.txt").read_bytes())


def check_runtime(resources, home):
    """Run after ZIP extraction, away from the build tree and with no Python on PATH."""
    test = """
import pathlib, sqlite3, ssl, sys
runtime = pathlib.Path(sys.argv[1])
assert pathlib.Path(sys.executable).is_relative_to(runtime)
assert sys.version_info[:3] == (3, 13, 18)
assert sys.flags.isolated and sys.dont_write_bytecode
assert sqlite3.connect(':memory:').execute('SELECT 42').fetchone() == (42,)
assert pathlib.Path(ssl.get_default_verify_paths().cafile) == runtime / 'cacert.pem'
ctx = ssl.create_default_context()
assert ctx.check_hostname and ctx.verify_mode == ssl.CERT_REQUIRED and ctx.get_ca_certs()
"""
    subprocess.run(["/bin/bash", resources / "python.sh", "-c", test, resources / "python-runtime"],
                   cwd=home, env={"HOME": str(home), "PATH": "/nonexistent"}, timeout=30, check=True)


if __name__ == "__main__":
    bundle(Path(sys.argv[1]))
