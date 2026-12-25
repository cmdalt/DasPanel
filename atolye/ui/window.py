"""Ana pencere: solda bölümler, sağda seçilen sayfa."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from gi.repository import Adw, Gtk

from .. import VERSION, catalog, components, shell
from . import pages, rows
from .bootpage import BootPage
from .buttonpage import ButtonPage
from .componentpage import ComponentPage, ComponentSwitch
from .cursorpage import CursorPage


def installed_shell_major():
    """Çalışan Shell'e bağlanılamadığında kurulu sürümü kullanır."""
    if not shutil.which("gnome-shell"):
        return None
    try:
        done = subprocess.run(("gnome-shell", "--version"), capture_output=True,
                              text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return shell.parse_major(done.stdout)


def installed_version():
    """Diskteki sürüm. Atölye açıkken paket yenilenirse çalışan sürümden farklı olur."""
    try:
        text = (Path(__file__).resolve().parents[1] / "__init__.py").read_text(encoding="utf-8")
    except OSError:
        return VERSION  # paket şu anda yenileniyor ya da kaldırılmış
    match = re.search(r'^VERSION = "([^"]+)"', text, re.M)
    return match[1] if match else VERSION


def restart():
    """Yeni sürümü aynı sürecin yerine başlatır."""
    os.execv(sys.executable, (sys.executable, *sys.argv))


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Atölye", default_width=920, default_height=680,
                         width_request=360, height_request=360)
        self.stack = Gtk.Stack()
        self.toasts = Adw.ToastOverlay(child=self.stack)
        self.sidebar = Gtk.ListBox(css_classes=["navigation-sidebar"])
        self.names = []
        for page in catalog.PAGES:
            self._add(page.name, page.title, page.icon, self._catalog_page(page))
            if page.name == "appearance":
                self._add("cursor", "İmleç", "input-mouse-symbolic", CursorPage(self))
            if page.name == "windows":
                self._add("buttons", "Pencere düğmeleri", "window-close-symbolic",
                          ButtonPage(self))
        for page, component in zip(catalog.COMPONENT_PAGES, components.COMPONENTS):
            widget = ComponentPage(self, component)
            widget.set_layout_rows(self._add_groups(widget, page))
            self._add(page.name, page.title, page.icon, widget)
        self.extensions = pages.ExtensionsPage(self)
        self._add("extensions", "Eklentiler", "application-x-addon-symbolic", self.extensions)
        self._add("boot", "Açılış", "system-shutdown-symbolic", BootPage(self))
        self._add("maintenance", "Bakım", "software-update-available-symbolic",
                  pages.MaintenancePage(self))
        self._add("profiles", "Profiller", "document-save-symbolic", pages.ProfilesPage(self))
        self._add("developer", "Geliştirici", "utilities-terminal-symbolic", pages.DeveloperPage(
            self, lambda: self.extensions.service.shell_major() or installed_shell_major()))

        side = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=self.sidebar))
        header = Adw.HeaderBar()
        about = Gtk.Button(icon_name="help-about-symbolic", tooltip_text="Hakkında",
                           action_name="app.about")
        header.pack_end(about)
        side.add_top_bar(header)
        main = Adw.ToolbarView(content=self.toasts)
        main.add_top_bar(Adw.HeaderBar())
        self.updated = Adw.Banner(button_label="Yeniden başlat")
        self.updated.connect("button-clicked", lambda *_: restart())
        main.add_top_bar(self.updated)
        self.connect("notify::is-active", lambda *_: self.check_version())
        self.page = Adw.NavigationPage(child=main, title="Atölye")
        self.split = Adw.NavigationSplitView(
            sidebar=Adw.NavigationPage(child=side, title="Atölye"), content=self.page)
        self.set_content(self.split)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 600sp"))
        narrow.add_setter(self.split, "collapsed", True)
        self.add_breakpoint(narrow)

        self.sidebar.connect("row-selected", lambda _b, row: row and self._show(row))
        self.sidebar.connect("row-activated", lambda *_: self.split.set_show_content(True))
        self.sidebar.select_row(self.sidebar.get_row_at_index(0))

    def check_version(self):
        """Açık kalan eski sürüm yeni ayarları göstermez; yeniden başlatmayı önerir."""
        version = installed_version()
        self.updated.set_title(f"Atölye {version} kuruldu. Yeni ayarlar yeniden başlatınca görünür.")
        self.updated.set_revealed(version != VERSION)

    def _add(self, name, title, icon, widget):
        box = Gtk.Box(spacing=12, margin_top=10, margin_bottom=10, margin_start=4, margin_end=4)
        box.append(Gtk.Image(icon_name=icon))
        box.append(Gtk.Label(label=title, xalign=0))
        self.sidebar.append(box)
        self.stack.add_named(widget, name)
        self.names.append((name, title))

    def _show(self, row):
        name, title = self.names[row.get_index()]
        self.stack.set_visible_child_name(name)
        self.page.set_title(title)

    def show_page(self, name):
        index = [n for n, _ in self.names].index(name)
        self.sidebar.select_row(self.sidebar.get_row_at_index(index))

    def _catalog_page(self, page):
        widget = Adw.PreferencesPage()
        self._add_groups(widget, page)
        return widget

    def _add_groups(self, widget, page):
        """Panellerin birleşik ya da ayrı olmasına bağlı satırları döndürür: (düzen, satır)."""
        layout = []
        for group in page.groups:
            built = [(item, row) for item in group.items if (row := rows.build(item))]
            own = [row for item, row in built
                   if group.switch and item.schema == group.switch[0].schema]
            layout += [(item.panels, row) for item, row in built if item.panels]
            built = [row for _item, row in built]
            if group.switch:
                # Bileşenin kendi ayarları, o ya da aynı işi yapan ayrı eklenti açıkken geçerli.
                toggle = ComponentSwitch(self, *group.switch, lambda status, own=own: [
                    row.set_sensitive(status.on or status.separate) for row in own])
                built = [toggle.row, toggle.old, *built]
            if built:
                box = Adw.PreferencesGroup(title=group.title, description=group.description)
                for row in built:
                    box.add(row)
                widget.add(box)
                if group.items and all(item.panels == "merged" for item in group.items):
                    layout.append(("merged", box))
        return layout

    def toast(self, message):
        self.toasts.add_toast(Adw.Toast(title=message, use_markup=False))
