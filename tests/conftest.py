import sys

import pytest


@pytest.fixture(autouse=True)
def no_service(monkeypatch):
    """Tests never reach a service on the real buses (the ones that use it set up their own bus), nor the
    user's agent on Windows (the pipe tests serve one of their own)."""
    monkeypatch.setenv("MEKATRONIK_BUS", "none")
    if sys.platform == "win32":
        from mekatronik.transport import pipeclient, winpipe
        monkeypatch.setattr(pipeclient, "NAME", winpipe.PREFIX + "tests.none")
