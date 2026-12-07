"""mekatronik-agent.exe: Mekatronik Agent (the tray program)."""
import sys

from mekatronik.agent import run

sys.exit(run())
