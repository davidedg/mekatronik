"""mekatronik <command>: check, keys, new, import-windows without the keyboard; list, status, read, monitor
read from it; apply, apply-set, init, select, mode, light write to it; driver (Windows) gives it its driver.
pyusb and gi are imported only by the commands that use the keyboard.

The keyboard is reached through the program that owns it when it runs: the service mekatronikd on Linux
(or the bus can start it), the Mekatronik agent on Windows; else directly (Linux: development, root);
--direct asks for direct access, refused while that program runs (two programs sending requests at once
could hang the keyboard).

Exit codes: 0 done, 1 invalid file, 2 usage, 3 device, 4 warnings not accepted.
"""
import argparse
import atexit
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from mekatronik import layouts, version
from mekatronik.control import lights as control_lights
from mekatronik.control import slots as control_slots
from mekatronik.control import write as control_write
from mekatronik.control.lights import current_lights
from mekatronik.model import lights
from mekatronik.model.codec import SHARE_ALWAYS, SHARE_AUTO, SHARE_NEVER, allocate_slots
from mekatronik.model.keys import POSITIONS, TKey, key_name, usage_name
from mekatronik.model.keytable import CODE_NAMES, USAGE_TO_CODE
from mekatronik.model.profile import MacroRef, ProfileSet, SingleKey, merged_iss
from mekatronik.model.validate import check_profile
from mekatronik.protocol import tables as tb
from mekatronik.protocol.requests import MODE_GAME, MODE_NORMAL, PROFILES
from mekatronik.storage import paths, settings, state, template
from mekatronik.storage.profiles import (CODE_TO_USAGE, FileError, dump_profile, dump_set, is_set_text, load_profile,
                                        load_set, read_text)
from mekatronik.transport import DeviceError

EXIT_OK, EXIT_INVALID, EXIT_USAGE, EXIT_DEVICE, EXIT_DECLINED = 0, 1, 2, 3, 4


class UsageError(Exception):
    pass


def hexdump(data, indent="    "):
    return "\n".join(f"{indent}{off:04x}: {data[off:off + 16].hex(' ')}" for off in range(0, len(data), 16))


def describe(profile, image, iss):
    lines = []
    slots = allocate_slots(profile)
    entries = tb.decode_index(image.index)[1] if image else None
    for key, function in profile.keys.items():
        name = key_name(key)
        if key in slots:
            name += f" (T{13 + slots[key]})"
        if isinstance(function, MacroRef):
            repeat = function.repeat if not isinstance(function.repeat, int) else f"{function.repeat} times"
            what = f"macro {function.name} ({repeat})"
        elif isinstance(function, SingleKey):
            what = f"key {usage_name(function.usage)}"
        else:
            what = f"launch {function.command!r}"
        if entries:
            entry = key.number - 1 if key not in slots else tb.T_KEYS + slots[key]
            what += f", {entries[entry].length} bytes"
        lines.append(f"  {name:16} {what}")
    for key, usage in profile.remaps.items():
        lines.append(f"  {key_name(key):16} types {usage_name(usage) if usage else 'nothing'} (remap)")
    for modifier, target in (profile.iss if iss is None else iss).items():
        lines.append(f"  {usage_name(modifier):16} Instant Shift to slot {target}")
    return lines


def tables_dump(image, launches):
    lines = [f"  18 matrix:\n{hexdump(image.matrix)}", f"  10 index:\n{hexdump(image.index)}"]
    for off, block in tb.data_blocks(image.data):
        lines.append(f"  12 data, wValue {off:04x}, {len(block)} bytes:\n{hexdump(block)}")
    lines.append(f"  16 key map:\n{hexdump(image.keymap)}")
    lines.append(f"  1a wValue {image.iss:04x}" if image.iss is not None else "  1a: depends on the slot (--slot)")
    for number, command in launches.items():
        lines.append(f"  launch key {number}: {command!r} (kept on the computer)")
    return lines


def shared_groups(profile, image):
    """The keys whose macros share one copy of data: [[key name, ...]]."""
    slots = allocate_slots(profile)
    names = {(k.number - 1 if isinstance(k, TKey) else tb.T_KEYS + slots[k]): key_name(k) for k in profile.keys}
    groups = {}
    for entry, e in enumerate(tb.decode_index(image.index)[1]):
        if e.function == tb.FUNC_MACRO and e.length:
            groups.setdefault((e.offset, e.length), []).append(names.get(entry, f"T{entry + 1}"))
    return [g for g in groups.values() if len(g) > 1]


def check_one(path, profile, report, slot, iss, show_bytes, out, share=SHARE_AUTO, launch_slot=False):
    """Validate and describe one profile into out -> (report, image or None, launch commands)."""
    report, image, launches = control_write.check(profile, report, slot, iss, share, launch_slot)
    where = f" for slot {slot}" if slot else ""
    out.append(f"{path}: profile {profile.name!r}{where}")
    out += describe(profile, image, iss)
    if image:
        copies = sum(e.length for e in tb.decode_index(image.index)[1])
        line = f"  macro data: {len(image.data)} bytes"
        if copies != len(image.data):
            groups = ", ".join("+".join(g) for g in shared_groups(profile, image))
            line += f" ({copies} without sharing; shared by {groups})"
        out.append(line)
        if image.iss is None:
            out.append("  Instant Shift: absolute slots, give --slot to check them")
        if show_bytes:
            out += tables_dump(image, launches)
    if report.warnings:
        out.append("  warnings:")
        out += [f"    {line}" for line in report.warning_lines()]
    if report.errors:
        out.append("  errors:")
        out += [f"    {e.message}" for e in report.errors]
    return report, image, launches


def launch_slot(args):
    """Whether launch keys are written with their slot: the option, else the setting (storage/settings)."""
    if getattr(args, "launch_slot", None) is not None:
        return args.launch_slot
    try:
        return settings.get("keyboard", "launch_slot_in_key")
    except FileError as e:
        raise UsageError(str(e)) from None


def find_file(ref):
    path = paths.find(ref, paths.profiles_dir(), paths.sets_dir())
    if path is None:
        raise UsageError(f"{ref}: no such file (also looked in {paths.profiles_dir()} and {paths.sets_dir()})")
    return path




def cmd_check(args):
    path = find_file(args.file)
    out = []
    if is_set_text(read_text(path), str(path)):
        if args.slot:
            raise UsageError("--slot is for a profile; a set gives the slots itself")
        pset, report = load_set(path)
        ok = not report.errors
        out.append(f"{path}: set {pset.name!r}")
        out += [f"  {e.message}" for e in report.errors]
        if pset.lights:
            out.append(f"  lights: {set_lights_text(pset.lights)}")
        for slot, ref in sorted(pset.slots.items()):
            ppath = paths.set_member(path, ref)
            if ppath is None:
                out.append(f"  slot {slot}: {ref}: no such profile")
                ok = False
                continue
            profile, preport = load_profile(ppath)
            iss = merged_iss(profile.iss, (pset.iss or {}).get(slot))
            ok &= not check_one(ppath, profile, preport, slot, iss, args.bytes, out, args.share,
                                  launch_slot(args))[0].errors
    else:
        profile, report = load_profile(path)
        ok = not check_one(path, profile, report, args.slot, None, args.bytes, out, args.share,
                                  launch_slot(args))[0].errors
    print("\n".join(out))
    return EXIT_OK if ok else EXIT_INVALID


def set_lights_text(changes):
    text = ", ".join(f"{lights.ZONES[zone]} {value}" for zone, value in sorted(changes.items()))
    return text + ("" if len(changes) == len(lights.ZONES) else " (the other zones stay as they are)")


def cmd_keys(args):
    layout = None
    if args.layout:
        try:
            layout = layouts.load(args.layout, CODE_TO_USAGE)
        except layouts.LayoutError as e:
            raise UsageError(str(e)) from None
    print("T1-T12: the macro keys on the left (functions only)")
    print(f"{'name':20} {'usage':6} {'on the keyboard':16}" + ("  alone shift altgr" if layout else ""))
    for usage, code in sorted(USAGE_TO_CODE.items()):
        name = usage_name(usage)
        aliases = CODE_NAMES[code][1:]
        where = "key" if usage in POSITIONS else "target only"
        line = f"{name:20} 0x{usage:02x}   {where:16}"
        if layout and usage in POSITIONS:
            chars = [layout.character(code, s, a) for s, a in ((False, False), (True, False), (False, True))]
            line += "  " + "  ".join(f"{(c if c.isprintable() and c.strip() else '-'):5}" for c in chars)
        if aliases:
            line += f"  (also: {', '.join(aliases)})"
        print(line.rstrip())
    return EXIT_OK


def exists(target):
    """Files are never overwritten (checked before the keyboard is read)."""
    if target.exists():
        print(f"{target} exists: not overwritten", file=sys.stderr)
        return True
    return False


def write_new(target, text, what):
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    print(f"{target}: {what}")
    return EXIT_OK


def cmd_new(args):
    if args.output:
        target = Path(args.output)
    else:
        if "/" in args.name or args.name.startswith(".") or not args.name.strip():
            raise UsageError(f"{args.name!r}: give a plain name, or -o FILE")
        target = paths.profiles_dir() / f"{args.name}.toml"
    if exists(target):
        return EXIT_INVALID
    if args.from_slot:
        return write_new(target, read_profile_text(args, args.from_slot, args.name),
                         f"new profile {args.name!r} from slot {args.from_slot}")
    return write_new(target, template.render(args.name, str(target)), f"new profile {args.name!r}")


def cmd_import_windows(args):
    from mekatronik.importers import windows
    if "/" in args.name or args.name.startswith(".") or not args.name.strip():
        raise UsageError(f"{args.name!r}: give a plain name")
    try:
        result = windows.import_dir(args.dir, args.layout, args.name)
    except windows.VendorFileError as e:
        raise UsageError(str(e)) from None
    out_dir = Path(args.output) if args.output else None
    profile_dir, set_dir = (out_dir, out_dir) if out_dir else (paths.profiles_dir(), paths.sets_dir())
    targets = [profile_dir / f"{p.profile.name}.toml" for p in result.profiles]
    set_target = set_dir / f"{args.name}.toml"
    if any([exists(t) for t in targets + [set_target]]):
        print("give another --name, or another directory with -o", file=sys.stderr)
        return EXIT_INVALID

    ok, out = True, []
    for imported, target in zip(result.profiles, targets):
        report, _ = check_profile(imported.profile, slot=imported.slot)
        ok &= not report.errors
        out.append(f"slot {imported.slot}: {target}")
        out += [f"  {note}" for note in imported.notes]
        out += [f"  warning: {line}" for line in report.warning_lines()]
        out += [f"  error: {e.message}" for e in report.errors]
        write_new(target, dump_profile(imported.profile, imported.notes), f"profile {imported.profile.name!r}")
    pset = ProfileSet(args.name, {p.slot: t.name for p, t in zip(result.profiles, targets)}, lights=result.lights)
    write_new(set_target, dump_set(pset), f"set {args.name!r} (mekatronik apply-set {args.name})")
    print("\n".join(out + result.notes))
    return EXIT_OK if ok else EXIT_INVALID


def service_client():
    """The client of the program that owns the keyboards (transport/direct.owner): the service's D-Bus
    client on Linux, the agent's pipe client on Windows; None when there is none to use."""
    from mekatronik.transport import direct
    return direct.owner()


def start_polkit_agent():
    """In a terminal: a text polkit agent for this process (as systemctl does), so that the service can
    ask for the password when no desktop agent answers. Nothing when pkttyagent is missing."""
    agent = shutil.which("pkttyagent")
    if not agent or not sys.stdin.isatty():
        return
    ready, notify = os.pipe()
    try:
        process = subprocess.Popen([agent, "--process", str(os.getpid()), "--notify-fd", str(notify), "--fallback"],
                                   pass_fds=(notify,), stdout=subprocess.DEVNULL)
    except OSError:
        os.close(ready)
        os.close(notify)
        return
    os.close(notify)
    os.read(ready, 1)   # closed once the agent is registered (or gave up)
    os.close(ready)
    atexit.register(process.terminate)


def found_keyboards(args):
    client = service_client()
    if getattr(args, "direct", False):
        if client and client.running():
            raise UsageError(f"{client.OWNER} is running: leave --direct out, or {client.STOP_HINT}")
        from mekatronik.transport import direct
        keyboards = direct.find()
    elif client and client.available():
        if sys.platform != "win32":
            start_polkit_agent()
        keyboards = client.find()
    else:
        from mekatronik.transport import direct
        keyboards = direct.find()
    for keyboard in keyboards:
        if args.verbose:
            keyboard.log = lambda line: print(line, file=sys.stderr)
    if not keyboards:
        raise DeviceError("no MEKA G-Unit connected")
    if len(keyboards) == 1:
        follow(keyboards[0].port)
    return keyboards


def follow(port):
    """The only keyboard connected takes what is kept under other ports (moved to another port)."""
    try:
        taken = state.follow(port)
    except FileError as e:
        print(f"warning: {e}", file=sys.stderr)
        return
    if taken:
        print(f"keyboard on port {port}: taken from other ports of the state file (newer there): "
              f"{', '.join(taken)}", file=sys.stderr)


def via_service(keyboard):
    return getattr(keyboard, "via", "direct") == "service"


def open_keyboard(args):
    """The keyboard to use, with its firmware checked."""
    keyboards = found_keyboards(args)
    if args.keyboard:
        keyboards = [k for k in keyboards if k.port == args.keyboard]
        if not keyboards:
            raise DeviceError(f"no MEKA G-Unit on port {args.keyboard}")
    if len(keyboards) > 1:
        raise UsageError("more than one keyboard connected, choose one with --keyboard: "
                         + ", ".join(k.port for k in keyboards))
    keyboards[0].open()
    return keyboards[0]


def cmd_list(args):
    result = EXIT_OK
    for keyboard in found_keyboards(args):
        try:
            keyboard.open()
            print(f"{keyboard.port:12} firmware {keyboard.firmware}, slot {keyboard.active_profile()} active")
        except DeviceError as e:
            print(f"{keyboard.port:12} {e}")
            result = EXIT_DEVICE
    return result


def describe_slot(content):
    """Lines on what a slot holds and which of the found profiles it is."""
    if content.state in (control_slots.ERASED, control_slots.INVALID):
        return [control_slots.unreadable(content)]
    if content.state == control_slots.UNRECOGNISED:
        return [f"content not recognised ({content.error})"]
    total = content.total
    size = f"{total} bytes of macro data" + (f" (not readable: more than {tb.DATA_BLOCK})" if total > tb.DATA_BLOCK else "")
    content_line = f"{len(content.profile.keys)} keys with a function, {len(content.profile.remaps)} remaps, {size}"
    exact = content.exact
    if len(exact) == 1:
        return [f"profile {exact[0][1].name!r} ({exact[0][0]})", content_line]
    if exact:
        return ["the same as several profiles: " + ", ".join(f"{c.name!r} ({p})" for p, c in exact), content_line]
    line = "not one of the profiles in " + str(paths.profiles_dir())
    best = content.closest
    if best:
        line += f" (closest: {best[1].name!r}, {best[2].same} of {best[2].total} keys and remaps)"
    return [line, content_line, f"mekatronik read --slot {content.read.slot} shows it"]


def state_line(written):
    """What the state file says of a slot, and whether the slot still holds what was written."""
    entry = written.entry
    what = f"{entry.get('profile')!r}" + (f" of set {entry['set']!r}" if "set" in entry else "")
    when = entry["time"]
    if written.incomplete:
        return f"a write of {what} did not end ({when}): write the slot again"
    if written.differs:
        return f"differs from {what} as mekatronik wrote it ({when}): the slot or the profile file changed since"
    return f"written by mekatronik{'' if written.verified else ', not verified'}: {what}, {when}"


LIGHT_SOURCES = {"light": "mekatronik light", "backlight key": "the backlight key"}


def lights_lines(kept, now, status, verbose):
    """The lights now and where they come from."""
    if kept is None:
        where = {lights.SAME: "not set by mekatronik: the power-on default, unless another program set them",
                 lights.BACKLIGHT_KEY: "not set by mekatronik: the power-on default, then the backlight key",
                 lights.OTHER: "not set by mekatronik: the keyboard reports other levels than the power-on "
                               "default (set by another program?)"}[now.change]
        lines = [lights.describe(now.lights), where]
    else:
        source = kept["source"]
        source = f"the set {source[4:]!r}" if source.startswith("set ") else LIGHT_SOURCES.get(source, source)
        by = f"set by {source}, {kept['time']}"
        lines = [lights.describe(now.lights),
                 {lights.SAME: by, lights.BACKLIGHT_KEY: f"{by}, then changed by the backlight key",
                  lights.OTHER: f"as {by}; the keyboard reports other levels (another program?)"}[now.change],
                 "forgotten when the keyboard loses power: mekatronik light --restore sends them again"]
    if verbose:
        lines.append(f"04: backlight {status.backlight}, zones {' '.join(map(str, status.zones))} (the logo is not "
                     "reported, off reads 0, pulse 4)")
    return lines


def send_lights(args, keyboard, zones, source):
    control_lights.send_lights(keyboard, zones, source, not args.no_verify,
                               on_retry=lambda line: print(f"lights: {line}"))


def cmd_status(args):
    keyboard = open_keyboard(args)
    active = keyboard.active_profile()
    kept, now, status = current_lights(keyboard)
    print(f"keyboard on port {keyboard.port}: firmware {keyboard.firmware}")
    print(f"  active slot: {active}")
    lines = lights_lines(kept, now, status, args.verbose)
    print(f"  lights: {lines[0]}")
    for line in lines[1:]:
        print(f"          {line}")
    mode = keyboard.mode() if via_service(keyboard) else "unknown"
    if mode == "unknown":
        print("  mode: not readable (mekatronik monitor shows the mode key)")
    else:
        print(f"  mode: {mode} (as {service_client().OWNER} last saw it)")
    found = control_slots.candidates()
    for slot in PROFILES:
        read = keyboard.read_slot(slot)
        lines = describe_slot(control_slots.identify_slot(read, found))
        entry = state.slot(keyboard.port, slot)
        if entry:
            lines.append(state_line(control_slots.written(read, entry)))
        print(f"  slot {slot}: {lines[0]}")
        for line in lines[1:]:
            print(f"          {line}")
    return EXIT_OK


def read_profile_text(args, slot, name):
    keyboard = open_keyboard(args)
    profile = control_slots.read_profile(keyboard, slot, name)
    return (f"# Read from slot {slot} of the keyboard on port {keyboard.port} (firmware {keyboard.firmware}).\n"
            + dump_profile(profile))


def cmd_read(args):
    if not args.output:
        print(read_profile_text(args, args.slot, f"slot {args.slot}"), end="")
        return EXIT_OK
    target = Path(args.output)
    if exists(target):
        return EXIT_INVALID
    return write_new(target, read_profile_text(args, args.slot, target.stem),
                     f"profile {target.stem!r} from slot {args.slot}")


def confirm(args, warnings):
    """Ask before writing when there are warnings: --yes accepts them, without a terminal they refuse."""
    if not warnings or args.yes:
        return True
    if not sys.stdin.isatty():
        print("mekatronik: warnings not accepted (give --yes to accept them)", file=sys.stderr)
        return False
    return input("Write anyway? [y/N] ").strip().lower() in ("y", "yes")


def write_jobs(args, jobs, keyboard=None, warnings=(), light_changes=None):
    """Validate every slot first, then send the lights of a set, write the slots one by one, verify,
    and keep the state file."""
    out, checked, warned = [], [], list(warnings)
    for job in jobs:
        report, image, launches = check_one(job.file or "(empty profile)", job.profile, job.report, job.slot,
                                            job.iss, False, out, getattr(args, "share", SHARE_AUTO),
                                            launch_slot(args))
        # also the errors of the file, which check_profile does not see
        checked.append(control_write.Checked(job, report, None if report.errors else image, launches))
        warned += report.warning_lines()
    print("\n".join(out))
    if any(item.image is None for item in checked):
        return EXIT_INVALID
    keyboard = keyboard or open_keyboard(args)
    erased = next(control_write.erased_targets(keyboard, checked), None)
    if erased:
        print(f"slot {erased[0]}: Instant Shift to slot {erased[1]}, which was never written: it would play "
              f"its erased memory (mekatronik init --slot {erased[1]})")
        return EXIT_INVALID
    if warnings:
        print("warnings:\n" + "\n".join(f"  {line}" for line in warnings))
    if not confirm(args, warned):
        return EXIT_DECLINED
    active = keyboard.active_profile()
    after = jobs[0].slot if getattr(args, "activate", False) else active
    if light_changes:
        zones = control_write.send_set_lights(keyboard, light_changes, jobs[0].set_name, not args.no_verify,
                                              on_retry=lambda line: print(f"lights: {line}"))
        print(f"lights: {lights.describe(zones)}" + ("" if args.no_verify else " (verified)"))
    print("Writing: do not type until it is done (the keyboard releases all keys meanwhile).")
    control_write.write_slots(keyboard, checked, after, not args.no_verify,
                              on_retry=lambda slot, line: print(f"slot {slot}: {line}"),
                              on_written=lambda job: print(f"slot {job.slot}: {job.profile.name!r} written"
                                                           + ("" if args.no_verify else " and verified")))
    if after != active:
        print(f"slot {after} active")
    return EXIT_OK


def profile_file(ref):
    path = find_file(ref)
    if is_set_text(read_text(path), str(path)):
        raise UsageError(f"{path} is a set: use apply-set")
    return path


def cmd_apply(args):
    path = profile_file(args.profile)
    profile, report = load_profile(path)
    return write_jobs(args, [control_write.Job(args.slot, profile, report, path)])


def cmd_apply_set(args):
    path = find_file(args.set)
    if not is_set_text(read_text(path), str(path)):
        raise UsageError(f"{path} is a profile: use apply --slot N")
    pset, jobs, problems = control_write.set_jobs(path)
    if problems:
        print("\n".join([f"{path}: set {pset.name!r}"] + [f"  {p}" for p in problems]))
        return EXIT_INVALID
    return write_jobs(args, jobs, light_changes=pset.lights)


def cmd_init(args):
    keyboard = open_keyboard(args)
    warnings = []
    if args.slot:
        slots = sorted(set(args.slot))
        for slot in slots:
            read = keyboard.read_slot(slot)
            if read.image is not None and not read.erased:
                warnings.append(f"slot {slot} holds a profile: it will be emptied")
    else:
        slots = [slot for slot in PROFILES if tb.is_erased(keyboard.read_index(slot))]
        if not slots:
            print("No slot was never written: nothing to do (init --slot N empties a slot).")
            return EXIT_OK
    return write_jobs(args, [control_write.empty_job(slot) for slot in slots], keyboard, warnings)


def cmd_select(args):
    keyboard = open_keyboard(args)
    keyboard.select(args.slot)
    print(f"slot {args.slot} active")
    return EXIT_OK


def cmd_mode(args):
    keyboard = open_keyboard(args)
    keyboard.set_mode(MODE_GAME if args.mode == "game" else MODE_NORMAL)
    print(f"{args.mode} mode (the keyboard shows no sign of it: the remaps and T13-T20 work in Game mode only)")
    return EXIT_OK


def cmd_light(args):
    items = []
    for arg in args.zones:
        name, sep, value = arg.partition("=")
        if not sep:
            raise UsageError(f"{arg!r}: give ZONE=VALUE, e.g. wasd=3 or logo=off")
        items.append((name.strip(), value.strip()))
    try:
        changes = lights.parse(items)
    except lights.LightError as e:
        raise UsageError(str(e)) from None
    if args.restore and changes:
        raise UsageError("--restore sends the lights kept on the computer: give no zones")
    keyboard = open_keyboard(args)
    kept, now, status = current_lights(keyboard)
    if not (changes or args.default or args.restore):
        lines = lights_lines(kept, now, status, args.verbose)
        print("\n".join([f"lights: {lines[0]}"] + [f"  {line}" for line in lines[1:]]))
        return EXIT_OK
    if args.restore:
        if kept is None:
            print("lights: never set by mekatronik on this keyboard: nothing sent")
            return EXIT_OK
        zones = now.lights
        source = "backlight key" if now.change == lights.BACKLIGHT_KEY else kept["source"]
    else:
        zones, source = lights.apply(lights.DEFAULT if args.default else now.lights, changes), "light"
    send_lights(args, keyboard, zones, source)
    print(f"lights: {lights.describe(zones)}" + ("" if args.no_verify else " (verified, but for the logo)"))
    return EXIT_OK


NOTIFICATIONS = {"profile": "slot {} active", "mode": "{} mode", "backlight": "backlight level {}",
                 "launch": "launch key T{}"}


def cmd_driver(args):
    """Windows: the driver of interface 1 of the keyboards (WinUSB needed), bound or restored."""
    if sys.platform != "win32":
        raise UsageError("driver: only on Windows (on Linux the service and its udev rule give the access)")
    from mekatronik.transport import pipeclient, windriver
    try:
        if args.repair:
            windriver.check_vendor_driver()
        if args.restore and pipeclient.running():     # it holds interface 1: Windows could not give it back
            raise DeviceError(f"{pipeclient.OWNER} is running: {pipeclient.STOP_HINT}, then run this again")
    except DeviceError as e:
        if windriver.is_admin():
            windriver.record_error(str(e))            # for who asked, not an administrator
        raise
    if args.new_ports:
        if not windriver.is_admin():
            if (args.new_ports == "on") == windriver.binds_new_ports():
                print("nothing to do: new USB ports are " + ("already" if args.new_ports == "on" else "not")
                      + " set up by Mekatronik itself")
                return EXIT_OK
            print("asking for administrator rights...", file=sys.stderr)
            code = windriver.run_elevated("driver", "--new-ports", args.new_ports)
            if code != EXIT_OK:
                raise DeviceError(f"it could not be changed: {windriver.failure(code)}")
            print("new USB ports: " + ("set up by Mekatronik itself from now on" if windriver.binds_new_ports()
                                       else "not set up by Mekatronik itself"))
            return EXIT_OK
        try:
            lines = [windriver.bind_new_ports(args.new_ports == "on")]
        except DeviceError as e:
            windriver.record_error(str(e))            # for who asked, not an administrator
            raise
        windriver.record_error("")
        if args.new_ports == "on":
            lines += driver_known_ports(windriver)
        print("\n".join(lines))
        return EXIT_OK
    if args.repair or args.restore:
        if not windriver.is_admin():
            lines, todo = driver_todo(windriver, args.repair)
            if not todo:                         # no UAC prompt for nothing
                print("\n".join(lines))
                return EXIT_OK if lines[0].startswith("nothing") else EXIT_DEVICE
            print("asking for administrator rights...", file=sys.stderr)
            code = windriver.run_elevated("driver", "--repair" if args.repair else "--restore")
            if code != EXIT_OK:
                print(f"mekatronik: not every keyboard could be changed: {windriver.failure(code)}", file=sys.stderr)
            args.all = args.restore
            driver_status(windriver, args)       # what it is now, read again here (the elevated run is hidden)
            return EXIT_DEVICE if code != EXIT_OK else EXIT_OK
        lines, code = driver_change(windriver, args.repair)
        windriver.record_error("; ".join(lines) if code != EXIT_OK else "")     # for who asked, not an administrator
        if args.repair and windriver.binds_new_ports():
            # also at an update and at each run of the task: the ports it would never be started for
            forgotten = driver_forget_ports(windriver)
            lines += forgotten if args.verbose else []
        print("\n".join(lines))
        return code
    return driver_status(windriver, args)


def driver_status(windriver, args):
    nodes = windriver.nodes(present_only=not args.all)
    if not nodes:
        raise DeviceError("no MEKA G-Unit connected")
    for node in nodes:
        state_text = "WinUSB: ready" if node.bound else (
            f"{node.service or 'no driver'}: not usable by this tool, run 'mekatronik driver --repair'")
        print(f"{node.location or node.instance}{'' if node.present else ' (not connected)'}: {state_text}")
        if args.verbose:
            print(f"  {node.instance}")
    if args.verbose:
        print("new USB ports: " + ("set up by Mekatronik itself" if windriver.binds_new_ports()
                                   else "not set up by Mekatronik itself (driver --new-ports on)"))
    present = [n for n in nodes if n.present]
    if not present:
        print("mekatronik: no MEKA G-Unit connected now", file=sys.stderr)
        return EXIT_DEVICE
    return EXIT_OK if all(n.bound for n in present) else EXIT_DEVICE


def driver_todo(windriver, repair):
    """The nodes to change: WinUSB on the connected keyboards that lack it (repair), or Windows' own driver
    back on every keyboard it knows (restore) -> (lines when there is nothing to do, nodes)."""
    nodes = windriver.nodes(present_only=repair)
    todo = [n for n in nodes if (not n.bound if repair else n.bound)]
    if not nodes:
        return ["no MEKA G-Unit " + ("connected" if repair else "known to Windows")], []
    if not todo:
        return ["nothing to do: " + ("every keyboard has WinUSB" if repair else "no keyboard has WinUSB")], []
    return [], todo


def driver_change(windriver, repair):
    """As administrator: driver_todo's nodes changed -> (lines, exit code)."""
    try:
        lines, todo = driver_todo(windriver, repair)
    except DeviceError as e:
        return [f"error: {e}"], EXIT_DEVICE
    code = EXIT_OK if not lines or lines[0].startswith("nothing") else EXIT_DEVICE
    for node in todo:
        try:
            lines += windriver.bind(node.instance) if repair else windriver.restore(node.instance)
        except (DeviceError, OSError) as e:
            lines.append(f"{node.instance}: {e}")
            code = EXIT_DEVICE
    return lines, code


def driver_known_ports(windriver):
    """As administrator, once the task of new USB ports is installed: Windows makes the task's event when it
    sets a port up, once per port, so the ports it already set up without WinUSB never start it. A keyboard
    connected to one gets WinUSB now; the others are forgotten (driver_forget_ports) -> lines.
    Nothing here undoes the task: what fails is told, and stays for `driver --repair`."""
    lines = []
    try:
        todo = [n for n in windriver.nodes() if not n.bound]
        vendor = windriver.vendor_driver()
    except (DeviceError, OSError) as e:
        lines.append(f"the connected keyboards were not read: {e}")
        todo = []
    for node in todo:
        try:
            if vendor:
                lines.append(f"{node.location or node.instance}: not set up, the keyboard maker's software is "
                             "installed")
            else:
                lines += windriver.bind(node.instance)
        except (DeviceError, OSError) as e:
            lines.append(f"{node.location or node.instance}: {e}")
    return lines + driver_forget_ports(windriver)


def driver_forget_ports(windriver):
    """As administrator, while the task of new USB ports is installed: the ports where Windows knows a keyboard
    that is not connected, without WinUSB, are forgotten. They are new ports again: Windows sets them up at
    the next plug, and the task runs -> lines. Then Windows looks for its devices once: a keyboard that came
    in the meantime is found again."""
    try:
        stale = [n for n in windriver.nodes(present_only=False) if not n.present and not n.bound]
    except (DeviceError, OSError) as e:
        return [f"the USB ports Windows knows were not read: {e}"]
    lines = []
    for node in stale:
        try:
            windriver.forget(node.instance)
            lines.append(f"{node.location or node.instance} (not connected): forgotten, a new USB port again")
        except (DeviceError, OSError) as e:
            lines.append(f"{node.location or node.instance} (not connected): {e}")
    if stale:
        try:
            windriver.rescan()
        except (DeviceError, OSError) as e:
            lines.append(str(e))
    return lines


def cmd_monitor(args):
    keyboard = open_keyboard(args)
    print(f"keyboard on port {keyboard.port}, slot {keyboard.active_profile()} active; Ctrl+C to stop",
          file=sys.stderr)
    if via_service(keyboard):
        notes = service_client().notifications(keyboard)
    elif sys.platform == "win32":
        from mekatronik.transport import winsources
        notes = winsources.notifications(keyboard)
    else:
        from mekatronik.transport import hidraw
        notes = hidraw.notifications(keyboard.port)
    try:
        for note in notes:
            print(f"{time.strftime('%H:%M:%S')}  {NOTIFICATIONS[note.kind].format(note.value)}", flush=True)
    except KeyboardInterrupt:
        pass
    return EXIT_OK


def shown(*parts):
    """A directory of the tool for a help text (argparse formats it: % doubled)."""
    return paths.shown(*parts).replace("%", "%%")


def parser():
    ap = argparse.ArgumentParser(prog="mekatronik",
                                 description="Program the Thermaltake MEKA G-Unit keyboard (060b:5253).",
                                 epilog="Exit codes: 0 done, 1 invalid file, 2 usage, 3 device, "
                                        "4 warnings not accepted.")
    ap.add_argument("--version", action="version", version=f"%(prog)s {version()}")
    sub = ap.add_subparsers(dest="command", metavar="command")
    verbose = argparse.ArgumentParser(add_help=False)
    verbose.add_argument("-v", "--verbose", action="store_true", help="show the requests sent and the replies "
                                                                       "(through the service: the calls)")
    verbose.add_argument("--direct", action="store_true", help="talk to the keyboard without the service "
                                                              "(development, root; refused while it runs)")
    keyboard = argparse.ArgumentParser(add_help=False)
    keyboard.add_argument("--keyboard", metavar="PORT", help="the keyboard on this USB port (see list), "
                                                             "when more than one is connected")
    sharing = argparse.ArgumentParser(add_help=False)
    sharing.set_defaults(share=SHARE_AUTO)
    group = sharing.add_mutually_exclusive_group()
    group.add_argument("--disable-shared-macros", dest="share", action="store_const", const=SHARE_NEVER,
                       help="write a copy of a macro for each key that has it (as the Windows software)")
    group.add_argument("--force-shared-macros", dest="share", action="store_const", const=SHARE_ALWAYS,
                       help="keys with the same macro share one copy of its data even below 4096 bytes "
                            "(default: only when the macro data would exceed 4096 bytes, the most "
                            "that can be read back)")
    sharing.add_argument("--launch-slot-in-key", dest="launch_slot", action=argparse.BooleanOptionalAction,
                         help="launch keys also hold their slot, so that on Windows a launch key pressed during "
                              "an Instant Shift runs the command of the shifted slot; not needed on Linux, "
                              "only for a keyboard also used on Windows (default: the setting "
                              "keyboard.launch_slot_in_key, on for Windows, off for Linux)")
    p = sub.add_parser("check", help="validate a profile or a set, without the keyboard", parents=[sharing])
    p.add_argument("file", help=f"profile or set file, or a name in {shown('profiles')} or sets")
    p.add_argument("--slot", type=int, choices=PROFILES, help="slot the profile is meant for (Instant Shift)")
    p.add_argument("--bytes", action="store_true", help="show the tables as they would be written")
    p.set_defaults(func=cmd_check)
    p = sub.add_parser("keys", help="key names accepted in profile files")
    p.add_argument("--layout", help="show the characters of each key in this layout (e.g. it, de(nodeadkeys))")
    p.set_defaults(func=cmd_keys)
    p = sub.add_parser("new", help="create a profile file from a commented template, or from a slot",
                       parents=[verbose, keyboard])
    p.add_argument("name")
    p.add_argument("-o", "--output", help=f"file to create (default {shown('profiles', 'NAME.toml')})")
    p.add_argument("--from-slot", type=int, choices=PROFILES, metavar="N", help="read the profile from slot N")
    p.set_defaults(func=cmd_new)
    p = sub.add_parser("import-windows", help="profiles and a set from the files of the Windows software")
    p.add_argument("dir", help="a copy of %%APPDATA%%\\Thermaltake\\MEKA (Profile0.prof to Profile2.prof)")
    p.add_argument("--layout", choices=("us", "it"), default="us",
                   help="Windows keyboard layout the macros were recorded on (default us)")
    p.add_argument("--name", default="windows", help="name of the set; the profiles are NAME-1 to NAME-3 "
                                                     "(default windows)")
    p.add_argument("-o", "--output", metavar="DIR", help="directory for the profiles and the set (default "
                                                         f"{shown('profiles')} and sets)")
    p.set_defaults(func=cmd_import_windows)
    p = sub.add_parser("list", help="connected keyboards", parents=[verbose])
    p.set_defaults(func=cmd_list)
    p = sub.add_parser("status", help="firmware, active slot, lights, and which profile each slot holds",
                       parents=[verbose, keyboard])
    p.set_defaults(func=cmd_status)
    p = sub.add_parser("read", help="read a slot as a profile file", parents=[verbose, keyboard])
    p.add_argument("--slot", type=int, choices=PROFILES, required=True, metavar="N")
    p.add_argument("-o", "--output", help="file to create (default: print it)")
    p.set_defaults(func=cmd_read)
    p = sub.add_parser("monitor", help="show the profile, mode, backlight and launch keys as they are pressed",
                       parents=[verbose, keyboard])
    p.set_defaults(func=cmd_monitor)
    writing = argparse.ArgumentParser(add_help=False)
    writing.add_argument("-y", "--yes", action="store_true", help="accept the warnings without asking")
    writing.add_argument("--no-verify", action="store_true", help="do not read the slot back after writing it")
    p = sub.add_parser("apply", help="write a profile to a slot", parents=[verbose, keyboard, writing, sharing])
    p.add_argument("profile", help=f"profile file, or a name in {shown('profiles')}")
    p.add_argument("--slot", type=int, choices=PROFILES, required=True, metavar="N")
    p.add_argument("--activate", action="store_true", help="leave the written slot active (default: the slot "
                                                           "active before)")
    p.set_defaults(func=cmd_apply)
    p = sub.add_parser("apply-set", help="write the three slots of a set",
                       parents=[verbose, keyboard, writing, sharing])
    p.add_argument("set", help=f"set file, or a name in {shown('sets')}")
    p.set_defaults(func=cmd_apply_set)
    p = sub.add_parser("init", help="write the empty profile to the slots that were never written, or to --slot N",
                       parents=[verbose, keyboard, writing])
    p.add_argument("--slot", type=int, choices=PROFILES, action="append", metavar="N",
                   help="this slot, even if it holds a profile (repeatable)")
    p.set_defaults(func=cmd_init)
    p = sub.add_parser("select", help="make a slot active", parents=[verbose, keyboard])
    p.add_argument("slot", type=int, choices=PROFILES)
    p.set_defaults(func=cmd_select)
    p = sub.add_parser("mode", help="set Normal or Game mode", parents=[verbose, keyboard])
    p.add_argument("mode", choices=("normal", "game"))
    p.set_defaults(func=cmd_mode)
    p = sub.add_parser("light", help="show the lights, or set them (the zones not given stay as they are)",
                       parents=[verbose, keyboard],
                       epilog="Zones: wasd (W, A, S, D, left Shift, left Ctrl, Space), arrows, keypad (8, 4, 2, 6): "
                              "off, 0-3 or pulse (0 is dark but follows the backlight key); logo: pulse or off; "
                              "keys = the three key zones. The keyboard forgets the lights when it loses power.")
    p.add_argument("zones", nargs="*", metavar="ZONE=VALUE", help="e.g. keys=2 logo=off")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--default", action="store_true", help="start from the power-on lights (keys 3, logo "
                                                               "pulse) instead of the current ones")
    group.add_argument("--restore", action="store_true", help="send the lights kept on the computer again")
    p.add_argument("--no-verify", action="store_true", help="do not read the levels back")
    p.set_defaults(func=cmd_light)
    p = sub.add_parser("driver", help="Windows: the driver the keyboard needs (WinUSB on its interface 1), "
                                      "or repair it")
    p.add_argument("-v", "--verbose", action="store_true", help="show the device instance of each keyboard")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--repair", action="store_true", help="give WinUSB to the connected keyboards that lack it "
                                                             "(asks for administrator rights)")
    group.add_argument("--restore", action="store_true", help="give every keyboard Windows' own driver back (the "
                                                              "media keys then work without the agent)")
    group.add_argument("--new-ports", choices=("on", "off"),
                       help="on: a keyboard plugged into a new USB port gets WinUSB by itself (a scheduled task "
                            "of the installed program; the ports Windows knows without WinUSB become new "
                            "ones); off: it asks each time")
    p.add_argument("--all", action="store_true", help="also the USB ports the keyboard is not connected to now")
    p.set_defaults(func=cmd_driver)
    return ap


def utf8_output():
    """Windows: output that is not a console (a pipe, a file) is encoded with the ANSI code page, which has
    no Cyrillic, arrows...: UTF-8 instead, so that nothing is lost and nothing fails."""
    if sys.platform != "win32":
        return
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and not stream.isatty():
            stream.reconfigure(encoding="utf-8")


def main(argv=None):
    utf8_output()
    ap = parser()
    args = ap.parse_args(argv)
    if not args.command:          # nothing asked: what can be asked
        ap.print_help()
        return EXIT_OK
    try:
        return args.func(args)
    except UsageError as e:
        print(f"mekatronik: {e}", file=sys.stderr)
        return EXIT_USAGE
    except FileError as e:
        print(f"mekatronik: {e}", file=sys.stderr)
        return EXIT_INVALID
    except DeviceError as e:
        print(f"mekatronik: {e}", file=sys.stderr)
        return EXIT_DEVICE
