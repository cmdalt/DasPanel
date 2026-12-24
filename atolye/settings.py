"""GSettings erişimi. Eksik şema ve anahtarlar hata yerine None döndürür."""

from gi.repository import Gio, GLib

from . import components

_cache = {}


def get_settings(schema_id):
    """Şema kurulu değilse None döner (Gio.Settings böyle durumda süreci durdurur)."""
    if schema_id not in _cache:
        source = Gio.SettingsSchemaSource.get_default()
        folder = components.schema_dir(schema_id)
        if folder:
            source = Gio.SettingsSchemaSource.new_from_directory(str(folder), source, True)
        schema = source.lookup(schema_id, True) if source else None
        _cache[schema_id] = Gio.Settings.new_full(schema, None, None) if schema else None
    return _cache[schema_id]


def has_key(schema_id, key):
    settings = get_settings(schema_id)
    return settings is not None and settings.props.settings_schema.has_key(key)


def schema_key(schema_id, key):
    return get_settings(schema_id).props.settings_schema.get_key(key)


def allowed_values(schema_id, key):
    """Enum anahtarının izin verdiği değerler; enum değilse None."""
    kind, value = schema_key(schema_id, key).get_range().unpack()
    return list(value) if kind == "enum" else None


def set_value(schema_id, key, variant):
    """Değeri aralık ve tür denetiminden sonra yazar. Başarıyı döndürür."""
    settings = get_settings(schema_id)
    if not has_key(schema_id, key) or not settings.is_writable(key):
        return False
    info = schema_key(schema_id, key)
    if not variant.is_of_type(info.get_value_type()) or not info.range_check(variant):
        return False
    return settings.set_value(key, variant)


def parse_value(schema_id, key, text):
    """Metni anahtarın türünde GVariant'a çevirir; geçersizse ValueError."""
    try:
        return GLib.Variant.parse(schema_key(schema_id, key).get_value_type(), text, None, None)
    except GLib.Error as error:
        raise ValueError(error.message) from error


# Pencere düğmeleri

BUTTONS = ("minimize", "maximize", "close")


def parse_button_layout(layout):
    """(küçült var mı, büyüt var mı, solda mı) döndürür."""
    left, _, right = layout.partition(":")
    left_names, right_names = left.split(","), right.split(",")
    names = left_names + right_names
    on_left = any(b in left_names for b in BUTTONS)
    return "minimize" in names, "maximize" in names, on_left


def build_button_layout(minimize, maximize, on_left):
    if on_left:
        names = ["close"] + ["minimize"] * minimize + ["maximize"] * maximize
        return ",".join(names) + ":appmenu"
    names = ["minimize"] * minimize + ["maximize"] * maximize + ["close"]
    return "appmenu:" + ",".join(names)


# Klavye seçenekleri (xkb)

def current_option(options, managed):
    return next((o for o in options if o in managed), "")


def with_option(options, managed, value):
    """managed içindeki seçenekleri value ile değiştirir, diğerlerini korur."""
    kept = [o for o in options if o not in managed]
    return kept + [value] if value else kept


# Sol taraftaki seçim -> (⌃ Ctrl, ⌥ Option, ⌘ Cmd) tuşlarının yaptığı iş
LEFT_KEYS = {
    "": ("Ctrl", "Alt", "Super"),
    "ctrl:swap_lwin_lctl": ("Super", "Alt", "Ctrl"),
    "altwin:swap_lalt_lwin": ("Ctrl", "Super", "Alt"),
    "ctrl:swap_lalt_lctl": ("Alt", "Ctrl", "Super"),
    "ctrl:swap_lalt_lctl_lwin": ("Super", "Ctrl", "Alt"),
}


def describe_left(option):
    keys = LEFT_KEYS.get(option)
    return "⌃ = {}   ⌥ = {}   ⌘ = {}".format(*keys) if keys else ""


# Caps Lock

CAPS_CHOICES = (
    ("", "Varsayılan"),
    ("caps:escape", "Esc"),
    ("ctrl:nocaps", "Ctrl"),
    ("caps:super", "Super"),
    ("caps:backspace", "Geri silme"),
    ("caps:swapescape", "Esc ile yer değiştir"),
    ("ctrl:swapcaps", "Ctrl ile yer değiştir"),
    ("caps:none", "Devre dışı"),
)
_CAPS_CTRL = ("ctrl:nocaps", "ctrl:swapcaps")


def _is_caps(option):
    return option.startswith("caps:") or option in _CAPS_CTRL


def current_caps(options):
    return next((o for o in options if _is_caps(o)), "")


def with_caps(options, value):
    """Caps Lock seçeneğini değiştirir, diğer xkb seçeneklerini korur."""
    kept = [o for o in options if not _is_caps(o)]
    return kept + [value] if value else kept
