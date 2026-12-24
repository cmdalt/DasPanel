"""Açılış sayfası: Plymouth animasyonu ve GRUB menüsü."""

import shutil
from pathlib import Path

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .. import boot, bootanim, maintenance
from .command import CommandDialog
from .common import action_button, confirm, in_thread

HELPER = ("pkexec", "/usr/libexec/atolye-boot")
WIDTH, HEIGHT, SCALE = 560, 315, 0.4375  # 1280x720 ekranın önizlemesi


class BootPage(Adw.PreferencesPage):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.design = bootanim.load()
        self.frames, self.logo, self.position = [], None, 0
        self.pending = self.timer = 0
        self._build_animation()
        self._build_grub()
        self._refresh()
        self._render()
        self.connect("map", lambda *_: self._play(True))
        self.connect("unmap", lambda *_: self._play(False))

    # Animasyon

    def _build_animation(self):
        view = Adw.PreferencesGroup(title="Açılış animasyonu",
                                    description="Bilgisayar açılırken ve kapanırken görünür.")
        self.picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, height_request=HEIGHT,
                                   css_classes=["card"], overflow=Gtk.Overflow.HIDDEN,
                                   alternative_text="Animasyon önizlemesi")
        view.add(self.picture)
        self.problem = Gtk.Label(wrap=True, margin_top=6, css_classes=["error"], visible=False)
        view.add(self.problem)
        self.add(view)

        group = Adw.PreferencesGroup()
        names = [name for name, _ in bootanim.STYLES]
        style = Adw.ComboRow(title="Stil", model=Gtk.StringList.new(
            [label for _, label in bootanim.STYLES]), selected=names.index(self.design.style))
        style.connect("notify::selected",
                      lambda row, _p: self._change("style", names[row.get_selected()]))
        group.add(style)
        self.gif = self._file_row("GIF dosyası", "gif", ("image/gif",))
        group.add(self.gif)
        self.logo_row = self._file_row("Logo", "logo", ("image/png", "image/jpeg", "image/svg+xml"))
        group.add(self.logo_row)
        self.logo_size = self._spin("Logo yüksekliği", "logo_size", 32, 480, 8)
        group.add(self.logo_size)
        group.add(self._spin("Animasyon boyutu", "size", 32, 600, 8))
        self.speed = self._spin("Bir turun süresi (saniye)", "seconds", 0.4, 6, 0.2, 1)
        group.add(self.speed)
        self.color = self._color_row("Animasyon rengi", "color")
        group.add(self.color)
        group.add(self._color_row("Arka plan rengi", "background"))
        self.add(group)

        actions = Adw.PreferencesGroup()
        self.install = Adw.ActionRow(title="Animasyonu uygula")
        self.install_button = action_button("Uygula", self._install, "suggested-action")
        self.install.add_suffix(self.install_button)
        actions.add(self.install)
        self.remove = Adw.ActionRow(title="Önceki animasyona dön",
                                    subtitle="Atölye'den önce kullanılan temayı geri getirir")
        self.remove.add_suffix(action_button("Geri al", lambda: self._ask(
            "Önceki animasyona dönülsün mü?", "Açılış dosyaları yenilenecek, bu biraz sürebilir.",
            "Geri al", "remove-theme")))
        actions.add(self.remove)
        self.add(actions)

    def _spin(self, title, field, low, high, step, digits=0):
        row = Adw.SpinRow.new_with_range(low, high, step)
        row.set_title(title)
        row.set_digits(digits)
        row.set_value(getattr(self.design, field))
        kind = float if digits else int
        row.connect("notify::value", lambda r, _p: self._change(field, kind(r.get_value())))
        return row

    def _color_row(self, title, field):
        rgba = Gdk.RGBA()
        rgba.red, rgba.green, rgba.blue = getattr(self.design, field)
        rgba.alpha = 1
        button = Gtk.ColorDialogButton(dialog=Gtk.ColorDialog(with_alpha=False), rgba=rgba,
                                       valign=Gtk.Align.CENTER)
        button.connect("notify::rgba", lambda b, _p: self._change(
            field, (b.get_rgba().red, b.get_rgba().green, b.get_rgba().blue)))
        row = Adw.ActionRow(title=title)
        row.add_suffix(button)
        return row

    def _file_row(self, title, field, types):
        row = Adw.ActionRow(title=title, use_markup=False, subtitle_lines=1)
        clear = Gtk.Button(icon_name="edit-clear-symbolic", tooltip_text="Kaldır",
                           valign=Gtk.Align.CENTER, css_classes=["flat"])

        def show():
            value = getattr(self.design, field)
            row.set_subtitle(Path(value).name if value else "Seçilmedi")
            clear.set_visible(bool(value))

        def picked(dialog, result):
            try:
                path = dialog.open_finish(result).get_path()
            except GLib.Error:
                return  # Kullanıcı vazgeçti
            if path is None:
                self.window.toast("Yalnızca yerel dosyalar açılabilir")
                return
            self._change(field, path)
            show()

        def choose():
            images = Gtk.FileFilter(name="Resimler")
            for kind in types:
                images.add_mime_type(kind)
            Gtk.FileDialog(title=title, default_filter=images).open(self.window, None, picked)

        clear.connect("clicked", lambda *_: (self._change(field, ""), show()))
        row.add_suffix(clear)
        row.add_suffix(action_button("Seç…", choose))
        show()
        return row

    def _change(self, field, value):
        if getattr(self.design, field) == value:
            return
        setattr(self.design, field, value)
        # Art arda gelen değişiklikler tek çizimde toplanır.
        if self.pending:
            GLib.source_remove(self.pending)
        self.pending = GLib.timeout_add(150, self._render)

    def _render(self):
        self.pending = 0
        custom = self.design.style == "gif"
        self.gif.set_visible(custom)
        self.color.set_visible(not custom)
        self.speed.set_visible(not custom)
        self.logo_size.set_visible(bool(self.design.logo))
        try:
            self.logo = bootanim.load_logo(self.design)
            self.frames = bootanim.render(self.design)
            message = ""
        except bootanim.DesignError as error:
            self.frames, message = [], str(error)
        self.problem.set_label(message)
        self.problem.set_visible(bool(message))
        self.install_button.set_sensitive(bool(self.frames) and self._has_plymouth())
        self._show_frame()
        return GLib.SOURCE_REMOVE

    def _show_frame(self):
        if not self.frames:
            self.picture.set_paintable(None)
            return
        self.position = (self.position + 1) % len(self.frames)
        surface = bootanim.compose(self.design, self.logo, self.frames[self.position],
                                   WIDTH, HEIGHT, SCALE)
        self.picture.set_paintable(Gdk.MemoryTexture.new(
            WIDTH, HEIGHT, Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
            GLib.Bytes.new(bytes(surface.get_data())), surface.get_stride()))

    def _play(self, on):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        if on:
            def tick():
                self._show_frame()
                return GLib.SOURCE_CONTINUE
            self.timer = GLib.timeout_add(1000 // bootanim.FPS, tick)

    @staticmethod
    def _has_plymouth():
        return bool(shutil.which("plymouth", path="/usr/bin:/bin"))

    def _install(self):
        def ready(result):
            self.install_button.set_sensitive(True)
            if isinstance(result, Exception):
                self.window.toast(str(result))
                return
            self._ask("Animasyon uygulansın mı?",
                      "Açılış dosyaları yenilenecek, bu biraz sürebilir. Bir adım başarısız "
                      "olursa önceki ayarlara dönülür.", "Uygula", "install-theme", str(result))
        try:
            bootanim.save(self.design)
        except OSError as error:
            self.window.toast(str(error))
        self.install_button.set_sensitive(False)
        in_thread(lambda: bootanim.export(self.design), ready)

    # GRUB

    def _build_grub(self):
        self.grub = Adw.PreferencesGroup(
            title="GRUB menüsü",
            description="Gizliyken bir açılış yarım kalırsa menü sonraki açılışta kendiliğinden "
                        "görünür.")
        self.wait = Adw.ComboRow(
            title="Esc için bekleme", subtitle="Bu sürede Esc'e bir kez basılırsa menü açılır",
            model=Gtk.StringList.new(["Yok (en hızlı)", "1 saniye", "2 saniye"]), selected=1)
        self.grub.add(self.wait)
        self.hide_row = Adw.ActionRow(title="Menüyü gizle")
        self.hide_button = action_button("Gizle", self._hide, "suggested-action")
        self.hide_row.add_suffix(self.hide_button)
        self.grub.add(self.hide_row)
        self.once_row = Adw.ActionRow(title="Bir sonraki açılışta menüyü göster",
                                      subtitle="Yalnızca bir kez")
        self.once_row.add_suffix(action_button("Ayarla", lambda: self._ask(
            "Menü bir kez gösterilsin mi?", "Sonraki açılışta GRUB menüsü 30 saniye görünür.",
            "Ayarla", "menu-once")))
        self.grub.add(self.once_row)
        self.show_row = Adw.ActionRow(title="Menüyü her zaman göster",
                                      subtitle="Önceki GRUB ayarlarına döner")
        self.show_row.add_suffix(action_button("Göster", lambda: self._ask(
            "GRUB menüsü yeniden gösterilsin mi?", "Önceki GRUB ayarlarına dönülecek.",
            "Göster", "show-grub")))
        self.grub.add(self.show_row)
        self.add(self.grub)

    def _hide(self):
        wait = self.wait.get_selected()
        body = ("Bilgisayar doğrudan Debian'ı başlatacak. Bir sorun olursa menü "
                "kendiliğinden geri gelir.")
        if boot.other_systems():
            body += ("\n\nBu bilgisayarda başka bir işletim sistemi de var. Ona geçmek için "
                     "menüyü Esc ile ya da “Bir sonraki açılışta menüyü göster” ile açmanız "
                     "gerekecek.")
        self._ask("GRUB menüsü gizlensin mi?", body, "Gizle", "hide-grub", str(wait))

    # Ortak

    def _refresh(self):
        plymouth, hidden = self._has_plymouth(), boot.grub_hidden()
        if plymouth:
            self.install.set_subtitle("Şu anda Atölye animasyonu kullanılıyor"
                                      if boot.theme_installed() else "Önceki tema saklanır")
        else:
            self.install.set_subtitle("Önce Bakım bölümünden Plymouth paketini kurun")
        self.install_button.set_sensitive(plymouth and bool(self.frames))
        self.remove.set_visible(boot.theme_installed())
        self.hide_row.set_subtitle("Menü şu anda gizli" if hidden else "Menü şu anda görünüyor")
        self.hide_button.set_label("Yeniden uygula" if hidden else "Gizle")
        self.once_row.set_visible(hidden)
        self.show_row.set_visible(hidden)
        self.grub.set_visible(boot.grub_available())

    def _ask(self, heading, body, action, *command):
        def run():
            CommandDialog(heading.rstrip("?"), HELPER + command,
                          lambda _ok: self._refresh()).present(self.window)
        confirm(self.window, heading, body, action, run)
