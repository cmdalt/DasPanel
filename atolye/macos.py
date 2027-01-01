"""macOS masaüstü düzeni hazır ayarı ve araç takımı fotoğraf yönetimi."""

import hashlib
from pathlib import Path

import gi

gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib

from . import components, settings, winbuttons
from .design import data_home

PHOTO_WIDTH = 660   # 330px × 2x HiDPI
PHOTO_HEIGHT = 316  # 158px × 2x HiDPI

IFACE = "org.gnome.desktop.interface"
WM = "org.gnome.desktop.wm.preferences"
PANEL = components.PANEL.schema
MAC = components.MAC.schema
TOPBAR = components.TOPBAR.schema


def widget_photo_dir():
    return data_home() / "atolye" / "widgets"


def find_widget_photo(name):
    """Araç takımı fotoğraf dosyasını güvenli biçimde döndürür; yoksa None."""
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return None
    path = widget_photo_dir() / Path(name).name
    return path if path.is_file() else None


def store_widget_photo(source):
    """Resmi 330:158 oranına ortalayarak kırpar ve 660×316 PNG olarak saklar."""
    try:
        image = GdkPixbuf.Pixbuf.new_from_file(str(source)).apply_embedded_orientation()
        width, height = image.get_width(), image.get_height()
        target_ratio = PHOTO_WIDTH / PHOTO_HEIGHT
        src_ratio = width / height
        if src_ratio > target_ratio:
            crop_h = height
            crop_w = max(1, round(height * target_ratio))
            off_x = (width - crop_w) // 2
            off_y = 0
        else:
            crop_w = width
            crop_h = max(1, round(width / target_ratio))
            off_x = 0
            off_y = (height - crop_h) // 2
        cropped = image.new_subpixbuf(off_x, off_y, crop_w, crop_h)
        scaled = cropped.scale_simple(PHOTO_WIDTH, PHOTO_HEIGHT, GdkPixbuf.InterpType.HYPER)
        done, data = scaled.save_to_bufferv("png", [], [])
        if not done:
            raise ValueError("Fotoğraf kaydedilemedi.")
        name = hashlib.sha256(data).hexdigest()[:16] + ".png"
        folder = widget_photo_dir()
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
    except (GLib.Error, OSError) as error:
        raise ValueError("Bu dosya resim olarak açılamadı.") from error
    return name


def _set(schema, key, setter):
    if settings.has_key(schema, key):
        gsettings = settings.get_settings(schema)
        if gsettings.is_writable(key):
            setter(gsettings, key)


def apply_preset(monitor_count=1):
    """Üst menü çubuğu, yüzen cam Dock, araç takımları ve sol pencere düğmelerini uygular."""
    count = max(1, int(monitor_count))

    def set_monitor(s, k, value):
        s.set_string(k, components.write_monitors(s.get_string(k), value, count))

    # Dash to Panel: yüzen, zeminsiz Dock
    _set(PANEL, "atolye-merged", lambda s, k: s.set_boolean(k, False))
    _set(PANEL, "stockgs-keep-top-panel", lambda s, k: s.set_boolean(k, True))
    _set(PANEL, "panel-positions", lambda s, k: set_monitor(s, k, "BOTTOM"))
    _set(PANEL, "panel-lengths", lambda s, k: set_monitor(s, k, -1))
    _set(PANEL, "panel-anchors", lambda s, k: set_monitor(s, k, "MIDDLE"))
    _set(PANEL, "panel-sizes", lambda s, k: set_monitor(s, k, 56))
    _set(PANEL, "panel-element-positions", lambda s, k: s.set_string(k, "{}"))
    _set(PANEL, "atolye-show-apps-index", lambda s, k: s.set_int(k, 0))
    _set(PANEL, "panel-top-bottom-margins", lambda s, k: s.set_int(k, 8))
    _set(PANEL, "panel-side-margins", lambda s, k: s.set_int(k, 0))
    _set(PANEL, "global-border-radius", lambda s, k: s.set_int(k, 5))
    _set(PANEL, "trans-use-custom-opacity", lambda s, k: s.set_boolean(k, True))
    _set(PANEL, "trans-panel-opacity", lambda s, k: s.set_double(k, 0.0))
    _set(PANEL, "trans-use-dynamic-opacity", lambda s, k: s.set_boolean(k, False))
    _set(PANEL, "trans-use-border", lambda s, k: s.set_boolean(k, False))
    _set(PANEL, "trans-use-custom-bg", lambda s, k: s.set_boolean(k, True))
    _set(PANEL, "trans-bg-color", lambda s, k: s.set_string(k, "#1c1e26"))
    _set(PANEL, "dot-style-focused", lambda s, k: s.set_string(k, "DOTS"))
    _set(PANEL, "dot-style-unfocused", lambda s, k: s.set_string(k, "DOTS"))
    _set(PANEL, "dot-position", lambda s, k: s.set_string(k, "BOTTOM"))
    _set(PANEL, "dot-size", lambda s, k: s.set_int(k, 4))
    _set(PANEL, "dot-color-override", lambda s, k: s.set_boolean(k, True))
    for i in range(1, 5):
        _set(PANEL, f"dot-color-{i}", lambda s, k: s.set_string(k, "rgba(255,255,255,0.88)"))
    _set(PANEL, "focus-highlight", lambda s, k: s.set_boolean(k, False))
    _set(PANEL, "highlight-appicon-hover", lambda s, k: s.set_boolean(k, False))
    _set(PANEL, "animate-appicon-hover", lambda s, k: s.set_boolean(k, True))
    _set(PANEL, "animate-appicon-hover-animation-type", lambda s, k: s.set_string(k, "PLANK"))
    _set(PANEL, "animate-appicon-hover-animation-zoom",
         lambda s, k: s.set_value(k, GLib.Variant("a{sd}", {
             "SIMPLE": 1.0, "RIPPLE": 1.25, "PLANK": 1.45,
         })))
    _set(PANEL, "appicon-margin", lambda s, k: s.set_int(k, 4))
    _set(PANEL, "appicon-padding", lambda s, k: s.set_int(k, 4))
    _set(PANEL, "show-window-previews", lambda s, k: s.set_boolean(k, False))
    _set(PANEL, "hide-overview-on-startup", lambda s, k: s.set_boolean(k, True))
    _set(PANEL, "intellihide-hide-from-windows", lambda s, k: s.set_boolean(k, True))
    _set(PANEL, "intellihide-hide-from-monitor-windows", lambda s, k: s.set_boolean(k, False))
    _set(PANEL, "intellihide-behaviour", lambda s, k: s.set_string(k, "ALL_WINDOWS"))
    _set(PANEL, "show-favorites", lambda s, k: s.set_boolean(k, True))
    _set(PANEL, "show-running-apps", lambda s, k: s.set_boolean(k, True))
    _set(PANEL, "group-apps", lambda s, k: s.set_boolean(k, True))

    # Üst çubuk ve masaüstü araç takımları
    _set(MAC, "bar-height", lambda s, k: s.set_int(k, 28))
    _set(MAC, "menu-start", lambda s, k: s.set_int(k, 12))
    _set(MAC, "menu-spacing", lambda s, k: s.set_int(k, 18))
    _set(MAC, "custom-opacity", lambda s, k: s.set_boolean(k, True))
    _set(MAC, "bar-opacity", lambda s, k: s.set_double(k, 0.0))
    _set(MAC, "bar-items", lambda s, k: s.set_strv(k, [
        "left:files", "left:devices", "left:timer", "left:github", "center:terminal",
        "right:battery", "right:wifi", "right:search", "right:control-center",
        "right:shutdown", "right:clock"]))
    for key in ("show-start", "show-phone", "show-timex", "show-github", "show-terminal", "show-clock", "show-wifi", "show-battery",
                "show-search", "show-control-center", "show-shutdown", "show-dock-extras",
                "show-widgets", "show-widget-calendar", "show-widget-clock", "show-widget-photo",
                "show-widget-weather", "show-widget-radio", "show-widget-timer"):
        _set(MAC, key, lambda s, k: s.set_boolean(k, True))
    _set(MAC, "widgets-position", lambda s, k: s.set_string(k, "left"))
    _set(MAC, "widgets-locked", lambda s, k: s.set_boolean(k, False))
    _set(MAC, "widget-calendar-size", lambda s, k: s.set_int(k, 158))
    _set(MAC, "widget-clock-size", lambda s, k: s.set_int(k, 158))
    _set(MAC, "widget-photo-width", lambda s, k: s.set_int(k, 330))
    _set(MAC, "widget-photo-height", lambda s, k: s.set_int(k, 158))
    _set(MAC, "widget-weather-width", lambda s, k: s.set_int(k, 330))
    _set(MAC, "widget-radio-width", lambda s, k: s.set_int(k, 330))
    _set(MAC, "widget-timer-size", lambda s, k: s.set_int(k, 240))
    for key in ("widget-calendar-x", "widget-calendar-y",
                "widget-clock-x", "widget-clock-y",
                "widget-photo-x", "widget-photo-y",
                "widget-weather-x", "widget-weather-y",
                "widget-radio-x", "widget-radio-y",
                "widget-timer-x", "widget-timer-y"):
        _set(MAC, key, lambda s, k: s.set_int(k, -1))

    # Durum simgesi aralığı ve saat
    _set(TOPBAR, "icon-spacing", lambda s, k: s.set_int(k, 10))
    _set(IFACE, "clock-show-weekday", lambda s, k: s.set_boolean(k, True))
    _set(IFACE, "clock-show-date", lambda s, k: s.set_boolean(k, True))
    _set(IFACE, "clock-show-seconds", lambda s, k: s.set_boolean(k, False))

    # Sol tarafta Mac pencere düğmeleri
    if settings.has_key(WM, "button-layout"):
        winbuttons.apply(winbuttons.PRESETS[0][1], settings.get_settings(WM))

    Gio.Settings.sync()
