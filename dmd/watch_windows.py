"""Small Windows directory notification reader with one outstanding request."""

import ctypes as ct
import struct
from ctypes import wintypes as wt


class _Overlapped(ct.Structure):
    _fields_ = [
        ("Internal", ct.c_size_t),
        ("InternalHigh", ct.c_size_t),
        ("Offset", wt.DWORD),
        ("OffsetHigh", wt.DWORD),
        ("hEvent", wt.HANDLE),
    ]


def _unpack(data):
    """Return (action, relative name) pairs or None if a full refresh is needed."""
    if not data:
        return None
    events = []
    offset = 0
    while offset + 12 <= len(data):
        step, action, length = struct.unpack_from("<III", data, offset)
        end = offset + 12 + length
        if action not in (1, 2, 3, 4, 5) or not length or length % 2 or end > len(data):
            return None
        name = data[offset + 12:end].decode("utf-16-le", "surrogatepass")
        events.append((action, name))
        if not step:
            return events
        if step < 12 + length or step % 4:
            return None
        offset += step
    return None


def _bind(library, name, returns, *args):
    function = getattr(library, name)
    function.argtypes = args
    function.restype = returns
    return function


if hasattr(ct, "WinDLL"):
    _k = ct.WinDLL("kernel32", use_last_error=True)
    _ov = ct.POINTER(_Overlapped)
    _create_file = _bind(_k, "CreateFileW", wt.HANDLE, wt.LPCWSTR, wt.DWORD, wt.DWORD,
                         wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE)
    _create_event = _bind(_k, "CreateEventW", wt.HANDLE, wt.LPVOID, wt.BOOL, wt.BOOL, wt.LPCWSTR)
    _read = _bind(_k, "ReadDirectoryChangesW", wt.BOOL, wt.HANDLE, wt.LPVOID, wt.DWORD,
                  wt.BOOL, wt.DWORD, wt.LPDWORD, _ov, wt.LPVOID)
    _result = _bind(_k, "GetOverlappedResult", wt.BOOL, wt.HANDLE, _ov, wt.LPDWORD, wt.BOOL)
    _cancel = _bind(_k, "CancelIoEx", wt.BOOL, wt.HANDLE, _ov)
    _reset = _bind(_k, "ResetEvent", wt.BOOL, wt.HANDLE)
    _wait = _bind(_k, "WaitForSingleObject", wt.DWORD, wt.HANDLE, wt.DWORD)
    _close = _bind(_k, "CloseHandle", wt.BOOL, wt.HANDLE)


class DirectoryNotifications:
    """ReadDirectoryChangesW in overlapped mode. Call close() even on interruption."""

    def __init__(self, root):
        # LIST_DIRECTORY, share read/write/delete, OPEN_EXISTING,
        # BACKUP_SEMANTICS | OVERLAPPED | OPEN_REPARSE_POINT.
        self._buffer = ct.create_string_buffer(65536)
        self._op = _Overlapped()
        self._handle = _create_file(root, 1, 7, None, 3, 0x42200000, None)
        if self._handle == ct.c_void_p(-1).value:
            raise ct.WinError(ct.get_last_error())
        try:
            self._op.hEvent = _create_event(None, True, False, None)
            if not self._op.hEvent:
                raise ct.WinError(ct.get_last_error())
            self._arm()
        except BaseException:
            self.close()
            raise

    def _arm(self):
        if not _reset(self._op.hEvent):
            raise ct.WinError(ct.get_last_error())
        # Changes to names, attributes, sizes, last write, creation, and security.
        changes = 0x01 | 0x02 | 0x04 | 0x08 | 0x10 | 0x40 | 0x100
        if not _read(self._handle, self._buffer, len(self._buffer), True, changes,
                     None, ct.byref(self._op), None):
            raise ct.WinError(ct.get_last_error())

    def poll(self, timeout):
        state = _wait(self._op.hEvent, max(1, round(timeout * 1000)))
        if state == 258:  # WAIT_TIMEOUT
            return []
        if state != 0:
            raise ct.WinError(ct.get_last_error())
        length = wt.DWORD()
        if not _result(self._handle, ct.byref(self._op), ct.byref(length), False):
            raise ct.WinError(ct.get_last_error())
        data = self._buffer[:length.value]
        self._arm()
        return _unpack(data)

    def close(self):
        if self._handle is None:
            return
        try:
            if self._op.hEvent:
                # CancelIoEx only requests cancellation. Wait before freeing the buffer.
                _cancel(self._handle, ct.byref(self._op))
                _result(self._handle, ct.byref(self._op), ct.byref(wt.DWORD()), True)
        finally:
            _close(self._handle)
            self._handle = None
            if self._op.hEvent:
                _close(self._op.hEvent)
