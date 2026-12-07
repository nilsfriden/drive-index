"""Safely remove USB drives, the same way as the Windows tray icon does.

Windows ejects a whole USB device, not a drive letter. A two-bay dock or a disk
with several partitions is therefore one device with several letters.
"""
import ctypes
import string
import time
from ctypes import wintypes

IOCTL_STORAGE_GET_DEVICE_NUMBER = 0x2D1080
IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS = 0x560000
DIGCF_PRESENT_INTERFACE = 0x12
INVALID_HANDLE = ctypes.c_void_p(-1).value
FILE_DEVICE_DISK = 7

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
setup = ctypes.WinDLL("setupapi", use_last_error=True)
cfg = ctypes.WinDLL("cfgmgr32")


class GUID(ctypes.Structure):
    _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD),
                ("d", ctypes.c_ubyte * 8)]


class DeviceNumber(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("number", wintypes.DWORD),
                ("partition", wintypes.DWORD)]


class Extent(ctypes.Structure):
    _fields_ = [("disk", wintypes.DWORD), ("start", ctypes.c_longlong),
                ("length", ctypes.c_longlong)]


class Extents(ctypes.Structure):
    _fields_ = [("count", wintypes.DWORD), ("items", Extent * 32)]


class InterfaceData(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("guid", GUID), ("flags", wintypes.DWORD),
                ("reserved", ctypes.c_void_p)]


class DeviceInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("guid", GUID), ("devinst", wintypes.DWORD),
                ("reserved", ctypes.c_void_p)]


class InterfaceDetail(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("path", ctypes.c_wchar * 1024)]


GUID_DISK = GUID(0x53F56307, 0xB6BF, 0x11D0,
                 (ctypes.c_ubyte * 8)(0x94, 0xF2, 0x00, 0xA0, 0xC9, 0x1E, 0xFB, 0x8B))

k32.CreateFileW.restype = ctypes.c_void_p
k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                            wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
k32.DeviceIoControl.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
k32.CloseHandle.argtypes = [ctypes.c_void_p]
setup.SetupDiGetClassDevsW.restype = ctypes.c_void_p
setup.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p,
                                       wintypes.DWORD]
setup.SetupDiEnumDeviceInterfaces.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                                              wintypes.DWORD, ctypes.c_void_p]
setup.SetupDiGetDeviceInterfaceDetailW.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                                   ctypes.c_void_p, wintypes.DWORD,
                                                   ctypes.c_void_p, ctypes.c_void_p]
setup.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]


def _query(path, code, result):
    """Ask a device about itself. Opened without read or write access."""
    handle = k32.CreateFileW(path, 0, 3, None, 3, 0, None)
    if handle in (None, INVALID_HANDLE):
        return None
    try:
        used = wintypes.DWORD()
        ok = k32.DeviceIoControl(handle, code, None, 0, ctypes.byref(result),
                                 ctypes.sizeof(result), ctypes.byref(used), None)
        return result if ok else None
    finally:
        k32.CloseHandle(handle)


def _disk_numbers(letter):
    """Physical disk numbers behind a drive letter."""
    path = f"\\\\.\\{letter}:"
    extents = _query(path, IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS, Extents())
    if extents and extents.count:
        return {extents.items[i].disk for i in range(min(extents.count, 32))}
    number = _query(path, IOCTL_STORAGE_GET_DEVICE_NUMBER, DeviceNumber())
    return {number.number} if number and number.type == FILE_DEVICE_DISK else set()


def _usb_parents():
    """{disk number: device node of the USB device it belongs to}. USB disks only."""
    found = {}
    devices = setup.SetupDiGetClassDevsW(ctypes.byref(GUID_DISK), None, None,
                                         DIGCF_PRESENT_INTERFACE)
    if devices in (None, INVALID_HANDLE):
        return found
    try:
        index = 0
        while True:
            interface = InterfaceData(size=ctypes.sizeof(InterfaceData))
            if not setup.SetupDiEnumDeviceInterfaces(devices, None, ctypes.byref(GUID_DISK),
                                                     index, ctypes.byref(interface)):
                return found
            index += 1
            # The size Windows expects here is that of its own packed header.
            detail = InterfaceDetail(size=8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6)
            info = DeviceInfo(size=ctypes.sizeof(DeviceInfo))
            if not setup.SetupDiGetDeviceInterfaceDetailW(
                    devices, ctypes.byref(interface), ctypes.byref(detail),
                    ctypes.sizeof(detail), None, ctypes.byref(info)):
                continue
            number = _query(detail.path, IOCTL_STORAGE_GET_DEVICE_NUMBER, DeviceNumber())
            parent = wintypes.DWORD()
            if number is None or cfg.CM_Get_Parent(ctypes.byref(parent), info.devinst, 0):
                continue
            name = ctypes.create_unicode_buffer(512)
            if cfg.CM_Get_Device_IDW(parent, name, 512, 0) == 0 and \
                    name.value.upper().startswith("USB\\"):
                found[number.number] = parent.value
    finally:
        setup.SetupDiDestroyDeviceInfoList(devices)


def usb_devices():
    """{root: (device, [every root on that device])} for letters on USB drives."""
    parents = _usb_parents()
    mask = k32.GetLogicalDrives()
    owner = {}
    for i, letter in enumerate(string.ascii_uppercase):
        if mask >> i & 1:
            nodes = {parents.get(n) for n in _disk_numbers(letter)}
            if len(nodes) == 1 and None not in nodes:
                owner[f"{letter}:\\"] = nodes.pop()
    return {root: (device, sorted(r for r, d in owner.items() if d == device))
            for root, device in owner.items()}


def eject(device):
    """Returns True once Windows says the device is safe to unplug."""
    for attempt in range(4):
        if attempt:
            time.sleep(0.7)
        veto = ctypes.c_int()
        name = ctypes.create_unicode_buffer(512)
        # Passing the veto buffers keeps Windows from showing its own message.
        result = cfg.CM_Request_Device_EjectW(wintypes.DWORD(device), ctypes.byref(veto),
                                              name, 512, 0)
        if result == 0 and veto.value == 0:
            return True
    return False
