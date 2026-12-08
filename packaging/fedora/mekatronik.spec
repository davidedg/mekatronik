# Maintainer: Davide Del Grande (ddg)
# One source, split by directory into subpackages; the main package mekatronik installs them all.
# Test build of the working copy's HEAD in a clean Fedora container: packaging/fedora/build.sh.

Name:           mekatronik
Version:        0.2.3
Release:        1%{?dist}
Summary:        Program the Thermaltake MEKA G-Unit keyboard: macros, remaps, profiles, lights

License:        GPL-2.0-only
URL:            https://github.com/davidedg/mekatronik
Source0:        %{url}/archive/v%{version}/%{name}-%{version}.tar.gz
BuildArch:      noarch

# a change event for each MEKA G-Unit plugged in and everything below it (interfaces, hidraw, input)
%global mekatronik_trigger %{expand:
for d in /sys/bus/usb/devices/*; do
    [ "$(cat "$d/idVendor" 2>/dev/null)" = 060b ] && [ "$(cat "$d/idProduct" 2>/dev/null)" = 5253 ] &&
        udevadm trigger --action=change --parent-match="$d" >/dev/null 2>&1
done
udevadm settle >/dev/null 2>&1 || :
}

BuildRequires:  python3-devel
BuildRequires:  systemd-rpm-macros
BuildRequires:  desktop-file-utils
BuildRequires:  libappstream-glib
# %%check: the whole suite (GUI offscreen, the service on a private D-Bus)
BuildRequires:  python3dist(pytest)
BuildRequires:  python3dist(pytest-qt)
BuildRequires:  python3dist(pyside6)
BuildRequires:  python3dist(python-dbusmock)
BuildRequires:  python3dist(dbus-python)
BuildRequires:  python3-gobject
BuildRequires:  libgudev
BuildRequires:  libxkbcommon
BuildRequires:  xkeyboard-config
BuildRequires:  dbus-daemon

Requires:       %{name}-hwdb = %{version}-%{release}
Requires:       %{name}-common = %{version}-%{release}
Requires:       %{name}-cli = %{version}-%{release}
Requires:       %{name}-gui = %{version}-%{release}
Requires:       %{name}-agent = %{version}-%{release}

%description
mekatronik programs the on-board macros, key remaps, Instant Shift, profiles
and lights of the Thermaltake MEKA G-Unit keyboard (USB 060b:5253). This
package installs all of it: the service, the command, the configuration program
and the agent.


%package hwdb
Summary:        MEKA G-Unit: keep the keyboard's notification codes from acting as keys
Requires:       systemd-udev

%description hwdb
The keyboard reports profile, mode and backlight changes as key codes that the
desktop would take for Sleep, Screen Lock, Back, Forward and so on. This hwdb
entry maps them to "reserved". Useful even without the rest of mekatronik.


%package common
Summary:        MEKA G-Unit: library, service mekatronikd, icons
Requires:       %{name}-hwdb = %{version}-%{release}
Requires:       python3-gobject
Requires:       libgudev
# loaded with ctypes: no automatic dependency
Requires:       libxkbcommon
Requires:       xkeyboard-config
Requires:       polkit
Requires:       dbus
Requires:       hicolor-icon-theme
%{?systemd_requires}

%description common
The library shared by the other packages, and the system service mekatronikd:
the only program that opens the keyboard (its interface 0 carries every key
typed). It runs as the user mekatronik, starts when a keyboard is plugged in
and answers on the D-Bus system bus, with polkit.


%package cli
Summary:        MEKA G-Unit: the command mekatronik
Requires:       %{name}-common = %{version}-%{release}

%description cli
The command mekatronik: check profile files, write them to the keyboard, read
it back, lights, mode, sets, import of the Windows vendor files.


%package gui
Summary:        MEKA G-Unit: the configuration program
Requires:       %{name}-common = %{version}-%{release}
Requires:       python3dist(pyside6)
# offered alone by the software centres (its metainfo has the keyboard's modalias)
Recommends:     %{name}-agent = %{version}-%{release}

%description gui
mekatronik-gui (PySide6): the keyboard's slots, mode and lights, the profile
editor with the drawn keyboard and the macro editor, sets and settings.


%package agent
Summary:        MEKA G-Unit: tray icon, notifications, launch keys, lights at login
Requires:       %{name}-common = %{version}-%{release}

%description agent
Mekatronik Agent, started with the desktop: tray menu (profile, mode,
Configure), notifications of profile, mode and backlight changes, the programs
of the launch keys, and the lights sent again when the keyboard has forgotten
them.


%prep
%autosetup -p1

%generate_buildrequires
%pyproject_buildrequires

%build
%pyproject_wheel

%install
%pyproject_install
install -Dpm 0644 linux/udev/70-mekatronik.hwdb -t %{buildroot}%{_udevhwdbdir}/
install -Dpm 0644 linux/udev/70-mekatronik-service.rules -t %{buildroot}%{_udevrulesdir}/
install -Dpm 0644 linux/sysusers.d/mekatronik.conf %{buildroot}%{_sysusersdir}/mekatronik.conf
install -Dpm 0644 linux/systemd/mekatronikd.service -t %{buildroot}%{_unitdir}/
install -Dpm 0644 linux/dbus-1/system.d/*.conf -t %{buildroot}%{_datadir}/dbus-1/system.d/
install -Dpm 0644 linux/dbus-1/system-services/*.service -t %{buildroot}%{_datadir}/dbus-1/system-services/
install -Dpm 0644 linux/polkit-1/actions/*.policy -t %{buildroot}%{_datadir}/polkit-1/actions/
install -Dpm 0644 linux/polkit-1/rules.d/*.rules -t %{buildroot}%{_docdir}/%{name}/polkit/
install -Dpm 0644 README.md -t %{buildroot}%{_docdir}/%{name}/
install -Dpm 0644 docs/*.md -t %{buildroot}%{_docdir}/%{name}/docs/
install -d %{buildroot}%{_datadir}/icons
cp -pr linux/icons/hicolor %{buildroot}%{_datadir}/icons/
install -Dpm 0644 linux/applications/*.desktop -t %{buildroot}%{_datadir}/applications/
install -Dpm 0644 linux/metainfo/*.metainfo.xml -t %{buildroot}%{_metainfodir}/
install -Dpm 0644 linux/autostart/Mekatronik.Agent.desktop -t %{buildroot}%{_sysconfdir}/xdg/autostart/

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/*.desktop
desktop-file-validate %{buildroot}%{_sysconfdir}/xdg/autostart/Mekatronik.Agent.desktop
appstream-util validate-relax --nonet %{buildroot}%{_metainfodir}/*.metainfo.xml
export QT_QPA_PLATFORM=offscreen
%pytest -q -p no:cacheprovider


%post common
%systemd_post mekatronikd.service

%preun common
%systemd_preun mekatronikd.service

%postun common
# restarted after an upgrade; a stop waits for a write running
%systemd_postun_with_restart mekatronikd.service

%postun hwdb
# removed: systemd's file trigger compiles the hwdb on install only (in /etc/udev, as Fedora does)
if [ $1 -eq 0 ]; then
    systemd-hwdb update >/dev/null 2>&1 || :
fi

%posttrans hwdb
# the file triggers of systemd (hwdb update in /etc/udev, as Fedora does; udev reload) run after this: done here, so that a
# keyboard already plugged gets the new entry at once
systemd-hwdb update >/dev/null 2>&1 || :
%{mekatronik_trigger}

%posttrans common
# a keyboard already plugged: the D-Bus policy first, then the new rules (owner of its nodes; starts the
# service); the file triggers of systemd (udev reload) run after this
busctl call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus ReloadConfig >/dev/null 2>&1 || :
udevadm control --reload >/dev/null 2>&1 || :
%{mekatronik_trigger}
# polkit reads new actions by itself; one started before /usr changed under it never does (bootc
# usr-overlay on Fedora Atomic: its mount namespace keeps the old /usr): only then it is restarted
if systemctl -q is-active polkit.service 2>/dev/null; then
    n=0
    until pkaction --action-id io.github.davidedg.mekatronik.status >/dev/null 2>&1 || [ $n -ge 6 ]; do
        sleep 0.5; n=$((n + 1))
    done
    pkaction --action-id io.github.davidedg.mekatronik.status >/dev/null 2>&1 ||
        systemctl try-restart polkit.service >/dev/null 2>&1
fi
# ACL entries given to its hidraw nodes before (by another rule, at boot): void with mode 0600, removed
for n in /sys/bus/usb/devices/*/*:*/0003:060B:5253.*/hidraw/hidraw*; do
    [ -e "$n" ] && setfacl -b "/dev/${n##*/}" >/dev/null 2>&1
done
:


%files

%files hwdb
%license LICENSE
%{_udevhwdbdir}/70-mekatronik.hwdb

%files common
%license LICENSE
%{python3_sitelib}/mekatronik/
%exclude %{python3_sitelib}/mekatronik/cli/
%exclude %{python3_sitelib}/mekatronik/gui/
%exclude %{python3_sitelib}/mekatronik/agent/
%{python3_sitelib}/mekatronik-*.dist-info/
%{_bindir}/mekatronikd
%{_udevrulesdir}/70-mekatronik-service.rules
%{_sysusersdir}/mekatronik.conf
%{_unitdir}/mekatronikd.service
%{_datadir}/dbus-1/system.d/io.github.davidedg.Mekatronik1.conf
%{_datadir}/dbus-1/system-services/io.github.davidedg.Mekatronik1.service
%{_datadir}/polkit-1/actions/io.github.davidedg.mekatronik.policy
%{_docdir}/%{name}/
%{_datadir}/icons/hicolor/*/apps/Mekatronik*

%files cli
%license LICENSE
%{python3_sitelib}/mekatronik/cli/
%{_bindir}/mekatronik

%files gui
%license LICENSE
%{python3_sitelib}/mekatronik/gui/
%{_bindir}/mekatronik-gui
%{_datadir}/applications/Mekatronik.desktop
%{_metainfodir}/io.github.davidedg.Mekatronik.metainfo.xml

%files agent
%license LICENSE
%{python3_sitelib}/mekatronik/agent/
%{_bindir}/mekatronik-agent
%{_datadir}/applications/Mekatronik.Agent.desktop
%config(noreplace) %{_sysconfdir}/xdg/autostart/Mekatronik.Agent.desktop


%changelog
* Tue Dec 08 2026 Davide Del Grande <delgrande.davide@gmail.com> - 0.2.3-1
- Changes for Windows only (licences of the bundled software); nothing new on Linux

* Tue Dec 08 2026 Davide Del Grande <delgrande.davide@gmail.com> - 0.2.2-1
- mekatronik without a command shows its help; --version on the three programs
- The other changes are for Windows only

* Tue Dec 08 2026 Davide Del Grande <delgrande.davide@gmail.com> - 0.2.1-1
- Changes for Windows only (silent installation); nothing new on Linux

* Mon Dec 07 2026 Davide Del Grande <delgrande.davide@gmail.com> - 0.2.0-1
- Windows support in the same source
- The tray icon is titled Mekatronik; a settings note is shown whole

* Tue Oct 27 2026 Davide Del Grande <delgrande.davide@gmail.com> - 0.1.0-1
- First release
