"""Sayfaların paylaştığı küçük yardımcılar."""

import threading

from gi.repository import Adw, GLib, Gtk


def in_thread(work, done):
    """work() sonucunu ana döngüde done(sonuç) olarak iletir."""
    def run():
        try:
            result = work()
        except Exception as error:  # Hata iş parçacığında kaybolmasın
            result = error
        GLib.idle_add(lambda: done(result) and False)
    threading.Thread(target=run, daemon=True).start()


def confirm(parent, heading, body, action, on_yes, destructive=False):
    dialog = Adw.AlertDialog(heading=heading, body=body)
    dialog.add_response("cancel", "Vazgeç")
    dialog.add_response("ok", action)
    dialog.set_response_appearance("ok", Adw.ResponseAppearance.DESTRUCTIVE if destructive
                                   else Adw.ResponseAppearance.SUGGESTED)
    dialog.set_default_response("cancel" if destructive else "ok")
    dialog.set_close_response("cancel")
    dialog.connect("response", lambda _d, answer: on_yes() if answer == "ok" else None)
    dialog.present(parent)


def action_button(label, clicked, *classes):
    button = Gtk.Button(label=label, valign=Gtk.Align.CENTER, css_classes=list(classes))
    button.connect("clicked", lambda *_: clicked())
    return button
