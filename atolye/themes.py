"""Kurulu GTK, simge ve imleç temalarını bulur."""

import os
from pathlib import Path


def data_dirs():
    home = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    system = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    return [Path(home)] + [Path(p) for p in system.split(":") if p]


def _children(path):
    try:
        return [p for p in path.iterdir() if p.is_dir()]
    except OSError:
        return []


def _is_icon_theme(path):
    # Yalnızca imleç içeren temalarda Directories satırı bulunmaz.
    try:
        text = (path / "index.theme").read_text(errors="replace")
    except OSError:
        return False
    return any(line.startswith("Directories=") and line.strip() != "Directories="
               for line in text.splitlines()) and "Hidden=true" not in text


def find(kind, bases=None):
    bases = data_dirs() if bases is None else [Path(b) for b in bases]
    home = Path.home()
    if kind == "gtk":
        roots = [b / "themes" for b in bases] + [home / ".themes"]
        found = {p.name for r in roots for p in _children(r) if (p / "gtk-3.0").is_dir()}
        # GTK 3 bu temaları kitaplığın içinde taşır.
        found |= {"Adwaita", "Adwaita-dark", "HighContrast", "HighContrastInverse"}
    else:
        roots = [b / "icons" for b in bases] + [home / ".icons"]
        test = ((lambda p: (p / "cursors").is_dir()) if kind == "cursors" else _is_icon_theme)
        found = {p.name for r in roots for p in _children(r) if test(p)}
        found -= {"hicolor", "default"}
    return sorted(found, key=str.casefold)
