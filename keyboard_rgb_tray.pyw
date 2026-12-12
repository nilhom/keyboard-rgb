"""
keyboard_rgb_tray.pyw - Keychron (QMK/VIA) RGB that follows the Windows wallpaper
and the time of day, with a settings window and a system tray icon.

Install:  pip install pystray pillow hidapi
Run:      double-click this file (or: pythonw keyboard_rgb_tray.pyw)
          starts minimized to the tray; open Settings from the tray icon menu
Settings are saved in %APPDATA%\\KeyboardRGB\\settings.json
"""
import os
import sys
import json
import time
import math
import ctypes
import colorsys
import datetime
import threading
from collections import defaultdict

from PIL import Image, ImageDraw
import hid
import pystray
from pystray import Menu, MenuItem as Item
import tkinter as tk
from tkinter import ttk

# ======================= FIXED SETTINGS =======================
DAY_START = 6.0            # hour when the "day" curve starts
DAY_END = 22.0             # hour when it ends
CHECK_EVERY = 30           # seconds between checks
VENDOR_ID = 0x3434         # Keychron. None = any VIA keyboard
SET_SOLID_EFFECT = True    # switch the keyboard to the solid color effect
EFFECT_ID = 1              # QMK: 1 = solid color
# ==============================================================

DEFAULTS = {"enabled": True, "algorithm": "vivid", "night": 0.15, "day": 1.0, "pastel": 0.35,
            "hue_shift": 0.0, "gamma": 2.2}
# allowed ranges for float settings (default: 0..1)
RANGES = {"gamma": (1.0, 3.0), "hue_shift": (-0.5, 0.5)}
SETTINGS_DIR = os.path.join(os.environ.get("APPDATA", "."), "KeyboardRGB")
SETTINGS_FILE = os.path.join(SETTINGS_DIR, "settings.json")
WALLPAPER = os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Themes\TranscodedWallpaper")
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_NAME = "KeyboardRGB"

settings = dict(DEFAULTS)
stop = threading.Event()
wake = threading.Event()
show_window = threading.Event()
quit_flag = threading.Event()
state = {"force": False, "rgb": None, "orig_rgb": None, "sent_rgb": None, "error": None}

# ---------------- settings ----------------


def load_settings():
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return
    if not isinstance(data, dict):
        return
    for key, default in DEFAULTS.items():
        v = data.get(key, default)
        if isinstance(default, bool):
            v = bool(v) if isinstance(v, (bool, int)) else default
        elif isinstance(default, float):
            lo, hi = RANGES.get(key, (0.0, 1.0))
            try:
                v = min(max(float(v), lo), hi)
            except (TypeError, ValueError):
                v = default
        elif key == "algorithm":
            v = v if v in ALGOS else default
        settings[key] = v


def save_settings():
    try:
        os.makedirs(SETTINGS_DIR, exist_ok=True)
        with open(SETTINGS_FILE, "w", encoding="utf-8") as f:
            json.dump(settings, f, indent=2)
    except Exception:
        pass

# ---------------- wallpaper ----------------


def wallpaper_path():
    if os.path.exists(WALLPAPER):
        return WALLPAPER
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Control Panel\Desktop") as k:
        return winreg.QueryValueEx(k, "WallPaper")[0]


def wallpaper_key():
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

# ---- rasterizing algorithms: median-cut the image into color clusters ----


def clusters(px, n=8):
    """Downsample into n color clusters as [(count, (r, g, b)), ...], biggest first."""
    img = Image.new("RGB", (len(px), 1))
    img.putdata(px)
    q = img.quantize(colors=n)
    pal = q.getpalette()
    return sorted(((count, tuple(pal[3 * idx:3 * idx + 3])) for count, idx in q.getcolors()),
                  reverse=True)


def pastel(px):
    """Biggest cluster lifted to a soft, light tone that always looks tame."""
    count, (r, g, b) = clusters(px)[0]
    h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
    s = 0.25 + 0.30 * s
    v = 0.75 + 0.15 * v
    return tuple(c * 255 for c in colorsys.hsv_to_rgb(h, s, v))


def harmony(px):
    """Complementary accent (opposite hue) of the most striking cluster."""
    best = None
    for count, (r, g, b) in clusters(px, 12):
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        score = count * s * v
        if best is None or score > best:
            best = score
            hue = h
    if best is None:
        return average(px)
    r, g, b = colorsys.hsv_to_rgb((hue + 0.5) % 1, 0.6, 0.8)
    return (r * 255, g * 255, b * 255)


def accent(px):
    """Most striking cluster, clamped into a range that looks good on LEDs."""
    best = None
    for count, (r, g, b) in clusters(px, 12):
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        score = count * (s * v) ** 2
        if best is None or score > best:
            best = score
            hue, sat, val = h, s, v
    if best is None:
        return average(px)
    sat = min(max(sat, 0.55), 0.85)
    val = min(max(val, 0.60), 0.95)
    return tuple(c * 255 for c in colorsys.hsv_to_rgb(hue, sat, val))


ALGOS.update({"pastel": pastel, "harmony": harmony, "accent": accent})

# ---------------- time of day ----------------


def daylight_factor():
    now = datetime.datetime.now()
    h = now.hour + now.minute / 60
    if h < DAY_START or h > DAY_END:
        return 0.0
    return math.sin(math.pi * (h - DAY_START) / (DAY_END - DAY_START))


def target_hsv(rgb):
    r, g, b = (c / 255 for c in rgb)
    h, s, _ = colorsys.rgb_to_hsv(r, g, b)
    d = daylight_factor()
    v = settings["night"] + (settings["day"] - settings["night"]) * d
    s = s * (1 - settings["pastel"] * d)
    if s > 0.1:
        s = max(s, 0.4)
    return h, s, v


def corrected_hsv(h, s, v):
    """Apply the LED hue correction (e.g. blue looks teal when dim)."""
    return (h + settings["hue_shift"]) % 1.0, s, v


def wire_hsv(h, s, v):
    """HSV values to send so the keyboard shows the intended color. LED light
    output is linear in the PWM duty while the eye is not, so the color has to
    be gamma-encoded first (QMK does not do this)."""
    r, g, b = (c ** settings["gamma"] for c in colorsys.hsv_to_rgb(h, s, v))
    return colorsys.rgb_to_hsv(r, g, b)


def led_rgb(h, s, v):
    """Simulate what the keyboard shows for an intended (perceptual) color:
    the gamma-encoded wire values are rounded to 8 bit, emitted linearly by
    the LEDs, and made perceptual again by the gamma response."""
    g = 1.0 / settings["gamma"]
    wh, ws, wv = wire_hsv(h, s, v)
    wh = round(wh * 255) % 256 / 255
    ws = min(round(ws * 255), 255) / 255
    wv = min(round(wv * 255), 255) / 255
    return tuple(round(255 * c ** g) for c in colorsys.hsv_to_rgb(wh, ws, wv))


# ---------------- keyboard (VIA raw HID) ----------------


def find_device():
    for d in hid.enumerate():
        if d["usage_page"] == 0xFF60 and d["usage"] == 0x61:
            if VENDOR_ID is None or d["vendor_id"] == VENDOR_ID:
                return d
    return None


def send(h, s, v):
    """h, s, v in 0..1 describe the color as it should look; wire_hsv handles
    the LED gamma. Uses the VIA 'custom set value' command, RGB matrix channel."""
    info = find_device()
    if info is None:
        raise RuntimeError("Keyboard not found (USB cable? Launcher closed?)")
    dev = hid.device()
    dev.open_path(info["path"])
    try:
        def cmd(value_id, *data):
            buf = [0x00, 0x07, 0x03, value_id, *data]
            buf += [0] * (33 - len(buf))
            dev.write(buf)

        h, s, v = wire_hsv(h, s, v)
        if SET_SOLID_EFFECT:
            cmd(2, EFFECT_ID)
        cmd(4, int(h * 255) % 256, int(s * 255))
        cmd(1, int(v * 255))
    finally:
        dev.close()

# ---------------- tray icon ----------------


def make_icon(rgb):
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if rgb is None:
        fill = (120, 120, 120, 255)
    else:
        # show the color at readable brightness, independent of the night dimming
        h, s, _ = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
        r, g, b = colorsys.hsv_to_rgb(h, max(s, 0.5), 1.0)
        fill = (int(r * 255), int(g * 255), int(b * 255), 255)
    d.ellipse((6, 6, 58, 58), fill=fill, outline=(255, 255, 255, 255), width=4)
    return img


def refresh_icon(icon):
    enabled = settings["enabled"]
    icon.icon = make_icon(state["rgb"] if enabled else None)
    title = "Keyboard RGB" + ("" if enabled else " (paused)")
    if state["error"]:
        title += " - " + state["error"][:60]
    icon.title = title

# ---------------- worker ----------------


def worker(icon):
    last_key = base = last_sent = None
    while not stop.is_set():
        try:
            if settings["enabled"]:
                key = (wallpaper_key(), settings["algorithm"])
                if key != last_key or base is None:
                    base = ALGOS[settings["algorithm"]](pixels())
                    last_key = key
                state["rgb"] = base
                h, s, v = target_hsv(base)
                state["orig_rgb"] = tuple(int(c * 255) for c in colorsys.hsv_to_rgb(h, s, v))
                h, s, v = corrected_hsv(h, s, v)
                state["sent_rgb"] = led_rgb(h, s, v)
                quant = (round(h * 255), round(s * 255), round(v * 50))
                if quant != last_sent or state["force"]:
                    send(h, s, v)
                    last_sent = quant
                    state["force"] = False
                state["error"] = None
            else:
                state["error"] = None
        except Exception as e:
            state["error"] = str(e)
        try:
            refresh_icon(icon)
        except Exception:
            pass
        wake.wait(CHECK_EVERY)
        wake.clear()

# ---------------- autostart ----------------


def autostart_enabled():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, APP_NAME)
            return True
    except Exception:
        return False


def set_autostart(on):
    import winreg
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        exe = exe[:-10] + "pythonw.exe"
    cmd = f'"{exe}" "{os.path.abspath(__file__)}"'
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, APP_NAME, 0, winreg.REG_SZ, cmd)
        else:
            try:
                winreg.DeleteValue(k, APP_NAME)
            except FileNotFoundError:
                pass

# ---------------- settings window ----------------

PAD = {"padx": 10, "pady": 4}


def screen_scale():
    """Min 1.0; bigger on 4K screens (e.g. 2.0 at 200% scaling)."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor DPI aware
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    try:
        user32 = ctypes.windll.user32
        try:
            dpi = user32.GetDpiForSystem()  # Win10 1607+
        except Exception:
            gdi32 = ctypes.windll.gdi32
            dc = user32.GetDC(0)
            dpi = gdi32.GetDeviceCaps(dc, 88)  # LOGPIXELSX (96 = 100%)
            user32.ReleaseDC(0, dc)
        return max(dpi / 96.0, 1.0)
    except Exception:
        return 1.0


class SettingsWindow:
    """Tk window with the settings; runs on the main thread via a queue."""

    def __init__(self, on_change, scale=1.0):
        self.on_change = on_change
        self.root = tk.Tk()
        self.root.title("Keyboard RGB")
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        self.root.withdraw()
        # scale fonts and geometry up on high-DPI screens
        self.root.tk.call("tk", "scaling", 96.0 * scale / 72.0)
        self.root.option_add("*Font", ("Segoe UI", int(round(10 * scale))))
        self.s = scale
        self._build()

    def _build(self):
        s = self.s
        pad = {"padx": int(10 * s), "pady": int(5 * s)}
        f = ttk.Frame(self.root, padding=int(14 * s))
        f.grid(sticky="nsew")

        # color preview: original (computed) vs. LED (after hue correction)
        box = int(56 * s)
        self.canvas = tk.Canvas(f, width=box, height=box, highlightthickness=1,
                                highlightbackground="#999999")
        self.canvas.grid(row=0, column=0, rowspan=2, **pad)
        self.canvas2 = tk.Canvas(f, width=box, height=box, highlightthickness=1,
                                 highlightbackground="#999999")
        self.canvas2.grid(row=0, column=1, rowspan=2, sticky="w", **pad)
        labels = ttk.Frame(f)
        labels.grid(row=0, column=2, sticky="w", **pad)
        ttk.Label(labels, text="Original").grid(row=0, column=0, sticky="w")
        ttk.Label(labels, text="LED (sent)").grid(row=1, column=0, sticky="w")
        self.status = tk.Label(labels, text="", anchor="w")
        self.status.grid(row=0, column=1, rowspan=2, sticky="w", padx=(int(12 * s), 0))

        self.enabled = tk.BooleanVar(value=settings["enabled"])
        ttk.Checkbutton(f, text="Enabled", variable=self.enabled,
                        command=self._changed).grid(row=1, column=1, columnspan=2, sticky="w", **pad)

        self._scale(f, 2, "Night brightness", "night", 0.0, 1.0)
        self._scale(f, 4, "Day brightness", "day", 0.0, 1.0)
        self._scale(f, 6, "Pastel by day", "pastel", 0.0, 1.0)

        ttk.Label(f, text="Algorithm").grid(row=8, column=0, sticky="w", **pad)
        self.algo = tk.StringVar(value=settings["algorithm"])
        ttk.Combobox(f, textvariable=self.algo, state="readonly", width=18,
                     values=list(ALGOS)).grid(row=8, column=1, sticky="w", **pad)
        self.algo.trace_add("write", lambda *a: self._changed())

        self._scale(f, 9, "LED gamma", "gamma", 1.0, 3.0, fmt=lambda x: f"{x:.1f}")
        self._scale(f, 10, "Hue correction (LED)", "hue_shift", -0.5, 0.5, fmt=self._deg)
        ttk.Label(f, text="Gamma ~2.2 and the hue shift make the keyboard match the preview.",
                  foreground="gray").grid(row=11, column=0, columnspan=2, sticky="w", **pad)

        ttk.Button(f, text="Refresh now", command=self._refresh).grid(row=12, column=0, **pad)
        self.autostart = tk.BooleanVar(value=autostart_enabled())
        ttk.Checkbutton(f, text="Start with Windows", variable=self.autostart,
                        command=self._autostart).grid(row=12, column=1, sticky="w", **pad)
        ttk.Label(f, text="Closing the window keeps the app in the tray.",
                  foreground="gray").grid(row=13, column=0, columnspan=2, sticky="w", **pad)

    def _scale(self, f, row, label, key, lo, hi, fmt=None):
        ttk.Label(f, text=label).grid(row=row, column=0, sticky="w", **PAD)
        var = tk.DoubleVar(value=settings[key])
        s = ttk.Scale(f, from_=lo, to=hi, variable=var, length=int(280 * self.s))
        s.set(settings[key])
        s.grid(row=row, column=1, sticky="w", **PAD)
        f2 = fmt or self._pct
        val = ttk.Label(f, width=6, text=f2(var.get()))
        val.grid(row=row, column=2, sticky="w")
        var.trace_add("write", lambda *a, v=var, l=val, f2=f2: l.config(text=f2(v.get())))
        var.trace_add("write", lambda *a: self._changed())
        setattr(self, key + "_var", var)

    @staticmethod
    def _pct(x):
        return f"{int(round(x * 100))}%"

    @staticmethod
    def _deg(x):
        return f"{int(round(x * 360)):+d}deg"

    def _collect(self):
        settings["enabled"] = bool(self.enabled.get())
        settings["night"] = round(self.night_var.get(), 3)
        settings["day"] = round(self.day_var.get(), 3)
        settings["pastel"] = round(self.pastel_var.get(), 3)
        settings["gamma"] = round(self.gamma_var.get(), 2)
        settings["hue_shift"] = round(self.hue_shift_var.get(), 3)
        settings["algorithm"] = self.algo.get()

    def _changed(self):
        self._collect()
        self.on_change()

    def _refresh(self):
        state["force"] = True
        wake.set()

    def _autostart(self):
        try:
            set_autostart(bool(self.autostart.get()))
        except Exception as e:
            state["error"] = str(e)

    def update(self):
        """Called from the main thread to reflect worker state."""
        on = settings["enabled"]
        orig = state.get("orig_rgb") if on else None
        sent = state.get("sent_rgb") if on else None
        self.canvas.config(background="#%02x%02x%02x" % orig if orig else "#787878")
        self.canvas2.config(background="#%02x%02x%02x" % sent if sent else "#787878")
        txt = "running" if on else "paused"
        if state["error"]:
            txt += " - " + state["error"]
        self.status.config(text=txt)

    def show(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def hide(self):
        self.root.withdraw()

    def quit(self):
        self.root.destroy()


# ---------------- tray icon ----------------


def apply_change(icon):
    save_settings()
    state["force"] = True
    wake.set()
    icon.update_menu()


def choice_item(label, key, value, tag=None):
    def on_click(icon, item):
        settings[key] = value
        apply_change(icon)

    def is_checked(item):
        return abs(settings[key] - value) < 1e-9 if isinstance(value, float) else settings[key] == value

    return Item(label, on_click, checked=is_checked, radio=True)


def open_window(icon, item):
    show_window.set()


def build_menu():
    def toggle_enabled(icon, item):
        settings["enabled"] = not settings["enabled"]
        apply_change(icon)

    def toggle_autostart(icon, item):
        try:
            set_autostart(not autostart_enabled())
        except Exception as e:
            state["error"] = str(e)
        try:
            refresh_icon(icon)
        except Exception:
            pass
        icon.update_menu()

    def refresh_now(icon, item):
        state["force"] = True
        wake.set()

    def quit_app(icon, item):
        stop.set()
        wake.set()
        quit_flag.set()
        icon.stop()

    pct = lambda x: f"{int(round(x * 100))}%"
    deg = lambda x: f"{int(round(x * 360)):+d}deg"
    return Menu(
        Item("Settings", open_window, default=True),
        Item("Enabled", toggle_enabled, checked=lambda item: settings["enabled"]),
        Item("Refresh now", refresh_now),
        Menu.SEPARATOR,
        Item("Algorithm", Menu(*[choice_item(n.capitalize(), "algorithm", n) for n in ALGOS])),
        Item("Night brightness", Menu(*[choice_item(pct(x), "night", x) for x in (0.05, 0.10, 0.15, 0.25, 0.40)])),
        Item("Day brightness", Menu(*[choice_item(pct(x), "day", x) for x in (0.50, 0.75, 1.00)])),
        Item("Pastel by day", Menu(*[choice_item(pct(x) if x else "Off", "pastel", x) for x in (0.0, 0.2, 0.35, 0.5)])),
        Item("LED gamma", Menu(*[choice_item(f"{x:.1f}", "gamma", x)
                                 for x in (1.0, 1.6, 2.0, 2.2, 2.5, 3.0)])),
        Item("Hue correction", Menu(*[choice_item(deg(x), "hue_shift", x)
                                     for x in (-0.2, -0.1, -0.05, 0.0, 0.05, 0.1, 0.2)])),
        Menu.SEPARATOR,
        Item("Start with Windows", toggle_autostart, checked=lambda item: autostart_enabled()),
        Item("Quit", quit_app),
    )

# ---------------- main ----------------


def main():
    # only one instance at a time
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    mutex = kernel32.CreateMutexW(None, False, "KeyboardRGB_Tray_Mutex")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return

    load_settings()
    scale = screen_scale()  # for 4K screens: e.g. 2.0 at 200% display scaling
    win = SettingsWindow(on_change=lambda: (save_settings(), state.__setitem__("force", True), wake.set()),
                         scale=scale)
    icon = pystray.Icon("keyboard_rgb", make_icon(None), "Keyboard RGB", build_menu())

    def poll():
        """Tk mainloop hook: refresh window + icon from worker state."""
        win.update()
        try:
            enabled = settings["enabled"]
            icon.icon = make_icon(state["rgb"] if enabled else None)
            title = "Keyboard RGB" + ("" if enabled else " (paused)")
            if state["error"]:
                title += " - " + state["error"][:60]
            icon.title = title
        except Exception:
            pass
        if show_window.is_set():
            show_window.clear()
            win.show()
        if quit_flag.is_set():
            win.root.quit()  # ends the Tk mainloop, main() cleans up
            return
        win.root.after(500, poll)

    def setup(ic):
        ic.visible = True
        threading.Thread(target=worker, args=(ic,), daemon=True).start()

    # schedule everything Tk-related from the main thread (Tk is not thread-safe)
    win.root.after(100, poll)
    # run pystray's icon loop on a side thread, Tk's mainloop on the main thread
    threading.Thread(target=icon.run, kwargs={"setup": setup}, daemon=True).start()
    win.root.mainloop()

    # mainloop ended (Quit menu or WM_QUIT): stop the icon thread and clean up
    stop.set()
    wake.set()
    icon.stop()
    kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    main()
