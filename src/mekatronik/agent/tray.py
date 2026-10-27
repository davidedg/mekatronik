"""The tray icon and the desktop notifications, straight on the session bus (no toolkit): a
StatusNotifierItem with its menu as com.canonical.dbusmenu, and org.freedesktop.Notifications.

The item says ItemIsMenu, so the desktop opens the menu with either mouse button and places it itself:
on Wayland a program without a window cannot open a menu of its own where the icon is. Without a
StatusNotifierWatcher (GNOME without the AppIndicator extension, XEmbed-only bars) there is no icon;
the notifications and the launch keys work all the same. The item registers again whenever the watcher
appears (a desktop shell started again).
"""
import logging
import os
import time
from dataclasses import dataclass, field

from gi.repository import Gio, GLib

log = logging.getLogger("mekatronik-agent")
WATCHER = ("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher", "org.kde.StatusNotifierWatcher")
NOTIFICATIONS = ("org.freedesktop.Notifications", "/org/freedesktop/Notifications", "org.freedesktop.Notifications")
ITEM = ("/StatusNotifierItem", "org.kde.StatusNotifierItem")
MENU = ("/MenuBar", "com.canonical.dbusmenu")
DESKTOP_ENTRY = "Mekatronik.Agent"   # its desktop file, Mekatronik.Agent.desktop
NOTIFICATION_MS = 3000
DBUS = ("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus")

XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="ContextMenu"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="Activate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="SecondaryActivate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
    <method name="Scroll"><arg name="delta" type="i" direction="in"/><arg name="orientation" type="s" direction="in"/></method>
    <signal name="NewTitle"/>
    <signal name="NewIcon"/>
    <signal name="NewToolTip"/>
    <signal name="NewStatus"><arg name="status" type="s"/></signal>
  </interface>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/><arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/><arg name="layout" type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/><arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg name="id" type="i" direction="in"/><arg name="name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/><arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/><arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg name="events" type="a(isvu)" direction="in"/><arg name="idErrors" type="ai" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/><arg name="needUpdate" type="b" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="updatesNeeded" type="ai" direction="out"/><arg name="idErrors" type="ai" direction="out"/>
    </method>
    <signal name="ItemsPropertiesUpdated">
      <arg name="updatedProps" type="a(ia{sv})"/><arg name="removedProps" type="a(ias)"/>
    </signal>
    <signal name="LayoutUpdated"><arg name="revision" type="u"/><arg name="parent" type="i"/></signal>
    <signal name="ItemActivationRequested"><arg name="id" type="i"/><arg name="timestamp" type="u"/></signal>
  </interface>
</node>
"""


def session_bus():
    """A connection of its own to the session bus (the tray's objects live there)."""
    address = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None)
    return Gio.DBusConnection.new_for_address_sync(
        address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
        None, None)


def own_name(connection, name):
    """Take a well-known name on the bus at once: False when another program has it (one instance)."""
    try:
        reply = connection.call_sync(*DBUS, "RequestName", GLib.Variant("(su)", (name, 4)),   # DO_NOT_QUEUE
                                     GLib.VariantType("(u)"), Gio.DBusCallFlags.NONE, -1, None).unpack()[0]
    except GLib.Error as e:
        log.warning("bus name %s: %s", name, e.message)
        return True
    return reply in (1, 4)   # primary owner, already the owner


def notify_now(connection, app_name, icon, title, text):
    """A notification sent before exiting (waits for the server, at most 2 s)."""
    hints = {"desktop-entry": GLib.Variant("s", DESKTOP_ENTRY), "transient": GLib.Variant("b", True)}
    try:
        connection.call_sync(*NOTIFICATIONS, "Notify", GLib.Variant("(susssasa{sv}i)", (
            app_name, 0, icon, title, text, [], hints, NOTIFICATION_MS)), None, Gio.DBusCallFlags.NONE, 2000, None)
    except GLib.Error:
        pass


def once(fn, *args):
    """For GLib.idle_add: run fn once, whatever it returns."""
    fn(*args)
    return GLib.SOURCE_REMOVE


@dataclass
class Item:
    """A menu entry: a label with an action, a radio entry (checked or not), a separator or a heading.
    key names it across menus: the same key keeps its id (see StatusNotifierItem.set_menu)."""
    key: str
    label: str = ""
    action: object = None
    radio: bool = False
    checked: bool = False
    enabled: bool = True
    separator: bool = False
    id: int = field(default=0, compare=False)

    def properties(self):
        if self.separator:
            return {"type": GLib.Variant("s", "separator")}
        properties = {"label": GLib.Variant("s", self.label.replace("_", "__")),   # "_" marks a mnemonic
                      "enabled": GLib.Variant("b", self.enabled), "visible": GLib.Variant("b", True)}
        if self.radio:
            properties["toggle-type"] = GLib.Variant("s", "radio")
            properties["toggle-state"] = GLib.Variant("i", 1 if self.checked else 0)
        return properties


def _only(properties, names):
    return {k: v for k, v in properties.items() if k in names} if names else properties


class StatusNotifierItem:
    def __init__(self, connection, item_id, title, icon, icon_path=""):
        """icon: an icon name, looked up in icon_path too (a folder of icon themes, ending in "icons")."""
        self.connection, self.item_id, self.title = connection, item_id, title
        self.icon, self.icon_path = icon, icon_path
        self.tooltip = ""
        self.items = []
        self.revision = 1
        self.ids = {}             # item key -> its id, never given to another item
        self.name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self.registered = False
        node = Gio.DBusNodeInfo.new_for_xml(XML)
        self.registrations = [
            connection.register_object(ITEM[0], node.lookup_interface(ITEM[1]), self._item_call, self._item_property,
                                       None),
            connection.register_object(MENU[0], node.lookup_interface(MENU[1]), self._menu_call, self._menu_property,
                                       None)]
        self.owner = Gio.bus_own_name_on_connection(connection, self.name, Gio.BusNameOwnerFlags.NONE,
                                                    self._acquired, None)
        self.watch = None

    def close(self):
        if self.watch is not None:
            Gio.bus_unwatch_name(self.watch)
        Gio.bus_unown_name(self.owner)
        for registration in self.registrations:
            self.connection.unregister_object(registration)

    # the watcher

    def _acquired(self, connection, name):
        if self.watch is None:
            self.watch = Gio.bus_watch_name_on_connection(connection, WATCHER[0], Gio.BusNameWatcherFlags.NONE,
                                                          self._watcher_appeared, self._watcher_vanished)

    def _watcher_appeared(self, connection, name, owner):
        def registered(connection, result):
            try:
                connection.call_finish(result)
            except GLib.Error as e:
                log.warning("tray icon not registered: %s", e.message)
                return
            self.registered = True
            log.info("tray icon registered")
        self.connection.call(WATCHER[0], WATCHER[1], WATCHER[2], "RegisterStatusNotifierItem",
                             GLib.Variant("(s)", (self.name,)), None, Gio.DBusCallFlags.NONE, -1, None, registered)

    def _watcher_vanished(self, connection, name):
        if self.registered:
            log.info("the tray (StatusNotifierWatcher) went away: the icon comes back with it")
        else:
            log.info("no tray on this desktop (StatusNotifierWatcher): notifications only")
        self.registered = False

    # the item

    def _item_property(self, connection, sender, path, interface, name):
        values = {
            "Category": ("s", "Hardware"), "Id": ("s", self.item_id), "Title": ("s", self.title),
            "Status": ("s", "Active"), "WindowId": ("i", 0), "IconName": ("s", self.icon),
            "IconThemePath": ("s", self.icon_path),
            "ToolTip": ("(sa(iiay)ss)", (self.icon, [], self.title, self.tooltip)), "ItemIsMenu": ("b", True),
            "Menu": ("o", MENU[0])}
        return GLib.Variant(*values[name])

    def _item_call(self, connection, sender, path, interface, method, parameters, invocation):
        invocation.return_value(None)   # ContextMenu, Activate, SecondaryActivate, Scroll: the host shows the menu

    def set_icon(self, icon):
        if icon != self.icon:
            self.icon = icon
            self.connection.emit_signal(None, ITEM[0], ITEM[1], "NewIcon", None)

    def set_tooltip(self, text):
        if text != self.tooltip:
            self.tooltip = text
            self.connection.emit_signal(None, ITEM[0], ITEM[1], "NewToolTip", None)

    # the menu

    def set_menu(self, items):
        """Replace the menu. The host keeps an entry by its id and changes only its properties (a
        separator stays a separator), so an id is never given to another entry. Same entries: their
        properties are sent again (also those that did not change: a check mark the host set on a click
        that was refused goes back); otherwise the layout."""
        same = [item.key for item in items] == [item.key for item in self.items]
        for item in items:
            item.id = self.ids.setdefault(item.key, len(self.ids) + 1)
        self.items = items
        if same:
            self.connection.emit_signal(None, MENU[0], MENU[1], "ItemsPropertiesUpdated", GLib.Variant(
                "(a(ia{sv})a(ias))", ([(item.id, item.properties()) for item in items], [])))
            return
        self.revision += 1
        self.connection.emit_signal(None, MENU[0], MENU[1], "LayoutUpdated", GLib.Variant("(ui)", (self.revision, 0)))

    def _menu_property(self, connection, sender, path, interface, name):
        values = {"Version": ("u", 3), "TextDirection": ("s", "ltr"), "Status": ("s", "normal"),
                  "IconThemePath": ("as", [])}
        return GLib.Variant(*values[name])

    def _item(self, item_id):
        return next((item for item in self.items if item.id == item_id), None)

    def _layout(self, parent, names):
        if parent == 0:
            children = [GLib.Variant("(ia{sv}av)", (item.id, _only(item.properties(), names), []))
                        for item in self.items]
            return 0, {"children-display": GLib.Variant("s", "submenu")}, children
        item = self._item(parent)
        return parent, _only(item.properties(), names) if item else {}, []

    def _menu_call(self, connection, sender, path, interface, method, parameters, invocation):
        args = parameters.unpack()
        if method == "GetLayout":
            reply = GLib.Variant("(u(ia{sv}av))", (self.revision, self._layout(args[0], args[2])))
        elif method == "GetGroupProperties":
            ids = args[0] or [item.id for item in self.items]
            reply = GLib.Variant("(a(ia{sv}))", ([(i, _only(self._item(i).properties(), args[1]))
                                                  for i in ids if self._item(i)],))
        elif method == "GetProperty":
            item = self._item(args[0])
            value = item.properties().get(args[1]) if item else None
            if value is None:
                invocation.return_dbus_error("com.canonical.dbusmenu.Error", f"no property {args[1]} of {args[0]}")
                return
            reply = GLib.Variant("(v)", (value,))
        elif method == "Event":
            self._event(args[0], args[1])
            reply = None
        elif method == "EventGroup":
            reply = GLib.Variant("(ai)", ([i for i, event, _, _ in args[0] if not self._event(i, event)],))
        elif method == "AboutToShow":
            reply = GLib.Variant("(b)", (False,))
        elif method == "AboutToShowGroup":
            reply = GLib.Variant("(aiai)", ([], []))
        else:
            invocation.return_dbus_error("org.freedesktop.DBus.Error.UnknownMethod", method)
            return
        invocation.return_value(reply)

    def _event(self, item_id, event):
        """A menu event; the action runs after the reply. False for an unknown entry."""
        item = self._item(item_id)
        if item is None:
            return False
        if event == "clicked" and item.action is not None and item.enabled:
            GLib.idle_add(once, item.action)
        return True


class Notifications:
    """Desktop notifications. Those of one kind (profile, mode, backlight) replace the last one while it
    is shown (a backlight key sweep: one, the last level) and stay out of the history (transient); once
    it is gone a new one is made (a replacement of a closed notification is not shown). While one of a
    kind is on its way, the next waits for its id; a later one replaces it."""

    def __init__(self, connection, app_name, icon):
        self.connection, self.app_name, self.icon = connection, app_name, icon
        self.shown = {}           # kind -> (id, time) of its last notification, while shown
        self.sending = {}         # kind -> (title, text) to send once the one on its way has its id
        self.markup = True        # escape the text until the server says it takes no markup
        self.failed = False

        def capabilities(connection, result):
            try:
                self.markup = "body-markup" in connection.call_finish(result).unpack()[0]
            except GLib.Error:
                pass
        connection.call(*NOTIFICATIONS, "GetCapabilities", None, GLib.VariantType("(as)"), Gio.DBusCallFlags.NONE,
                        -1, None, capabilities)
        self.subscription = connection.signal_subscribe(
            NOTIFICATIONS[0], NOTIFICATIONS[2], "NotificationClosed", NOTIFICATIONS[1], None,
            Gio.DBusSignalFlags.NONE, self._closed)

    def _closed(self, connection, sender, path, interface, name, parameters):
        closed = parameters.unpack()[0]
        for kind, (number, _) in list(self.shown.items()):
            if number == closed:
                del self.shown[kind]

    def _replaces(self, kind):
        """The id to replace: the last of this kind while it is surely still shown (the server may
        close it at its timeout without saying so)."""
        number, sent = self.shown.get(kind, (0, 0))
        return number if time.monotonic() - sent < (NOTIFICATION_MS - 500) / 1000 else 0

    def show(self, title, text, kind=None):
        if kind in self.sending:
            self.sending[kind] = (title, text)
            return
        if kind:
            self.sending[kind] = None
        body = GLib.markup_escape_text(text) if self.markup else text
        hints = {"desktop-entry": GLib.Variant("s", DESKTOP_ENTRY)}
        if kind:
            hints["transient"] = GLib.Variant("b", True)
        parameters = GLib.Variant("(susssasa{sv}i)", (self.app_name, self._replaces(kind) if kind else 0, self.icon,
                                                      title, body, [], hints, NOTIFICATION_MS))

        def shown(connection, result):
            try:
                number = connection.call_finish(result).unpack()[0]
            except GLib.Error as e:
                number = None
                if "ExcessNotificationGeneration" in e.message:   # the server's guard against the same text
                    log.info("desktop notifications: the same text again within a second, not shown")
                elif not self.failed:
                    log.warning("desktop notifications: %s", e.message)
                    self.failed = True
            else:
                self.failed = False
            if kind:
                if number is not None:
                    self.shown[kind] = (number, time.monotonic())
                waiting = self.sending.pop(kind, None)
                if waiting:
                    self.show(*waiting, kind)
        self.connection.call(*NOTIFICATIONS, "Notify", parameters, GLib.VariantType("(u)"), Gio.DBusCallFlags.NONE,
                             -1, None, shown)
