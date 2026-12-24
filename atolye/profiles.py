"""Ayar profilleri: dışa aktarma, içe aktarma, yedek ve sıfırlama."""

import json
import os
import time
from pathlib import Path

from gi.repository import Gio

from . import catalog, settings

FORMAT = 1


def backup_dir():
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(base) / "atolye" / "yedekler"


def snapshot():
    """Yönetilen anahtarların değerleri. None, anahtarın varsayılanda olduğunu gösterir."""
    values = {}
    for item in catalog.all_items():
        if settings.has_key(item.schema, item.key):
            value = settings.get_settings(item.schema).get_user_value(item.key)
            values[item.id] = None if value is None else value.print_(True)
    return {"format": FORMAT, "app": "atolye", "settings": values}


def save(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(snapshot(), indent=2, ensure_ascii=False) + "\n",
                         encoding="utf-8")
    temporary.replace(path)
    return path


def backup():
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
    path, number = backup_dir() / f"{stamp}.json", 1
    while path.exists():
        path, number = backup_dir() / f"{stamp}_{number}.json", number + 1
    return save(path)


def backups():
    return sorted(backup_dir().glob("*.json"), reverse=True)


def load(path):
    """Dosyayı okur ve biçimini denetler; geçersizse ValueError."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ValueError("Dosya okunamadı ya da geçerli bir JSON değil.") from error
    if not isinstance(data, dict) or data.get("app") != "atolye" \
            or not isinstance(data.get("settings"), dict):
        raise ValueError("Bu dosya bir Atölye profili değil.")
    if data.get("format") != FORMAT:
        raise ValueError("Bu profil desteklenmeyen bir sürümle oluşturulmuş.")
    return data["settings"]


def apply(values):
    """Profili uygular. (uygulanan sayısı, atlanan anahtarlar) döndürür.

    Yalnızca katalogdaki anahtarlar yazılır; dosya başka bir ayarı değiştiremez.
    """
    known = {item.id: item for item in catalog.all_items()}
    applied, skipped = 0, []
    for name, text in values.items():
        item = known.get(name)
        if item is None or not settings.has_key(item.schema, item.key):
            skipped.append(name)
        elif text is None:
            settings.get_settings(item.schema).reset(item.key)
            applied += 1
        else:
            try:
                variant = settings.parse_value(item.schema, item.key, str(text))
                ok = settings.set_value(item.schema, item.key, variant)
            except ValueError:
                ok = False
            if ok:
                applied += 1
            else:
                skipped.append(name)
    Gio.Settings.sync()
    return applied, skipped


def reset_all():
    return apply({item.id: None for item in catalog.all_items()
                  if settings.has_key(item.schema, item.key)})
