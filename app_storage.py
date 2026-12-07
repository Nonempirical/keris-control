"""Per-user storage for Keris Control."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def app_data_folder():
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    return local / "Keris Control"


def read_json(path, limit):
    with path.open("rb") as source:
        content = source.read(limit + 1)
    if len(content) > limit:
        raise ValueError("The settings file is too large.")
    return json.loads(content.decode("utf-8"))


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as target:
            temporary = Path(target.name)
            json.dump(value, target)
            target.flush()
            os.fsync(target.fileno())
        temporary.replace(path)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


@dataclass(frozen=True)
class WarningPreferences:
    breathe: bool = False
    sound: bool = False

    @classmethod
    def load(cls):
        try:
            data = read_json(app_data_folder() / "preferences.json", 1024)
            if not isinstance(data, dict):
                raise ValueError
            breathe, sound = data.get("breathe", False), data.get("sound", False)
            if type(breathe) is not bool or type(sound) is not bool:
                raise ValueError
            return cls(breathe, sound)
        except FileNotFoundError:
            return cls()
        except (ValueError, RecursionError, OSError) as error:
            raise OSError("Could not load warning preferences. Select Apply to save your choices.") from error

    def save(self):
        write_json(app_data_folder() / "preferences.json", {"breathe": self.breathe, "sound": self.sound})
