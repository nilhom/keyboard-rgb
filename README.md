# Keyboard RGB

A Windows tray app that colors a Keychron QMK/VIA keyboard to match the
current desktop wallpaper. Brightness and color softness change smoothly
throughout the day.

## Features

- Samples the current Windows wallpaper and derives a keyboard color.
- Offers `average`, `vivid`, `dominant`, `pastel`, `harmony`, and `accent`
  color algorithms.
- Adjusts brightness and pastel amount based on time of day.
- Sends color updates over VIA raw HID; it does not flash keyboard firmware.
- Provides a tray menu and settings window, with optional Windows startup.

## Requirements

- Windows 10 or later and Python 3.10 or later.
- A Keychron QMK/VIA keyboard connected by USB. Bluetooth and 2.4 GHz
  connections are not supported.
- Close the Keychron Launcher before using the app so it does not hold the
  keyboard's HID interface.

## Install and run

From this directory, open PowerShell and run:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
pythonw .\keyboard_rgb_tray.pyw
```

The tray app starts in the notification area. Right-click its icon to open
settings, pause color updates, refresh the wallpaper color, or quit.

## Console version

`keyboard_rgb.pyw` is a smaller console-based version:

```powershell
python .\keyboard_rgb.pyw --list
python .\keyboard_rgb.pyw --test
python .\keyboard_rgb.pyw
```

`--list` shows connected HID devices. `--test` sends red, green, and blue to
the keyboard.

## Settings and troubleshooting

The tray app stores its settings in
`%APPDATA%\KeyboardRGB\settings.json`. Windows startup is controlled through
the current user's `Run` registry key.

If the keyboard is not detected, connect it with a USB data cable, close the
Keychron Launcher, and check that the keyboard exposes the VIA raw HID
interface. The default vendor ID is `0x3434`.
