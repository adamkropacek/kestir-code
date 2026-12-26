"""Private native update channel. Never exposed to the webview or phone."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading

_CLT_GIT = '/Library/Developer/CommandLineTools/usr/bin/git'
GIT = _CLT_GIT if os.access(_CLT_GIT, os.X_OK) else '/usr/bin/git'
TRUSTED = ('git@github.com:adamkropacek/kestir-code.git', 'https://github.com/adamkropacek/kestir-code.git')
CHECK_EVERY = 15 * 60
SHA = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')
MAIN, TRACKING = 'refs/heads/main', 'refs/remotes/origin/main'


def source_files(root):
    paths = [root / name for name in (
        'index.html', 'brand.png', 'brand@2x.png', 'favicon.ico', 'THIRD_PARTY_NOTICES.txt',
        'usage-meter.rs', 'build-meter.sh', 'meter/Cargo.lock', 'meter/Cargo.toml',
        'meter/kestir_usage.rs', 'macos/icon.icns', 'macos/Info.plist', 'macos/PYTHON_NOTICES.txt')]
    for pattern in ('*.js', '*.py', 'macos/*.swift', 'macos/*.py', 'macos/*.sh'):
        paths.extend(p for p in root.glob(pattern) if not p.name.startswith('test_'))
    return sorted(paths)


def fingerprint(root):
    digest = hashlib.sha256()
    for path in source_files(root):
        digest.update(str(path.relative_to(root)).encode() + b'\0')
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


class GitSource:
    """Opt-in fast-forward of a clean source checkout of trusted origin/main. Never resets, stashes or forces."""
    git = GIT
    trusted = TRUSTED

    def __init__(self, root):
        self.root = root
        self.lock = threading.Lock()
        self.env = {
            'PATH': '/usr/bin:/bin:/usr/sbin:/sbin', 'LC_ALL': 'C',
            'GIT_TERMINAL_PROMPT': '0', 'GIT_ASKPASS': '/usr/bin/false',
            'SSH_ASKPASS': '/usr/bin/false', 'SSH_ASKPASS_REQUIRE': 'never',
            'GIT_SSH_COMMAND': '/usr/bin/ssh -o BatchMode=yes -o ConnectTimeout=8',
            'GIT_HTTP_LOW_SPEED_LIMIT': '1000', 'GIT_HTTP_LOW_SPEED_TIME': '15'}
        self.env.update((k, os.environ[k]) for k in ('HOME', 'USER', 'SSH_AUTH_SOCK') if k in os.environ)

    def run(self, *args, timeout=10):
        """Output of git, or None on any failure. Stderr is discarded so nothing sensitive is logged."""
        command = [self.git, '-c', 'core.hooksPath=/dev/null', '-c', 'core.fsmonitor=false',
                   '-c', 'gc.auto=0', '-c', 'maintenance.auto=false', '-C', str(self.root), *args]
        try:
            done = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, env=self.env, cwd=self.root, timeout=timeout)
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout.decode(errors='replace').strip() if done.returncode == 0 else None

    def local(self):
        """HEAD SHA when the checkout is exactly root, on main tracking trusted origin/main, with a clean tree."""
        top = self.run('rev-parse', '--show-toplevel')
        if not top or Path(top).resolve() != self.root.resolve():
            return None
        if self.run('symbolic-ref', '--quiet', 'HEAD') != MAIN:
            return None
        if self.run('rev-parse', '--symbolic-full-name', 'main@{upstream}') != TRACKING:
            return None
        urls = (self.run('remote', 'get-url', '--all', 'origin') or '').splitlines()
        if len(urls) != 1 or urls[0] not in self.trusted:
            return None
        if self.run('status', '--porcelain', '--untracked-files=all', '--ignore-submodules=none') != '':
            return None
        head = self.run('rev-parse', '--verify', 'HEAD^{commit}')
        return head if head and SHA.fullmatch(head) else None

    def tracking(self):
        return self.run('rev-parse', '--verify', '--quiet', TRACKING + '^{commit}')

    def check(self, *, include_current=False):
        """Check clean HEAD against remote main, including a retry of the same commit when requested."""
        with self.lock:
            head = self.local()
            if not head:
                return None
            line = (self.run('ls-remote', '--exit-code', 'origin', MAIN, timeout=20) or '').split()
            if len(line) != 2 or line[1] != MAIN or not SHA.fullmatch(line[0]):
                return None
            sha = line[0]
            if sha == head:
                return (head, sha) if include_current and self.tracking() == sha else None
            if self.run('fetch', '--quiet', '--no-tags', '--no-recurse-submodules',
                        'origin', '+%s:%s' % (MAIN, TRACKING), timeout=60) is None:
                return None
            if self.tracking() != sha or self.run('merge-base', '--is-ancestor', head, sha) is None:
                return None
            return (head, sha) if self.local() == head else None

    def apply(self, head, sha):
        """Fast-forward HEAD to sha only if everything still matches what check() saw."""
        with self.lock:
            if not SHA.fullmatch(sha) or self.local() != head or self.tracking() != sha:
                return False
            if sha == head:
                return True
            if self.run('merge-base', '--is-ancestor', head, sha) is None:
                return False
            if self.run('merge', '--ff-only', '--no-overwrite-ignore', '--no-edit', '--quiet', sha, timeout=30) is None:
                return False
            return self.run('rev-parse', '--verify', 'HEAD^{commit}') == sha


class Updates:
    def __init__(self, resources):
        self.prepared = threading.Event()
        self.root = None
        self.child = None
        self.git = None
        self.pending = None
        self.lock = threading.Lock()
        self.requested = threading.Event()
        self.expected = None
        self.built = None
        self.resources = resources
        config = resources / 'source.json'
        if config.is_file():
            info = json.loads(config.read_text())
            if info.get('root'):
                self.root = Path(info['root'])
                self.original = info['hash']
                if (self.root / '.git').exists() and os.access(GIT, os.X_OK):
                    self.git = GitSource(self.root)
                    threading.Thread(target=self.poll, daemon=True).start()
                    threading.Thread(target=self.watch, daemon=True).start()

    def preview(self):
        if self.root is None:
            return 'portable'
        if not self.git:
            return 'unavailable'
        with self.lock:
            if self.pending:
                return 'git ' + self.pending[1]
        try:
            if self.root.resolve(strict=True) == self.root and fingerprint(self.root) == self.original:
                return 'current'
        except (OSError, RuntimeError):
            pass
        return 'unavailable'

    def changed(self):
        try:
            return self.root.resolve(strict=True) == self.root and fingerprint(self.root) != self.original
        except (OSError, RuntimeError):
            return False

    def poll(self):
        while True:
            found = self.git.check(include_current=self.changed())
            with self.lock:
                self.pending = found
            threading.Event().wait(CHECK_EVERY)

    def source_ready(self):
        """Only build a clean public checkout at the checked origin/main commit."""
        expected = getattr(self, 'expected', None)
        with self.lock:
            if expected and (not self.pending or self.pending[1] != expected):
                return False
            pending, self.pending = self.pending, None
        return bool(pending and self.git and self.git.apply(*pending)) and self.changed()

    def watch(self):
        shown = False
        while True:
            changed = self.pending is not None
            if changed != shown:
                print('update available' if changed else 'update hidden', flush=True)
                shown = changed
            if not self.requested.wait(4):
                continue
            self.requested.clear()
            try:
                if not self.source_ready():
                    print('update failed' if self.expected else 'update hidden', flush=True)
                    shown = bool(self.expected)
                    continue
                self.built = fingerprint(self.root)
                self.child = subprocess.Popen(
                    [sys.executable, '-I', '-B', self.root / 'macos/deploy.py', '--prepare'],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    start_new_session=True, env=dict(os.environ, KESTIR_EXPECTED_SOURCE=self.built))
                timer = threading.Timer(300, self.child.kill)
                timer.start()
                try:
                    ready = self.child.stdout.readline() == b'prepared\n'
                finally:
                    timer.cancel()
                if ready and self.built == fingerprint(self.root):
                    self.prepared.set()
                    print('update ready', flush=True)
                    return
                self.child.stdin.close()
                self.child.wait()
            except (OSError, RuntimeError):
                if self.child and self.child.stdin:
                    self.child.stdin.close()
            print('update failed', flush=True)

    def can_apply(self):
        if not self.prepared.is_set() or self.child.poll() is not None:
            return False
        try:
            if self.root.resolve(strict=True) == self.root and fingerprint(self.root) == self.built:
                return True
        except (OSError, RuntimeError):
            pass
        self.child.stdin.close()
        self.prepared.clear()
        threading.Thread(target=self.watch, daemon=True).start()
        return False

    def retry_if_exited(self):
        # watch() returns at ready. A dead installer needs a fresh watcher for Retry.
        if self.prepared.is_set() and self.child.poll() is not None:
            self.prepared.clear()
            threading.Thread(target=self.watch, daemon=True).start()

    def commit(self):
        # can_apply() ran before interrupting work. deploy.py must handle a late
        # source change itself so it can reopen the previous application.
        if self.prepared.is_set() and self.child.poll() is None:
            self.child.stdin.write(b'install\n')
            self.child.stdin.close()


if __name__ == '__main__':
    root = Path(__file__).resolve().parents[1]
    Path(sys.argv[1]).write_text(json.dumps(dict(root=os.getenv('KESTIR_LOCAL_SOURCE'), hash=fingerprint(root))))
