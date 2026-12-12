"""
keyboard_rgb.pyw - colors a Keychron (QMK/VIA) keyboard based on the current
Windows wallpaper and the time of day.

Install:   pip install pillow hidapi
Test:      python keyboard_rgb.py --list     (shows HID devices)
           python keyboard_rgb.py --test     (flashes red/green/blue)
Run:       python keyboard_rgb.pyw

Needs the keyboard connected via USB cable (not Bluetooth / 2.4 GHz).
"""
import os
import sys
import time
import math
import colorsys
import datetime
from collections import defaultdict

from PIL import Image
import hid

# ======================= SETTINGS =======================
ALGORITHM = "vivid"        # "average" | "vivid" | "dominant"
NIGHT_BRIGHTNESS = 0.15    # 0..1  keyboard brightness at night
DAY_BRIGHTNESS = 1.00      # 0..1  keyboard brightness at midday
DAY_START = 6.0            # hour when the "day" curve starts (6.0 = 06:00)
DAY_END = 22.0             # hour when it ends (22.0 = 22:00)
PASTEL_AMOUNT = 0.35       # 0..1  how much lighter/less saturated by day
LED_GAMMA = 2.2            # LED gamma; pre-distorts colors so they look right
CHECK_EVERY = 30           # seconds between checks

VENDOR_ID = 0x3434         # Keychron. Set to None to accept any VIA keyboard.
SET_SOLID_EFFECT = True    # switch the keyboard to the "solid color" effect
EFFECT_ID = 1              # QMK: 1 = solid color (may differ on some boards)
# ========================================================

WALLPAPER = os.path.expandvars(
    r"%APPDATA%\Microsoft\Windows\Themes\TranscodedWallpaper"
)

# ---------------- wallpaper handling ----------------


def wallpaper_path():
    if os.path.exists(WALLPAPER):
        return WALLPAPER
    try:  # fallback: path stored in the registry
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop") as k:
            return winreg.QueryValueEx(k, "WallPaper")[0]
    except Exception:
        raise RuntimeError("Wallpaper file not found")


def wallpaper_key():
    """Changes whenever the wallpaper changes."""
    p = wallpaper_path()
    st = os.stat(p)
    return (p, st.st_mtime, st.st_size)


def pixels():
    img = Image.open(wallpaper_path()).convert("RGB")
    img.thumbnail((64, 64))
    return list(img.getdata())


# ---------------- color algorithms ----------------


def average(px):
    n = len(px)
    return tuple(sum(p[i] for p in px) / n for i in range(3))


def vivid(px):
    """Average weighted by saturation*value: dull/dark areas count less."""
    tot = [0.0, 0.0, 0.0]
    w_sum = 0.0
    for r, g, b in px:
        _, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        w = (s * v) ** 2
        tot[0] += r * w
        tot[1] += g * w
        tot[2] += b * w
        w_sum += w
    if w_sum == 0:
        return average(px)
    return tuple(c / w_sum for c in tot)


def dominant(px):
    """Biggest hue bucket (12 buckets), weighted by saturation."""
    buckets = defaultdict(list)
    for r, g, b in px:
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if s > 0.2 and v > 0.2:
            buckets[int(h * 12) % 12].append((r, g, b, s))
    if not buckets:
        return average(px)
    best = max(buckets.values(), key=lambda lst: sum(p[3] for p in lst))
    return average([p[:3] for p in best])


ALGOS = {"average": average, "vivid": vivid, "dominant": dominant}

# ---------------- time of day ----------------


def daylight_factor(now=None):
    """0 at night, 1 at the middle of the day, smooth in between."""
    now = now or datetime.datetime.now()
    h = now.hour + now.minute / 60
    if h < DAY_START or h > DAY_END:
        return 0.0
    return math.sin(math.pi * (h - DAY_START) / (DAY_END - DAY_START))


def target_hsv(rgb):
    r, g, b = (c / 255 for c in rgb)
    h, s, _ = colorsys.rgb_to_hsv(r, g, b)
    d = daylight_factor()
    v = NIGHT_BRIGHTNESS + (DAY_BRIGHTNESS - NIGHT_BRIGHTNESS) * d
    s = s * (1 - PASTEL_AMOUNT * d)
    if s > 0.1:
        s = max(s, 0.4)
    return h, s, v


# ---------------- keyboard (VIA raw HID) ----------------


def find_device():
    for d in hid.enumerate():
        if d["usage_page"] == 0xFF60 and d["usage"] == 0x61:
            if VENDOR_ID is None or d["vendor_id"] == VENDOR_ID:
                return d
    return None


def send(h, s, v):
    """h, s, v in 0..1. Gamma-encodes the color (LEDs are non-linear, QMK does
    not compensate) and uses the VIA 'custom set value' command, RGB matrix channel."""
    info = find_device()
    if info is None:
        raise RuntimeError(
            "Keyboard not found. Use the USB cable and close the Keychron Launcher tab."
        )
    dev = hid.device()
    dev.open_path(info["path"])
    try:
        def cmd(value_id, *data):
            buf = [0x00, 0x07, 0x03, value_id, *data]   # report id, set_value, channel 3
            buf += [0] * (33 - len(buf))
            dev.write(buf)

        r, g, b = (c ** LED_GAMMA for c in colorsys.hsv_to_rgb(h, s, v))
        h, s, v = colorsys.rgb_to_hsv(r, g, b)
        if SET_SOLID_EFFECT:
            cmd(2, EFFECT_ID)                           # effect
        cmd(4, int(h * 255) % 256, int(s * 255))        # color: hue, saturation
        cmd(1, int(v * 255))                            # brightness
    finally:
        dev.close()


# ---------------- main ----------------


def list_devices():
    for d in hid.enumerate():
        mark = "  <-- VIA interface" if (d["usage_page"] == 0xFF60 and d["usage"] == 0x61) else ""
        print(f"{d['vendor_id']:04x}:{d['product_id']:04x}  {d['manufacturer_string']} "
              f"{d['product_string']}  usage_page={d['usage_page']:#06x}{mark}")


def test():
    for name, (h, s, v) in {"red": (0, 1, 1), "green": (1 / 3, 1, 1), "blue": (2 / 3, 1, 1)}.items():
        print("sending", name)
        send(h, s, v)
        time.sleep(1.5)


def main():
    last_key, base, last_sent = None, None, None
    try:
        while True:
            try:
                key = wallpaper_key()
                if key != last_key:
                    base = ALGOS[ALGORITHM](pixels())
                    last_key = key
                h, s, v = target_hsv(base)
                quant = (round(h * 255), round(s * 255), round(v * 50))  # only send real changes
                if quant != last_sent:
                    send(h, s, v)
                    last_sent = quant
            except Exception as e:
                print("error:", e)
            time.sleep(CHECK_EVERY)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    if "--list" in sys.argv:
        list_devices()
    elif "--test" in sys.argv:
        test()
    else:
        main()