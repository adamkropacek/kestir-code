"""Windows implementation of bounded previews and read-only Git operations."""
import ctypes
from ctypes import wintypes
from contextlib import contextmanager, ExitStack
import msvcrt
import os
from pathlib import Path
import subprocess
import threading
import time

import win_provider
import workspace

kernel = ctypes.WinDLL("kernel32", use_last_error=True)
kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
kernel.CreateFileW.restype = wintypes.HANDLE
kernel.CloseHandle.argtypes = [wintypes.HANDLE]
kernel.GetFileInformationByHandleEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]


@contextmanager
def _hold(path, directory, selected=False):
    # No FILE_SHARE_DELETE. Hold each parent until the operation completes.
    # OPEN_REPARSE_POINT opens the link itself, never a link's destination.
    handle = kernel.CreateFileW(str(path), 0x80 if directory else 0x80000000,
                                3, None, 3, 0x00200000 | (0x02000000 if directory else 0), None)
    if handle == wintypes.HANDLE(-1).value:
        raise ValueError(workspace.UNAVAILABLE)
    try:
        attrs = (wintypes.DWORD * 2)()
        if (not kernel.GetFileInformationByHandleEx(handle, 9, ctypes.byref(attrs), ctypes.sizeof(attrs))
                or attrs[0] & (0x400 | 0x1000 | (0 if selected else 0x6)) or bool(attrs[0] & 16) != directory):
            raise ValueError(workspace.UNAVAILABLE)
        if directory:
            yield path
        else:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
            handle = None  # The CRT owns it now.
            try:
                if os.fstat(fd).st_nlink != 1:
                    raise ValueError(workspace.UNAVAILABLE)
                yield fd
            finally:
                os.close(fd)
    finally:
        if handle is not None:
            kernel.CloseHandle(handle)


@contextmanager
def walk(root, parts, directory):
    if (not win_provider.check_folder(root) or any('\\' in part or ':' in part for part in parts)
            or not win_provider.valid_path(str(root.joinpath(*parts)))):
        raise ValueError(workspace.INVALID)
    with ExitStack() as stack:
        # AppData may be hidden, so only check hidden attributes inside the selected project.
        path = root
        # The default Windows workspace is below AppData. Pin even those parents to prevent swaps.
        for parent in [*reversed(root.parents), root]:
            if parent == Path(root.anchor):
                continue
            stack.enter_context(_hold(parent, True, selected=True))
        value = root
        for index, name in enumerate(parts):
            path = path / name
            value = stack.enter_context(_hold(path, directory or index < len(parts) - 1))
        yield value


def git_paths():
    return tuple(str(Path(os.environ[var]) / suffix) for var, suffix in (
        ("LOCALAPPDATA", "Programs/PortableGit/cmd/git.exe"),
        ("LOCALAPPDATA", "Programs/Git/cmd/git.exe"), ("PROGRAMFILES", "Git/cmd/git.exe"),
        ("USERPROFILE", "scoop/apps/git/current/cmd/git.exe")) if os.environ.get(var))


def run(command, root, env, limit, deadline):
    system = os.environ["SYSTEMROOT"]
    env.update(SYSTEMROOT=system, WINDIR=system, PATH=os.path.dirname(command[0]) + ";" + system + r"\System32",
               HOME=system, GIT_CONFIG_GLOBAL="NUL", NoDefaultCurrentDirectoryInExePath="1")
    if not win_provider.trusted_file(command[0]):
        raise ValueError(workspace.GIT_FAILED)
    # Windows selectors cannot wait on a subprocess pipe. Bound both the reader and the job.
    with win_provider.spawn(command, root, env) as child:
        child.stdin.close()
        result = []
        def read():
            try:
                result.append(child.stdout.read(limit + 1))
            except OSError:
                pass
        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        try:
            reader.join(max(0, deadline - time.monotonic()))
            if not result:
                raise ValueError("Git took too long to respond.")
            data = result[0]
            if len(data) > limit:
                return data[:limit], True
            if child.wait(timeout=max(0.1, deadline - time.monotonic())):
                raise ValueError(workspace.GIT_FAILED)
            return data, False
        except subprocess.TimeoutExpired:
            raise ValueError("Git took too long to respond.") from None
        finally:
            child.terminate_tree()
            reader.join(1)
