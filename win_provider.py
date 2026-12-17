"""Local CLI launch on Windows. Imported by providers only when os.name == "nt".

No cmd.exe, PowerShell or PATH lookup: the CLI is a trusted absolute .exe, or an
npm package script run by an absolute node.exe. Every run is placed in a Job
Object before its first instruction, so Stop, timeouts and the end of a run
terminate all descendants. Path checks are pure where possible so they can be
tested on any platform; Win32 calls are loaded lazily.
"""

import ntpath
import os
import re
import stat
import subprocess
from pathlib import Path, PureWindowsPath

REPARSE_POINT = 0x400
DIRECTORY = 0x10
_DRIVE_REMOVABLE, _DRIVE_FIXED = 2, 3
_ADMINISTRATORS = "S-1-5-32-544"
_CREATE_SUSPENDED, _CREATE_NO_WINDOW = 0x00000004, 0x08000000

# Matches pc.py: the user's own installs, never the selected project or PATH.
_NATIVE = r"{USERPROFILE}\.local\bin\{name}.exe"
_NODES = (r"{LOCALAPPDATA}\Programs\node\node.exe", r"{PROGRAMFILES}\nodejs\node.exe")
_SCRIPTS = {
    "codex": r"{APPDATA}\npm\node_modules\@openai\codex\bin\codex.js",
    "claude": r"{APPDATA}\npm\node_modules\@anthropic-ai\claude-code\cli.js",
}

# Never forward API billing keys, proxies, NODE_OPTIONS or PYTHON* options.
_KEEP = ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERPROFILE",
         "APPDATA", "LOCALAPPDATA", "USERNAME", "USERDOMAIN", "HOMEDRIVE", "HOMEPATH", "PROGRAMFILES",
         "PROGRAMFILES(X86)", "PROGRAMW6432", "PROGRAMDATA", "COMMONPROGRAMFILES",
         "COMMONPROGRAMFILES(X86)", "COMMONPROGRAMW6432", "PROCESSOR_ARCHITECTURE",
         "NUMBER_OF_PROCESSORS", "OS", "COMPUTERNAME", "PUBLIC", "ALLUSERSPROFILE")
_RESERVED = re.compile(r"(?i)(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|(?:COM|LPT)[0-9¹²³]) *(?:\..*)?")
_BAD_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')


def valid_path(value):
    """Absolute drive path below a drive root. No UNC/device paths, '..', streams or reserved names."""
    if not isinstance(value, (str, os.PathLike)):
        return False
    text = os.fspath(value)
    if not isinstance(text, str) or len(text) > 1024 or "/" in text:
        return False
    path = PureWindowsPath(text)
    if not re.fullmatch(r"[A-Za-z]:", path.drive) or path.root != "\\" or len(path.parts) < 2:
        return False
    if text.endswith("\\") or ntpath.normpath(text) != text:
        return False
    for part in path.parts[1:]:
        if (part in (".", "..") or part.endswith((" ", ".")) or _BAD_CHARS.search(part)
                or _RESERVED.fullmatch(part)):
            return False
    return True


def _components(path):
    parts = PureWindowsPath(path).parts
    current = parts[0]
    for part in parts[1:]:
        current = ntpath.join(current, part)
        yield current


def _attributes(path):
    return getattr(os.lstat(path), "st_file_attributes", 0)


def _local_drive(path):
    return _win32().kernel32.GetDriveTypeW(PureWindowsPath(path).drive + "\\") in (_DRIVE_REMOVABLE, _DRIVE_FIXED)


def check_folder(path):
    """An existing local folder with no junction, symlink or cloud placeholder on the way."""
    text = os.fspath(path)
    if not valid_path(text) or not _local_drive(text):
        return False
    try:
        for part in _components(text):
            attributes = _attributes(part)
            if not attributes & DIRECTORY or attributes & REPARSE_POINT:
                return False
    except OSError:
        return False
    return True


def trusted_file(path):
    """A regular local file, reached without reparse points. Never resolved through PATH or cwd."""
    text = os.fspath(path)
    if not valid_path(text) or not _local_drive(text):
        return False
    try:
        *folders, target = _components(text)
        for part in folders:
            attributes = _attributes(part)
            if not attributes & DIRECTORY or attributes & REPARSE_POINT:
                return False
        info = os.lstat(target)
        return (stat.S_ISREG(info.st_mode) and info.st_size > 0
                and not getattr(info, "st_file_attributes", 0) & REPARSE_POINT)
    except OSError:
        return False


def _expand(template, environ, **extra):
    values = {key: environ.get(key, "") for key in ("USERPROFILE", "LOCALAPPDATA", "APPDATA", "PROGRAMFILES")}
    if not all(values[key] for key in re.findall(r"\{([A-Z]+)\}", template) if key in values):
        return None
    path = template.format(**values, **extra)
    return path if valid_path(path) else None


def resolve(name, environ=None, *, trusted=trusted_file):
    """Absolute argv prefix for the CLI, or None if it is not installed in a trusted location."""
    if name not in _SCRIPTS:
        return None
    environ = os.environ if environ is None else environ
    native = _expand(_NATIVE, environ, name=name)
    if native and trusted(native):
        return [native]
    script = _expand(_SCRIPTS[name], environ)
    if not script or not trusted(script):
        return None
    for template in _NODES:
        node = _expand(template, environ)
        if node and trusted(node):
            return [node, script]
    return None


def environment(name, command, environ=None):
    """Minimal child environment: system variables and a PATH without relative or UNC entries."""
    environ = os.environ if environ is None else environ
    upper = {key.upper(): value for key, value in environ.items()}
    env = {key: upper[key] for key in _KEEP if upper.get(key)}
    root = upper.get("SYSTEMROOT", r"C:\Windows")
    entries = [ntpath.dirname(command[0]), ntpath.join(root, "System32"), root,
               ntpath.join(root, r"System32\Wbem"), ntpath.join(root, r"System32\WindowsPowerShell\v1.0")]
    entries += upper.get("PATH", "").split(";")
    seen, path = set(), []
    for entry in entries:
        entry = entry.strip().strip('"')
        if entry and entry.lower() not in seen and valid_path(entry.rstrip("\\") or entry):
            seen.add(entry.lower())
            path.append(entry)
    env["PATH"] = ";".join(path)
    if name == "claude":
        # Same account boundary as the existing SSH worker. Never expose it to Codex or the UI.
        if upper.get("CLAUDE_CODE_OAUTH_TOKEN"):
            env["CLAUDE_CODE_OAUTH_TOKEN"] = upper["CLAUDE_CODE_OAUTH_TOKEN"]
        bash = upper.get("CLAUDE_CODE_GIT_BASH_PATH", "")
        if valid_path(bash) and bash.lower().endswith("\\bash.exe") and os.path.isfile(bash):
            env["CLAUDE_CODE_GIT_BASH_PATH"] = bash
    env.update(TERM="dumb", DO_NOT_TRACK="1", NoDefaultCurrentDirectoryInExePath="1")
    return env


class _Win32:
    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ctypes = ctypes
        k = self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        a = self.advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        self.ntdll = ctypes.WinDLL("ntdll")
        handle, dword, ptr = wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p
        for fn, args, res in (
                (k.GetDriveTypeW, (wintypes.LPCWSTR,), wintypes.UINT),
                (k.CreateJobObjectW, (ptr, wintypes.LPCWSTR), handle),
                (k.SetInformationJobObject, (handle, ctypes.c_int, ptr, dword), wintypes.BOOL),
                (k.AssignProcessToJobObject, (handle, handle), wintypes.BOOL),
                (k.TerminateJobObject, (handle, wintypes.UINT), wintypes.BOOL),
                (k.OpenProcess, (dword, wintypes.BOOL, dword), handle),
                (k.CloseHandle, (handle,), wintypes.BOOL),
                (k.LocalFree, (ptr,), ptr),
                (k.GetCurrentProcess, (), handle),
                (self.ntdll.NtResumeProcess, (handle,), ctypes.c_long),
                (a.OpenProcessToken, (handle, dword, ctypes.POINTER(handle)), wintypes.BOOL),
                (a.GetTokenInformation, (handle, ctypes.c_int, ptr, dword, ctypes.POINTER(dword)), wintypes.BOOL),
                (a.ConvertSidToStringSidW, (ptr, ctypes.POINTER(ptr)), wintypes.BOOL),
                (a.GetNamedSecurityInfoW, (wintypes.LPCWSTR, ctypes.c_int, dword, ctypes.POINTER(ptr),
                                           ctypes.POINTER(ptr), ctypes.POINTER(ptr), ctypes.POINTER(ptr),
                                           ctypes.POINTER(ptr)), dword)):
            fn.argtypes, fn.restype = args, res

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", dword), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", dword),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", dword), ("SchedulingClass", dword)]

        class Extended(ctypes.Structure):
            _fields_ = [("BasicLimitInformation", Basic), ("IoInfo", ctypes.c_uint64 * 6),
                        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]
        self.Extended = Extended

    def error(self):
        return self.ctypes.WinError(self.ctypes.get_last_error())

    def sid_string(self, sid):
        ctypes = self.ctypes
        text = ctypes.c_void_p()
        if not self.advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise self.error()
        try:
            return ctypes.wstring_at(text.value)
        finally:
            self.kernel32.LocalFree(text)

    def user_sid(self):
        ctypes = self.ctypes
        token = ctypes.c_void_p()
        if not self.advapi32.OpenProcessToken(self.kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
            raise self.error()
        try:
            from ctypes import wintypes
            size = wintypes.DWORD()
            self.advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser
            buffer = ctypes.create_string_buffer(size.value)
            if not self.advapi32.GetTokenInformation(token, 1, ctypes.cast(buffer, ctypes.c_void_p),
                                                     size, ctypes.byref(size)):
                raise self.error()
            return self.sid_string(ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0])
        finally:
            self.kernel32.CloseHandle(token)

    def owner_sid(self, path):
        ctypes = self.ctypes
        owner, descriptor = ctypes.c_void_p(), ctypes.c_void_p()
        # SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION
        code = self.advapi32.GetNamedSecurityInfoW(str(path), 1, 1, ctypes.byref(owner), None, None, None,
                                                   ctypes.byref(descriptor))
        if code:
            raise OSError(code, "GetNamedSecurityInfoW")
        try:
            return self.sid_string(owner)
        finally:
            self.kernel32.LocalFree(descriptor)


_WIN32 = None


def _win32():
    global _WIN32
    if _WIN32 is None:
        _WIN32 = _Win32()
    return _WIN32


def secure_workspace(path, base=None):
    """Create the default workspace below LOCALAPPDATA, refusing links and foreign owners.

    The inherited profile ACL keeps it private, matching chmod 0700 on the Mac.
    Raises OSError on any problem.
    """
    path = Path(path)
    base = Path(os.environ["LOCALAPPDATA"] if base is None else base)
    relative = path.relative_to(base)
    if not check_folder(base) or not relative.parts:
        raise PermissionError("workspace base")
    current = base
    for part in relative.parts:
        current = current / part
        try:
            os.mkdir(current)
        except FileExistsError:
            pass
        attributes = _attributes(current)
        if not attributes & DIRECTORY or attributes & REPARSE_POINT:
            raise PermissionError("workspace link")
    win32 = _win32()
    if win32.owner_sid(path) not in (win32.user_sid(), _ADMINISTRATORS):
        raise PermissionError("workspace owner")


class JobProcess(subprocess.Popen):
    """Popen whose whole process tree lives in a kill-on-close Job Object."""
    job = None

    def terminate_tree(self):
        if self.job:
            _win32().kernel32.TerminateJobObject(self.job, 1)
        try:
            self.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.kill()
            self.wait(timeout=2)

    def close_job(self):
        job, self.job = self.job, None
        if job:
            _win32().kernel32.CloseHandle(job)  # KILL_ON_JOB_CLOSE ends any survivors.

    def __exit__(self, *exc):
        try:
            return super().__exit__(*exc)
        finally:
            self.close_job()


def _create_job(win32):
    job = win32.kernel32.CreateJobObjectW(None, None)
    if not job:
        raise win32.error()
    info = win32.Extended()
    info.BasicLimitInformation.LimitFlags = 0x2000 | 0x400  # KILL_ON_JOB_CLOSE, DIE_ON_UNHANDLED_EXCEPTION
    if not win32.kernel32.SetInformationJobObject(job, 9, win32.ctypes.byref(info), win32.ctypes.sizeof(info)):
        error = win32.error()
        win32.kernel32.CloseHandle(job)
        raise error
    return job


def spawn(args, cwd, env):
    """Start suspended, join the job, then resume. No shell, prompt only via stdin."""
    win32 = _win32()
    job = _create_job(win32)
    try:
        process = JobProcess(args, executable=args[0], cwd=str(cwd), env=env, stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, shell=False,
                             creationflags=_CREATE_SUSPENDED | _CREATE_NO_WINDOW)
    except BaseException:
        win32.kernel32.CloseHandle(job)
        raise
    process.job = job
    # PROCESS_TERMINATE | PROCESS_SET_QUOTA | PROCESS_SUSPEND_RESUME
    handle = win32.kernel32.OpenProcess(0x0001 | 0x0100 | 0x0800, False, process.pid)
    try:
        if not handle or not win32.kernel32.AssignProcessToJobObject(job, handle):
            raise PermissionError("job")
        if win32.ntdll.NtResumeProcess(handle) != 0:
            raise PermissionError("resume")
    except BaseException:
        with process:
            process.kill()
        raise
    finally:
        if handle:
            win32.kernel32.CloseHandle(handle)
    return process
