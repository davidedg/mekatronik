"""Programming tool for the Thermaltake Tt eSPORTS MEKA G-Unit keyboard (USB 060b:5253)."""
import importlib.metadata


def version():
    """The installed version, "source tree" when run from one that is not installed."""
    try:
        return importlib.metadata.version("mekatronik")
    except importlib.metadata.PackageNotFoundError:
        return "source tree"
