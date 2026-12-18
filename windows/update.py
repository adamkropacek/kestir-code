"""Opt-in update of the Windows app from a local source checkout. Never exposed to the webview.

The checkout is linked only locally by install.ps1 -Source, never by the archive. A check only hashes
source files and, for a clean trusted Git checkout, asks Git at most once per CHECK_EVERY. Nothing from
the checkout runs until the native confirmation is accepted. Output lines are fixed words without paths.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import threading

HERE = Path(__file__).resolve().parent
SHARED = HERE.parent / 'macos' / 'update.py'
CHECK_EVERY = 15 * 60
LOCAL_EVERY = 5
BUILD_TIMEOUT = 30 * 60
INSTALL_TIMEOUT = 5 * 60
DIGEST = re.compile(r'[0-9a-f]{64}')
LOCAL_DIR = re.compile(r'[A-Za-z]:\\[^<>:"/|?*\x00-\x1f]*')
REQUIRED = ('windows/build.ps1', 'windows/install.ps1', 'windows/update.py', 'macos/update.py')
FIXED = ('index.html', 'brand.png', 'brand@2x.png', 'favicon.ico', 'THIRD_PARTY_NOTICES.txt',
         'macos/update.py', 'macos/Info.plist')
PATTERNS = ('*.js', '*.py', 'windows/*.py', 'windows/*.cs', 'windows/*.ps1', 'windows/*.manifest')
SECRETS = frozenset({'CLAUDE_CODE_OAUTH_TOKEN', 'ANTHROPIC_API_KEY', 'OPENAI_API_KEY', 'GH_TOKEN', 'GITHUB_TOKEN'})
KEEP = ('USERPROFILE', 'HOMEDRIVE', 'HOMEPATH', 'HOME', 'APPDATA', 'LOCALAPPDATA', 'ProgramData', 'TEMP', 'TMP',
        'USERNAME', 'USERDOMAIN', 'COMPUTERNAME', 'SSH_AUTH_SOCK', 'HTTP_PROXY', 'HTTPS_PROXY', 'NO_PROXY')


def fingerprint(root):
    """SHA-256 over every source the Windows build consumes."""
    paths = [root / name for name in FIXED]
    for pattern in PATTERNS:
        paths.extend(p for p in root.glob(pattern) if not p.name.startswith('test_'))
    digest = hashlib.sha256()
    for path in sorted(set(paths)):
        digest.update(path.relative_to(root).as_posix().encode() + b'\0')
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def known_dir(names, fallback):
    for name in names:
        value = os.environ.get(name, '')
        if LOCAL_DIR.fullmatch(value):
            return Path(value)
    return Path(fallback)


def system_root():
    return known_dir(('SystemRoot',), 'C:\\Windows')


def powershell():
    return system_root() / 'System32' / 'WindowsPowerShell' / 'v1.0' / 'powershell.exe'


def git_path():
    """Fixed local installations only. Never search PATH, a checkout or a linked directory."""
    system = known_dir(('ProgramW6432', 'ProgramFiles'), 'C:\\Program Files') / 'Git'
    local = Path.home() / 'AppData' / 'Local' / 'Programs' / 'PortableGit'
    for base in (system, local):
        git = base / 'cmd' / 'git.exe'
        try:
            if git.is_file() and git.resolve(strict=True) == git:
                return git
        except (OSError, RuntimeError):
            continue
    return None


def git_env(git):
    """Minimal non-interactive Windows environment for git.exe. No model credentials."""
    system = system_root()
    tools = git.parent.parent / 'usr' / 'bin'
    env = {k: os.environ[k] for k in KEEP if k in os.environ}
    env.update({
        'SystemRoot': str(system), 'WINDIR': str(system),
        'PATH': os.pathsep.join((str(git.parent), str(system / 'System32'))),
        'LC_ALL': 'C', 'GIT_TERMINAL_PROMPT': '0', 'GCM_INTERACTIVE': 'never',
        'GIT_HTTP_LOW_SPEED_LIMIT': '1000', 'GIT_HTTP_LOW_SPEED_TIME': '15'})
    # Git for Windows can otherwise launch an interactive helper selector from a background check.
    manager = git.parent.parent / 'mingw64' / 'bin' / 'git-credential-manager.exe'
    env.update(GIT_CONFIG_COUNT='2', GIT_CONFIG_KEY_0='credential.helper', GIT_CONFIG_VALUE_0='',
               GIT_CONFIG_KEY_1='credential.helper', GIT_CONFIG_VALUE_1='manager' if manager.is_file() else '')
    ssh = system / 'System32' / 'OpenSSH' / 'ssh.exe'
    if not ssh.is_file():
        ssh = tools / 'ssh.exe'
    env['GIT_SSH_COMMAND'] = '"%s" -o BatchMode=yes -o ConnectTimeout=8' % ssh.as_posix()
    false = tools / 'false.exe'
    if false.is_file():
        env.update(GIT_ASKPASS=str(false), SSH_ASKPASS=str(false), SSH_ASKPASS_REQUIRE='never')
    return env


def git_source(root):
    """The shared macOS GitSource, loaded by explicit file path from this installation, with Windows git and env."""
    git = git_path()
    if git is None or not (root / '.git').exists():
        return None
    spec = importlib.util.spec_from_file_location('kestir_shared_update', SHARED)
    shared = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(shared)
    source = shared.GitSource(root)
    source.git, source.env = str(git), git_env(git)
    return source


def load_source(resources):
    """(root, build fingerprint) when install.ps1 -Source linked a local checkout, else None."""
    try:
        info = json.loads((resources / 'source.json').read_text(encoding='utf-8'))
        original = (resources / 'app' / 'windows' / 'source.hash').read_text(encoding='ascii').strip()
        if not (isinstance(info, dict) and set(info) == {'root'} and isinstance(info['root'], str)
                and DIGEST.fullmatch(original)):
            return None
        root = Path(info['root'])
        if (not root.is_absolute() or info['root'].startswith(('\\\\', '//'))
                or root.resolve(strict=True) != root):
            return None
        if not all((root / name).is_file() for name in REQUIRED):
            return None
    except (OSError, ValueError):
        return None
    return root, original


class Updates:
    def __init__(self, resources, say):
        self.say = say
        self.root, self.original = load_source(resources) or (None, None)
        self.git = None
        self.pending = None
        self.child = None
        self.shown = False
        self.lock = threading.Lock()
        self.requested = threading.Event()
        self.stopped = threading.Event()

    def start(self):
        if self.root is None:
            return
        try:
            self.git = git_source(self.root)
        except Exception:  # A broken shared module only disables Git, never the app.
            self.git = None
        if self.git:
            threading.Thread(target=self.poll, daemon=True).start()
            threading.Thread(target=self.watch, daemon=True).start()

    def stop(self):
        self.stopped.set()
        with self.lock:
            child = self.child
        if child and child.poll() is None:
            child.kill()

    def request(self):
        if self.root is None:
            self.say('update hidden')
        else:
            self.requested.set()

    def changed(self):
        try:
            return self.root.resolve(strict=True) == self.root and fingerprint(self.root) != self.original
        except OSError:
            return False

    def poll(self):
        while not self.stopped.is_set():
            found = self.git.check(include_current=self.changed())
            with self.lock:
                self.pending = found
            self.stopped.wait(CHECK_EVERY)

    def announce(self):
        available = self.pending is not None
        if available != self.shown:
            self.shown = available
            self.say('update available' if available else 'update hidden')

    def watch(self):
        while not self.stopped.is_set():
            self.announce()
            if self.requested.wait(LOCAL_EVERY) and not self.stopped.is_set():
                self.requested.clear()
                if self.handle():
                    return

    def source_ready(self):
        """Only build a clean community checkout at the checked origin/main commit."""
        with self.lock:
            pending, self.pending = self.pending, None
        return bool(pending and self.git and self.git.apply(*pending)) and self.changed()

    def handle(self):
        if not self.source_ready():
            self.shown = False
            self.say('update hidden')
            return False
        if self.deploy():
            self.say('update ready')
            return True
        self.shown = False
        self.say('update failed')
        return False

    def deploy(self):
        """Build and verify a new archive, then install it into a new folder. The running copy stays intact."""
        out = self.root / '.build' / ('update-' + secrets.token_hex(4))
        if self.call('build.ps1', '-Verify', '-Output', str(out), timeout=BUILD_TIMEOUT) != 0:
            return False
        try:
            archives = list(out.glob('KESTIR-CODE-windows-x64-*.zip'))
        except OSError:
            return False
        if len(archives) != 1:
            return False
        return self.call('install.ps1', '-Archive', str(archives[0]), '-Source', str(self.root),
                         timeout=INSTALL_TIMEOUT) == 0

    def call(self, script, *args, timeout):
        """Exit code of a checkout script run by the absolute system PowerShell, without a shell. Output is discarded."""
        command = [str(powershell()), '-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass',
                   '-File', str(self.root / 'windows' / script), *args]
        env = {k: v for k, v in os.environ.items() if k.upper() not in SECRETS}
        with self.lock:
            if self.stopped.is_set():
                return None
            try:
                child = self.child = subprocess.Popen(
                    command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    cwd=self.root, env=env)
            except OSError:
                return None
        try:
            return child.wait(timeout)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
            return None


if __name__ == '__main__':
    if len(sys.argv) != 3 or sys.argv[1] != '--fingerprint':
        raise SystemExit(2)
    print(fingerprint(Path(sys.argv[2]).resolve()))
