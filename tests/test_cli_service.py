"""The CLI's keyboard tests again, through the service on a private bus (same fake keyboards, same
expectations): the client must behave as the direct transport."""
import pytest

pytest.importorskip("gi")
from gi.repository import Gio  # noqa: E402

import test_cli  # noqa: E402
from service_harness import FakeDevices, ServiceThread  # noqa: E402
from test_cli import config  # noqa: E402,F401
from mekatronik.transport import direct  # noqa: E402

THROUGH_SERVICE = ["test_status", "test_read", "test_keyboard_choice", "test_monitor_service", "test_apply",
                   "test_apply_shared_macros", "test_apply_refuses", "test_apply_busy_shows_the_retry", "test_apply_set",
                   "test_apply_set_lights", "test_init", "test_light", "test_light_restore", "test_select_and_mode",
                   "test_moved_keyboard_takes_its_lights"]
# not here, as the failures they set count the requests of a direct run: their service versions below


@pytest.fixture
def service_keyboards(monkeypatch):
    test_bus = Gio.TestDBus.new(Gio.TestDBusFlags.NONE)
    test_bus.up()
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", test_bus.get_bus_address())
    monkeypatch.setenv("MEKATRONIK_BUS", "session")
    services = []

    def keyboards(monkeypatch, *fakes):
        while services:   # plugged again: a new service
            services.pop().stop()
        services.append(ServiceThread(test_bus.get_bus_address(),
                                      FakeDevices({direct.port_of(fake): fake for fake in fakes})))
    monkeypatch.setattr(test_cli, "keyboards", keyboards)
    yield
    for service in services:
        service.stop()
    test_bus.down()


@pytest.mark.parametrize("name", [n for n in THROUGH_SERVICE if hasattr(test_cli, n)])
def test_through_service(name, service_keyboards, config, monkeypatch, capsys):  # noqa: F811
    import inspect
    test = getattr(test_cli, name)
    available = {"config": config, "monkeypatch": monkeypatch, "capsys": capsys}
    test(**{p: available[p] for p in inspect.signature(test).parameters})


def test_apply_failure_through_service(service_keyboards, config, monkeypatch, capsys):  # noqa: F811
    """As test_cli.test_apply_failure_leaves_the_slot_incomplete; the service opened the keyboard already,
    and after a keyboard that stopped answering it refuses everything until the keyboard is plugged again."""
    import errno
    from mekatronik.cli.main import main
    from mekatronik.storage import state
    test_cli.put_profiles(config, test_cli.RETRY)
    fake = test_cli.fake_with_slots()
    test_cli.keyboards(monkeypatch, fake)
    fake.failures = [None] * 4 + [errno.ETIMEDOUT]  # 11 of slot 2, 15, 18, its `15`, then 10
    assert main(["apply", test_cli.RETRY, "--slot", "1"]) == 3
    assert "The keyboard still answers: write the slot again" in capsys.readouterr().err
    assert state.slot("1-1.3", 1)["status"] == "incomplete"
    assert main(["status"]) == 0 and "did not end" in capsys.readouterr().out
    fake.failures = [None] * 4 + [errno.ETIMEDOUT] + [errno.EPIPE] * 50  # no answer for 10 s
    assert main(["apply", test_cli.RETRY, "--slot", "1"]) == 3
    assert "does not answer any more: unplug it" in capsys.readouterr().err
    sent = len(fake.requests)
    assert main(["status"]) == 3 and "unplug it and plug it back" in capsys.readouterr().err
    assert len(fake.requests) == sent     # blocked: nothing more is sent
    fake.failures = []
    test_cli.keyboards(monkeypatch, fake)   # plugged again
    fake.busy = {0x12: [1000]}  # refuses for longer than 2.5 s, then 10 s
    assert main(["apply", test_cli.RETRY, "--slot", "1"]) == 3
    assert "no answer for 10 s: unplug the keyboard and plug it back, then write slot 1 again" in (
        capsys.readouterr().err)


def test_light_lost_through_service(service_keyboards, config, monkeypatch, capsys):  # noqa: F811
    from mekatronik.cli.main import main
    from mekatronik.storage import state
    fake = test_cli.fake_with_slots()
    test_cli.keyboards(monkeypatch, fake)
    fake.failures = [None] * 2 + [("lost", 0)]  # `04`, `31`, then one completes at once but is not applied
    assert main(["light", "keys=1"]) == 3
    assert "the keyboard reports another level for arrows: send them again" in capsys.readouterr().err
    assert state.lights("1-1.3") is None


def test_direct_refused_while_the_service_runs(service_keyboards, config, monkeypatch, capsys):  # noqa: F811
    from mekatronik.cli.main import main
    fake = test_cli.fake_with_slots()
    test_cli.keyboards(monkeypatch, fake)
    assert main(["status", "--direct"]) == 2 and "mekatronikd is running" in capsys.readouterr().err
    assert fake.requests == []
    assert main(["list", "-v"]) == 0
    captured = capsys.readouterr()
    assert "mekatronikd ListKeyboards" not in captured.err and "mekatronikd Info" in captured.err
