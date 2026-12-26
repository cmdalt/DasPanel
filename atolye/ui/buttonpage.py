"""Windows sayfası: pencere ayarları, ardından kapatma, küçültme ve büyütme düğmelerini tasarlama."""

from dataclasses import replace

from gi.repository import Adw, Gdk, GLib, Gtk

from .. import electron, settings, winbuttons
from .common import action_button, color_row, in_thread, spin_row

ICONS = {"close": "window-close-symbolic", "minimize": "window-minimize-symbolic",
         "maximize": "window-maximize-symbolic"}
BARS = (  # başlık, sınıf
    ("Açık pencere", "atolye-acik"),
    ("Koyu pencere", "atolye-koyu"),
    ("Arka plandaki pencere", "atolye-acik atolye-arkada"),
)
BAR_CSS = """
.atolye-bar { min-height: 44px; padding: 0 10px; border-radius: 10px; }
.atolye-acik { background: #ebebed; color: #2f2f33; }
.atolye-koyu { background: #2e2e32; color: #ffffff; }
.atolye-arkada > label { opacity: 0.5; }
"""


def _provider(priority):
    provider = Gtk.CssProvider()
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider, priority)
    return provider


def controls(design):
    """Gerçek pencereyle aynı CSS adlarını taşıyan, bir şey yapmayan düğmeler."""
    box = Gtk.Box(css_name="windowcontrols", valign=Gtk.Align.CENTER)
    for name in winbuttons.layout(design).replace(":", ",").split(","):
        if name in ICONS:
            box.append(Gtk.Button(child=Gtk.Image(icon_name=ICONS[name]), css_classes=[name],
                                  focusable=False, valign=Gtk.Align.CENTER))
    return box


class ButtonPage(Adw.PreferencesPage):
    def __init__(self, window, add_settings):
        """add_settings(sayfa), katalogdaki pencere ayarlarını sayfanın başına ekler."""
        super().__init__()
        add_settings(self)
        self.window = window
        self.design = winbuttons.load()
        self.gsettings = settings.get_settings("org.gnome.desktop.wm.preferences")
        self.pending = 0
        self.found = "Kurulu uygulamalar aranıyor…"
        # Kullanıcının gtk.css dosyasından sonra gelmeli ki önizleme ondan etkilenmesin.
        self.applied = _provider(Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
        self.preview = _provider(Gtk.STYLE_PROVIDER_PRIORITY_USER + 2)
        self._build_static()
        self.editor = []
        self._build_editor()
        self._render()
        self._refresh()
        in_thread(electron.find_apps, self._show_apps)

    def _build_static(self):
        view = Adw.PreferencesGroup(
            title="Pencere düğmeleri",
            description="Denemek için fareyi düğmelerin üzerine getirin.")
        self.bars = []
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for title, classes in BARS:
            bar = Gtk.CenterBox(css_classes=["atolye-bar", *classes.split()])
            bar.set_center_widget(Gtk.Label(label=title, css_classes=["heading"]))
            box.append(bar)
            self.bars.append(bar)
        view.add(box)
        self.add(view)

        actions = Adw.PreferencesGroup(
            description="GNOME ve öteki GTK uygulamalarında, LibreOffice'te görünür. Chrome ve "
                        "Chromium'da Ayarlar › Görünüm bölümünden GTK temasını seçin. Firefox "
                        "kendi düğmelerini çizer.")
        self.apply_row = Adw.ActionRow(title="Düğmeleri uygula")
        self.apply_button = action_button("Uygula", self._apply, "suggested-action")
        self.apply_row.add_suffix(self.apply_button)
        actions.add(self.apply_row)
        self.back = Adw.ActionRow(title="Önceki düğmelere dön",
                                  subtitle="Eski görünümü ve yerleşimi geri getirir")
        self.back.add_suffix(action_button("Geri al", self._restore))
        actions.add(self.back)
        self.add(actions)

        ready = Adw.PreferencesGroup(title="Hazır örnekler")
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                           min_children_per_line=2, max_children_per_line=3)
        self.presets = []
        css = BAR_CSS
        for index, (label, design) in enumerate(winbuttons.PRESETS):
            sample = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                             css_classes=[f"atolye-ornek-{index}"])
            buttons = controls(design)
            buttons.set_can_target(False)
            buttons.set_halign(Gtk.Align.CENTER)
            buttons.set_size_request(-1, 32)
            sample.append(buttons)
            sample.append(Gtk.Label(label=label, css_classes=["caption"]))
            button = Gtk.Button(child=sample, css_classes=["flat"])
            button.connect("clicked", lambda _b, i=index: self._use(i))
            flow.append(button)
            self.presets.append(button)
            css += winbuttons.css(design, 4, f".atolye-ornek-{index} > ", ".atolye-arkada")
        _provider(Gtk.STYLE_PROVIDER_PRIORITY_USER + 2).load_from_string(css)
        ready.add(flow)
        self.add(ready)

    def _build_editor(self):
        """Tasarım satırları. Hazır örnek seçilince yeniden kurulur."""
        for group in self.editor:
            self.remove(group)
        look = Adw.PreferencesGroup(title="Biçim")
        look.add(self._combo("Şekil", "shape", winbuttons.SHAPES))
        look.add(self._spin("Boyut", "size", 10, 32))
        look.add(self._spin("Aralık", "gap", 0, 24))
        self.icons = self._combo("Simgeler", "icons", winbuttons.ICONS)
        look.add(self.icons)
        shapes = self._combo("Simge şekli", "glyphs", winbuttons.GLYPHS)
        shapes.set_subtitle("Atölye şekilleri her bilgisayarda aynı görünür")
        look.add(shapes)
        self.border = self._switch("İnce kenar çizgisi", "", "border")
        look.add(self.border)
        look.add(self._switch("Arka planda gri", "Kullanılmayan pencerelerin düğmeleri solar",
                              "inactive"))
        colors = Adw.PreferencesGroup(title="Renkler")
        for title, field in (("Kapatma", "close"), ("Küçültme", "minimize"),
                             ("Büyütme", "maximize")):
            colors.add(color_row(title, getattr(self.design, field),
                                 lambda value, f=field: self._change(f, value)))
        place = Adw.PreferencesGroup(title="Yerleşim")
        place.add(self._switch("Düğmeler solda", "", "left"))
        place.add(self._switch("Küçültme düğmesi", "", "show_minimize"))
        place.add(self._switch("Büyütme düğmesi", "", "show_maximize"))
        self.electron = self._combo("Electron uygulamaları", "electron", winbuttons.ELECTRON)
        self.electron.set_subtitle(self.found)
        place.add(self.electron)
        if winbuttons.has_flatpak():
            place.add(self._switch(
                "Flatpak uygulamalarına da uygula",
                "GTK ayar klasörünüzü bu uygulamalara salt okunur açar", "flatpak"))
        self.editor = [look, colors, place]
        for group in self.editor:
            self.add(group)

    def _show_apps(self, apps):
        if isinstance(apps, Exception):
            apps = []
        ready = sorted({app.name for app in apps if app.supported})
        old = sorted({app.name for app in apps if not app.supported} - set(ready))
        lines = [", ".join(ready)] if ready else []
        if old:
            lines.append("Electron sürümü eski olduğu için değişmez: " + ", ".join(old))
        self.found = GLib.markup_escape_text("\n".join(lines) or "Kurulu uygulama bulunamadı")
        self.electron.set_subtitle(self.found)

    def _combo(self, title, field, options):
        names = [name for name, _ in options]
        row = Adw.ComboRow(title=title, model=Gtk.StringList.new([label for _, label in options]),
                           selected=names.index(getattr(self.design, field)))
        row.connect("notify::selected",
                    lambda r, _p: self._change(field, names[r.get_selected()]))
        return row

    def _spin(self, title, field, low, high):
        return spin_row(title, getattr(self.design, field), low, high, 1,
                        lambda value: self._change(field, value))

    def _switch(self, title, subtitle, field):
        row = Adw.SwitchRow(title=title, subtitle=subtitle, active=getattr(self.design, field))
        row.connect("notify::active", lambda r, _p: self._change(field, r.get_active()))
        return row

    def _use(self, index):
        self.design = winbuttons.preset(index, self.design)
        self._build_editor()
        self._render()

    def _change(self, field, value):
        if getattr(self.design, field) == value:
            return
        setattr(self.design, field, value)
        if self.pending:
            GLib.source_remove(self.pending)
        self.pending = GLib.timeout_add(60, self._render)

    def _render(self):
        self.pending = 0
        plain = self.design.shape == "plain"
        self.icons.set_sensitive(not plain)
        self.border.set_sensitive(not plain)
        self.preview.load_from_string(
            winbuttons.css(self.design, 4, ".atolye-bar > ", ".atolye-solgun"))
        for bar in self.bars:
            buttons = controls(self.design)
            if bar.has_css_class("atolye-arkada"):
                child = buttons.get_first_child()
                while child:
                    child.add_css_class("atolye-solgun")
                    child = child.get_next_sibling()
            bar.set_start_widget(buttons if self.design.left else None)
            bar.set_end_widget(None if self.design.left else buttons)
        return GLib.SOURCE_REMOVE

    def _refresh(self):
        ours = winbuttons.installed()
        self.apply_row.set_subtitle(
            "Şu anda Atölye düğmeleri kullanılıyor" if ours
            else "Açık uygulamalarda oturumu kapatıp açınca görünür")
        self.back.set_visible(ours)

    def _apply(self):
        design = replace(self.design)
        try:
            winbuttons.apply(design, self.gsettings)
        except OSError as error:
            self.window.toast(str(error))
            return
        self.applied.load_from_string(winbuttons.css(self.design, 4))
        self._refresh()
        self.apply_button.set_sensitive(False)

        def done(result):
            self.apply_button.set_sensitive(True)
            self.window.toast(str(result) if isinstance(result, Exception) else
                              "Uygulandı. Her yerde görmek için oturumu kapatıp açın")

        in_thread(lambda: winbuttons.apply_electron(design), done)

    def _restore(self):
        try:
            winbuttons.restore(self.gsettings)
        except OSError as error:
            self.window.toast(str(error))
            return
        self.applied.load_from_string("")
        self._refresh()
        self.window.toast("Geri alındı. Her yerde görmek için oturumu kapatıp açın")
