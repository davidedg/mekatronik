import pytest


@pytest.fixture(autouse=True)
def no_service(monkeypatch):
    """Tests never reach a service on the real buses: the ones that use it set up their own bus."""
    monkeypatch.setenv("MEKATRONIK_BUS", "none")
