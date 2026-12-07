"""Console-free Windows settings window for Keris Control."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tkinter as tk
from tkinter import font, messagebox, ttk

from app_storage import WarningPreferences
from keris_control import BatteryLighting, LIGHT_MODES, RATES, SLEEP_CODES, WARNINGS, connect, play_low_battery_sound
from windows_hid import mouse_session


RGB = {"Off": "off", "Static": "static", "Breathing": "breathing", "Color cycle": "cycle",
       "Reactive": "reactive", "Battery status": "battery"}
POLLING = {f"{rate:,} Hz": rate for rate in RATES}
SLEEP = {f"{minutes} min" if minutes else "Never": minutes for minutes in SLEEP_CODES}
WARNING = {f"{percent}%" if percent else "Off": percent for percent in WARNINGS}
SETTINGS = (
    ("rgb", "RGB lighting", RGB),
    ("battery_warning", "Low-battery warning", WARNING),
    ("polling", "Polling rate", POLLING),
    ("sleep", "Sleep after", SLEEP),
)


class KerisRoot(tk.Tk):
    def readprofile(self, baseName, className):
        """Skip Tk's optional Python and Tcl startup scripts."""


class KerisWindow:
    def __init__(self, root):
        self.root = root
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.future = None
        self.monitor_timer = None
        self.closing = False
        self.warned = False
        self.current = None
        self.settings_target = None
        self.battery = tk.StringVar(value="Checking battery…")
        self.connection = tk.StringVar(value="ROG Keris II Ace")
        self.feedback = tk.StringVar()
        self.preferences_error = None
        try:
            self.preferences = WarningPreferences.load()
        except OSError as error:
            self.preferences = WarningPreferences()
            self.preferences_error = str(error)
        self.monitor = tk.BooleanVar(value=self.preferences.sound)
        self.breathe = tk.BooleanVar(value=self.preferences.breathe)
        self.lighting = BatteryLighting()
        self.fields = {}

        root.title("Keris Control")
        root.iconbitmap(str(Path(__file__).with_name("keris.ico")))
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)

        main = ttk.Frame(root, padding=22)
        main.grid()
        main.columnconfigure(1, weight=1)
        title_font = font.nametofont("TkDefaultFont").copy()
        title_font.configure(size=18, weight="bold")
        self.title_font = title_font
        ttk.Label(main, textvariable=self.battery, font=title_font).grid(row=0, columnspan=2, sticky="w")
        ttk.Label(main, textvariable=self.connection).grid(row=1, columnspan=2, sticky="w", pady=(2, 14))
        ttk.Separator(main).grid(row=2, columnspan=2, sticky="ew", pady=(0, 10))

        for row, (key, label, options) in enumerate(SETTINGS, start=3):
            ttk.Label(main, text=label).grid(row=row, column=0, sticky="w", padx=(0, 28), pady=5)
            field = ttk.Combobox(main, width=17, state="disabled", values=tuple(options))
            field.grid(row=row, column=1, sticky="ew")
            self.fields[key] = field

        self.sound_checkbox = ttk.Checkbutton(main, text="Play a low-battery sound while this window is open",
                                              variable=self.monitor, command=self.note_warning_edit)
        self.sound_checkbox.grid(row=8, columnspan=2, sticky="w", pady=(2, 8))
        self.breathe_checkbox = ttk.Checkbutton(main, text="Keep RGB off until low battery, then breathe red",
                                                variable=self.breathe, command=self.note_warning_edit)
        self.breathe_checkbox.grid(row=7, columnspan=2, sticky="w", pady=(12, 2))
        buttons = ttk.Frame(main)
        buttons.grid(row=9, columnspan=2, sticky="ew", pady=(4, 8))
        self.refresh_button = ttk.Button(buttons, text="Refresh", command=self.refresh)
        self.refresh_button.pack(side="left")
        self.saver_button = ttk.Button(buttons, text="Battery saver", command=self.battery_saver, state="disabled")
        self.saver_button.pack(side="left", padx=6)
        self.apply_button = ttk.Button(buttons, text="Apply", command=self.apply, state="disabled")
        self.apply_button.pack(side="right")
        ttk.Label(main, textvariable=self.feedback, wraplength=355).grid(row=10, columnspan=2, sticky="w")
        root.after_idle(self.refresh)
        if self.preferences.breathe or self.preferences.sound:
            self.schedule_monitor(30000)

    def read_settings(self, breathing, changes=None, preferences_saved=False, expected_target=None):
        with mouse_session(), connect() as mouse:
            target = (mouse.identity(), mouse.profile())
            if changes and target != expected_target:
                raise OSError("The mouse or active profile changed. Select Refresh before applying settings.")
            changed = mouse.configure(**changes, expected_profile=target[1]) if changes else False
            power = mouse.power()
            lighting_code = mouse.normal_lighting().mode
            rgb = next((name for name, code in LIGHT_MODES.items() if code == lighting_code), None)
            sleep = next((minutes for minutes, code in SLEEP_CODES.items() if code == power.sleep_code), None)
            values = {"rgb": rgb, "battery_warning": power.warning, "polling": mouse.polling(), "sleep": sleep}
            if mouse.profile() != target[1]:
                raise OSError("The active mouse profile changed. Select Refresh to read its settings.")
            if breathing:
                self.lighting.update(mouse, power)
            elif self.lighting.preview:
                self.lighting.restore(mouse)
            return power, values, target, mouse.connection_name(), mouse.booster_present(), changed or preferences_saved

    def read_battery(self, breathing):
        with mouse_session(), connect() as mouse:
            if not breathing:
                self.lighting.restore(mouse)
            power = mouse.power()
            if breathing:
                self.lighting.update(mouse, power)
            return power

    def refresh(self):
        breathing = self.preferences.breathe
        self.run(lambda: self.read_settings(breathing), "Reading settings…", self.show_settings)

    def note_warning_edit(self):
        self.feedback.set("Select Apply to save your warning preferences.")

    def apply(self):
        if self.closing or self.future is not None:
            return
        changes = {}
        if self.current is not None:
            for key, _, options in SETTINGS:
                value = options.get(self.fields[key].get())
                if value is not None and value != self.current[key]:
                    changes[key] = value

        draft = WarningPreferences(self.breathe.get(), self.monitor.get())
        preferences_saved = draft != self.preferences or self.preferences_error is not None
        prefix = ""
        if preferences_saved:
            try:
                draft.save()
            except OSError as error:
                self.feedback.set(f"Could not save warning preferences. {error}")
                return
            self.preferences = draft
            self.preferences_error = None
            if not draft.sound:
                self.warned = False
            prefix = "Warning preferences saved. "

        if changes:
            target = self.settings_target
            self.run(lambda: self.read_settings(draft.breathe, changes, preferences_saved, target),
                     "Saving settings…", self.show_settings, prefix)
            if preferences_saved:
                self.schedule_monitor(30000)
        elif preferences_saved:
            self.feedback.set(prefix.strip())
            self.schedule_monitor(0, prefix)
        else:
            self.feedback.set("Settings already match.")

    def battery_saver(self):
        self.fields["rgb"].set("Off")
        self.fields["battery_warning"].set("20%")
        self.fields["polling"].set("500 Hz")
        self.fields["sleep"].set("2 min")
        self.feedback.set("Select Apply to save the battery saver settings.")

    def run(self, action, message, done, error_prefix=""):
        if self.closing or self.future is not None:
            return
        self.set_editable(False, busy=True)
        self.refresh_button.state(["disabled"])
        if message:
            self.feedback.set(message)
        self.future = self.executor.submit(action)
        self.root.after(25, self.wait, done, error_prefix)

    def wait(self, done, error_prefix):
        if not self.future.done():
            self.root.after(25, self.wait, done, error_prefix)
            return
        future, self.future = self.future, None
        try:
            done(future.result())
        except OSError as error:
            self.battery.set("Battery unavailable")
            self.feedback.set(error_prefix + str(error).replace("Run status to check.", "Select Refresh to check."))
            if done == self.show_settings:
                self.current = None
        except Exception as error:
            messagebox.showerror("Keris Control", str(error), parent=self.root)
        finally:
            if not self.closing:
                self.set_editable(self.current is not None)
                self.refresh_button.state(["!disabled"])

    def set_editable(self, enabled, *, busy=False):
        for field in self.fields.values():
            field.configure(state="readonly" if enabled else "disabled")
        self.saver_button.configure(state="normal" if enabled else "disabled")
        for control in (self.apply_button, self.breathe_checkbox, self.sound_checkbox):
            control.configure(state="disabled" if busy else "normal")

    def show_settings(self, result):
        power, self.current, self.settings_target, connection, booster, changed = result
        self.show_battery(power)
        self.connection.set("ROG Keris II Ace · " + connection)
        self.fields["polling"].configure(values=tuple(POLLING if booster else list(POLLING)[:4]))
        for key, _, options in SETTINGS:
            label = next((label for label, value in options.items() if value == self.current[key]), "Unknown")
            self.fields[key].set(label)
        self.feedback.set(self.preferences_error or ("Saved and verified." if changed else "Settings loaded."))

    def show_battery(self, power):
        state = " charging" if power.charging else " · low battery" if power.is_low else " battery"
        self.battery.set(f"{power.battery}%{state}")
        if self.preferences.sound:
            if power.is_low and not self.warned:
                play_low_battery_sound()
            self.warned = power.is_low

    def schedule_monitor(self, delay, error_prefix=""):
        if self.closing:
            return
        if self.monitor_timer is not None:
            self.root.after_cancel(self.monitor_timer)
        self.monitor_timer = self.root.after(delay, self.check_battery, error_prefix)

    def check_battery(self, error_prefix):
        self.monitor_timer = None
        if self.future is not None:
            self.schedule_monitor(500, error_prefix)
            return
        breathing = self.preferences.breathe
        if breathing or self.preferences.sound or self.lighting.preview:
            self.run(lambda: self.read_battery(breathing), None, self.show_battery, error_prefix)
            self.schedule_monitor(30000)

    def close(self):
        if self.closing:
            return
        self.closing = True
        if self.monitor_timer is not None:
            self.root.after_cancel(self.monitor_timer)
            self.monitor_timer = None
        self.set_editable(False, busy=True)
        self.refresh_button.state(["disabled"])
        self.finish_pending_work()

    def finish_pending_work(self):
        if self.future is not None:
            self.root.after(50, self.finish_pending_work)
            return
        if self.lighting.preview:
            self.feedback.set("Restoring original lighting…")
            self.close_when_ready(self.executor.submit(self.restore_lighting))
        else:
            self.close_when_ready()

    def restore_lighting(self):
        with mouse_session(), connect() as mouse:
            self.lighting.restore(mouse)

    def close_when_ready(self, restore=None):
        if restore is not None:
            if not restore.done():
                self.root.after(50, self.close_when_ready, restore)
                return
            try:
                restore.result()
            except OSError as error:
                messagebox.showwarning("Original lighting unavailable",
                                       f"{error}\n\nKeris Control will recover the lighting before the next settings save.",
                                       parent=self.root)
        self.executor.shutdown(wait=False)
        self.root.destroy()


if __name__ == "__main__":
    root = KerisRoot()
    KerisWindow(root)
    root.mainloop()
