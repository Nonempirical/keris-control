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


class HidAttributes(c.Structure):
    _fields_ = [("size", w.ULONG), ("vendor", w.WORD), ("product", w.WORD), ("version", w.WORD)]


class HidCaps(c.Structure):
    _fields_ = [("usage", w.WORD), ("usage_page", w.WORD), ("input_length", w.WORD),
                ("output_length", w.WORD), ("feature_length", w.WORD), ("reserved", w.WORD * 17),
                ("capability_counts", w.WORD * 10)]


def bind(dll, name, result, *arguments):
    function = getattr(dll, name)
    function.restype = result
    function.argtypes = arguments
    return function


LOAD_LIBRARY_SEARCH_SYSTEM32 = 0x00000800
kernel = c.WinDLL("kernel32.dll", winmode=LOAD_LIBRARY_SEARCH_SYSTEM32, use_last_error=True)
config = c.WinDLL("cfgmgr32.dll", winmode=LOAD_LIBRARY_SEARCH_SYSTEM32)
hid = c.WinDLL("hid.dll", winmode=LOAD_LIBRARY_SEARCH_SYSTEM32, use_last_error=True)
pointer = c.c_void_p
get_guid = bind(hid, "HidD_GetHidGuid", None, c.POINTER(Guid))
get_attributes = bind(hid, "HidD_GetAttributes", c.c_ubyte, w.HANDLE, c.POINTER(HidAttributes))
get_preparsed = bind(hid, "HidD_GetPreparsedData", c.c_ubyte, w.HANDLE, c.POINTER(pointer))
free_preparsed = bind(hid, "HidD_FreePreparsedData", c.c_ubyte, pointer)
get_caps = bind(hid, "HidP_GetCaps", c.c_long, pointer, c.POINTER(HidCaps))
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
virtual_alloc = bind(kernel, "VirtualAlloc", pointer, pointer, c.c_size_t, w.DWORD, w.DWORD)
virtual_free = bind(kernel, "VirtualFree", w.BOOL, pointer, c.c_size_t, w.DWORD)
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


# At most one unfinished transfer is retained. A stalled driver must finish
# using its buffers before this process can open another HID channel.
pending_cleanup = None


def reap_transfer():
    global pending_cleanup
    if pending_cleanup is None:
        return
    handle, event, memory = pending_cleanup
    if wait_handle(event, 0) != 0:
        raise TimeoutError("Windows is still cancelling a mouse request. Reconnect the receiver and retry.")
    close_handle(handle)
    close_handle(event)
    virtual_free(memory, 0, 0x8000)  # MEM_RELEASE
    pending_cleanup = None


class HidChannel:
    def __init__(self, path):
        self.path = path

    def __enter__(self):
        reap_transfer()
        self.handle = open_file(self.path, 0xC0000000, 3, None, 3, 0x40000000, None)
        if self.handle == c.c_void_p(-1).value:
            raise c.WinError(c.get_last_error())
        return self

    def __exit__(self, *_):
        if self.handle is not None:
            close_handle(self.handle)

    def descriptor(self):
        attributes = HidAttributes(size=c.sizeof(HidAttributes))
        if not get_attributes(self.handle, c.byref(attributes)):
            raise OSError("Windows could not read the receiver's HID identifiers.")
        preparsed = pointer()
        if not get_preparsed(self.handle, c.byref(preparsed)):
            raise OSError("Windows could not read the receiver's HID descriptor.")
        try:
            caps = HidCaps()
            if get_caps(preparsed, c.byref(caps)) != 0x00110000:  # HIDP_STATUS_SUCCESS
                raise OSError("Windows could not read the receiver's HID capabilities.")
        finally:
            free_preparsed(preparsed)
        return attributes, caps

    def transfer(self, operation, length, timeout_ms, data=None):
        global pending_cleanup
        if self.handle is None:
            raise TimeoutError("This mouse connection timed out. Reconnect the receiver and retry.")
        event = create_event(None, True, False, None)
        if not event:
            raise c.WinError(c.get_last_error())
        # Windows can retain these pointers after a timeout. Allocate them outside
        # Python's heap so interpreter shutdown cannot release a pending buffer.
        memory = virtual_alloc(None, c.sizeof(Overlapped) + length, 0x3000, 0x04)
        if not memory:
            error = c.get_last_error()
            close_handle(event)
            raise c.WinError(error)
        request = Overlapped.from_address(memory)
        request.event = event
        buffer = memory + c.sizeof(Overlapped)
        received = w.DWORD()
        pending = False
        try:
            if data is not None:
                c.memmove(buffer, data, length)
            pending = True
            if not operation(self.handle, buffer, length, None, c.byref(request)):
                error = c.get_last_error()
                if error != 997:  # ERROR_IO_PENDING
                    pending = False
                    raise c.WinError(error)
            if not wait_io(self.handle, c.byref(request), c.byref(received), timeout_ms, False):
                error = c.get_last_error()
                if error in (258, 1460):  # WAIT_TIMEOUT or ERROR_TIMEOUT
                    raise TimeoutError("The mouse did not answer. Move it to wake it and retry.")
                raise c.WinError(error)
            pending = False
            if received.value > length:
                raise OSError("Windows reported an invalid HID transfer length.")
            if data is None:
                return c.string_at(buffer, received.value)
            return received.value
        finally:
            if pending:
                cancel_io(self.handle, c.byref(request))
                if wait_handle(event, 100) != 0:
                    pending_cleanup = (self.handle, event, memory)
                    self.handle = None
                    memory = None
            if memory is not None:
                close_handle(event)
                virtual_free(memory, 0, 0x8000)

    def write(self, data, timeout_ms=1000):
        if self.transfer(write_file, len(data), timeout_ms, data) != len(data):
            raise OSError("Windows sent an incomplete HID report.")

    def read(self, length, timeout_ms):
        return self.transfer(read_file, length, timeout_ms)
