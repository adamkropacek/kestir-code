"""Plan, stamp and publish the two tested desktop archives from the same commit."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys
import time
import zipfile

REPO = "adamkropacek/kestir-code"
PLIST = Path("macos/Info.plist")
PLATFORMS = ("mac-arm64", "windows-x64")
VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def numbers(value):
    require(VERSION.fullmatch(value), "Expected a three-part version")
    return tuple(map(int, value.split(".")))


def next_version(source, latest):
    previous = numbers(latest)
    if numbers(source) > previous:
        return source
    major, minor, patch = previous
    return f"{major}.{minor}.{patch+1}"


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def api(path):
    return json.loads(run("gh", "api", f"repos/{REPO}/{path}"))


def latest():
    tag = api("releases/latest")["tag_name"]
    require(tag.startswith("v"), "Unexpected release tag")
    numbers(tag[1:])
    return tag


def head():
    sha = os.environ["GITHUB_SHA"]
    require(os.environ["GITHUB_REPOSITORY"] == REPO and os.environ["GITHUB_REF"] == "refs/heads/main"
            and re.fullmatch("[a-f0-9]{40}", sha) and run("git", "rev-parse", "HEAD") == sha,
            "Expected the public main checkout")
    return sha


def plan():
    sha = head()
    tag = latest()
    subprocess.run(["git", "merge-base", "--is-ancestor", tag, sha], check=True)
    # Compare against the last published code, so a failed run is retried on the next push.
    result = subprocess.run(["git", "diff", "--quiet", tag, sha, "--", ".",
                             ":(exclude)*.md", ":(exclude)docs/**", ":(exclude)test_*.py",
                             ":(exclude)macos/tests/**", ":(exclude).github/**", ":(exclude)tools/**"])
    require(result.returncode in (0, 1), "Could not compare release sources")
    if result.returncode == 0:
        print("No unpublished application changes")
        return
    info = plistlib.loads(PLIST.read_bytes())
    version = next_version(info["CFBundleShortVersionString"], tag[1:])
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        print("version=" + version, file=output)
        print("previous=" + tag, file=output)
    print(f"Preparing v{version} after {tag}")


def stamp(version):
    info = plistlib.loads(PLIST.read_bytes())
    source = info["CFBundleShortVersionString"]
    require(numbers(version) >= numbers(source), "Refusing an older build")
    if source != version:
        info["CFBundleShortVersionString"] = version
        # A patch build may be necessary when main changed without a plist bump.
        info["CFBundleVersion"] = str(int(info["CFBundleVersion"]) + max(1, numbers(version)[2] - numbers(source)[2]))
        PLIST.write_bytes(plistlib.dumps(info, sort_keys=False))


def checksum(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare(folder, version):
    numbers(version)
    paths = []
    for platform in PLATFORMS:
        source = folder / f"KESTIR-CODE-{platform}-{version}.zip"
        require(source.is_file() and not source.is_symlink(), "Missing release archive")
        with zipfile.ZipFile(source) as archive:
            require(archive.testzip() is None, "Damaged release archive")
            if platform == "mac-arm64":
                contents = "KESTIR CODE.app/Contents/"
                info = plistlib.loads(archive.read(contents + "Info.plist"))
                require(info["CFBundleShortVersionString"] == version, "Incorrect Mac version")
                require(not json.loads(archive.read(contents + "Resources/source.json"))["root"],
                        "Linked development checkout")
                archive.getinfo(contents + "Resources/python-runtime/bin/python3.13")
            else:
                archive.getinfo("KESTIR CODE/KESTIR CODE.exe")
                archive.getinfo("KESTIR CODE/python/python.exe")
        paths.append((source, folder / f"KESTIR-CODE-{platform}.zip"))
    for source, target in paths:
        require(not target.exists() and not target.is_symlink(), "Unexpected output path")
        source.rename(target)
    sums = folder / "SHA256SUMS.txt"
    with sums.open("x", encoding="ascii") as output:
        for _, path in paths:
            print(f"{checksum(path)}  {path.name}", file=output)
    return [path for _, path in paths] + [sums]


def verify_assets(release, files):
    expected = {p.name: "sha256:" + checksum(p) for p in files}
    actual = {a["name"]: a["digest"] for a in release["assets"] if a["state"] == "uploaded"}
    require(len(release["assets"]) == len(files) and actual == expected, "Uploaded files differ from tested files")


def publish(version, previous):
    sha = head()
    files = prepare(Path("dist"), version)
    require(previous == latest() and numbers(version) > numbers(previous[1:]), "Release changed during build")
    tag = "v" + version
    base = f"https://github.com/{REPO}"
    notes = f"""Download one ZIP below. Both include Python.

- **Mac with Apple silicon, macOS 13 or later** - extract the ZIP and drag KESTIR CODE to Applications. This build is ad hoc signed and has no Apple notarization.
- **Windows x64** - choose Extract All and open KESTIR CODE.exe. Keep the files together. The app is unsigned and needs Microsoft Edge WebView2.

[Installation and checksum verification]({base}/blob/{tag}/INSTALL.md) · [First chat]({base}/blob/{tag}/GETTING_STARTED.md) · [Changes since {previous}]({base}/compare/{previous}...{tag})
"""
    # Never replace an existing public tag or overwrite existing assets on retry.
    require(not run("git", "tag", "--list", tag), "Tag already exists")
    drafts = api("releases?per_page=100")
    draft = next((r for r in drafts if r["tag_name"] == tag), None)
    if draft is None:
        # The list can lag behind creation. Use the ID in the POST response.
        draft = json.loads(run("gh", "api", "--method", "POST", f"repos/{REPO}/releases",
                               "-f", "tag_name=" + tag, "-f", "target_commitish=" + sha,
                               "-f", "name=KESTIR CODE " + version, "-f", "body=" + notes,
                               "-F", "draft=true"))
    require(draft["draft"] and draft["target_commitish"] == sha and draft["tag_name"] == tag,
            "Release belongs to another commit")
    endpoint = "releases/" + str(draft["id"])
    current = {a["name"]: a["digest"] for a in draft["assets"]}
    for path in files:
        if path.name in current:
            require(current[path.name] == "sha256:" + checksum(path), "Review existing draft before retrying")
        else:
            for attempt in range(4):
                try:
                    run("gh", "release", "upload", tag, str(path), "--repo", REPO)
                    break
                except subprocess.CalledProcessError:
                    # A lost response can mean a successful upload. Never overwrite.
                    time.sleep(2**attempt)
                    saved = api(endpoint)
                    require(saved["draft"] and saved["target_commitish"] == sha, "Draft changed")
                    if any(a["name"] == path.name and a["digest"] == "sha256:" + checksum(path)
                           for a in saved["assets"]):
                        break
                    if attempt == 3:
                        raise
    for delay in (0, 1, 2, 4, 8, 16):
        time.sleep(delay)
        saved = api(endpoint)
        if len(saved["assets"]) >= len(files) and all(a.get("digest") for a in saved["assets"]):
            break
    verify_assets(saved, files)
    require(saved["draft"] and saved["target_commitish"] == sha and saved["tag_name"] == tag
            and latest() == previous, "Release changed before publication")
    run("gh", "api", "--method", "PATCH", f"repos/{REPO}/{endpoint}",
        "-F", "draft=false", "-f", "make_latest=true")
    for delay in (0, 1, 2, 4, 8, 16):
        time.sleep(delay)
        release = api("releases/latest")
        if release["tag_name"] == tag and release["id"] == draft["id"]:
            break
    require(release["tag_name"] == tag and release["id"] == draft["id"], "Latest did not advance")
    verify_assets(release, files)
    print(release["html_url"])


if __name__ == "__main__":
    {"plan": plan, "stamp": stamp, "publish": publish}[sys.argv[1]](*sys.argv[2:])
