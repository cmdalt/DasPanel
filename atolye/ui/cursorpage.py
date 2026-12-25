"""İmleç sayfası: şekil, renk ve boyut seçimi."""

from dataclasses import replace

import cairo
from gi.repository import Adw, Gdk, GLib, Gtk

from .. import cursor, gemset, settings
from .common import action_button, color_row, in_thread, spin_row

SET = (  # Kristal setin tamamını gösteren resimdeki sıra
    "default", "progress", "alias", "dnd-no-drop", "context-menu", "copy", "help", "right_ptr",
    "wait", "pointer", "grab", "grabbing", "no-drop", "not-allowed", "color-picker", "pencil",
    "move", "all-scroll", "ew-resize", "ns-resize", "nesw-resize", "nwse-resize", "col-resize",
    "row-resize", "n-resize", "s-resize", "e-resize", "w-resize", "ne-resize", "nw-resize",
    "se-resize", "sw-resize", "text", "vertical-text", "crosshair", "cell", "up-arrow",
    "zoom-in", "zoom-out")
SET_COLUMNS, SET_SIDE = 8, 96
SAMPLES = ("default", "pointer", "text", "grab", "wait")
SIDE, GAP = 128, 36  # önizleme çizimindeki imleç boyu ve aralık; ekranda yarısı görünür


def _texture(surface):
    return Gdk.MemoryTexture.new(
        surface.get_width(), surface.get_height(), Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
        GLib.Bytes.new(bytes(surface.get_data())), surface.get_stride())


class CursorPage(Adw.PreferencesPage):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.design = cursor.load()
        self.gsettings = settings.get_settings("org.gnome.desktop.interface")
        self.pending = 0
        self.own_look = None  # Kristal sete geçmeden önceki renk ve kenar
        self._build()
        self._render()
        self._refresh()
        self.gsettings.connect("changed::cursor-theme", lambda *_: self._refresh())

    def _build(self):
        view = Adw.PreferencesGroup(
            title="Fare imleci",
            description="Gerçek boyutunu görmek için fareyi aşağıdaki resmin üzerine getirin.")
        self.picture = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, height_request=164,
                                   css_classes=["card"], overflow=Gtk.Overflow.HIDDEN,
                                   alternative_text="İmleç önizlemesi")
        view.add(self.picture)
        self.add(view)

        shapes = Adw.PreferencesGroup(title="Şekil")
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                           min_children_per_line=2, max_children_per_line=4)
        self.shapes = {}
        first = None
        for name, label in cursor.SHAPES:
            image = Gtk.Image(pixel_size=48)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            box.append(image)
            box.append(Gtk.Label(label=label, css_classes=["caption"]))
            button = Gtk.ToggleButton(child=box, active=name == self.design.shape,
                                      css_classes=["flat", "cursor-shape"])
            button.set_group(first)
            first = first or button
            button.connect("toggled", lambda b, n=name: b.get_active() and self._choose(n))
            flow.append(button)
            self.shapes[name] = (button, image)
        shapes.add(flow)
        self.add(shapes)

        self.set_group = Adw.PreferencesGroup(title="Setteki imleçler")
        self.set_picture = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, height_request=330,
                                       css_classes=["card"], overflow=Gtk.Overflow.HIDDEN,
                                       alternative_text="Kristal setteki tüm imleçler")
        self.set_group.add(self.set_picture)
        self.add(self.set_group)

        look = Adw.PreferencesGroup(title="Görünüm")
        look.add(self._spin("Boyut", "size", cursor.MIN_SIZE, cursor.MAX_SIZE, 4))
        self.color = self._color("Renk", "color")
        self.outline = self._color("Kenar rengi", "outline")
        self.width = self._spin("Kenar kalınlığı", "outline_width", 0, 3, 0.1, 1)
        for row in (self.color, self.outline, self.width):
            look.add(row)
        self.roundness = self._spin("Köşe yuvarlaklığı (%)", "roundness", 0, 100, 10)
        look.add(self.roundness)
        look.add(self._switch("Kabartma", "Kenarlara 3B görünüm verir", "relief"))
        look.add(self._switch("Gölge", "", "shadow"))
        self.add(look)

        actions = Adw.PreferencesGroup()
        self.apply_row = Adw.ActionRow(title="İmleci uygula")
        self.apply_button = action_button("Uygula", self._apply, "suggested-action")
        self.apply_row.add_suffix(self.apply_button)
        actions.add(self.apply_row)
        self.back = Adw.ActionRow(title="Önceki imlece dön",
                                  subtitle="Atölye'den önceki temayı ve boyutu geri getirir")
        self.back.add_suffix(action_button("Geri al", lambda: cursor.restore(self.gsettings)))
        actions.add(self.back)
        self.add(actions)

    def _spin(self, title, field, low, high, step, digits=0):
        return spin_row(title, getattr(self.design, field), low, high, step,
                        lambda value: self._change(field, value), digits)

    def _color(self, title, field):
        return color_row(title, getattr(self.design, field),
                         lambda value: self._change(field, value))

    def _switch(self, title, subtitle, field):
        row = Adw.SwitchRow(title=title, subtitle=subtitle, active=getattr(self.design, field))
        row.connect("notify::active", lambda r, _p: self._change(field, r.get_active()))
        return row

    def _choose(self, shape):
        """Kristal set kendi renkleriyle gelir; başka şekle dönünce önceki renkler geri gelir."""
        before = self.design.shape
        if shape == before:
            return
        self._change("shape", shape)
        if shape == "gem":
            self.own_look = {field: getattr(self.design, field) for field in gemset.LOOK}
            self._show_look(gemset.LOOK)
        elif before == "gem":
            plain = cursor.Design()
            self._show_look(self.own_look or
                            {field: getattr(plain, field) for field in gemset.LOOK})

    def _show_look(self, look):
        self.color.set_color(look["color"])
        self.outline.set_color(look["outline"])
        self.width.set_value(look["outline_width"])

    def _change(self, field, value):
        if getattr(self.design, field) == value:
            return
        setattr(self.design, field, value)
        # Art arda gelen değişiklikler tek çizimde toplanır.
        if self.pending:
            GLib.source_remove(self.pending)
        self.pending = GLib.timeout_add(80, self._render)

    def _render(self):
        self.pending = 0
        self.roundness.set_sensitive(self.design.shape not in ("dot", "ring"))
        for name, (_button, image) in self.shapes.items():
            look = gemset.LOOK if name == "gem" != self.design.shape else {}
            image.set_from_paintable(_texture(
                cursor.draw(replace(self.design, shape=name, **look), "default", 96)[0]))
        # Aynı imleçler açık ve koyu zeminde alt alta görünür.
        width, height = len(SAMPLES) * (SIDE + GAP) + GAP, SIDE + GAP
        sheet = cairo.ImageSurface(cairo.FORMAT_ARGB32, width * 2, height * 2)
        ctx = cairo.Context(sheet)
        for row, shade in enumerate((0.96, 0.16)):
            ctx.set_source_rgb(shade, shade, shade)
            ctx.rectangle(0, row * height, width * 2, height)
            ctx.fill()
            for column, name in enumerate(SAMPLES):
                image, _spot = cursor.draw(self.design, name, SIDE, 0.1)
                ctx.set_source_surface(image, width / 2 + GAP + column * (SIDE + GAP),
                                       row * height + GAP / 2)
                ctx.paint()
        self.picture.set_paintable(_texture(sheet))
        self.set_group.set_visible(self.design.shape == "gem")
        if self.design.shape == "gem":
            self.set_picture.set_paintable(_texture(self._set_sheet()))
        image, spot = cursor.draw(self.design, "default", self.design.size)
        self.picture.set_cursor(Gdk.Cursor.new_from_texture(_texture(image), *spot, None))
        return GLib.SOURCE_REMOVE

    def _set_sheet(self):
        cell = SET_SIDE + GAP
        rows = -(-len(SET) // SET_COLUMNS)
        sheet = cairo.ImageSurface(cairo.FORMAT_ARGB32, SET_COLUMNS * cell, rows * cell)
        ctx = cairo.Context(sheet)
        ctx.set_source_rgb(0.96, 0.96, 0.96)
        ctx.paint()
        for index, name in enumerate(SET):
            image, _spot = cursor.draw(self.design, name, SET_SIDE, 0.1)
            ctx.set_source_surface(image, index % SET_COLUMNS * cell + GAP / 2,
                                   index // SET_COLUMNS * cell + GAP / 2)
            ctx.paint()
        return sheet

    def _refresh(self):
        ours = cursor.active(self.gsettings)
        self.apply_row.set_subtitle("Şu anda Atölye imleci kullanılıyor" if ours
                                    else "Önceki imleciniz saklanır")
        self.back.set_visible(ours)

    def _apply(self):
        design = replace(self.design)
        theme = cursor.next_theme(self.gsettings)

        def work():
            cursor.save(design)
            return cursor.export(design, theme)

        def done(result):
            self.apply_button.set_sensitive(True)
            if isinstance(result, Exception):
                self.window.toast(str(result))
                return
            cursor.activate(self.gsettings, theme, design.size)
            self.window.toast("İmleç uygulandı")

        self.apply_button.set_sensitive(False)
        in_thread(work, done)
