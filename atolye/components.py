"""Atölye ile gelen GNOME Shell bileşenleri: panel, üst çubuk ve hareketler."""

import json
import os
from dataclasses import dataclass
from pathlib import Path

INSTALLED = Path("/usr/share/gnome-shell/extensions")


@dataclass(frozen=True)
class Component:
    name: str
    uuid: str
    title: str
    original: str = ""  # aynı işi yapan ayrı eklentinin kimliği
    based_on: str = ""
    schema: str = ""


PANEL = Component("panel", "atolye-panel@atolye.org", "Atölye Panel",
                  "dash-to-panel@jderose9.github.com", "Dash to Panel", "org.gnome.shell.extensions.dash-to-panel")
GESTURES = Component("gestures", "atolye-gestures@atolye.org", "Atölye Hareketler")
TOPBAR = Component("topbar", "atolye-topbar@atolye.org", "Atölye Üst Çubuk",
                   schema="org.atolye.shell.topbar")
# özgün kimlikler: bu ikisi Atölye'ye alınmadan önce ayrı eklentilerdi
MAC = Component("mac", "atolye-macbar@atolye.org", "Atölye Mac Düzeni",
                "atolye-mac@atolye.org", "Atölye Mac Stili", "org.gnome.shell.extensions.atolye-mac")
START = Component("start", "atolye-start@atolye.org", "Atölye Başlat Menüsü",
                  "atolye-baslat@atolye.org", "Atölye Başlat", "org.gnome.shell.extensions.atolye-baslat")
TERMINAL = Component("terminal", "atolye-terminal@atolye.org", "Atölye Terminal",
                     schema="org.atolye.shell.terminal")
WINDOWS = Component("windows", "atolye-windows@atolye.org", "Atölye Pencere Belleği")

COMPONENTS = (PANEL,)  # kendi sayfası ve ayarları olanlar
OWN = (GESTURES, TOPBAR, MAC, START, TERMINAL, WINDOWS)  # kaynağı shell/ altında olanlar
USER_SCHEMA = "org.atolye.shell.user"  # paneldeki kullanıcı fotoğrafı, Mac düzeniyle gelir
UUIDS = frozenset(c.uuid for c in (*COMPONENTS, *OWN))


def directory():
    """Kaynak dizininden çalışırken build/shell kullanılır."""
    if os.environ.get("ATOLYE_SHELL_DIR"):
        return Path(os.environ["ATOLYE_SHELL_DIR"])
    built = Path(__file__).resolve().parents[1] / "build/shell"
    return built if built.is_dir() else INSTALLED


def schema_dir(schema_id):
    """Şema bir bileşene aitse derlenmiş şemaların dizini, değilse None."""
    if schema_id == USER_SCHEMA:
        schema_id = MAC.schema
    for component in (*COMPONENTS, *OWN):
        if component.schema and (schema_id == component.schema or schema_id.startswith(component.schema + ".")):
            path = directory() / component.uuid / "schemas"
            return path if (path / "gschemas.compiled").is_file() else None
    return None


# Panelin konumu, boyutu ve uzunluğu her ekran için ayrı, JSON olarak saklanır.

def read_monitors(text, fallback):
    values = _monitors(text)
    return next(iter(values.values()), fallback)


def write_monitors(text, value, count):
    """Kayıtlı ekranların ve bağlı count ekranın değerini value yapar."""
    values = dict.fromkeys(_monitors(text), value)
    values.update((str(index), value) for index in range(max(count, 1)))
    return json.dumps(values)


def _monitors(text):
    try:
        values = json.loads(text)
    except ValueError:
        return {}
    return values if isinstance(values, dict) else {}


# Üst çubuğun bölümleri
BAR_AREAS = {"left": "Sol", "center": "Orta", "right": "Sağ"}


def bar_layout(saved, names):
    """Üst çubuk öğelerinin (bölüm, ad) listesi; bölümler soldan sağa sıralıdır.

    names: varsayılan (bölüm, ad) listesi. Bilinmeyen ve yinelenenler atılır, eksikler kendi
    varsayılan bölümünün sonuna girer. shell/mac/bar-layout.js aynı kuralı kullanır.
    """
    known = {name for _, name in names}
    places = {}
    for entry in saved:
        area, _, name = entry.partition(":")
        if area in BAR_AREAS and name in known:
            places.setdefault(name, area)
    for area, name in names:
        places.setdefault(name, area)
    return [(area, name) for area in BAR_AREAS for name, place in places.items() if place == area]


# Panel, uygulama simgesinin iki yanına kenar payı ve iç boşluk koyar; işaretler için de
# her yanda 4 piksel ayırır. İki simgenin arası bunların toplamıdır.
APP_GAP = 8


def app_gap(margin, padding):
    return APP_GAP + 2 * (margin + padding)


def app_margin(gap, padding):
    return max(0, round((gap - APP_GAP) / 2) - padding)


# GNOME Shell'in ListExtensions yanıtından bileşenin durumu.

ACTIVE, ERROR, OUT_OF_DATE = 1, 3, 4
TYPE_USER = 2  # kullanıcının ev dizininde; GNOME Shell kaldırabilir


@dataclass(frozen=True)
class Status:
    on: bool = False  # bileşen açık ve çalışıyor
    available: bool = True  # anahtar kullanılabilir
    separate: bool = False  # ayrı eklenti aynı işi yapıyor
    removable: bool = False  # kapalı, ayrı kurulmuş kopya kaldırılabilir
    text: str = ""


def in_use(info):
    """Eklenti çalışıyor ya da açık olarak işaretli mi?"""
    state = int(info.get("state", 0))
    return state == ACTIVE or (state != OUT_OF_DATE and bool(info.get("enabled", False)))


def status(component, extensions, disabled_all=False):
    ours = extensions.get(component.uuid)
    original = extensions.get(component.original)
    if ours is None:
        return Status(available=False, text="Oturumu kapatıp yeniden açınca kullanılabilir")
    if disabled_all:
        return Status(available=False,
                      text="Eklentiler bölümündeki “Eklentileri kullan” ayarı kapalı")
    if original and in_use(original):
        return Status(separate=True, text=f"Şu anda ayrı {component.based_on} eklentisi "
                      "çalışıyor. Açarsan onun yerine geçer, ayarların aynı kalır.")
    state = int(ours.get("state", 0))
    if state == OUT_OF_DATE:
        return Status(available=False, text="Bu GNOME sürümüyle uyumsuz")
    removable = bool(original) and original.get("type") == TYPE_USER and state == ACTIVE
    if state == ERROR:
        return Status(on=True, text=f"Hata: {ours.get('error', '')}".strip())
    return Status(on=state == ACTIVE, removable=removable)
