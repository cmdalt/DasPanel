"""Katalogdaki her ayar türü için bir satır üretir."""

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from .. import components, settings, themes, userphoto

SETTLE = 250  # ms; basılı tutulan tuşun yineleme aralığından uzun

ACCENTS = {
    "blue": ("Mavi", "#3584e4"), "teal": ("Turkuaz", "#2190a4"),
    "green": ("Yeşil", "#3a944a"), "yellow": ("Sarı", "#c88800"),
    "orange": ("Turuncu", "#ed5b00"), "red": ("Kırmızı", "#e62d42"),
    "pink": ("Pembe", "#d56199"), "purple": ("Mor", "#9141ac"),
    "slate": ("Arduvaz", "#6f8396"),
}

CSS = """
.accent-dot { min-width: 22px; min-height: 22px; padding: 0; border-radius: 99px; }
.accent-dot:checked { outline: 2px solid currentColor; outline-offset: 2px; }
.log { padding: 12px; }
.cursor-shape { padding: 8px; }
""" + "".join(f".accent-{name} {{ background: {color}; }}\n"
              for name, (_, color) in ACCENTS.items())


def load_css():
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS.encode())
    Gtk.StyleContext.add_provider_for_display(
        Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def build(item):
    """Ayar bu sistemde yoksa None döner."""
    if not settings.has_key(item.schema, item.key):
        return None
    row = _BUILDERS[item.kind](item, settings.get_settings(item.schema))
    row.set_title(item.title)
    if item.subtitle:
        row.set_subtitle(item.subtitle)
    row.set_sensitive(settings.get_settings(item.schema).is_writable(item.key))
    return row


def _follow(widget, gsettings, key, refresh):
    """Ayar başka bir yerden değişince satırı günceller."""
    handler = gsettings.connect(f"changed::{key}", lambda *_: refresh())
    widget.connect("destroy", lambda *_: gsettings.disconnect(handler))
    refresh()


def _combo(gsettings, key, options, read, write):
    """options: (değer, etiket) listesi. Listede olmayan geçerli değer sona eklenir."""
    row = Adw.ComboRow()
    values = [value for value, _ in options]
    model = Gtk.StringList.new([label for _, label in options])
    row.set_model(model)
    updating = False

    def refresh():
        nonlocal updating
        current = read()
        if current not in values:
            values.append(current)
            model.append(str(current))
        updating = True
        row.set_selected(values.index(current))
        updating = False

    def selected(*_):
        index = row.get_selected()
        if not updating and index != Gtk.INVALID_LIST_POSITION and values[index] != read():
            write(values[index])

    _follow(row, gsettings, key, refresh)
    row.connect("notify::selected", selected)
    return row


def _switch(item, gsettings):
    row = Adw.SwitchRow()
    gsettings.bind(item.key, row, "active", Gio.SettingsBindFlags.DEFAULT)
    return row


def _choice(item, gsettings):
    allowed = settings.allowed_values(item.schema, item.key)
    options = [c for c in item.choices if allowed is None or c[0] in allowed]
    return _combo(gsettings, item.key, options,
                  lambda: gsettings.get_string(item.key),
                  lambda value: gsettings.set_string(item.key, value))


def _theme(item, gsettings):
    options = [(name, name) for name in themes.find(item.theme_kind)]
    return _combo(gsettings, item.key, options,
                  lambda: gsettings.get_string(item.key),
                  lambda value: gsettings.set_string(item.key, value))


def _caps(item, gsettings):
    return _combo(
        gsettings, item.key, list(settings.CAPS_CHOICES),
        lambda: settings.current_caps(gsettings.get_strv(item.key)),
        lambda value: gsettings.set_strv(
            item.key, settings.with_caps(gsettings.get_strv(item.key), value)))


def _xkb(item, gsettings):
    managed = {value for value, _ in item.choices if value} | set(item.replaces)

    def read():
        return settings.current_option(gsettings.get_strv(item.key), managed)

    row = _combo(
        gsettings, item.key, list(item.choices), read,
        lambda value: gsettings.set_strv(item.key, settings.with_option(
            gsettings.get_strv(item.key), managed, value)))
    if any(value in settings.LEFT_KEYS for value, _ in item.choices if value):
        # Alt başlık, tuşların şu anda ne yaptığını gösterir.
        _follow(row, gsettings, item.key,
                lambda: row.set_subtitle(settings.describe_left(read())))
    return row


def _spin(item, gsettings):
    kind = gsettings.get_value(item.key).get_type_string()

    def write(value):
        gsettings.set_value(item.key, GLib.Variant(kind, value if kind == "d" else int(value)))
    return _number(item, gsettings, lambda: gsettings.get_value(item.key).unpack(), write)


def _monitor_access(item, gsettings):
    """Her ekran için ayrı saklanan JSON ayarını tek değer gibi okur ve yazar."""
    def read():
        fallback = item.fallback
        if isinstance(fallback, str) and settings.has_key(item.schema, fallback):
            fallback = gsettings.get_value(fallback).unpack()
        return components.read_monitors(gsettings.get_string(item.key), fallback)

    def write(value):
        count = Gdk.Display.get_default().get_monitors().get_n_items()
        gsettings.set_string(item.key, components.write_monitors(
            gsettings.get_string(item.key), value, count))
    return read, write


def _monitor_choice(item, gsettings):
    return _combo(gsettings, item.key, list(item.choices), *_monitor_access(item, gsettings))


def _number(item, gsettings, read, write):
    """İlk değişiklik hemen, tuş basılı tutulurken gelenler durunca tek seferde yazılır.

    GNOME Shell bazı ayarlarda her değer için bütün masaüstünü yeniden biçimlendirir; art arda
    gelen değerler birikirse ekran kilitlenir.
    """
    low, high, step, digits = item.range
    row = Adw.SpinRow.new_with_range(low, high, step)
    row.set_digits(digits)
    updating = waiting = False  # waiting: satırdaki değer henüz yazılmadı
    timer = 0

    def refresh():
        nonlocal updating
        if waiting:
            return
        updating = True
        row.set_value(read())
        updating = False

    def current():
        return round(row.get_value(), digits) if digits else round(row.get_value())

    def save():
        nonlocal waiting
        value, waiting = current(), False
        if value != read():
            write(value)

    def settled():
        nonlocal timer
        timer = 0
        if waiting:
            save()
        return GLib.SOURCE_REMOVE

    def changed(*_):
        nonlocal timer, waiting
        if updating:
            return
        if timer:
            GLib.source_remove(timer)
            waiting = current() != read()
        else:
            save()
        timer = GLib.timeout_add(SETTLE, settled)

    def flush(*_):
        if timer:
            GLib.source_remove(timer)
            settled()

    _follow(row, gsettings, item.key, refresh)
    row.connect("notify::value", changed)
    row.connect("unmap", flush)
    return row


def _monitor_spin(item, gsettings):
    return _number(item, gsettings, *_monitor_access(item, gsettings))


def _app_gap(item, gsettings):
    """Kenar payını, simgelerin arasında görünen uzaklık olarak gösterir."""
    def padding():
        return gsettings.get_int("appicon-padding")

    row = _number(item, gsettings,
                  lambda: components.app_gap(gsettings.get_int(item.key), padding()),
                  lambda value: gsettings.set_int(
                      item.key, components.app_margin(value, padding())))

    def padding_changed():
        row.get_adjustment().set_lower(components.app_gap(0, padding()))
        row.set_value(components.app_gap(gsettings.get_int(item.key), padding()))

    _follow(row, gsettings, "appicon-padding", padding_changed)
    return row


def _order(item, gsettings):
    """Açılan satırda, yukarı ve aşağı oklarıyla sıralanan liste."""
    row = Adw.ExpanderRow()
    titles = dict(item.choices)
    rows = {}

    def order():
        return components.full_order(gsettings.get_strv(item.key), list(titles))

    def move(name, step):
        names = order()
        index = names.index(name)
        names.insert(index + step, names.pop(index))
        gsettings.set_strv(item.key, names)

    for name, title in item.choices:
        child = Adw.ActionRow(title=title)
        for icon, text, step in (("go-up-symbolic", "Yukarı taşı", -1),
                                 ("go-down-symbolic", "Aşağı taşı", 1)):
            button = Gtk.Button(icon_name=icon, tooltip_text=f"{title}: {text}",
                                valign=Gtk.Align.CENTER, css_classes=["flat"])
            button.connect("clicked", lambda *_, name=name, step=step: move(name, step))
            child.add_suffix(button)
            rows.setdefault(name, [child]).append(button)

    def refresh():
        names = order()
        for name in names:
            child, up, down = rows[name]
            if child.get_parent():
                row.remove(child)
            row.add_row(child)
            up.set_sensitive(name != names[0])
            down.set_sensitive(name != names[-1])

    _follow(row, gsettings, item.key, refresh)
    return row


def _font(item, gsettings):
    row = Adw.ActionRow()
    button = Gtk.FontDialogButton(dialog=Gtk.FontDialog(), valign=Gtk.Align.CENTER)
    row.add_suffix(button)

    def refresh():
        current = gsettings.get_string(item.key)
        desc = button.get_font_desc()
        if desc is None or desc.to_string() != current:
            button.set_font_desc(Pango.FontDescription.from_string(current))

    def chosen(*_):
        text = button.get_font_desc().to_string()
        old = Pango.FontDescription.from_string(gsettings.get_string(item.key))
        if text != old.to_string():
            gsettings.set_string(item.key, text)

    _follow(row, gsettings, item.key, refresh)
    button.connect("notify::font-desc", chosen)
    return row


def _accent(item, gsettings):
    row = Adw.ActionRow()
    box = Gtk.Box(spacing=8, valign=Gtk.Align.CENTER)
    row.add_suffix(box)
    buttons, first = {}, None
    for name in settings.allowed_values(item.schema, item.key):
        label = ACCENTS.get(name, (name, ""))[0]
        button = Gtk.ToggleButton(tooltip_text=label, css_classes=[
            "accent-dot", f"accent-{name}"], valign=Gtk.Align.CENTER)
        button.update_property([Gtk.AccessibleProperty.LABEL], [label])
        if first:
            button.set_group(first)
        first = first or button
        buttons[name] = button
        box.append(button)

    def refresh():
        buttons[gsettings.get_string(item.key)].set_active(True)

    def toggled(button, name):
        if button.get_active() and gsettings.get_string(item.key) != name:
            gsettings.set_string(item.key, name)

    _follow(row, gsettings, item.key, refresh)
    for name, button in buttons.items():
        button.connect("toggled", toggled, name)
    return row


def _buttons(item, gsettings):
    row = Adw.ExpanderRow()
    minimize = Adw.SwitchRow(title="Küçültme düğmesi")
    maximize = Adw.SwitchRow(title="Büyütme düğmesi")
    left = Adw.SwitchRow(title="Düğmeler solda")
    parts = (minimize, maximize, left)
    updating = False

    def refresh():
        nonlocal updating
        updating = True
        for part, value in zip(parts, settings.parse_button_layout(
                gsettings.get_string(item.key))):
            part.set_active(value)
        updating = False

    def changed(*_):
        if not updating:
            gsettings.set_string(item.key, settings.build_button_layout(
                *(part.get_active() for part in parts)))

    for part in parts:
        row.add_row(part)
    _follow(row, gsettings, item.key, refresh)
    for part in parts:
        part.connect("notify::active", changed)
    return row


def _image_dialog(title):
    images = Gtk.FileFilter(name="Resimler")
    images.add_mime_type("image/*")
    return Gtk.FileDialog(title=title, default_filter=images)


def _photo(item, gsettings):
    row = Adw.ActionRow()
    avatar = Adw.Avatar(size=48, margin_top=6, margin_bottom=6)
    remove = Gtk.Button(label="Kaldır", valign=Gtk.Align.CENTER, css_classes=["flat"])
    button = Gtk.Button(label="Seç…", valign=Gtk.Align.CENTER)
    row.add_prefix(avatar)
    row.add_suffix(remove)
    row.add_suffix(button)
    row.set_activatable_widget(button)

    def refresh():
        name = gsettings.get_string(item.key)
        file = userphoto.find(name)
        try:
            avatar.set_custom_image(Gdk.Texture.new_from_filename(str(file)) if file else None)
        except GLib.Error:
            avatar.set_custom_image(None)
        remove.set_visible(bool(name))
        row.set_subtitle("" if name else "Seçmezsen hesabının fotoğrafı kullanılır")

    def finished(dialog, result):
        try:
            file = dialog.open_finish(result)
        except GLib.Error:
            return  # Kullanıcı vazgeçti
        try:
            gsettings.set_string(item.key, userphoto.store(file.get_path() or ""))
        except ValueError as error:
            row.set_subtitle(str(error))

    _follow(row, gsettings, item.key, refresh)
    button.connect("clicked", lambda *_: _image_dialog("Fotoğraf seç").open(
        button.get_root(), None, finished))
    remove.connect("clicked", lambda *_: gsettings.reset(item.key))
    return row


def _wallpaper(item, gsettings):
    row = Adw.ActionRow(subtitle_lines=1)
    button = Gtk.Button(label="Seç…", valign=Gtk.Align.CENTER)
    row.add_suffix(button)
    row.set_activatable_widget(button)

    def refresh():
        uri = gsettings.get_string(item.key)
        file = Gio.File.new_for_uri(uri) if uri else None
        row.set_subtitle(GLib.markup_escape_text(file.get_basename() or uri)
                         if file else "Seçilmedi")

    def finished(dialog, result):
        try:
            file = dialog.open_finish(result)
        except GLib.Error:
            return  # Kullanıcı vazgeçti
        gsettings.set_string(item.key, file.get_uri())

    def choose(*_):
        _image_dialog(item.title).open(button.get_root(), None, finished)

    _follow(row, gsettings, item.key, refresh)
    button.connect("clicked", choose)
    return row


_BUILDERS = {
    "switch": _switch, "choice": _choice, "theme": _theme, "caps": _caps, "xkb": _xkb, "spin": _spin,
    "font": _font, "accent": _accent, "buttons": _buttons, "wallpaper": _wallpaper,
    "photo": _photo,
    "monitor-choice": _monitor_choice, "monitor-spin": _monitor_spin,
    "app-gap": _app_gap,
    "order": _order,
}
