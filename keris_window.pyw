"""Console-free Windows settings window for Keris Control."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tkinter as tk
from tkinter import font, messagebox, ttk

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


class KerisWindow:
    def __init__(self, root):
        self.root = root
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.future = None
        self.monitor_timer = None
        self.closing = False
        self.warned = False
        self.current = None
        self.battery = tk.StringVar(value="Checking battery…")
        self.connection = tk.StringVar(value="ROG Keris II Ace")
        self.feedback = tk.StringVar()
        self.monitor = tk.BooleanVar()
        self.breathe = tk.BooleanVar()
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

        ttk.Checkbutton(main, text="Play a low-battery sound while this window is open",
                        variable=self.monitor, command=self.toggle_monitor).grid(
                            row=8, columnspan=2, sticky="w", pady=(2, 8))
        ttk.Checkbutton(main, text="Keep RGB off until low battery, then breathe red",
                        variable=self.breathe, command=self.toggle_monitor).grid(
                            row=7, columnspan=2, sticky="w", pady=(12, 2))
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

    def read_settings(self, breathing, changes=None):
        with mouse_session(), connect() as mouse:
            changed = mouse.configure(**changes) if changes else False
            power = mouse.power()
            lighting_code = mouse.normal_lighting().mode
            rgb = next((name for name, code in LIGHT_MODES.items() if code == lighting_code), None)
            sleep = next((minutes for minutes, code in SLEEP_CODES.items() if code == power.sleep_code), None)
            values = {"rgb": rgb, "battery_warning": power.warning, "polling": mouse.polling(), "sleep": sleep}
            if breathing:
                self.lighting.update(mouse, power)
            return power, values, mouse.booster_present(), changed

    def read_battery(self, breathing):
        with mouse_session(), connect() as mouse:
            if not breathing:
                self.lighting.restore(mouse)
            power = mouse.power()
            if breathing:
                self.lighting.update(mouse, power)
            return power

    def refresh(self):
        breathing = self.breathe.get()
        self.run(lambda: self.read_settings(breathing), "Reading settings…", self.show_settings)

    def apply(self):
        changes = {}
        for key, _, options in SETTINGS:
            value = options.get(self.fields[key].get())
            if value is not None and value != self.current[key]:
                changes[key] = value
        if changes:
            breathing = self.breathe.get()
            self.run(lambda: self.read_settings(breathing, changes), "Saving settings…", self.show_settings)
        else:
            self.feedback.set("Settings already match.")

    def battery_saver(self):
        self.fields["rgb"].set("Off")
        self.fields["battery_warning"].set("20%")
        self.fields["polling"].set("500 Hz")
        self.fields["sleep"].set("2 min")
        self.feedback.set("Select Apply to save the battery saver settings.")

    def run(self, action, message, done):
        if self.closing or self.future is not None:
            return
        self.set_editable(False)
        self.refresh_button.state(["disabled"])
        if message:
            self.feedback.set(message)
        self.future = self.executor.submit(action)
        self.root.after(25, self.wait, done)

    def wait(self, done):
        if not self.future.done():
            self.root.after(25, self.wait, done)
            return
        future, self.future = self.future, None
        try:
            done(future.result())
        except OSError as error:
            self.battery.set("Battery unavailable")
            self.feedback.set(str(error).replace("Run status to check.", "Select Refresh to check."))
            if done == self.show_settings:
                self.current = None
        except Exception as error:
            messagebox.showerror("Keris Control", str(error), parent=self.root)
        finally:
            if not self.closing:
                self.set_editable(self.current is not None)
                self.refresh_button.state(["!disabled"])

    def set_editable(self, enabled):
        for field in self.fields.values():
            field.configure(state="readonly" if enabled else "disabled")
        for button in (self.saver_button, self.apply_button):
            button.configure(state="normal" if enabled else "disabled")

    def show_settings(self, result):
        power, self.current, booster, changed = result
        self.show_battery(power)
        self.connection.set("ROG Keris II Ace · " + ("Polling Rate Booster" if booster else "Omni receiver"))
        self.fields["polling"].configure(values=tuple(POLLING if booster else list(POLLING)[:4]))
        for key, _, options in SETTINGS:
            label = next((label for label, value in options.items() if value == self.current[key]), "Unknown")
            self.fields[key].set(label)
        self.feedback.set("Saved and verified." if changed else "Settings loaded.")

    def show_battery(self, power):
        state = " charging" if power.charging else " · low battery" if power.is_low else " battery"
        self.battery.set(f"{power.battery}%{state}")
        if self.monitor.get():
            if power.is_low and not self.warned:
                play_low_battery_sound()
            self.warned = power.is_low

    def toggle_monitor(self):
        if self.closing:
            return
        if self.monitor_timer is not None:
            self.root.after_cancel(self.monitor_timer)
            self.monitor_timer = None
        if not self.monitor.get():
            self.warned = False
        self.check_battery()

    def check_battery(self):
        self.monitor_timer = None
        if self.future is not None:
            self.monitor_timer = self.root.after(500, self.check_battery)
            return
        breathing = self.breathe.get()
        if breathing or self.monitor.get() or self.lighting.preview:
            self.run(lambda: self.read_battery(breathing), None, self.show_battery)
            self.monitor_timer = self.root.after(30000, self.check_battery)

    def close(self):
        if self.closing:
            return
        self.closing = True
        if self.monitor_timer is not None:
            self.root.after_cancel(self.monitor_timer)
            self.monitor_timer = None
        self.set_editable(False)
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
    root = tk.Tk()
    KerisWindow(root)
    root.mainloop()
