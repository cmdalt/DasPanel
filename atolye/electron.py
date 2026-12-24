"""Electron uygulamalarının (Claude, VS Code gibi) kendi çizdiği pencere düğmeleri.

Electron 44 ve sonrası bu düğmeleri gri bir daire ve GTK simge temasından aldığı simgeyle
çizer, stil dosyalarına bakmaz. Bu yüzden yalnızca bu uygulamalar, düğme simgeleri renkli olan
bir ek simge klasörüyle başlatılır. Klasör genele açılsaydı öteki uygulamaların sekme
kapatma düğmeleri de değişirdi.
"""

import mmap
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from . import themes
from .design import data_home

OLDEST = 44  # düğme simgelerini temadan alan ilk Electron sürümü
CIRCLE = 24  # Electron'un simgenin arkasına çizdiği gri dairenin çapı
MARK = "X-Atolye-Kopya=true"
SYSTEM = (Path("/usr/share/applications"), Path("/usr/local/share/applications"))


@dataclass
class App:
    file: Path  # kaynak .desktop dosyası
    name: str
    version: int  # Electron ana sürümü, bilinmiyorsa 0

    @property
    def supported(self):
        return self.version >= OLDEST


# Uygulamaları bulma

def _is_electron(folder):
    resources = folder / "resources"
    return (folder / "chrome_100_percent.pak").is_file() and any(
        (resources / name).exists() for name in ("app.asar", "app", "default_app.asar"))


def _version(folder):
    """Klasördeki en büyük çalıştırılabilir dosyanın içinden Electron sürümünü okur."""
    programs = [p for p in folder.iterdir()
                if p.is_file() and os.access(p, os.X_OK) and ".so" not in p.name]
    if not programs:
        return 0
    program = max(programs, key=lambda p: p.stat().st_size)
    try:
        with open(program, "rb") as file, \
                mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
            found = re.search(rb"Electron/(\d+)\.\d+\.\d+", data)
            return int(found.group(1)) if found else 0
    except (OSError, ValueError):
        return 0


def _entry(text):
    """[Desktop Entry] bölümündeki değerler."""
    values, inside = {}, False
    for line in text.splitlines():
        if line.startswith("["):
            inside = line.strip() == "[Desktop Entry]"
        elif inside and "=" in line:
            key, value = line.split("=", 1)
            values.setdefault(key.strip(), value.strip())
    return values


def _command(entry):
    """Exec satırındaki programın yolu; bizim ve env'in eklediği baş kısmı atlar."""
    try:
        words = shlex.split(entry.get("Exec", ""))
    except ValueError:
        return None
    while words and (Path(words[0]).name in ("env", launcher().name) or "=" in words[0]):
        words.pop(0)
    path = shutil.which(words[0]) if words else None
    return Path(path) if path else None


def _folder_of(command):
    """Programın Electron klasörü. Başlatıcı bir betikse içindeki yollara da bakar."""
    real = command.resolve()
    places = [real.parent, real.parent.parent]
    try:
        with open(real, "rb") as file:
            head = file.read(20000)
    except OSError:
        head = b""
    if head.startswith(b"#!"):
        for found in re.findall(rb"/(?:usr|opt)/[\w./+-]+", head):
            path = Path(found.decode())
            places += [path, path.parent]
    places += [base / command.name for base in map(Path, ("/usr/lib", "/usr/share", "/opt"))]
    return next((place for place in places if _is_electron(place)), None)


def _packaged():
    """Debian paketlerindeki Electron uygulamaları: .desktop yolu -> klasör."""
    def run(*command):
        try:
            return subprocess.run(command, capture_output=True, text=True, timeout=20,
                                  env={**os.environ, "LC_ALL": "C"}).stdout.splitlines()
        except (OSError, subprocess.TimeoutExpired):
            return []

    found = {}
    for line in run("dpkg-query", "-S", "*/chrome_100_percent.pak"):
        package, _, path = line.partition(": ")
        folder = Path(path).parent
        if _is_electron(folder):
            for name in run("dpkg-query", "-L", package):
                if name.endswith(".desktop"):
                    found[Path(name)] = folder
    return found


def find_apps():
    """Kurulu Electron uygulamaları. Kullanıcının kendi başlatıcısı sistemdekinden önce gelir."""
    packaged, versions, apps, seen = _packaged(), {}, [], set()
    for base in (user_folder(), *SYSTEM):
        for file in sorted(base.glob("*.desktop")):
            try:
                text = file.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if MARK in text or file.name in seen:
                continue
            seen.add(file.name)
            entry = _entry(text)
            command = _command(entry)
            folder = packaged.get(file) or (command and _folder_of(command))
            if folder:
                if folder not in versions:
                    versions[folder] = _version(folder)
                apps.append(App(file, entry.get("Name", file.stem), versions[folder]))
    return apps


# Başlatıcılar

def user_folder():
    return data_home() / "applications"


def _autostart():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return Path(base) / "autostart"


def _icons():
    return data_home() / "atolye" / "electron"


def launcher():
    # Kullanıcının klasöründe durur ki Atölye kaldırılsa da uygulamalar açılmaya devam etsin.
    return data_home() / "atolye" / "electron-baslat"


def _prefix():
    path = str(launcher())
    return f'"{path}" ' if re.search(r"[^\w./+-]", path) else f"{path} "


def _patched(text, copy, command=None):
    lines = []
    for line in text.splitlines():
        if line.startswith("Exec=") and not line.startswith("Exec=" + _prefix()):
            line = "Exec=" + _prefix() + line[len("Exec="):]
        elif line.startswith("DBusActivatable=") and copy:
            line = "DBusActivatable=false"
        lines.append(line)
        if line.strip() == "[Desktop Entry]" and copy:
            lines.append(MARK)
            if command and "TryExec=" not in text:
                # Uygulama kaldırılırsa kopya menüde kalmasın.
                lines.append(f"TryExec={command}")
    return "\n".join(lines) + "\n"


def _unpatch(folder):
    for file in folder.glob("*.desktop"):
        try:
            text = file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if MARK in text:
            file.unlink()
        elif "Exec=" + _prefix() in text:
            file.write_text(text.replace("Exec=" + _prefix(), "Exec="), encoding="utf-8")


# Simgeler

GLYPHS = {  # 10 birimlik kare, ortası (0, 0)
    "close": "M-4 -4 L4 4 M4 -4 L-4 4",
    "minimize": "M-4 0 L4 0",
    "maximize": "M-3.5 -3.5 H3.5 V3.5 H-3.5 Z",
    "restore": "M-4 -1.5 H1.5 V4 H-4 Z M-1.5 -4 H4 V1.5",
}


def _svg(name, design, color, edge, ink, cover):
    """GTK simgeyi tek renge boyamasın diye renkler !important ile verilir."""
    plain = design.shape == "plain"
    size = CIRCLE if cover or plain else min(CIRCLE, design.size)
    radius = {"rounded": size * 0.3, "square": 0}.get(design.shape, size / 2)
    height, line = size, 1 if design.border else 0
    if design.shape == "pill" and not cover:
        height = round(size / 1.8)
        radius = height / 2
    parts = []
    if not plain:
        style = (f"fill:{color} !important;stroke:{edge if line else 'none'} !important;"
                 f"stroke-width:{line}")
        parts.append(f'<rect x="{16 - size / 2 + line / 2:g}" y="{16 - height / 2 + line / 2:g}" '
                     f'width="{size - line:g}" height="{height - line:g}" '
                     f'rx="{max(0, radius - line / 2):g}" style="{style}"/>')
    # Electron fare üstündeyken ayrı simge istemez; bu yüzden "üzerindeyken" gizli sayılır.
    if plain or design.icons == "always":
        scale = (16 if plain else height * 0.62) / 10
        parts.append(f'<path transform="translate(16 16) scale({scale:g})" d="{GLYPHS[name]}" '
                     f'style="fill:none !important;stroke:{ink} !important;stroke-width:1.7"/>')
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="32" height="32">'
            + "".join(parts) + "</svg>\n")


def _index(theme):
    """Temanın kendi listesinin başına bizim klasörümüzü ekler; gerisi değişmez."""
    for base in themes.data_dirs():
        file = base / "icons" / theme / "index.theme"
        if file.is_file():
            text = file.read_text(encoding="utf-8", errors="replace")
            break
    else:
        return None
    text, count = re.subn(r"(?m)^Directories\s*=\s*", "Directories=atolye,atolye@2x,", text, count=1)
    if not count:
        return None
    # Threshold türü, simgenin 16 yerine kendi boyutunda çizilmesini sağlar.
    return text + "".join(f"\n[{name}]\nSize=32\nType=Threshold\nThreshold=30\nScale={scale}\n"
                          "Context=Actions\n" for name, scale in (("atolye", 1), ("atolye@2x", 2)))


def _write_icons(images):
    shutil.rmtree(_icons() / "icons", ignore_errors=True)
    for theme in {*themes.find("icons"), "Adwaita"}:
        text = _index(theme)
        if text is None:
            continue
        folder = _icons() / "icons" / theme
        for name in ("atolye", "atolye@2x"):
            (folder / name).mkdir(parents=True, exist_ok=True)
            for button, image in images.items():
                (folder / name / f"window-{button}-symbolic.svg").write_text(image)
        (folder / "index.theme").write_text(text, encoding="utf-8")


def apply(design, colors, cover):
    """colors: düğme -> (renk, kenar, simge rengi). Uygulanan uygulamaları döndürür."""
    colors = {**colors, "restore": colors["maximize"]}
    _write_icons({name: _svg(name, design, *values, cover) for name, values in colors.items()})
    script = launcher()
    script.write_text(
        "#!/bin/sh\n# Atölye: Electron uygulamalarını renkli pencere düğmeleriyle başlatır.\n"
        f"XDG_DATA_DIRS={shlex.quote(str(_icons()))}:"
        '"${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"\nexport XDG_DATA_DIRS\nexec "$@"\n',
        encoding="utf-8")
    script.chmod(0o755)
    _unpatch(user_folder())
    _unpatch(_autostart())
    apps = [app for app in find_apps() if app.supported]
    user_folder().mkdir(parents=True, exist_ok=True)
    for app in apps:
        text = app.file.read_text(encoding="utf-8")
        copy = app.file.parent != user_folder()
        (user_folder() / app.file.name).write_text(
            _patched(text, copy, _command(_entry(text))), encoding="utf-8")
    # Oturumla açılan kopya eski düğmelerle başlayıp yenisinin yerini almasın.
    for file in _autostart().glob("*.desktop"):
        try:
            text = file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        command = _command(_entry(text))
        folder = command and _folder_of(command)
        if folder and not file.is_symlink() and _version(folder) >= OLDEST:
            file.write_text(_patched(text, False), encoding="utf-8")
    return apps


def restore():
    """Başlatıcıları eski haline getirir. Açık uygulamalar için simgeler yerinde kalır."""
    _unpatch(user_folder())
    _unpatch(_autostart())
