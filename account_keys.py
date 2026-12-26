"""Store user-supplied API keys in the native credential store, never in the chat DB."""
import ctypes as c
import hashlib
import sys


def _target(row):
    # A changed URL or protocol cannot silently redirect an existing credential.
    binding = "\0".join(row[k] for k in ("id", "protocol", "url", "model"))
    return "KESTIR CODE/" + hashlib.sha256(binding.encode()).hexdigest()


def _mac(target, op, data):
    security = c.CDLL("/System/Library/Frameworks/Security.framework/Security")
    service, account = b"KESTIR CODE", target.encode()
    args = (None, len(service), service, len(account), account)
    if op == "save":
        if security.SecKeychainAddGenericPassword(*args, len(data), data, None):
            raise OSError("Keychain write failed")
        return
    size, ptr, item = c.c_uint32(), c.c_void_p(), c.c_void_p()
    status = security.SecKeychainFindGenericPassword(
        *args, c.byref(size), c.byref(ptr), c.byref(item))
    if status == -25300 and op == "delete":  # errSecItemNotFound
        return
    if status:
        raise OSError("Keychain read failed")
    try:
        if op == "read":
            return c.string_at(ptr, size.value)
        if security.SecKeychainItemDelete(item):
            raise OSError("Keychain removal failed")
    finally:
        security.SecKeychainItemFreeContent(None, ptr)
        c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation").CFRelease(item)


def _windows(target, op, data):
    from ctypes import wintypes as w

    class Credential(c.Structure):
        _fields_ = [("flags", w.DWORD), ("type", w.DWORD), ("target", w.LPWSTR),
                    ("comment", w.LPWSTR), ("written", w.FILETIME), ("size", w.DWORD),
                    ("blob", c.c_void_p), ("persist", w.DWORD), ("count", w.DWORD),
                    ("attributes", c.c_void_p), ("alias", w.LPWSTR), ("user", w.LPWSTR)]

    api = c.WinDLL("Advapi32.dll", use_last_error=True)
    if op == "save":
        buf = c.create_string_buffer(data)
        entry = Credential(type=1, target=target, size=len(data), blob=c.addressof(buf),
                           persist=2, user="KESTIR CODE")
        if not api.CredWriteW(c.byref(entry), 0):
            raise OSError("Credential write failed")
    elif op == "delete":
        if not api.CredDeleteW(target, 1, 0) and c.get_last_error() != 1168:
            raise OSError("Credential removal failed")
    else:
        entry = c.POINTER(Credential)()
        if not api.CredReadW(target, 1, 0, c.byref(entry)):
            raise OSError("Credential read failed")
        try:
            return c.string_at(entry.contents.blob, entry.contents.size)
        finally:
            api.CredFree(entry)


def credential(row, op, key=""):
    if op not in ("save", "read", "delete"):
        raise ValueError("Invalid credential action")
    if sys.platform not in ("darwin", "win32"):
        raise OSError("No supported credential store")
    call = _mac if sys.platform == "darwin" else _windows
    result = call(_target(row), op, key.encode())
    if op == "read":
        return result.decode("ascii")
