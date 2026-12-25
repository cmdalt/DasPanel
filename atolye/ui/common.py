"""Sayfaların paylaştığı küçük yardımcılar."""

import threading

from gi.repository import Adw, Gdk, GLib, Gtk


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


def spin_row(title, value, low, high, step, changed, digits=0):
    row = Adw.SpinRow.new_with_range(low, high, step)
    row.set_title(title)
    row.set_digits(digits)
    row.set_value(value)
    kind = float if digits else int
    row.connect("notify::value", lambda r, _p: changed(kind(r.get_value())))
    return row


def _rgba(rgb):
    rgba = Gdk.RGBA()
    rgba.red, rgba.green, rgba.blue = rgb
    rgba.alpha = 1
    return rgba


def color_row(title, rgb, changed):
    button = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False), rgba=_rgba(rgb),
                                   valign=Gtk.Align.CENTER)
    button.connect("notify::rgba", lambda b, _p: changed(
        (b.get_rgba().red, b.get_rgba().green, b.get_rgba().blue)))
    row = Adw.ActionRow(title=title)
    row.add_suffix(button)
    row.set_color = lambda color: button.set_rgba(_rgba(color))
    return row
