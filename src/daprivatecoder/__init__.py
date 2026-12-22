"""DA Private Coder: Claude Code on NanoGPT's end-to-end encrypted private models."""

# First, before anything outside the standard library is imported by any entry point (the window, the command line,
# claude-private, a session's proxy, the search server): nothing can switch telemetry on, and telemetry code loaded
# before this ran stops the start (no_telemetry.py, the module every DA app shares, DA Vibe Manager's 841bdc0)
from . import no_telemetry

no_telemetry.seal()

__version__ = "0.1.0b15"
