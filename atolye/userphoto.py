"""Panelde ve başlat menüsünde görünen kullanıcı fotoğrafı."""

import getpass
import hashlib
from pathlib import Path

from gi.repository import GdkPixbuf, GLib

from .design import data_home

SIDE = 256  # piksel; panelde en çok 96, iki kat ölçekte 192 gerekir
ACCOUNT = Path("/var/lib/AccountsService/icons")


def folder():
    return data_home() / "atolye" / "kullanici"


def find(name):
    """Gösterilecek dosya: seçilen fotoğraf, yoksa hesabın fotoğrafı, o da yoksa None."""
    chosen = folder() / Path(name).name if name else None
    if chosen and chosen.is_file():
        return chosen
    account = ACCOUNT / getpass.getuser()
    return account if account.is_file() else None


def store(source):
    """Resmi kare olarak kırpıp saklar ve dosya adını döndürür. Okunamazsa ValueError.

    Ad içerikten gelir: aynı adla değişen resmi GNOME Shell yeniden yüklemez.
    """
    try:
        image = GdkPixbuf.Pixbuf.new_from_file(str(source)).apply_embedded_orientation()
        width, height = image.get_width(), image.get_height()
        side = min(width, height)
        # Dik fotoğraflarda yüz çoğunlukla üst yarıdadır.
        square = image.new_subpixbuf((width - side) // 2, (height - side) // 3, side, side)
        square = square.scale_simple(SIDE, SIDE, GdkPixbuf.InterpType.HYPER)
        done, data = square.save_to_bufferv("png", [], [])
        if not done:
            raise ValueError("Fotoğraf kaydedilemedi.")
        name = hashlib.sha256(data).hexdigest()[:16] + ".png"
        folder().mkdir(parents=True, exist_ok=True)
        (folder() / name).write_bytes(data)
    except (GLib.Error, OSError) as error:
        raise ValueError("Bu dosya resim olarak açılamadı.") from error
    return name
