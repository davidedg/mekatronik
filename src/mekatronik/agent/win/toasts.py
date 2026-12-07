"""The agent's messages (errors, warnings, "already running") as WinRT toasts (pywinrt), not the tray's
balloons: they carry Mekatronik's name and icon. The AppUserModelID is registered for the user under
HKCU\\Software\\Classes\\AppUserModelId (no Start menu shortcut needed; tried on Windows 11, 2026-12-06:
TOOLS/SCRIPTS/win_toast_poc.py); the uninstaller removes that key.

Profile, mode and backlight changes are not toasts but the on-screen display (osd): Windows queues toast
banners, drops some in bursts, and a replaced or updated toast does not reliably show on the screen.
"""
import logging
import winreg

log = logging.getLogger("mekatronik-agent")
AUMID = "io.github.davidedg.Mekatronik"
APP_KEY = rf"Software\Classes\AppUserModelId\{AUMID}"
XML = ('<toast duration="short"><visual><binding template="ToastGeneric"><text>{title}</text><text>{text}</text>'
       '</binding></visual><audio silent="true"/></toast>')


def register(name, icon):
    """The AppUserModelID, its display name and icon (a PNG file path or None) for this user."""
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, APP_KEY) as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, name)
        if icon:
            winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ, str(icon))


class Toasts:
    def __init__(self, name, icon):
        """OSError or ImportError when WinRT toasts cannot be had (the caller falls back to balloons)."""
        from winrt.windows.data.xml.dom import XmlDocument
        from winrt.windows.ui.notifications import NotificationData, ToastNotification, ToastNotificationManager
        self._xml, self._data, self._toast = XmlDocument, NotificationData, ToastNotification
        register(name, icon)
        self.notifier = ToastNotificationManager.create_toast_notifier(AUMID)

    def show(self, title, text):
        doc = self._xml()
        doc.load_xml(XML)
        toast = self._toast(doc)
        data = self._data()
        data.values.insert("title", title)
        data.values.insert("text", text)
        toast.data = data
        self.notifier.show(toast)
