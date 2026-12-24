"""Bakım görevleri ve önerilen paketler. Komutlar kabuk kullanılmadan çalıştırılır."""

import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

_APT = ("pkexec", "/usr/bin/env", "DEBIAN_FRONTEND=noninteractive", "/usr/bin/apt-get")
_KEEP_CONFIG = ("-o", "Dpkg::Options::=--force-confdef", "-o", "Dpkg::Options::=--force-confold")


@dataclass(frozen=True)
class Task:
    name: str
    title: str
    subtitle: str
    argv: tuple
    preview: tuple = ()  # Onay penceresinde gösterilecek etkisiz deneme komutu
    needs: str = "apt-get"


TASKS = (
    Task("update", "Paket listesini yenile", "Depolardaki güncel sürümleri denetler",
         _APT + ("update",)),
    Task("upgrade", "Güncellemeleri kur", "Kurulu paketleri yükseltir, hiçbir paketi kaldırmaz",
         _APT + _KEEP_CONFIG + ("-y", "--with-new-pkgs", "upgrade"),
         ("apt-get", "-s", "--with-new-pkgs", "upgrade")),
    Task("autoremove", "Gereksiz paketleri kaldır", "Artık hiçbir paketin gerektirmediği paketler",
         _APT + ("-y", "autoremove"), ("apt-get", "-s", "autoremove")),
    Task("clean", "İndirilen paketleri temizle", "/var/cache/apt/archives klasörünü boşaltır",
         _APT + ("clean",)),
    Task("journal", "Eski günlükleri temizle", "14 günden eski sistem günlüklerini siler",
         ("pkexec", "/usr/bin/journalctl", "--vacuum-time=14d"), needs="journalctl"),
    Task("flatpak", "Kullanılmayan Flatpak çalışma ortamları", "Hiçbir uygulamanın kullanmadıkları",
         ("flatpak", "uninstall", "--unused", "-y"), needs="flatpak"),
)

PACKAGES = (
    ("plymouth", "Plymouth", "Açılış animasyonu için gerekir"),
    ("gnome-shell-extension-manager", "Eklenti Yöneticisi", "Eklentileri uygulama içinden arar ve kurar"),
    ("gnome-tweaks", "GNOME İnce Ayarlar", "Başlangıç uygulamaları gibi ek ayarlar"),
    ("gnome-shell-extension-dashtodock", "Dash to Dock", "Uygulama çubuğunu masaüstünde tutar"),
    ("gnome-shell-extension-appindicator", "AppIndicator", "Üst çubukta uygulama simgeleri"),
    ("papirus-icon-theme", "Papirus", "Geniş kapsamlı simge teması"),
    ("flatpak", "Flatpak", "Depo dışı uygulamalar için paket sistemi"),
    ("gnome-software-plugin-flatpak", "Yazılımlar için Flatpak", "Flatpak uygulamalarını mağazada gösterir"),
)


def available_tasks():
    return [task for task in TASKS if shutil.which(task.needs)]


def install_argv(package):
    if package not in {name for name, _, _ in PACKAGES}:
        raise ValueError(f"Listede olmayan paket: {package}")
    return _APT + _KEEP_CONFIG + ("-y", "install", package)


def _output(argv):
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60,
                              env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def parse_simulation(text):
    """apt-get -s çıktısından (kurulacaklar, kaldırılacaklar) listesini çıkarır."""
    installs, removals = [], []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) > 1 and parts[0] == "Inst":
            installs.append(parts[1])
        elif len(parts) > 1 and parts[0] in ("Remv", "Purg"):
            removals.append(parts[1])
    return installs, removals


def preview(task):
    """Görevin etkileyeceği paketler; hesaplanamazsa None."""
    text = _output(task.preview)
    return None if text is None else parse_simulation(text)


def parse_policy(text):
    """apt-cache policy çıktısından paket adı -> 'installed', 'available' ya da 'missing'."""
    states, name, installed = {}, None, False
    for line in text.splitlines():
        if line and not line[0].isspace():
            name = line.rstrip(":")
        elif line.strip().startswith("Installed:"):
            installed = not line.endswith("(none)")
        elif line.strip().startswith("Candidate:"):
            states[name] = ("installed" if installed
                            else "missing" if line.endswith("(none)") else "available")
    return states


def package_states():
    names = [name for name, _, _ in PACKAGES]
    found = parse_policy(_output(("apt-cache", "policy", *names)) or "")
    return {name: found.get(name, "missing") for name in names}


def thumbnail_dir():
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return Path(base) / "thumbnails"


def directory_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def clear_thumbnails():
    """Küçük resim önbelleğini siler, boşalan bayt sayısını döndürür."""
    path = thumbnail_dir()
    if path.is_symlink() or not path.is_dir():
        return 0
    before = directory_size(path)
    for child in path.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child, ignore_errors=True)
        else:
            child.unlink(missing_ok=True)
    return before - directory_size(path)
