import sys
import types
from pathlib import Path

# Make the fan controller importable.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "service" / "fan_controller"))

# lgpio only installs on a Raspberry Pi: use an empty stand-in elsewhere.
try:
    import lgpio  # noqa: F401
except ImportError:
    sys.modules["lgpio"] = types.ModuleType("lgpio")
