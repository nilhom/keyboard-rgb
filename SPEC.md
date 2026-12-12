# Keyboard RGB – Spec

Windows tray app that colors a Keychron Q3 (QMK/VIA) based on the current wallpaper and the time of day.

## Features
- Reads the current Windows wallpaper (slideshow supported) and reacts when it changes
- Picks a color with a selectable algorithm: `average`, `vivid`, `dominant`
- Time of day: brighter, pastel colors by day, dim and richer colors at night (smooth curve, 06:00–22:00)
- Sends the color to the keyboard over USB via VIA raw HID (no OpenRGB, no flashing)
- Only sends when the color really changes
- Tray icon in the current color with a right-click menu:
  - Enable / pause, Refresh now
  - Algorithm, night brightness, day brightness, pastel amount
  - Start with Windows, Quit
- Saves settings to `%APPDATA%\KeyboardRGB\settings.json`
- Single instance only; errors shown in the tray tooltip, retries every 30 s

## Requirements
- Windows 11, Python, `pip install pystray pillow hidapi`
- Keyboard connected by USB cable (not Bluetooth / 2.4 GHz), Keychron Launcher closed

## Files
- `keyboard_rgb.py` – console version
- `keyboard_rgb_tray.pyw` – tray version

## Ideas for later
- Day start/end hours in the menu, or real sunrise/sunset times
- Manual color override