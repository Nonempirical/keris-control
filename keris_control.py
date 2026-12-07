"""Read and configure a ROG Keris II Ace over USB or its Omni receiver."""

import argparse
from contextlib import contextmanager
from dataclasses import dataclass, replace
from hashlib import sha256
import sys
from time import monotonic, sleep

from app_storage import app_data_folder, read_json, write_json


# Protocol references and hardware scope are recorded in the README.
KERIS_PAIR_ID = 0x1B18
ASUS_VENDOR_ID = 0x0B05
HID_INTERFACE = "{4d1e55b2-f16f-11cf-88cb-001111000030}"
RATES = (125, 250, 500, 1000, 2000, 4000, 8000)
SLEEP_CODES = {1: 0, 2: 1, 3: 2, 5: 3, 10: 4, 0: 0xFF}
LIGHT_MODES = {"off": 0xF0, "static": 0, "breathing": 1, "cycle": 2,
               "reactive": 4, "battery": 6}
WARNINGS = (0, 10, 20, 30, 40, 50)


@dataclass(frozen=True)
class Endpoint:
    product: int
    usage_page: int
    report_id: int
    report_size: int


WIRED = Endpoint(0x1B16, 0xFF01, 0, 65)
OMNI_PAIRING = Endpoint(0x1ACE, 0xFF02, 1, 64)
OMNI_MOUSE = Endpoint(0x1ACE, 0xFF01, 3, 64)


@dataclass(frozen=True)
class Power:
    battery: int
    charging: bool
    sleep_code: int
    warning: int
    battery_type: int
    full_charge_effect: int
    wired: bool = False

    @property
    def is_low(self):
        return bool(self.warning and self.battery <= self.warning and not (self.charging or self.wired))


@dataclass(frozen=True)
class Lighting:
    mode: int
    brightness: int
    color: bytes


def preview_effects(original):
    return (replace(original, mode=LIGHT_MODES["off"]),
            Lighting(LIGHT_MODES["breathing"], 35, b"\xff\0\0"))


def valid_lighting(light):
    return light.mode in LIGHT_MODES.values() and 0 <= light.brightness <= 100 and len(light.color) == 3


class LightingJournal:
    """Keep the pre-preview setting available to any Keris Control process."""

    def __init__(self, mouse, profile=None):
        self.directory = app_data_folder() / "lighting-previews"
        self.profile = mouse.profile() if profile is None else profile
        self.path = self.path_for(mouse) if self.directory.is_dir() else None

    def path_for(self, mouse):
        return self.directory / f"{mouse.identity()}-{self.profile}.json"

    def original(self):
        if self.path is None:
            return None
        try:
            mode, brightness, color = read_json(self.path, 256)
            if type(mode) is not int or type(brightness) is not int or not isinstance(color, str):
                raise ValueError
            light = Lighting(mode, brightness, bytes.fromhex(color))
            if not valid_lighting(light):
                raise ValueError
            return light
        except FileNotFoundError:
            return None
        except (ValueError, TypeError) as error:
            raise OSError("Keris Control could not read the lighting recovery record. Settings were not saved.") from error

    def record(self, mouse, light):
        if not valid_lighting(light):
            raise OSError("The mouse reported an unsupported lighting setting. The temporary effect was not applied.")
        if self.path is None:
            self.path = self.path_for(mouse)
        write_json(self.path, (light.mode, light.brightness, light.color.hex()))

    def restore(self, mouse):
        original = self.original()
        if original is None:
            return
        current = mouse.lighting()
        if current != original and current in preview_effects(original):
            mouse.require_profile(self.profile)
            mouse.set_lighting(original)
            if mouse.lighting() != original:
                raise OSError("The mouse did not confirm the original lighting.")
        mouse.require_profile(self.profile)
        self.path.unlink(missing_ok=True)


class BatteryLighting:
    """Apply a temporary effect without saving it to the mouse profile."""

    def __init__(self):
        self.preview = None

    def update(self, mouse, power):
        journal = LightingJournal(mouse)
        current = mouse.lighting()
        saved = journal.original()
        original = saved if saved and (current == saved or current in preview_effects(saved)) else current
        dark, breathing = preview_effects(original)
        effect = breathing if power.is_low else dark
        if effect != current:
            if original != saved:
                mouse.require_profile(journal.profile)
                journal.record(mouse, original)
            self.preview = journal.path
            mouse.require_profile(journal.profile)
            mouse.set_lighting(effect)
            if mouse.lighting() != effect:
                raise OSError("The mouse did not confirm the low-battery lighting effect.")
        if effect == original:
            if saved is not None:
                mouse.require_profile(journal.profile)
                journal.path.unlink(missing_ok=True)
            self.preview = None
        else:
            self.preview = journal.path

    def restore(self, mouse):
        if not self.preview:
            return
        journal = LightingJournal(mouse)
        if journal.path == self.preview:
            journal.restore(mouse)
        self.preview = None


def exchange(channel, endpoint, command, match_length=2):
    packet = bytes((endpoint.report_id, *command)).ljust(endpoint.report_size, b"\0")
    prefix = packet[:match_length + 1]
    channel.write(packet)
    deadline = monotonic() + 1.0
    while monotonic() < deadline:
        remaining = max(1, int((deadline - monotonic()) * 1000))
        reply = channel.read(endpoint.report_size, remaining)
        if not reply or reply[0] != endpoint.report_id:
            continue
        if reply[1:3] == b"\xff\xaa" or not any(reply[1:]):
            raise OSError("The device could not answer this command. Wake the mouse and retry.")
        if len(reply) == endpoint.report_size and reply.startswith(prefix):
            return reply
    raise TimeoutError("No matching HID reply. Wake the mouse and retry.")


@contextmanager
def connect():
    from windows_hid import HidChannel, device_paths

    paths = device_paths()
    interfaces = {}
    for path in paths:
        parts = path.split("#")
        if len(parts) == 4 and parts[0] == r"\\?\hid" and parts[3] == HID_INTERFACE:
            interfaces[parts[1], parts[2]] = path

    wired = [path for (hardware, _), path in interfaces.items() if hardware == "vid_0b05&pid_1b16&mi_00"]
    if len(wired) > 1:
        raise OSError("Multiple wired Keris II Ace mice found. Connect only the one you want to configure.")
    if wired:
        with HidChannel(wired[0]) as channel:
            validate_channel(channel, WIRED)
            yield Keris(channel, WIRED)
        return

    matches = []
    for (hardware, instance), path in interfaces.items():
        if hardware != "vid_0b05&pid_1ace&mi_02&col01" or not instance.endswith("&0000"):
            continue
        with HidChannel(path) as pairing:
            version = validate_channel(pairing, OMNI_PAIRING)
            reply = exchange(pairing, OMNI_PAIRING, (0xA0, 0x00, 0x00), match_length=2)
        for offset in range(5, len(reply) - 3, 4):
            product_id = int.from_bytes(reply[offset:offset + 2], "little")
            if product_id == 0:
                break
            if product_id == KERIS_PAIR_ID:
                mouse_path = interfaces.get(("vid_0b05&pid_1ace&mi_02&col03", instance[:-4] + "0002"))
                if mouse_path:
                    matches.append((mouse_path, version))
                break
    if not matches:
        raise OSError("No Keris II Ace found. Use a USB data cable or connect the Omni receiver in 2.4 GHz mode.")
    if len(matches) > 1:
        raise OSError("Multiple Keris II Ace receivers found. Connect only the one you want to configure.")
    mouse_path, version = matches[0]
    with HidChannel(mouse_path) as channel:
        if validate_channel(channel, OMNI_MOUSE) != version:
            raise OSError("The Omni receiver collections report different device versions.")
        yield Keris(channel)


def validate_channel(channel, endpoint):
    attributes, caps = channel.descriptor()
    if ((attributes.vendor, attributes.product) != (ASUS_VENDOR_ID, endpoint.product)
            or (caps.usage_page, caps.usage) != (endpoint.usage_page, 1)
            or (caps.input_length, caps.output_length) != (endpoint.report_size, endpoint.report_size)):
        raise OSError("Windows reported an unsupported Keris II Ace HID collection. No command was sent to it.")
    return attributes.version


class Keris:
    def __init__(self, channel, endpoint=OMNI_MOUSE):
        self.channel = channel
        self.endpoint = endpoint
        self._booster = False if endpoint == WIRED else None
        self._identity = None

    def command(self, *data, match_length=2):
        return exchange(self.channel, self.endpoint, data, match_length)

    def power(self):
        report = self.command(0x12, 0x07)
        battery, sleep_code, warning = report[5:8]
        charging = report[10] > 0
        if battery > 100 or (battery == 0 and not charging):
            raise OSError("Battery unavailable. Move the mouse to wake it and retry.")
        return Power(battery, charging, sleep_code, warning, report[11], report[12], wired=self.endpoint == WIRED)

    def connection_name(self):
        if self.endpoint == WIRED:
            return "USB cable"
        return "Omni receiver + Polling Rate Booster" if self.booster_present() else "Omni receiver"

    def booster_present(self):
        if self._booster is None:
            reply = self.command(0x7D, 0x20, 0x02, match_length=3)
            self._booster = reply[5] == 1
        return self._booster

    def polling(self):
        reply = self.command(0x12, 0x04, 0x00, match_length=3)
        raw = reply[13]
        code = raw >> 4 if self.booster_present() else raw & 0x07
        if code >= len(RATES):
            raise OSError(f"The mouse reported an unknown polling rate ({raw:#04x}).")
        return RATES[code]

    def lighting(self):
        reply = self.command(0x12, 0x03, 0x00, match_length=3)
        return Lighting(reply[5], reply[6], reply[7:10])

    def profile(self):
        profile = self.command(0x12, 0x00, 0x00, match_length=3)[11]
        if profile >= 5:
            raise OSError("The mouse reported an unsupported onboard profile.")
        return profile

    def identity(self):
        if self._identity is None:
            signature = self.command(0x12, 0x12, 0x02, match_length=3)[5:17].strip(b"\0 ")
            if len(signature) != 12 or not signature.isalnum():
                raise OSError("The receiver did not report a usable device identifier.")
            self._identity = sha256(signature).hexdigest()
        return self._identity

    def require_profile(self, expected):
        if self.profile() != expected:
            raise OSError("The active mouse profile changed. Refresh the settings and retry.")

    def normal_lighting(self):
        current = self.lighting()
        original = LightingJournal(self).original()
        if original and current in preview_effects(original):
            return original
        return current

    def set_lighting(self, light):
        if not valid_lighting(light):
            raise OSError("Refusing to send an unsupported lighting setting.")
        self.command(0x51, 0x28, 0x03, 0, light.mode, light.brightness, *light.color, 0, 0, 0)

    def configure(self, *, rgb=None, polling=None, sleep=None, battery_warning=None, expected_profile=None):
        profile = self.profile() if expected_profile is None else expected_profile
        power = self.power()
        if polling is not None and polling > 1000 and not self.booster_present():
            raise OSError("Keris Control supports rates above 1,000 Hz over the Omni receiver with the Polling Rate Booster.")
        self.require_profile(profile)
        LightingJournal(self, profile).restore(self)
        changes = {}
        if sleep is not None or battery_warning is not None:
            sleep_code = power.sleep_code if sleep is None else SLEEP_CODES[sleep]
            warning = power.warning if battery_warning is None else battery_warning
            if (sleep_code, warning) != (power.sleep_code, power.warning):
                if sleep_code not in SLEEP_CODES.values() or warning not in WARNINGS or power.full_charge_effect > 1:
                    raise OSError("The mouse reported an unsupported power settings layout.")
                changes["power"] = (sleep_code, warning)

        if polling is not None and polling != self.polling():
            changes["polling"] = polling

        if rgb is not None:
            lighting = self.lighting()
            mode = LIGHT_MODES[rgb]
            if mode != lighting.mode:
                light = replace(lighting, mode=mode)
                if not valid_lighting(light):
                    raise OSError("The mouse reported an unsupported lighting setting.")
                changes["lighting"] = light

        if not changes:
            return False

        try:
            if "power" in changes:
                self.require_profile(profile)
                sleep_code, warning = changes["power"]
                self.command(0x51, 0x37, 0, 0, sleep_code, 0, warning, power.battery_type, power.full_charge_effect)
            if "polling" in changes:
                self.require_profile(profile)
                self.command(0x51, 0x31, 0x04, 0, RATES.index(changes["polling"]))
            if "lighting" in changes:
                self.require_profile(profile)
                self.set_lighting(changes["lighting"])
            self.require_profile(profile)
            self.command(0x50, 0x03)

            if "power" in changes:
                actual = self.power()
                expected = (*changes["power"], power.battery_type, power.full_charge_effect)
                if (actual.sleep_code, actual.warning, actual.battery_type, actual.full_charge_effect) != expected:
                    raise OSError("Power settings differed on readback.")
            if "polling" in changes and self.polling() != changes["polling"]:
                raise OSError("Polling rate differed on readback.")
            if "lighting" in changes and self.lighting() != changes["lighting"]:
                raise OSError("Lighting settings differed on readback.")
            self.require_profile(profile)
        except OSError as error:
            raise OSError(f"{error} A change may have reached the mouse. Run status to check.") from error
        return True


def show_status(mouse):
    power = mouse.power()
    polling = mouse.polling()
    lighting = mouse.lighting()
    idle_minutes = next((minutes for minutes, code in SLEEP_CODES.items() if code == power.sleep_code), None)
    sleep_label = {None: f"unknown ({power.sleep_code:#04x})", 0: "disabled"}.get(
        idle_minutes, f"{idle_minutes} min"
    )
    mode = next((name for name, code in LIGHT_MODES.items() if code == lighting.mode), None)
    warning = f"{power.warning}%" if power.warning else "disabled"
    charge = " (charging)" if power.charging else ""
    print(f"ROG Keris II Ace ({mouse.connection_name()})")
    print(f"Battery {power.battery}%{charge} | Low battery warning {warning}")
    print(f"Polling {polling:,} Hz | Sleep {sleep_label} | RGB {mode or hex(lighting.mode)}")


def play_low_battery_sound():
    import winsound

    winsound.PlaySound("SystemExclamation", winsound.SND_ALIAS | winsound.SND_ASYNC)


def watch(interval):
    from windows_hid import mouse_session

    print(f"Checking the battery every {interval}s. Press Ctrl+C to stop.", flush=True)
    last_sample = None
    last_error = None
    warned = False
    while True:
        try:
            with mouse_session(), connect() as mouse:
                power = mouse.power()
        except OSError as error:
            if getattr(error, "winerror", None) == 5:
                raise
            if str(error) != last_error:
                print(f"Battery unavailable. {error}", flush=True)
                last_error = str(error)
        else:
            sample = (power.battery, power.charging, power.warning)
            if sample != last_sample or last_error is not None:
                charge = " (charging)" if power.charging else ""
                print(f"Battery {power.battery}%{charge}", flush=True)
            last_sample = sample
            last_error = None

            if power.is_low and not warned:
                print(f"Low mouse battery ({power.battery}%). Plug it in to charge.", flush=True)
                play_low_battery_sound()
            warned = power.is_low
        sleep(interval)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("status", help="show battery level and current settings")
    monitor = commands.add_parser("watch", help="play a Windows alert sound when the battery runs low")
    monitor.add_argument("--interval", type=int, default=60, help="seconds between checks (at least 15)")
    configure = commands.add_parser("configure", help="save and verify the settings you pass")
    configure.add_argument("--polling", type=int, choices=RATES, help="polling rate in Hz")
    configure.add_argument("--sleep", type=int, choices=SLEEP_CODES, help="idle minutes, or 0 to disable")
    configure.add_argument("--battery-warning", type=int, choices=WARNINGS, help="percent, or 0 to disable")
    configure.add_argument("--rgb", choices=LIGHT_MODES, help="normal scroll-wheel lighting mode")
    args = parser.parse_args()
    if args.command == "configure" and all(value is None for value in (
        args.polling, args.sleep, args.battery_warning, args.rgb
    )):
        configure.error("pass at least one setting")
    if args.command == "watch" and args.interval < 15:
        monitor.error("--interval must be at least 15 seconds")
    if sys.platform != "win32":
        parser.exit(1, "Keris Control requires Windows.\n")

    from windows_hid import mouse_session

    try:
        if args.command == "watch":
            watch(args.interval)
            return
        with mouse_session(), connect() as mouse:
            if args.command == "configure":
                changed = mouse.configure(rgb=args.rgb, polling=args.polling, sleep=args.sleep,
                                          battery_warning=args.battery_warning)
                print("Saved and verified." if changed else "Settings already match.")
            show_status(mouse)
    except KeyboardInterrupt:
        parser.exit(130)
    except OSError as error:
        if getattr(error, "winerror", None) == 5:
            parser.exit(1, "Windows denied access to the receiver. Run this from a regular Windows terminal instead of the Codex sandbox.\n")
        parser.exit(1, f"Keris Control: {error}\n")


if __name__ == "__main__":
    main()
