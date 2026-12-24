"""Yeni GNOME Shell eklentisi iskeleti oluşturur (GNOME 45 ve sonrası, ESM)."""

import json
import os
import re
import shutil
import tempfile
from pathlib import Path

UUID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*@[A-Za-z0-9][A-Za-z0-9._-]*")
TEMPLATES = (
    ("plain", "Boş eklenti"),
    ("indicator", "Üst çubuk simgesi"),
    ("quick-toggle", "Hızlı ayar düğmesi"),
)

_PLAIN = """\
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

export default class extends Extension {
    enable() {
        console.log(`${this.uuid} etkinleştirildi`);
    }

    // enable() içinde eklenen her şey burada kaldırılmalıdır.
    disable() {
        console.log(`${this.uuid} kapatıldı`);
    }
}
"""

_INDICATOR = """\
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';

export default class extends Extension {
    enable() {
        this._indicator = new PanelMenu.Button(0.0, this.metadata.name);
        this._indicator.add_child(new St.Icon({
            icon_name: 'face-smile-symbolic',
            style_class: 'system-status-icon',
        }));
        this._indicator.menu.addAction('Merhaba', () => {
            Main.notify(this.metadata.name, 'Eklenti çalışıyor');
        });
        Main.panel.addToStatusArea(this.uuid, this._indicator);
    }

    disable() {
        this._indicator?.destroy();
        this._indicator = null;
    }
}
"""

_TOGGLE = """\
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as QuickSettings from 'resource:///org/gnome/shell/ui/quickSettings.js';

export default class extends Extension {
    enable() {
        this._toggle = new QuickSettings.QuickToggle({
            title: this.metadata.name,
            iconName: 'face-smile-symbolic',
            toggleMode: true,
        });
        this._indicator = new QuickSettings.SystemIndicator();
        this._indicator.quickSettingsItems.push(this._toggle);
        Main.panel.statusArea.quickSettings.addExternalIndicator(this._indicator);
    }

    disable() {
        this._toggle?.destroy();
        this._toggle = null;
        this._indicator?.destroy();
        this._indicator = null;
    }
}
"""

_SOURCES = {"plain": _PLAIN, "indicator": _INDICATOR, "quick-toggle": _TOGGLE}


def extensions_dir():
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(base) / "gnome-shell" / "extensions"


def valid_uuid(uuid):
    return UUID.fullmatch(uuid) is not None


def create(name, uuid, description, template, shell_major, root=None):
    """Eklenti klasörünü oluşturur ve yolunu döndürür. Var olanın üzerine yazmaz."""
    name = name.strip()
    if not name:
        raise ValueError("Eklentiye bir ad verin.")
    if not valid_uuid(uuid):
        raise ValueError("Kimlik “ad@alan” biçiminde olmalı; harf, rakam, nokta, tire "
                         "ve alt çizgi kullanılabilir.")
    root = Path(root) if root else extensions_dir()
    target = root / uuid
    if target.exists():
        raise ValueError("Bu kimlikte bir eklenti zaten var.")
    metadata = {
        "uuid": uuid,
        "name": name,
        "description": description.strip() or name,
        "shell-version": [str(shell_major)],
    }
    root.mkdir(parents=True, exist_ok=True)
    # Yarım kalmış bir klasör bırakmamak için önce geçici klasöre yazılır.
    temporary = Path(tempfile.mkdtemp(prefix=".atolye-", dir=root))
    try:
        (temporary / "metadata.json").write_text(
            json.dumps(metadata, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        (temporary / "extension.js").write_text(_SOURCES[template], encoding="utf-8")
        temporary.chmod(0o755)
        temporary.rename(target)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return target
