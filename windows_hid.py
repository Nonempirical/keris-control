"""Small Windows HID transport using the built-in system APIs."""

from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w


class Guid(c.Structure):
    _fields_ = [("data1", w.DWORD), ("data2", w.WORD), ("data3", w.WORD),
                ("data4", w.BYTE * 8)]


class Overlapped(c.Structure):
    _fields_ = [("internal", c.c_size_t), ("internal_high", c.c_size_t),
                ("offset", w.DWORD), ("offset_high", w.DWORD), ("event", w.HANDLE)]


def bind(dll, name, result, *arguments):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = arguments
    return function


kernel = c.WinDLL("kernel32", use_last_error=True)
config = c.WinDLL("cfgmgr32")
hid = c.WinDLL("hid")
pointer = c.c_void_p
get_guid = bind(hid, "HidD_GetHidGuid", None, c.POINTER(Guid))
list_size = bind(config, "CM_Get_Device_Interface_List_SizeW", w.ULONG,
                 c.POINTER(w.ULONG), c.POINTER(Guid), w.LPCWSTR, w.ULONG)
list_paths = bind(config, "CM_Get_Device_Interface_ListW", w.ULONG,
                  c.POINTER(Guid), w.LPCWSTR, w.LPWSTR, w.ULONG, w.ULONG)
open_file = bind(kernel, "CreateFileW", w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD,
                 pointer, w.DWORD, w.DWORD, w.HANDLE)
close_handle = bind(kernel, "CloseHandle", w.BOOL, w.HANDLE)
create_event = bind(kernel, "CreateEventW", w.HANDLE, pointer, w.BOOL, w.BOOL, w.LPCWSTR)
create_mutex = bind(kernel, "CreateMutexW", w.HANDLE, pointer, w.BOOL, w.LPCWSTR)
wait_handle = bind(kernel, "WaitForSingleObject", w.DWORD, w.HANDLE, w.DWORD)
release_mutex = bind(kernel, "ReleaseMutex", w.BOOL, w.HANDLE)
cancel_io = bind(kernel, "CancelIoEx", w.BOOL, w.HANDLE, c.POINTER(Overlapped))
wait_io = bind(kernel, "GetOverlappedResultEx", w.BOOL, w.HANDLE, c.POINTER(Overlapped),
               c.POINTER(w.DWORD), w.DWORD, w.BOOL)
finish_io = bind(kernel, "GetOverlappedResult", w.BOOL, w.HANDLE, c.POINTER(Overlapped),
                 c.POINTER(w.DWORD), w.BOOL)
read_file = bind(kernel, "ReadFile", w.BOOL, w.HANDLE, pointer, w.DWORD,
                 pointer, c.POINTER(Overlapped))
write_file = bind(kernel, "WriteFile", w.BOOL, w.HANDLE, pointer, w.DWORD,
                  pointer, c.POINTER(Overlapped))


def device_paths():
    guid = Guid()
    get_guid(c.byref(guid))
    for _ in range(3):
        length = w.ULONG()
        status = list_size(c.byref(length), c.byref(guid), None, 0)
        if status:
            break
        buffer = c.create_unicode_buffer(length.value)
        status = list_paths(c.byref(guid), None, buffer, length.value, 0)
        if status == 0:
            return buffer[:].rstrip("\0").lower().split("\0")
        if status != 0x1A:  # List changed between sizing and reading.
            break
    raise OSError(f"Windows could not enumerate HID devices (0x{status:x}).")


@contextmanager
def mouse_session():
    handle = create_mutex(None, False, r"Local\KerisControl")
    if not handle:
        raise c.WinError(c.get_last_error())
    try:
        result = wait_handle(handle, 1000)
        if result == 258:
            raise OSError("Another Keris Control command is running. Please retry.")
        if result not in (0, 0x80):  # Acquired or recovered from an exited process.
            raise c.WinError(c.get_last_error())
        try:
            yield
        finally:
            release_mutex(handle)
    finally:
        close_handle(handle)


class HidChannel:
    def __init__(self, path):
        self.path = path

    def __enter__(self):
        self.handle = open_file(self.path, 0xC0000000, 3, None, 3, 0x40000000, None)
        if self.handle == c.c_void_p(-1).value:
            raise c.WinError(c.get_last_error())
        return self

    def __exit__(self, *_):
        close_handle(self.handle)

    def transfer(self, operation, buffer, timeout_ms):
        request = Overlapped()
        request.event = create_event(None, True, False, None)
        if not request.event:
            raise c.WinError(c.get_last_error())
        received = w.DWORD()
        pending = False
        try:
            if not operation(self.handle, buffer, len(buffer), None, c.byref(request)):
                error = c.get_last_error()
                if error != 997:  # ERROR_IO_PENDING
                    raise c.WinError(error)
                pending = True
            if not wait_io(self.handle, c.byref(request), c.byref(received), timeout_ms, False):
                error = c.get_last_error()
                if error in (258, 1460):
                    raise TimeoutError("The mouse did not answer. Move it to wake it and retry.")
                raise c.WinError(error)
            pending = False
            return received.value
        finally:
            if pending:
                # The driver owns the buffer until the cancelled operation finishes.
                cancel_io(self.handle, c.byref(request))
                finish_io(self.handle, c.byref(request), c.byref(received), True)
            close_handle(request.event)

    def write(self, data, timeout_ms=1000):
        buffer = c.create_string_buffer(data, len(data))
        if self.transfer(write_file, buffer, timeout_ms) != len(data):
            raise OSError("Windows sent an incomplete HID report.")

    def read(self, length, timeout_ms):
        buffer = c.create_string_buffer(length)
        received = self.transfer(read_file, buffer, timeout_ms)
        return buffer.raw[:received]
