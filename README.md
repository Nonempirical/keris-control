# Keris Control for ASUS ROG Keris II Ace

Keris Control is a lightweight Windows utility for the **ASUS ROG Keris II Ace** connected by USB cable or through the **2.4 GHz ROG Omni Receiver**. It reads the mouse battery level and controls RGB lighting, polling rate, and the idle sleep timer directly over USB HID. It is an alternative to Armoury Crate for these mouse settings. It uses Python's standard library and the Windows HID driver.

## Compatibility

| Hardware or connection | Status |
| --- | --- |
| ROG Keris II Ace with a direct USB data cable | Tested on Windows 11 with Python 3.14. Rates through 1,000 Hz. |
| ROG Keris II Ace with ROG Omni Receiver and Polling Rate Booster | Tested on Windows 11 with Python 3.14 |
| ROG Keris II Ace with ROG Omni Receiver alone | Implemented for standard polling rates through 1,000 Hz. This connection still needs hardware verification. |
| Bluetooth or other mouse models | Outside current support |

## Run on Windows

Install Python 3 with Tcl/Tk, then clone or download this repository. Open PowerShell in the extracted or cloned folder and launch the settings window:

```powershell
pythonw -B .\keris_window.pyw
```

Keep `keris_window.pyw`, the `.py` files, and `keris.ico` in the same folder. Connect a USB data cable or set the mouse to 2.4 GHz and connect the Omni Receiver. The app prefers the cable if both are connected. After changing connections, select **Refresh**. If the battery is unavailable in wireless mode, move the mouse to wake it.

<details>
<summary>Add Keris Control to the Windows Start menu</summary>

Run the following PowerShell in the project folder. Use a folder you plan to keep, since the shortcut launches the files from that location.

```powershell
$project = (Get-Location).Path
$programs = [Environment]::GetFolderPath('Programs')
$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut((Join-Path $programs 'Keris Control.lnk'))
$shortcut.TargetPath = (Get-Command pythonw.exe -ErrorAction Stop).Source
$shortcut.Arguments = '-B "' + (Join-Path $project 'keris_window.pyw') + '"'
$shortcut.WorkingDirectory = $project
$shortcut.IconLocation = (Join-Path $project 'keris.ico') + ',0'
$shortcut.Save()
```

</details>

## RGB off with a red breathing low-battery warning

Set **Low-battery warning** to a percentage, check **Keep RGB off until low battery, then breathe red**, and select **Apply**. The app checks every 30 seconds. At or below the threshold, the scroll wheel is set to breathe red when the mouse is running wirelessly on battery. Above the threshold, while charging or connected by cable, or when the threshold is Off, the app keeps the wheel dark.

**Apply** saves both warning checkboxes for the current Windows user, and Keris Control restores them when it opens. The breathing and sound warnings run while the window is open or minimized. Turning off breathing and selecting **Apply**, or closing the window, restores the regular lighting effect when the mouse is reachable.

Keris Control keeps a local recovery record while a temporary effect is active. Before saving settings, it restores the regular lighting on that mouse and profile, including when a previous window closed before it could restore the effect. Other ASUS or RGB utilities can still save settings independently, so close them while using temporary lighting.

The settings window checks the mouse identity and active onboard profile again when you apply hardware changes. If either changed since the settings were loaded, select **Refresh** and review the new settings before applying.

**Does the mouse warn when the app is closed?** The low-battery threshold is saved on the mouse. The behavior of the built-in warning LED with onboard RGB set to Off still needs visual verification. The app-controlled breathing effect needs the window open.

## Polling rate and sleep timer

Select **Battery saver** to preview 500 Hz polling, a two-minute sleep timer, RGB Off, and a 20% low-battery threshold, then select **Apply**. The values are a starting point for tuning battery life. Lighting and polling settings apply to the active onboard profile. Keris Control offers rates above 1,000 Hz when using the Omni Receiver with the ROG Polling Rate Booster.

## Command line

```powershell
python -B .\keris_control.py status
python -B .\keris_control.py configure --rgb off --battery-warning 20 --polling 500 --sleep 2
python -B .\keris_control.py configure --help
python -B .\keris_control.py watch
```

`status` reads battery, polling rate, and the current settings. `configure` saves the options you pass and checks the device's response. `watch` plays a Windows sound when the battery runs low. Press `Ctrl+C` to stop it.

## Protocol references

- [G-Helper Keris II Ace model and capabilities](https://github.com/seerge/g-helper/blob/main/app/Peripherals/Mouse/Models/KerisIIAce.cs)
- [G-Helper ASUS mouse HID reports](https://github.com/seerge/g-helper/blob/main/app/Peripherals/Mouse/AsusMouse.cs)
- [HaloBattery Omni Receiver protocol notes](https://github.com/HeyOkay/HaloBattery/blob/main/docs/protocols.md#asus-rog-omni-receiver-mice-and-keyboards)
- [RIGStats notes on Gear Link power settings](https://github.com/dvalfrid/rigstats/blob/main/docs/control-architecture.md)

[Agent-readable project index](llms.txt)
