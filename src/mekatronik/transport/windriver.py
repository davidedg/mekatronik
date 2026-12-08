"""Windows: the driver of the keyboard's interface 1 (consumer keys), through which libusb reaches it.

Windows gives every interface of the keyboard its HID driver (HidUsb). This tool needs WinUSB on interface 1
instead (USB\\VID_060B&PID_5253&MI_01): the driver of Windows itself (winusb.inf), so nothing is signed or
installed but the choice, as Device Manager does with "Let me pick from a list". Windows remembers the choice
per USB port: on another port the keyboard has HidUsb again until it is bound there too. Without WinUSB the
media keys are typed by HidUsb; with it, by the Mekatronik agent.

- nodes(): the interface-1 nodes and their drivers (no rights needed);
- bind(instance): WinUSB on a node, with a device interface for libusb (administrator);
- restore(instance): forget the node and scan again: Windows gives it HidUsb back (administrator);
- binds_new_ports(), bind_new_ports(on): the optional task that binds WinUSB by itself on a new USB port
- forget(instance): a port without the keyboard becomes a new one for Windows (and so for that task)
  (administrator; only the installed program);
- is_admin(), run_elevated(args): this program again with the given arguments, after the UAC prompt;
- vendor_driver(): is the keyboard maker's filter driver in the way? (Mekatronik refuses to work beside it.)
"""
import ctypes
import os
import subprocess
import sys
import tempfile
import winreg
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from xml.sax.saxutils import escape

from mekatronik.transport import DeviceError

PREFIX = "USB\\VID_060B&PID_5253&MI_01\\"
DEVICE_PREFIX = "USB\\VID_060B&PID_5253"     # the keyboard and each of its interfaces
WINUSB_INF = "winusb.inf"
WINUSB_ID = "USB\\MS_COMP_WINUSB"     # the generic driver of winusb.inf; its name is translated ("WinUsb Device",
WINUSB_DESCRIPTION = "WinUsb Device"  # "Dispositivo WinUsb"...), its hardware ID is not: the name only as a fallback
USB_DEVICE_CLASS = "{88BAE032-5A81-49F0-BC3D-A4FF138216D6}"          # USBDevice, the class of winusb.inf
INTERFACE_GUID = "{BFF2748B-A5F6-451C-B24E-245448558517}"            # the tool's own, for libusb
OWN_KEY, NEW_PORTS = r"SOFTWARE\Mekatronik", "BindNewPorts"     # HKLM: 1 while the task below is installed
LAST_ERROR = "LastDriverError"      # HKLM, same key: why the last driver change as administrator failed
TASK = "Mekatronik new USB ports"   # the optional scheduled task (SYSTEM)
VENDOR_SERVICE = "MK1FLTR"           # the filter driver of the keyboard maker's software (under interfaces 0 and 1)
VENDOR_MESSAGE = ("The keyboard maker's software is installed: its driver (MK1FLTR) sits under the keyboard, "
                  "also while that software is closed, and Mekatronik does not work beside it. Uninstall that "
                  "software (Settings > Apps), restart Windows, then start Mekatronik again.")
DIGCF_PRESENT, DIGCF_ALLCLASSES = 0x2, 0x4
SPDRP_SERVICE, SPDRP_CLASSGUID, SPDRP_LOWERFILTERS = 0x4, 0x8, 0x12
CM_DRP_LOCATION_INFORMATION = 0xE
SPDIT_CLASSDRIVER = 1
DI_ENUMSINGLEINF, DI_FLAGSEX_ALLOWEXCLUDEDDRVS = 0x10000, 0x800
INVALID_HANDLE = ctypes.c_void_p(-1).value
ERROR_NO_MORE_ITEMS, ERROR_INSUFFICIENT_BUFFER = 259, 122


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8)]


class _DEVINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("ClassGuid", _GUID), ("DevInst", wintypes.DWORD),
                ("Reserved", ctypes.c_size_t)]


class _INSTALL_PARAMS(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("Flags", wintypes.DWORD), ("FlagsEx", wintypes.DWORD),
                ("hwndParent", wintypes.HWND), ("InstallMsgHandler", ctypes.c_void_p),
                ("InstallMsgHandlerContext", ctypes.c_void_p), ("FileQueue", ctypes.c_void_p),
                ("ClassInstallReserved", ctypes.c_size_t), ("Reserved", wintypes.DWORD),
                ("DriverPath", wintypes.WCHAR * 260)]


class _DRVINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("DriverType", wintypes.DWORD), ("Reserved", ctypes.c_size_t),
                ("Description", wintypes.WCHAR * 256), ("MfgName", wintypes.WCHAR * 256),
                ("ProviderName", wintypes.WCHAR * 256), ("DriverDate", wintypes.FILETIME),
                ("DriverVersion", ctypes.c_ulonglong)]


class _DRVDETAIL(ctypes.Structure):       # SP_DRVINFO_DETAIL_DATA_W; cbSize is the size with HardwareID[1]
    _fields_ = [("cbSize", wintypes.DWORD), ("InfDate", wintypes.FILETIME), ("CompatIDsOffset", wintypes.DWORD),
                ("CompatIDsLength", wintypes.DWORD), ("Reserved", ctypes.c_size_t),
                ("SectionName", wintypes.WCHAR * 256), ("InfFileName", wintypes.WCHAR * 260),
                ("DrvDescription", wintypes.WCHAR * 256), ("HardwareID", wintypes.WCHAR * 1)]


class _DRVDETAIL_ROOM(ctypes.Structure):  # the same with room for the IDs
    _fields_ = _DRVDETAIL._fields_[:-1] + [("HardwareID", wintypes.WCHAR * 1024)]


@dataclass(frozen=True)
class Node:
    instance: str        # USB\VID_060B&PID_5253&MI_01\7&...
    service: str         # WINUSB, HidUsb, "" (none yet)
    location: str        # of the keyboard, as Device Manager shows it: "Port_#0001.Hub_#0007" ("" unknown)
    present: bool

    @property
    def bound(self):
        return self.service.upper() == "WINUSB"


_api = None


def _setupapi():
    global _api
    if _api is None:
        s = ctypes.WinDLL("setupapi", use_last_error=True)
        p, b, h = ctypes.c_void_p, wintypes.BOOL, ctypes.c_void_p
        for name, res, args in [
            ("SetupDiGetClassDevsW", h, [p, wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD]),
            ("SetupDiEnumDeviceInfo", b, [h, wintypes.DWORD, ctypes.POINTER(_DEVINFO)]),
            ("SetupDiGetDeviceInstanceIdW", b, [h, ctypes.POINTER(_DEVINFO), wintypes.LPWSTR, wintypes.DWORD,
                                               ctypes.POINTER(wintypes.DWORD)]),
            ("SetupDiGetDeviceRegistryPropertyW", b, [h, ctypes.POINTER(_DEVINFO), wintypes.DWORD,
                                                     ctypes.POINTER(wintypes.DWORD), p, wintypes.DWORD,
                                                     ctypes.POINTER(wintypes.DWORD)]),
            ("SetupDiSetDeviceRegistryPropertyW", b, [h, ctypes.POINTER(_DEVINFO), wintypes.DWORD, p, wintypes.DWORD]),
            ("SetupDiCreateDeviceInfoList", h, [p, wintypes.HWND]),
            ("SetupDiOpenDeviceInfoW", b, [h, wintypes.LPCWSTR, wintypes.HWND, wintypes.DWORD,
                                          ctypes.POINTER(_DEVINFO)]),
            ("SetupDiGetDeviceInstallParamsW", b, [h, ctypes.POINTER(_DEVINFO), ctypes.POINTER(_INSTALL_PARAMS)]),
            ("SetupDiSetDeviceInstallParamsW", b, [h, ctypes.POINTER(_DEVINFO), ctypes.POINTER(_INSTALL_PARAMS)]),
            ("SetupDiBuildDriverInfoList", b, [h, ctypes.POINTER(_DEVINFO), wintypes.DWORD]),
            ("SetupDiEnumDriverInfoW", b, [h, ctypes.POINTER(_DEVINFO), wintypes.DWORD, wintypes.DWORD,
                                          ctypes.POINTER(_DRVINFO)]),
            ("SetupDiGetDriverInfoDetailW", b, [h, ctypes.POINTER(_DEVINFO), ctypes.POINTER(_DRVINFO),
                                               ctypes.POINTER(_DRVDETAIL_ROOM), wintypes.DWORD,
                                               ctypes.POINTER(wintypes.DWORD)]),
            ("SetupDiSetSelectedDriverW", b, [h, ctypes.POINTER(_DEVINFO), ctypes.POINTER(_DRVINFO)]),
            ("SetupDiDestroyDeviceInfoList", b, [h]),
        ]:
            fn = getattr(s, name)
            fn.restype, fn.argtypes = res, args
        n = ctypes.WinDLL("newdev", use_last_error=True)
        n.DiInstallDevice.restype = wintypes.BOOL
        n.DiInstallDevice.argtypes = [wintypes.HWND, h, ctypes.POINTER(_DEVINFO), ctypes.POINTER(_DRVINFO),
                                      wintypes.DWORD, ctypes.POINTER(wintypes.BOOL)]
        _api = (s, n)
    return _api


def _error(what):
    return DeviceError(f"{what} failed (error {ctypes.get_last_error()})")


def _property(s, devs, info, prop):
    buf = ctypes.create_unicode_buffer(512)
    if not s.SetupDiGetDeviceRegistryPropertyW(devs, ctypes.byref(info), prop, None, buf, ctypes.sizeof(buf), None):
        return ""
    return buf.value


def _parent_location(devinst):
    """The location of the keyboard (the parent of an interface node), e.g. "Port_#0001.Hub_#0007"."""
    cm = ctypes.WinDLL("cfgmgr32")
    parent = wintypes.DWORD()
    if cm.CM_Get_Parent(ctypes.byref(parent), wintypes.DWORD(devinst), 0) != 0:
        return ""
    buf = ctypes.create_unicode_buffer(256)
    size = wintypes.ULONG(ctypes.sizeof(buf))
    if cm.CM_Get_DevNode_Registry_PropertyW(parent, CM_DRP_LOCATION_INFORMATION, None, buf, ctypes.byref(size), 0):
        return ""
    return buf.value


def nodes(present_only=True):
    """The interface-1 nodes of the keyboards Windows knows (present_only: plugged in now)."""
    s, _ = _setupapi()
    out = []
    for present in ((True,) if present_only else (True, False)):
        flags = DIGCF_ALLCLASSES | (DIGCF_PRESENT if present else 0)
        devs = s.SetupDiGetClassDevsW(None, "USB", None, flags)
        if devs in (None, INVALID_HANDLE):
            raise _error("SetupDiGetClassDevs")
        try:
            i = 0
            while True:
                info = _DEVINFO(cbSize=ctypes.sizeof(_DEVINFO))
                if not s.SetupDiEnumDeviceInfo(devs, i, ctypes.byref(info)):
                    break
                i += 1
                buf = ctypes.create_unicode_buffer(512)
                if not s.SetupDiGetDeviceInstanceIdW(devs, ctypes.byref(info), buf, 512, None):
                    continue
                instance = buf.value
                if not instance.upper().startswith(PREFIX) or any(n.instance == instance for n in out):
                    continue
                out.append(Node(instance, _property(s, devs, info, SPDRP_SERVICE), _parent_location(info.DevInst),
                                present))
        finally:
            s.SetupDiDestroyDeviceInfoList(devs)
    return out


def _hardware_id(s, devs, info, driver):
    """The hardware ID a driver of the list is for ("" unknown)."""
    detail = _DRVDETAIL_ROOM(cbSize=ctypes.sizeof(_DRVDETAIL))
    if not s.SetupDiGetDriverInfoDetailW(devs, ctypes.byref(info), ctypes.byref(driver), ctypes.byref(detail),
                                         ctypes.sizeof(detail), None) \
            and ctypes.get_last_error() != ERROR_INSUFFICIENT_BUFFER:       # the fixed part is filled all the same
        return ""
    return detail.HardwareID       # up to the first NUL: the hardware ID, before the compatible ones


def pick_driver(found):
    """The index of WinUSB's generic driver among (description, hardware ID) -> or None."""
    for wanted in (lambda d, i: i.upper() == WINUSB_ID, lambda d, i: d == WINUSB_DESCRIPTION):
        for n, (description, hardware_id) in enumerate(found):
            if wanted(description, hardware_id):
                return n
    return None


def bind(instance):
    """Give WinUSB to an interface-1 node (administrator) -> lines for the log."""
    if not instance.upper().startswith(PREFIX):
        raise ValueError(f"not interface 1 of a MEKA G-Unit: {instance}")
    s, n = _setupapi()
    devs = s.SetupDiCreateDeviceInfoList(None, None)
    if devs in (None, INVALID_HANDLE):
        raise _error("SetupDiCreateDeviceInfoList")
    lines = []
    try:
        info = _DEVINFO(cbSize=ctypes.sizeof(_DEVINFO))
        if not s.SetupDiOpenDeviceInfoW(devs, instance, None, 0, ctypes.byref(info)):
            raise _error(f"opening {instance}")
        # the node goes to the class of winusb.inf, so that the class driver list can hold its driver
        before = _property(s, devs, info, SPDRP_CLASSGUID)

        def set_class(value):
            guid = ctypes.create_unicode_buffer(value)
            return s.SetupDiSetDeviceRegistryPropertyW(devs, ctypes.byref(info), SPDRP_CLASSGUID, guid,
                                                       ctypes.sizeof(guid))
        if not set_class(USB_DEVICE_CLASS):
            raise _error("setting the device class")
        try:
            lines.append(_install(s, n, devs, info, instance))
        except DeviceError:
            if before:
                set_class(before)       # no driver changed: the node stays as it was
            raise
    finally:
        s.SetupDiDestroyDeviceInfoList(devs)
    # winusb.inf's generic section registers no device interface: libusb could not open the node
    path = rf"SYSTEM\CurrentControlSet\Enum\{instance}\Device Parameters"
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "DeviceInterfaceGUIDs", 0, winreg.REG_MULTI_SZ, [INTERFACE_GUID])
    lines += _pnputil("/restart-device", instance)
    return lines


def _install(s, n, devs, info, instance):
    """WinUSB's generic driver on the node opened in devs (its class already USBDevice) -> a line for the log."""
    params = _INSTALL_PARAMS(cbSize=ctypes.sizeof(_INSTALL_PARAMS))
    if not s.SetupDiGetDeviceInstallParamsW(devs, ctypes.byref(info), ctypes.byref(params)):
        raise _error("SetupDiGetDeviceInstallParams")
    params.Flags |= DI_ENUMSINGLEINF
    params.FlagsEx |= DI_FLAGSEX_ALLOWEXCLUDEDDRVS
    params.DriverPath = WINUSB_INF
    if not s.SetupDiSetDeviceInstallParamsW(devs, ctypes.byref(info), ctypes.byref(params)):
        raise _error("SetupDiSetDeviceInstallParams")
    if not s.SetupDiBuildDriverInfoList(devs, ctypes.byref(info), SPDIT_CLASSDRIVER):
        raise _error("SetupDiBuildDriverInfoList")
    driver = _DRVINFO(cbSize=ctypes.sizeof(_DRVINFO))
    found = []
    while s.SetupDiEnumDriverInfoW(devs, ctypes.byref(info), SPDIT_CLASSDRIVER, len(found), ctypes.byref(driver)):
        found.append((driver.Description, _hardware_id(s, devs, info, driver)))
    index = pick_driver(found)
    if index is None:
        raise DeviceError(f"the driver for {WINUSB_ID} was not found in {WINUSB_INF}: it has "
                          + (", ".join(f"{d!r} ({i or 'no ID'})" for d, i in found) or "no driver"))
    s.SetupDiEnumDriverInfoW(devs, ctypes.byref(info), SPDIT_CLASSDRIVER, index, ctypes.byref(driver))
    if not s.SetupDiSetSelectedDriverW(devs, ctypes.byref(info), ctypes.byref(driver)):
        raise _error("SetupDiSetSelectedDriver")
    reboot = wintypes.BOOL()
    if not n.DiInstallDevice(None, devs, ctypes.byref(info), ctypes.byref(driver), 0, ctypes.byref(reboot)):
        raise _error("DiInstallDevice")
    return (f"{instance}: {driver.Description} ({driver.ProviderName}) installed"
            + (", restart Windows to finish" if reboot.value else ""))


def restore(instance):
    """Forget an interface-1 node and scan again: Windows gives it its own driver back (administrator)."""
    if not instance.upper().startswith(PREFIX):
        raise ValueError(f"not interface 1 of a MEKA G-Unit: {instance}")
    return _pnputil("/remove-device", instance) + _pnputil("/scan-devices")


def forget(instance):
    """Forget an interface-1 node whose keyboard is not connected (administrator) -> lines for the log. The
    port is then a new one to Windows: it sets the node up again when the keyboard comes, with its event."""
    if not instance.upper().startswith(PREFIX):
        raise ValueError(f"not interface 1 of a MEKA G-Unit: {instance}")
    return _pnputil("/remove-device", instance, "/subtree")      # with the HID device under Windows' own driver


def rescan():
    """Have Windows look for its devices again (administrator) -> lines for the log."""
    return _pnputil("/scan-devices")


def record_error(text):
    """Keep (or with "" forget) why a driver change failed: the program that asked for it is not the
    administrator's and sees nothing of that run but its exit code. Under HKLM: only administrators write it."""
    try:
        if text:
            with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, OWN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.SetValueEx(key, LAST_ERROR, 0, winreg.REG_SZ, text)
        else:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, OWN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, LAST_ERROR)
    except OSError:
        pass


def failure(code):
    """What to tell after run_elevated("driver", ...) ended with this code: the reason it recorded, else the code."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, OWN_KEY) as key:
            return str(winreg.QueryValueEx(key, LAST_ERROR)[0])
    except OSError:
        return f"mekatronik driver ended with code {code}"


def binds_new_ports():
    """Is the optional task that binds WinUSB on new USB ports installed? The installer records it in
    HKLM\\SOFTWARE\\Mekatronik, BindNewPorts = 1 (the task itself is not readable without administrator rights)."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, OWN_KEY) as key:
            return winreg.QueryValueEx(key, NEW_PORTS)[0] == 1
    except OSError:
        return False


def _task_xml(exe):
    """The task: as SYSTEM, at each device that Windows sets up with HidUsb (Kernel-PnP event 410), the
    installed program binds the connected keyboards that lack WinUSB. Windows logs that event when it installs
    a node (a port it sees the keyboard on for the first time), not when the keyboard comes back to a port it
    knows: see forget()."""
    query = ("<QueryList><Query Id='0' Path='Microsoft-Windows-Kernel-PnP/Configuration'>"
             "<Select Path='Microsoft-Windows-Kernel-PnP/Configuration'>*[System[EventID=410]] and "
             "*[EventData[Data[@Name='ServiceName']='HidUsb']]</Select></Query></QueryList>")
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Mekatronik: sets up the MEKA G-Unit keyboard when it is plugged into a new USB port.</Description>
  </RegistrationInfo>
  <Triggers>
    <EventTrigger>
      <Enabled>true</Enabled>
      <Subscription>{escape(query)}</Subscription>
    </EventTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>S-1-5-18</UserId>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>Queue</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT5M</ExecutionTimeLimit>
    <Enabled>true</Enabled>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(exe)}</Command>
      <Arguments>driver --repair</Arguments>
    </Exec>
  </Actions>
</Task>
"""


def _schtasks(*args):
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "schtasks.exe")
    return subprocess.run([exe, *args], capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)


def bind_new_ports(on):
    """Install or remove the task that binds WinUSB on new USB ports, with its mark for binds_new_ports()
    (administrator) -> a line for the log. Only the installed program installs it: the task runs as SYSTEM,
    so what it runs must be where only administrators write (Program Files), never a development tree."""
    if on:
        if not getattr(sys, "frozen", False):
            raise DeviceError("only the installed Mekatronik can set up new USB ports by itself")
        fd, name = tempfile.mkstemp(suffix=".xml")
        try:
            with os.fdopen(fd, "w", encoding="utf-16") as f:
                f.write(_task_xml(own_command()[0]))
            result = _schtasks("/create", "/tn", TASK, "/xml", name, "/f")
        finally:
            os.unlink(name)
        if result.returncode:
            raise DeviceError(f"the task {TASK!r} was not created: " + (result.stderr or result.stdout).strip())
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, OWN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, NEW_PORTS, 0, winreg.REG_DWORD, 1)
        return "new USB ports: set up by Mekatronik itself from now on"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, OWN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, NEW_PORTS)
        winreg.DeleteKey(winreg.HKEY_LOCAL_MACHINE, OWN_KEY)       # with what else it holds (LAST_ERROR)
    except OSError:
        pass
    result = _schtasks("/delete", "/tn", TASK, "/f")
    if result.returncode and _schtasks("/query", "/tn", TASK).returncode == 0:
        raise DeviceError(f"the task {TASK!r} was not removed: " + (result.stderr or result.stdout).strip())
    return "new USB ports: not set up by Mekatronik itself"


def vendor_driver():
    """Is the keyboard maker's filter driver in the way? Its driver package in the driver store (Windows then
    gives it every new USB port of the keyboard, interfaces 0 and 1), or its filter under one of the
    keyboard's interfaces (loaded also while that software is closed). Not its service alone: uninstalling
    that software leaves the service registered, with nothing that loads it."""
    return bool(_vendor_infs() or _vendor_filtered())


def _vendor_infs():
    """The driver packages (oem*.inf) that install the keyboard maker's filter."""
    folder = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "INF"
    found = []
    for inf in folder.glob("oem*.inf"):
        try:
            data = inf.read_bytes()
        except OSError:
            continue
        text = data.decode("utf-16", "replace") if data[:2] in (b"\xff\xfe", b"\xfe\xff") else data.decode("latin-1")
        if VENDOR_SERVICE.lower() in text.lower():
            found.append(inf.name)
    return found


def _vendor_filtered():
    """The keyboard's device nodes (any interface, connected or not) with the maker's filter under them."""
    s, _ = _setupapi()
    devs = s.SetupDiGetClassDevsW(None, "USB", None, DIGCF_ALLCLASSES)
    if devs in (None, INVALID_HANDLE):
        raise _error("SetupDiGetClassDevs")
    found = []
    try:
        i = 0
        while True:
            info = _DEVINFO(cbSize=ctypes.sizeof(_DEVINFO))
            if not s.SetupDiEnumDeviceInfo(devs, i, ctypes.byref(info)):
                break
            i += 1
            buf = ctypes.create_unicode_buffer(512)
            if not s.SetupDiGetDeviceInstanceIdW(devs, ctypes.byref(info), buf, 512, None):
                continue
            if not buf.value.upper().startswith(DEVICE_PREFIX):
                continue
            filters = ctypes.create_unicode_buffer(512)
            if not s.SetupDiGetDeviceRegistryPropertyW(devs, ctypes.byref(info), SPDRP_LOWERFILTERS, None, filters,
                                                       ctypes.sizeof(filters), None):
                continue
            names = ctypes.wstring_at(ctypes.addressof(filters), len(filters)).split("\0")
            if any(n.upper() == VENDOR_SERVICE for n in names):
                found.append(buf.value)
    finally:
        s.SetupDiDestroyDeviceInfoList(devs)
    return found


def check_vendor_driver():
    """DeviceError(VENDOR_MESSAGE) when the keyboard maker's filter driver is in the way."""
    if vendor_driver():
        raise DeviceError(VENDOR_MESSAGE)


def _pnputil(*args):
    """Run pnputil (System32) -> its output lines; DeviceError when it fails."""
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "pnputil.exe")
    result = subprocess.run([exe, *args], capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW)
    lines = [line.strip() for line in (result.stdout + result.stderr).splitlines() if line.strip()]
    if result.returncode not in (0, 3010):     # 3010: done, a restart is needed
        raise DeviceError(f"pnputil {' '.join(args)} failed ({result.returncode}): " + " ".join(lines[-2:]))
    return [f"pnputil {args[0]}: " + (lines[-1] if lines else "done")]


class _SHELLEXECUTEINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


SEE_MASK_NOCLOSEPROCESS, SEE_MASK_NOASYNC, SW_HIDE = 0x40, 0x100, 0
ERROR_CANCELLED = 1223


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def own_command(*args):
    """The CLI with these arguments: when frozen the installed mekatronik.exe (next to the agent's and the
    GUI's exe), else python -m mekatronik."""
    if getattr(sys, "frozen", False):
        return [str(Path(sys.executable).with_name("mekatronik.exe")), *args]
    return [sys.executable, "-m", "mekatronik", *args]


def run_elevated(*args):
    """Run own_command(*args) as administrator (UAC prompt) and wait -> its exit code; DeviceError when the
    user declines or it cannot start."""
    command = own_command(*args)
    info = _SHELLEXECUTEINFO(cbSize=ctypes.sizeof(_SHELLEXECUTEINFO), fMask=SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC,
                             lpVerb="runas", lpFile=command[0], lpParameters=subprocess.list2cmdline(command[1:]),
                             nShow=SW_HIDE)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.ShellExecuteExW.argtypes = (ctypes.POINTER(_SHELLEXECUTEINFO),)
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        if ctypes.get_last_error() == ERROR_CANCELLED:
            raise DeviceError("administrator rights were not given: nothing was changed")
        raise _error("starting as administrator")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    try:
        kernel32.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        return code.value
    finally:
        kernel32.CloseHandle(info.hProcess)
