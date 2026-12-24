"""Kullanıcının tasarımlarını (dataclass) JSON dosyasında saklar."""

import json
import os
from dataclasses import asdict, fields
from pathlib import Path


def data_home():
    return Path(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"))


def read(design, name):
    """Dosyadaki geçerli alanları design'a yazar; bozuk alanlarda varsayılan kalır."""
    try:
        data = json.loads((data_home() / "atolye" / name).read_text(encoding="utf-8"))
        for field in fields(design):
            default, value = getattr(design, field.name), data.get(field.name)
            if isinstance(default, tuple):
                if isinstance(value, list) and len(value) == 3:
                    setattr(design, field.name, tuple(min(1.0, max(0.0, float(c))) for c in value))
            elif isinstance(default, (str, bool)):
                if isinstance(value, type(default)):
                    setattr(design, field.name, value)
            elif isinstance(value, (int, float)):
                setattr(design, field.name, type(default)(value))
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return design


def write(design, name):
    path = data_home() / "atolye" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(design), indent=2), encoding="utf-8")
