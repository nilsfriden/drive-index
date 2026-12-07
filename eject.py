"""Safely remove USB drives, the same way as the Windows tray icon does.

Windows ejects a whole USB device, not a drive letter. A two-bay dock or a disk
with several partitions is therefore one device with several letters.

When Windows refuses although no file is open (low-level drivers such as
MacDrive's can cause this), release() is the fallback: lock, flush, dismount and
take the disk offline. It needs administrator rights and never forces anything:
a drive with open files cannot be locked and is left alone.
"""
import ctypes
import string
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from ctypes import wintypes

IOCTL_STORAGE_GET_DEVICE_NUMBER = 0x2D1080
IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS = 0x560000
DIGCF_PRESENT_INTERFACE = 0x12
FSCTL_LOCK_VOLUME = 0x90018
FSCTL_DISMOUNT_VOLUME = 0x90020
IOCTL_DISK_GET_DISK_ATTRIBUTES = 0x700F0
IOCTL_DISK_SET_DISK_ATTRIBUTES = 0x7C0F4
IOCTL_DISK_UPDATE_PROPERTIES = 0x70140
DISK_OFFLINE = 1
READ_WRITE = 0xC0000000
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


class SetAttributes(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("persist", ctypes.c_ubyte),
                ("reserved1", ctypes.c_ubyte * 3), ("attributes", ctypes.c_ulonglong),
                ("mask", ctypes.c_ulonglong), ("reserved2", wintypes.DWORD * 4)]


class GetAttributes(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("reserved", wintypes.DWORD),
                ("attributes", ctypes.c_ulonglong)]


class ShellExecuteInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("mask", wintypes.ULONG), ("hwnd", ctypes.c_void_p),
                ("verb", wintypes.LPCWSTR), ("file", wintypes.LPCWSTR),
                ("parameters", wintypes.LPCWSTR), ("directory", wintypes.LPCWSTR),
                ("show", ctypes.c_int), ("instance", ctypes.c_void_p),
                ("idlist", ctypes.c_void_p), ("cls", wintypes.LPCWSTR),
                ("key", ctypes.c_void_p), ("hotkey", wintypes.DWORD), ("icon", ctypes.c_void_p),
                ("process", ctypes.c_void_p)]


GUID_DISK = GUID(0x53F56307, 0xB6BF, 0x11D0,
                 (ctypes.c_ubyte * 8)(0x94, 0xF2, 0x00, 0xA0, 0xC9, 0x1E, 0xFB, 0x8B))

k32.CreateFileW.restype = ctypes.c_void_p
k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                            wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
k32.DeviceIoControl.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]
k32.CloseHandle.argtypes = [ctypes.c_void_p]
k32.FlushFileBuffers.argtypes = [ctypes.c_void_p]
k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, wintypes.DWORD]
k32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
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
    for attempt in range(2):
        if attempt:
            time.sleep(1)
        veto = ctypes.c_int()
        name = ctypes.create_unicode_buffer(512)
        # Passing the veto buffers keeps Windows from showing its own message.
        result = cfg.CM_Request_Device_EjectW(wintypes.DWORD(device), ctypes.byref(veto),
                                              name, 512, 0)
        if result == 0 and veto.value == 0:
            return True
    return False


def blocker(device):
    """Name of the program Windows logged as blocking the last eject of this
    device, "System" for a driver or Windows itself, or "" if unknown."""
    name = ctypes.create_unicode_buffer(512)
    if cfg.CM_Get_Device_IDW(wintypes.DWORD(device), name, 512, 0):
        return ""
    query = ("*[System[Provider[@Name='Microsoft-Windows-Kernel-PnP'] and (EventID=225) and "
             "TimeCreated[timediff(@SystemTime) <= 60000]]]")
    try:
        output = subprocess.run(
            ["wevtutil", "qe", "System", "/q:" + query, "/c:10", "/rd:true", "/f:xml"],
            capture_output=True, stdin=subprocess.DEVNULL, timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW).stdout.decode("utf-8", "replace")
        for event in ET.fromstring(f"<all>{output}</all>"):
            data = {d.get("Name"): (d.text or "").strip() for d in event.iter()
                    if d.tag.endswith("}Data")}
            if data.get("DeviceInstance", "").upper() == name.value.upper():
                return data.get("ProcessName", "").rsplit("\\", 1)[-1]
    except (OSError, subprocess.SubprocessError, ET.ParseError):
        pass
    return ""


# ---------------------------------------------------------------- release (administrator)

RELEASED, CHANGED, IN_USE, FAILED, NO_ACCESS, DECLINED = 0, 10, 11, 12, 13, 14


def _open(path):
    handle = k32.CreateFileW(path, READ_WRITE, 3, None, 3, 0, None)
    return None if handle in (None, INVALID_HANDLE) else handle


def _control(handle, code, data=None, result=None):
    used = wintypes.DWORD()
    return bool(k32.DeviceIoControl(
        handle, code, ctypes.byref(data) if data is not None else None,
        ctypes.sizeof(data) if data is not None else 0,
        ctypes.byref(result) if result is not None else None,
        ctypes.sizeof(result) if result is not None else 0, ctypes.byref(used), None))


def _set_offline(disk, offline):
    """Not persistent: the disk comes back by itself when plugged in again."""
    request = SetAttributes(size=ctypes.sizeof(SetAttributes), persist=0,
                            attributes=DISK_OFFLINE if offline else 0, mask=DISK_OFFLINE)
    if not _control(disk, IOCTL_DISK_SET_DISK_ATTRIBUTES, request):
        return False
    _control(disk, IOCTL_DISK_UPDATE_PROPERTIES)
    now = GetAttributes()
    return (_control(disk, IOCTL_DISK_GET_DISK_ATTRIBUTES, None, now)
            and bool(now.attributes & DISK_OFFLINE) == offline)


def release(expected, read_ident):
    """expected: {root: ident} for every letter on one USB device."""
    usb = usb_devices()
    found = [usb.get(root) for root in expected]
    if not found or None in found or any(f != found[0] for f in found) \
            or set(found[0][1]) != set(expected) \
            or any(read_ident(root) != ident for root, ident in expected.items()):
        return CHANGED
    device = found[0][0]
    numbers = {n for n, parent in _usb_parents().items() if parent == device}
    volumes, disks, offline = [], [], []
    try:
        for root in expected:
            volume = _open(f"\\\\.\\{root[0]}:")
            if volume is None:
                return NO_ACCESS
            volumes.append(volume)
            k32.FlushFileBuffers(volume)
            for _ in range(20):
                if _control(volume, FSCTL_LOCK_VOLUME):
                    break
                time.sleep(0.5)
            else:
                return IN_USE
        for number in numbers:
            disk = _open(f"\\\\.\\PhysicalDrive{number}")
            if disk is None:
                return NO_ACCESS
            disks.append(disk)
        # Everything is locked, so no program can have a file open from here on.
        for volume in volumes:
            if not _control(volume, FSCTL_DISMOUNT_VOLUME):
                return FAILED
        for disk in disks:
            k32.FlushFileBuffers(disk)
            offline.append(disk)
            if not _set_offline(disk, True):
                for other in offline:
                    _set_offline(other, False)
                return FAILED
    finally:
        for handle in volumes + disks:
            k32.CloseHandle(handle)
    eject(device)  # with no volumes left this usually works, and powers the drive down
    return RELEASED


def release_elevated(expected, script=None):
    """Run release() in a second copy of the app, after the Windows admin prompt."""
    arguments = ["--release"] + [f"{root[0]}={ident}" for root, ident in expected.items()]
    if not getattr(sys, "frozen", False):
        arguments.insert(0, script)
    info = ShellExecuteInfo(size=ctypes.sizeof(ShellExecuteInfo), mask=0x40, verb="runas",
                            file=sys.executable, parameters=subprocess.list2cmdline(arguments),
                            show=1)
    ctypes.windll.ole32.CoInitialize(None)
    try:
        if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)) or not info.process:
            return DECLINED
    finally:
        ctypes.windll.ole32.CoUninitialize()
    k32.WaitForSingleObject(info.process, 0xFFFFFFFF)
    code = wintypes.DWORD()
    k32.GetExitCodeProcess(info.process, ctypes.byref(code))
    k32.CloseHandle(info.process)
    # Python itself exits with 0 only if release() returned RELEASED.
    return code.value
