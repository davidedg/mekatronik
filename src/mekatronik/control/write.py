"""Writing profiles to slots (apply, apply-set, init), shared by the CLI and the GUI: every slot is checked
before anything is sent, then the lights of a set, then the slots one by one, each read back and kept in
the state file. Asking about the warnings is the caller's."""
from dataclasses import dataclass
from pathlib import Path

from mekatronik.control import lights as control_lights
from mekatronik.model import lights
from mekatronik.model.codec import SHARE_AUTO, build_image
from mekatronik.model.profile import Profile, merged_iss
from mekatronik.model.validate import Report, check_profile
from mekatronik.protocol import tables as tb
from mekatronik.protocol.requests import PROFILES
from mekatronik.storage import paths, state
from mekatronik.storage.profiles import load_profile, load_set
from mekatronik.transport import DeviceError, NotAnswering, NotAuthorized


@dataclass
class Job:
    """One slot to write: the profile, how it was read, where from, and the Instant Shift of a set."""
    slot: int
    profile: Profile
    report: Report
    file: Path | None = None
    iss: dict | None = None
    set_name: str | None = None


@dataclass
class Checked:
    """A job checked: image None when it has errors (also the errors of its file)."""
    job: Job
    report: Report
    image: object
    launches: dict


def empty_job(slot, set_name=None):
    return Job(slot, Profile("empty"), Report(), set_name=set_name)


def set_jobs(path):
    """The jobs of a set file: all three slots (a slot it does not name gets the empty profile) ->
    (ProfileSet, jobs, problems); with problems (the set's errors, a profile not found) jobs is empty.
    FileError when a file cannot be read."""
    pset, report = load_set(path)
    if report.errors:
        return pset, [], [e.message for e in report.errors]
    jobs = []
    for slot in PROFILES:
        ref = pset.slots.get(slot)
        if ref is None:
            jobs.append(empty_job(slot, pset.name))
            continue
        ppath = paths.set_member(path, ref)
        if ppath is None:
            return pset, [], [f"{path}: slot {slot}: {ref}: no such profile"]
        profile, preport = load_profile(ppath)
        iss = merged_iss(profile.iss, (pset.iss or {}).get(slot))
        jobs.append(Job(slot, profile, preport, ppath, iss, pset.name))
    return pset, jobs, []


def check(profile, report, slot, iss, share=SHARE_AUTO, launch_slot=False):
    """Validate a profile for a slot -> (report with the file's findings, image or None, launch commands)."""
    extra, image = check_profile(profile, slot=slot, iss=iss, share=share, launch_slot=launch_slot)
    report.merge(extra)
    launches = build_image(profile, slot, iss)[1] if image else {}
    return report, image, launches


def check_job(job, share=SHARE_AUTO, launch_slot=False):
    report, image, launches = check(job.profile, job.report, job.slot, job.iss, share, launch_slot)
    return Checked(job, report, None if report.errors else image, launches)


def iss_target_slots(image, slot):
    """The slots the Instant Shift of a written image reaches."""
    to_next, to_after_next = tb.decode_iss(image.iss)
    return [target for modifier, target in ((to_next, slot % 3 + 1), (to_after_next, (slot + 1) % 3 + 1)) if modifier]


def erased_targets(keyboard, checked):
    """(slot, target), one by one, of an Instant Shift reaching a slot never written and not written now:
    shifting into it would play its erased memory."""
    written = {item.job.slot for item in checked}
    for item in checked:
        for target in iss_target_slots(item.image, item.job.slot):
            if target not in written and tb.is_erased(keyboard.read_index(target)):
                yield item.job.slot, target


def send_set_lights(keyboard, changes, set_name, verify=True, on_retry=None):
    """The lights of a set over the current ones (before the slots: never right after a `14`) -> zones."""
    zones = lights.apply(control_lights.current_lights(keyboard)[1].lights, changes)
    control_lights.send_lights(keyboard, zones, f"set {set_name}", verify, on_retry)
    return zones


def write_slots(keyboard, checked, after, verify=True, on_retry=None, on_written=None):
    """Write the checked slots in order, leaving slot after active. Each slot is "incomplete" in the state
    file until it was read back. on_retry(slot, line); on_written(job) after each slot. A write the service
    refuses (password not given, values) touched nothing: the slot keeps its entry, the error goes on."""
    for item in checked:
        job = item.job
        record = dict(profile=job.profile.name, file=job.file and job.file.resolve(), set_name=job.set_name,
                      launch=item.launches)
        before = state.slot(keyboard.port, job.slot)
        state.record(keyboard.port, job.slot, "incomplete", **record)
        try:
            keyboard.write_slot(job.slot, item.image, after,
                                on_retry=(lambda line, slot=job.slot: on_retry(slot, line)) if on_retry else None)
            differs = keyboard.verify_slot(job.slot, item.image) if verify else []
        except (NotAuthorized, ValueError):
            state.restore(keyboard.port, job.slot, before)
            raise
        except NotAnswering as e:
            raise DeviceError(f"slot {job.slot}: {e}: unplug the keyboard and plug it back, then write slot "
                              f"{job.slot} again") from None
        except DeviceError as e:
            if keyboard.answers():
                raise DeviceError(f"slot {job.slot}: {e}. The keyboard still answers: write the slot again (until "
                                  "then its T keys may play old data)") from None
            raise DeviceError(f"slot {job.slot}: {e}. The keyboard does not answer any more: unplug it and plug "
                              f"it back, then write slot {job.slot} again") from None
        if differs:
            raise DeviceError(f"slot {job.slot}: read back, the {', '.join(differs)} differ from what was written: "
                              "write the slot again")
        state.record(keyboard.port, job.slot, "ok" if verify else "written", **record)
        if on_written:
            on_written(job)
