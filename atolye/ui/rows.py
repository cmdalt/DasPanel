"""Katalogdaki her ayar türü için bir satır üretir."""

from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from .. import components, macos, menuicons, radio, settings, themes, userphoto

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
.menu-icon { background: #3a3a3c; color: #ffffff; border-radius: 8px; padding: 8px; }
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
    if item.key == "animate-appicon-hover":
        def ensure_plank(r, _p):
            if r.get_active() and gsettings.props.settings_schema.has_key(
                    "animate-appicon-hover-animation-type"):
                if gsettings.get_string("animate-appicon-hover-animation-type") == "SIMPLE":
                    gsettings.set_string("animate-appicon-hover-animation-type", "PLANK")
        row.connect("notify::active", ensure_plank)
    elif item.key == "intellihide":
        def ensure_dodge(r, _p):
            schema = gsettings.props.settings_schema
            if not r.get_active():
                return
            if schema.has_key("intellihide-hide-from-windows") and \
                    schema.has_key("intellihide-hide-from-monitor-windows"):
                if not gsettings.get_boolean("intellihide-hide-from-windows") and \
                        not gsettings.get_boolean("intellihide-hide-from-monitor-windows"):
                    gsettings.set_boolean("intellihide-hide-from-windows", True)
                    if schema.has_key("intellihide-behaviour"):
                        gsettings.set_string("intellihide-behaviour", "ALL_WINDOWS")
        row.connect("notify::active", ensure_dodge)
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


def _xkb_switch(item, gsettings):
    """Tek bir xkb seçeneğini açıp kapatır; açılınca çakışan seçenekleri kaldırır."""
    value = item.choices[0][0]
    managed = {value} | set(item.replaces)
    row = Adw.SwitchRow()

    def read():
        return value in gsettings.get_strv(item.key)

    def toggled(*_):
        if row.get_active() != read():
            gsettings.set_strv(item.key, settings.with_option(
                gsettings.get_strv(item.key), managed, value if row.get_active() else ""))

    _follow(row, gsettings, item.key, lambda: row.set_active(read()))
    row.connect("notify::active", toggled)
    return row


def _spin(item, gsettings):
    kind = gsettings.get_value(item.key).get_type_string()

    def write(value):
        if item.key == "trans-panel-opacity" and \
                gsettings.props.settings_schema.has_key("trans-use-custom-opacity") and \
                not gsettings.get_boolean("trans-use-custom-opacity"):
            gsettings.set_boolean("trans-use-custom-opacity", True)
        elif item.key == "bar-opacity" and \
                gsettings.props.settings_schema.has_key("custom-opacity") and \
                not gsettings.get_boolean("custom-opacity"):
            gsettings.set_boolean("custom-opacity", True)
        elif item.key == "timex-opacity" and int(value) < 100 and \
                gsettings.props.settings_schema.has_key("timex-transparent") and \
                not gsettings.get_boolean("timex-transparent"):
            gsettings.set_boolean("timex-transparent", True)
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


def _bar_items(item, gsettings):
    """Üst çubuğun öğeleri: bölüm seçimi ve bölüm içinde yukarı, aşağı sıralama."""
    row = Adw.ExpanderRow()
    rows = {}
    shown = []
    updating = False

    def layout():
        standard = [tuple(entry.split(":", 1)) for entry in
                    gsettings.get_default_value(item.key).unpack()]
        standard += [("left", app) for app, _ in gsettings.get_value("bar-apps").unpack()]
        return components.bar_layout(gsettings.get_strv(item.key), standard)

    def write(entries):
        gsettings.set_strv(item.key, [f"{area}:{name}" for area, name in entries])

    def move(name, step):
        entries = layout()
        index = next(i for i, entry in enumerate(entries) if entry[1] == name)
        entries.insert(index + step, entries.pop(index))
        write(entries)

    def toggled(button, name, area):
        entries = layout()
        if updating or not button.get_active() or (area, name) in entries:
            return
        # Yeni bölümün sonuna girer.
        write([entry for entry in entries if entry[1] != name] + [(area, name)])

    def build_row(name, title):
        child = Adw.ActionRow(use_markup=False)
        child.set_title(title)
        areas = {}
        box = Gtk.Box(valign=Gtk.Align.CENTER, css_classes=["linked"])
        for area, label in components.BAR_AREAS.items():
            button = Gtk.ToggleButton(label=label, tooltip_text=f"{title}: {label}")
            if areas:
                button.set_group(next(iter(areas.values())))
            button.connect("toggled", toggled, name, area)
            box.append(button)
            areas[area] = button
        child.add_suffix(box)
        arrows = []
        for icon, text, step in (("go-up-symbolic", "Yukarı taşı", -1),
                                 ("go-down-symbolic", "Aşağı taşı", 1)):
            button = Gtk.Button(icon_name=icon, tooltip_text=f"{title}: {text}",
                                valign=Gtk.Align.CENTER, css_classes=["flat"])
            button.connect("clicked", lambda *_, name=name, step=step: move(name, step))
            child.add_suffix(button)
            arrows.append(button)
        rows[name] = child, areas, arrows

    for name, title in item.choices:
        build_row(name, title)

    def refresh():
        nonlocal updating
        entries = layout()
        names = [name for _, name in entries]
        if names != shown:
            for name in shown:
                row.remove(rows[name][0])
            installed = None
            for name in names:
                if name not in rows:
                    installed = installed or _installed_apps()
                    build_row(name, _app_name(installed, name))
            for name in names:
                row.add_row(rows[name][0])
            shown[:] = names
        updating = True
        for index, (area, name) in enumerate(entries):
            _, areas, (up, down) = rows[name]
            areas[area].set_active(True)
            up.set_sensitive(index > 0 and entries[index - 1][0] == area)
            down.set_sensitive(index + 1 < len(entries) and entries[index + 1][0] == area)
        updating = False

    _follow(row, gsettings, item.key, refresh)
    _follow(row, gsettings, "bar-apps", refresh)
    return row


def _installed_apps():
    """Uygulama listesinde görünen programlar: {masaüstü dosyasının adı: Gio.AppInfo}"""
    return {app.get_id(): app for app in Gio.AppInfo.get_all()
            if app.get_id() and app.should_show()}


def _app_name(installed, name):
    return installed[name].get_display_name() if name in installed \
        else name.removesuffix(".desktop")


def _app_dialog(parent, apps, add):
    """Programlar arasında arama; seçilen programın adıyla add çağrılır."""
    search = Gtk.SearchEntry(placeholder_text="Program ara", margin_start=12, margin_end=12,
                             margin_bottom=6)
    listing = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, valign=Gtk.Align.START,
                          css_classes=["boxed-list"], margin_top=6, margin_bottom=18,
                          margin_start=12, margin_end=12)
    listing.set_placeholder(Gtk.Label(label="Program bulunamadı", margin_top=18, margin_bottom=18))
    names = {}
    for app in sorted(apps, key=lambda app: GLib.utf8_collate_key(app.get_display_name(), -1)):
        child = Adw.ActionRow(use_markup=False, activatable=True)
        child.set_title(app.get_display_name())
        child.add_prefix(Gtk.Image(gicon=app.get_icon(), pixel_size=32))
        names[child] = app.get_id()
        listing.append(child)
    listing.set_filter_func(
        lambda child: search.get_text().strip().casefold() in child.get_title().casefold())
    view = Adw.ToolbarView(content=Gtk.ScrolledWindow(
        child=listing, hscrollbar_policy=Gtk.PolicyType.NEVER))
    view.add_top_bar(Adw.HeaderBar())
    view.add_top_bar(search)
    dialog = Adw.Dialog(title="Program ekle", content_width=420, content_height=560, child=view)

    def activated(_listing, child):
        dialog.close()
        add(names[child])

    search.connect("search-changed", lambda *_: listing.invalidate_filter())
    listing.connect("row-activated", activated)
    dialog.set_focus(search)
    dialog.present(parent)
    return dialog


def _bar_apps(item, gsettings):
    """Üst çubuğa eklenen programlar: ekleme, simge seçme ve çıkarma."""
    row = Adw.ExpanderRow(expanded=True)
    add = Gtk.Button(label="Ekle…", valign=Gtk.Align.CENTER)
    row.add_suffix(add)
    built = []

    def read():
        return gsettings.get_value(item.key).unpack()

    def write(apps):
        gsettings.set_value(item.key, GLib.Variant("a(ss)", apps))

    def append(name):
        if name not in dict(read()):
            write(read() + [(name, "")])

    def set_icon(name, icon):
        write([(app, icon if app == name else old) for app, old in read()])

    def remove(name):
        write([entry for entry in read() if entry[0] != name])
        # Yeniden eklenirse eski yerine değil, sona girer.
        places = gsettings.get_strv("bar-items")
        kept = [entry for entry in places if entry.partition(":")[2] != name]
        if kept != places:
            gsettings.set_strv("bar-items", kept)

    def build_row(name, icon, installed):
        title = _app_name(installed, name)
        child = Adw.ActionRow(use_markup=False)
        child.set_title(title)
        if name not in installed:
            child.set_subtitle("Kurulu değil, çubukta görünmez")
        path = menuicons.chosen(icon)
        if path:
            preview = Gtk.Image(gicon=_file_icon(path), pixel_size=16, css_classes=["menu-icon"])
        elif name in installed and installed[name].get_icon():
            preview = Gtk.Image(gicon=installed[name].get_icon(), pixel_size=32)
        else:
            preview = Gtk.Image(icon_name="application-x-executable-symbolic", pixel_size=32)
        preview.set_valign(Gtk.Align.CENTER)
        child.add_prefix(preview)
        if icon:
            reset = Gtk.Button(label="Varsayılan", valign=Gtk.Align.CENTER, css_classes=["flat"],
                               tooltip_text=f"{title}: Programın kendi simgesi")
            reset.connect("clicked", lambda *_: set_icon(name, ""))
            child.add_suffix(reset)
        child.add_suffix(_icon_picker(
            title, lambda value: set_icon(name, value), child.set_subtitle))
        trash = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text=f"{title}: Çıkar",
                           valign=Gtk.Align.CENTER, css_classes=["flat"])
        trash.connect("clicked", lambda *_: remove(name))
        child.add_suffix(trash)
        return child

    def refresh():
        for child in built:
            row.remove(child)
        built.clear()
        apps = read()
        installed = _installed_apps() if apps else {}
        for name, icon in apps:
            built.append(build_row(name, icon, installed))
            row.add_row(built[-1])

    def choose(*_):
        present = dict(read())
        _app_dialog(row, [app for name, app in _installed_apps().items() if name not in present],
                    append)

    _follow(row, gsettings, item.key, refresh)
    add.connect("clicked", choose)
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


def _text(item, gsettings):
    """Yazılan metin, Enter ya da onay düğmesiyle kaydedilir."""
    row = Adw.EntryRow(show_apply_button=True)

    def refresh():
        current = gsettings.get_string(item.key)
        if row.get_text() != current:
            row.set_text(current)

    _follow(row, gsettings, item.key, refresh)
    row.connect("apply", lambda *_: gsettings.set_string(item.key, row.get_text().strip()))
    return row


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


def _widget_photo(item, gsettings):
    row = Adw.ActionRow()
    preview = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
    preview.set_size_request(64, 32)
    preview.set_valign(Gtk.Align.CENTER)
    fallback = Gtk.Image(icon_name="image-x-generic-symbolic", pixel_size=24)
    frame = Gtk.Frame(child=fallback, valign=Gtk.Align.CENTER,
                      margin_top=6, margin_bottom=6)
    remove = Gtk.Button(label="Kaldır", valign=Gtk.Align.CENTER, css_classes=["flat"])
    button = Gtk.Button(label="Seç…", valign=Gtk.Align.CENTER)
    row.add_prefix(frame)
    row.add_suffix(remove)
    row.add_suffix(button)
    row.set_activatable_widget(button)

    def refresh():
        name = gsettings.get_string(item.key)
        file = macos.find_widget_photo(name)
        if file:
            try:
                preview.set_paintable(Gdk.Texture.new_from_filename(str(file)))
                frame.set_child(preview)
            except GLib.Error:
                frame.set_child(fallback)
        else:
            frame.set_child(fallback)
        remove.set_visible(bool(name))
        row.set_subtitle("" if file else "Varsayılan manzara resmi gösteriliyor")

    def finished(dialog, result):
        try:
            file = dialog.open_finish(result)
        except GLib.Error:
            return
        try:
            gsettings.set_string(item.key, macos.store_widget_photo(file.get_path() or ""))
        except ValueError as error:
            row.set_subtitle(str(error))

    _follow(row, gsettings, item.key, refresh)
    button.connect("clicked", lambda *_: _image_dialog("Fotoğraf kartı resmi seç").open(
        button.get_root(), None, finished))
    remove.connect("clicked", lambda *_: gsettings.reset(item.key))
    return row


def _file_icon(path):
    return Gio.FileIcon.new(Gio.File.new_for_path(str(path)))


def _icon_picker(title, pick, failed):
    """Hazır simgeler açılır listede durur; altından kullanıcının SVG dosyası seçilir.

    pick hazır simgenin ya da saklanan dosyanın adıyla, failed hata iletisiyle çağrılır.
    """
    grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                       min_children_per_line=6, max_children_per_line=6)
    choose = Gtk.Button(label="SVG dosyası seç…")
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    box.append(grid)
    box.append(choose)
    popover = Gtk.Popover(child=box)
    button = Gtk.MenuButton(label="Değiştir", popover=popover, valign=Gtk.Align.CENTER)

    def finished(dialog, result):
        try:
            file = dialog.open_finish(result)
        except GLib.Error:
            return  # Kullanıcı vazgeçti
        try:
            pick(menuicons.store(file.get_path() or ""))
        except ValueError as error:
            failed(str(error))

    def open_file(*_):
        popover.popdown()
        svg = Gtk.FileFilter(name="SVG simgeleri")
        svg.add_mime_type("image/svg+xml")
        Gtk.FileDialog(title=f"{title} simgesi seç", default_filter=svg).open(
            button.get_root(), None, finished)

    def picked(_button, name):
        popover.popdown()
        pick(name)

    for name, label in menuicons.BUILTIN:
        icon = Gtk.Button(child=Gtk.Image(gicon=_file_icon(menuicons.builtin_path(name)),
                                          pixel_size=20),
                          tooltip_text=label, css_classes=["flat"])
        icon.connect("clicked", picked, name)
        grid.append(icon)
    choose.connect("clicked", open_file)
    return button


def _menu_icon(item, gsettings):
    row = Adw.ActionRow()
    preview = Gtk.Image(pixel_size=16, valign=Gtk.Align.CENTER, css_classes=["menu-icon"])

    def pick(name):
        if name == menuicons.DEFAULTS[item.key]:
            gsettings.reset(item.key)
        else:
            gsettings.set_string(item.key, name)

    button = _icon_picker(item.title, pick, row.set_subtitle)
    remove = Gtk.Button(label="Varsayılan", valign=Gtk.Align.CENTER, css_classes=["flat"])
    row.add_prefix(preview)
    row.add_suffix(remove)
    row.add_suffix(button)
    row.set_activatable_widget(button)

    def refresh():
        value = gsettings.get_string(item.key)
        path = menuicons.find(item.key, value)
        preview.set_visible(path is not None)
        if path:
            preview.set_from_gicon(_file_icon(path))
        remove.set_visible(bool(value))
        row.set_subtitle("Kendi SVG dosyan" if value.endswith(".svg")
                         else dict(menuicons.BUILTIN).get(value, "") if value
                         else menuicons.DEFAULT_TEXTS.get(item.key, "Varsayılan"))

    _follow(row, gsettings, item.key, refresh)
    remove.connect("clicked", lambda *_: gsettings.reset(item.key))
    return row


def _station_dialog(parent, station, save):
    """save(ad, adres) geçersiz değerde ValueError verir; iletisi pencerede gösterilir."""
    name = Adw.EntryRow(title="Ad", text=station[0] if station else "")
    url = Adw.EntryRow(title="Yayın adresi", text=station[1] if station else "",
                       input_purpose=Gtk.InputPurpose.URL)
    fields = Adw.PreferencesGroup()
    fields.add(name)
    fields.add(url)
    error = Gtk.Label(wrap=True, xalign=0, visible=False, css_classes=["error"])
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                  margin_top=12, margin_bottom=18, margin_start=18, margin_end=18)
    box.append(fields)
    box.append(error)
    cancel = Gtk.Button(label="Vazgeç")
    apply = Gtk.Button(label="Kaydet" if station else "Ekle", css_classes=["suggested-action"])
    header = Adw.HeaderBar(show_start_title_buttons=False, show_end_title_buttons=False)
    header.pack_start(cancel)
    header.pack_end(apply)
    view = Adw.ToolbarView(content=box)
    view.add_top_bar(header)
    dialog = Adw.Dialog(title="İstasyonu düzenle" if station else "İstasyon ekle",
                        content_width=460, child=view)

    def confirm(*_):
        try:
            save(name.get_text(), url.get_text())
        except ValueError as problem:
            error.set_label(str(problem))
            error.set_visible(True)
            return
        dialog.close()

    cancel.connect("clicked", lambda *_: dialog.close())
    apply.connect("clicked", confirm)
    name.connect("entry-activated", confirm)
    url.connect("entry-activated", confirm)
    dialog.present(parent)
    return dialog


def _stations(item, gsettings):
    """Radyo istasyonları: ekleme, düzenleme, sıralama ve silme."""
    row = Adw.ExpanderRow(expanded=True)
    add = Gtk.Button(label="Ekle…", valign=Gtk.Align.CENTER)
    row.add_suffix(add)
    built = []

    def read():
        return gsettings.get_value(item.key).unpack()

    def write(stations):
        gsettings.set_value(item.key, GLib.Variant("a(ss)", stations))

    def edit(index):
        def save(name, url):
            write(radio.with_station(read(), index, radio.clean_station(name, url)))
        _station_dialog(row, None if index is None else read()[index], save)

    def move_up(index):
        stations = read()
        stations.insert(index - 1, stations.pop(index))
        write(stations)

    def remove(index):
        stations = read()
        del stations[index]
        write(stations)

    def refresh():
        for child in built:
            row.remove(child)
        built.clear()
        stations = read()
        for index, (name, url) in enumerate(stations):
            # Metin sonradan atanır; kurucuda verilirse GTK, & işaretini biçimlendirme sanıp uyarır.
            child = Adw.ActionRow(use_markup=False, subtitle_lines=1)
            child.set_title(name)
            child.set_subtitle(url)
            for icon, text, action in (("go-up-symbolic", "Yukarı taşı", move_up),
                                       ("document-edit-symbolic", "Düzenle", edit),
                                       ("user-trash-symbolic", "Sil", remove)):
                button = Gtk.Button(icon_name=icon, tooltip_text=f"{name}: {text}",
                                    valign=Gtk.Align.CENTER, css_classes=["flat"])
                button.connect("clicked", lambda *_, action=action, index=index: action(index))
                if action is move_up:
                    button.set_sensitive(index > 0)
                child.add_suffix(button)
            row.add_row(child)
            built.append(child)
        row.set_subtitle(f"{len(stations)} / {radio.MAX_STATIONS}")
        add.set_sensitive(len(stations) < radio.MAX_STATIONS)

    _follow(row, gsettings, item.key, refresh)
    add.connect("clicked", lambda *_: edit(None))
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
    "switch": _switch, "choice": _choice, "theme": _theme, "caps": _caps, "xkb": _xkb,
    "xkb-switch": _xkb_switch, "spin": _spin,
    "font": _font, "accent": _accent, "buttons": _buttons, "wallpaper": _wallpaper,
    "text": _text, "photo": _photo, "widget-photo": _widget_photo,
    "menu-icon": _menu_icon,
    "monitor-choice": _monitor_choice, "monitor-spin": _monitor_spin,
    "app-gap": _app_gap,
    "bar-items": _bar_items, "bar-apps": _bar_apps, "stations": _stations,
}
