"""Characters <-> keys in a Windows keyboard layout, read from the layout's own DLL (ctypes).

Every layout of the system is a DLL in System32 (KBDIT.DLL...) whose KbdLayerDescriptor() gives its
tables (kbd.h): scan code -> virtual key, virtual key -> the character of each modifier column, and
whether right Alt is AltGr (KLLF_ALTGR). Reading them gives what ToUnicodeEx gives (tested on Italian
and US: the same characters for every key and form), also for layouts the user has not installed, in any
session, and without loading anything into the user's session (milestone 10, stage 0).

The rules are the ones of the xkb backend: forms alone, Shift, AltGr, AltGr + Shift in this order; AltGr
only when the layout has it; what only a dead key makes is not typeable; no Num Lock (the keypad digits
are navigation keys); ligatures make no character.

Layouts are named by their KLID (8 hex digits, the key under HKLM\\...\\Keyboard Layouts, e.g.
"00000410" Italian). Keys are Linux input codes: 1-88 are the set-1 scan codes; the others are mapped.
"""
import ctypes
import re
import winreg
from ctypes import wintypes

from mekatronik.layouts.base import Layout as _Base, LayoutError, printable
from mekatronik.layouts.klids import is_klid

LAYOUTS = r"SYSTEM\CurrentControlSet\Control\Keyboard Layouts"
LOAD_LIBRARY_SEARCH_SYSTEM32 = 0x800
WCH_NONE, WCH_DEAD, WCH_LGTR = 0xF000, 0xF001, 0xF002
SHFT_INVALID = 0x0F
KLLF_ALTGR = 1
KBDSHIFT, KBDCTRL, KBDALT = 1, 2, 4
# Linux codes above 88 that can make a character -> (E0 prefix, scan code)
SCAN = {89: (False, 0x73), 117: (False, 0x59), 121: (False, 0x7E), 124: (False, 0x7D),
        96: (True, 0x1C), 98: (True, 0x35)}

P = ctypes.c_void_p


class _KBDTABLES(ctypes.Structure):
    _fields_ = [("pCharModifiers", P), ("pVkToWcharTable", P), ("pDeadKey", P), ("pKeyNames", P),
                ("pKeyNamesExt", P), ("pKeyNamesDead", P), ("pusVSCtoVK", P), ("bMaxVSCtoVK", ctypes.c_ubyte),
                ("pVSCtoVK_E0", P), ("pVSCtoVK_E1", P), ("fLocaleFlags", wintypes.DWORD),
                ("nLgMax", ctypes.c_ubyte), ("cbLgEntry", ctypes.c_ubyte), ("pLigature", P)]


class _VK_TO_WCHAR_TABLE(ctypes.Structure):
    _fields_ = [("pVkToWchars", P), ("nModifications", ctypes.c_ubyte), ("cbSize", ctypes.c_ubyte)]


class _VSC_VK(ctypes.Structure):
    _fields_ = [("Vsc", ctypes.c_ubyte), ("Vk", ctypes.c_ushort)]


def _u8(address):
    return ctypes.c_ubyte.from_address(address).value


def _u16(address):
    return ctypes.c_ushort.from_address(address).value


_kernel32 = None


def _k32():
    global _kernel32
    if _kernel32 is None:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.LoadLibraryExW.argtypes = (wintypes.LPCWSTR, wintypes.HANDLE, wintypes.DWORD)
        k.LoadLibraryExW.restype = wintypes.HMODULE
        k.GetProcAddress.argtypes = (wintypes.HMODULE, ctypes.c_char_p)
        k.GetProcAddress.restype = P
        k.FreeLibrary.argtypes = (wintypes.HMODULE,)
        _kernel32 = k
    return _kernel32


def available():
    return ctypes.sizeof(P) == 8   # the tables are read with 64-bit pointers


def _key(klid):
    return winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{LAYOUTS}\{klid}")


def layout_file(klid):
    """The DLL of a layout: a bare file name of System32 (anything else is refused)."""
    try:
        with _key(klid) as k:
            name = winreg.QueryValueEx(k, "Layout File")[0]
    except OSError:
        raise LayoutError(f"Windows keyboard layout {klid} not found in the system") from None
    if not re.fullmatch(r"[\w.-]+\.dll", name, re.IGNORECASE):
        raise LayoutError(f"Windows keyboard layout {klid}: unexpected layout file {name!r}")
    return name


class _Tables:
    """What a layout DLL says, copied out of it: {scan: vk}, {E0 scan: vk}, {vk: [code point per column]},
    {modifier bits: column}, AltGr."""

    def __init__(self, klid):
        if not available():
            raise LayoutError("Windows keyboard layouts need a 64-bit Python")
        path = layout_file(klid)
        k = _k32()
        module = k.LoadLibraryExW(path, None, LOAD_LIBRARY_SEARCH_SYSTEM32)
        if not module:
            raise LayoutError(f"cannot load {path} (error {ctypes.get_last_error()})")
        try:
            proc = k.GetProcAddress(module, b"KbdLayerDescriptor")
            if not proc:
                raise LayoutError(f"{path} is not a keyboard layout")
            self._read(_KBDTABLES.from_address(ctypes.CFUNCTYPE(P)(proc)()))
        finally:
            k.FreeLibrary(module)

    def _read(self, t):
        mods = t.pCharModifiers
        self.columns = {bits: _u8(mods + 10 + bits) for bits in range(_u16(mods + 8) + 1)}
        self.vsc = {s: _u16(t.pusVSCtoVK + 2 * s) & 0xFF for s in range(t.bMaxVSCtoVK)}
        self.vsc_e0 = {}
        entry = t.pVSCtoVK_E0
        while entry:
            pair = _VSC_VK.from_address(entry)
            if not pair.Vsc:
                break
            self.vsc_e0[pair.Vsc] = pair.Vk & 0xFF
            entry += ctypes.sizeof(_VSC_VK)
        self.altgr = bool(t.fLocaleFlags & KLLF_ALTGR)
        self.chars = {}
        table = t.pVkToWcharTable
        while True:
            entry = _VK_TO_WCHAR_TABLE.from_address(table)
            if not entry.pVkToWchars:
                break
            row = entry.pVkToWchars
            while _u8(row):
                vk = _u8(row)
                # 0xFF: the dead characters of the row before (not typeable alone); a second row of the
                # same key: its characters with Caps Lock on (SGCAPS)
                if vk != 0xFF and vk not in self.chars:
                    self.chars[vk] = [_u16(row + 2 + 2 * i) for i in range(entry.nModifications)]
                row += entry.cbSize
            table += ctypes.sizeof(_VK_TO_WCHAR_TABLE)

    def character(self, code, shift, altgr):
        if altgr and not self.altgr:
            return ""
        e0, scan = SCAN.get(code, (False, code))
        vk = (self.vsc_e0 if e0 else self.vsc).get(scan) if code <= 88 or code in SCAN else None
        row = self.chars.get(vk)
        column = self.columns.get((KBDSHIFT if shift else 0) | (KBDCTRL | KBDALT if altgr else 0), SHFT_INVALID)
        if row is None or column == SHFT_INVALID or column >= len(row):
            return ""
        c = row[column]
        return "" if c in (WCH_NONE, WCH_DEAD, WCH_LGTR) else printable(c)


_tables = {}


class Layout(_Base):
    """A Windows layout by KLID, limited to the given Linux key codes (the keys the keyboard has)."""

    def __init__(self, klid, codes):
        if not is_klid(klid):
            raise LayoutError(f"bad Windows layout {klid!r}: 8 hex digits, e.g. 00000410")
        self.name = klid = klid.upper()
        if klid not in _tables:
            _tables[klid] = _Tables(klid)
        self._t = _tables[klid]
        self._build(codes)

    def character(self, code, shift=False, altgr=False):
        """The character the key makes with these modifiers, '' if none; Enter gives '\\n'."""
        return self._t.character(code, shift, altgr)


# --- the list of layouts, and the user's ------------------------------------------------------------

def display_name(klid):
    """The name Windows shows for a layout, in the language of the system ("Italiano")."""
    try:
        with _key(klid) as k:
            try:
                indirect = winreg.QueryValueEx(k, "Layout Display Name")[0]
                shlwapi = ctypes.WinDLL("shlwapi")
                shlwapi.SHLoadIndirectString.argtypes = (wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.UINT, P)
                buf = ctypes.create_unicode_buffer(256)
                if shlwapi.SHLoadIndirectString(indirect, buf, 256, None) == 0 and buf.value:
                    return buf.value
            except OSError:
                pass
            return winreg.QueryValueEx(k, "Layout Text")[0]
    except OSError:
        return klid


def system_klids():
    """Every keyboard layout of the system (not the input methods)."""
    out = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, LAYOUTS) as root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            name = winreg.EnumKey(root, i).upper()
            if is_klid(name) and not name.startswith("E"):
                out.append(name)
    return out


def _values(path):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
            return {winreg.EnumValue(k, i)[0]: winreg.EnumValue(k, i)[1] for i in range(winreg.QueryInfoKey(k)[1])}
    except OSError:
        return {}


def user_klids():
    """The user's layouts in their order (HKCU Keyboard Layout\\Preload, through Substitutes)."""
    substitutes = {k.upper(): str(v).upper() for k, v in _values(r"Keyboard Layout\Substitutes").items()}
    preload = _values(r"Keyboard Layout\Preload")
    out = []
    for _, value in sorted(preload.items(), key=lambda item: int(item[0]) if item[0].isdigit() else 99):
        klid = substitutes.get(str(value).upper(), str(value).upper())
        if is_klid(klid) and klid not in out:
            out.append(klid)
    return out


def _klid_of_hkl(hkl):
    """KLID of a loaded layout: high word 0xFxxx = a "Layout Id" of the registry, else the language."""
    value = (hkl or 0) & 0xFFFFFFFF
    high, language = value >> 16, value & 0xFFFF
    if high & 0xF000 == 0xE000:      # an input method: the language's own layout
        return f"0000{language:04X}"
    if high & 0xF000 != 0xF000:
        return f"0000{high:04X}"
    layout_id = f"{high & 0x0FFF:04x}"
    for klid in system_klids():
        try:
            with _key(klid) as k:
                if str(winreg.QueryValueEx(k, "Layout Id")[0]).lower() == layout_id:
                    return klid
        except OSError:
            continue
    return None


def active_klid():
    """The input layout the user is typing with (of the window in front), else the first of theirs."""
    try:
        user32 = ctypes.WinDLL("user32")
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, P)
        user32.GetKeyboardLayout.argtypes = (wintypes.DWORD,)
        user32.GetKeyboardLayout.restype = P
        window = user32.GetForegroundWindow()
        thread = user32.GetWindowThreadProcessId(window, None) if window else 0
        klid = _klid_of_hkl(user32.GetKeyboardLayout(thread)) if thread else None
    except (OSError, AttributeError):
        klid = None
    if klid is None:              # no window in front (a service, an ssh session)
        mine = user_klids()
        klid = mine[0] if mine else "00000409"
    return klid
