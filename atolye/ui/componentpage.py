"""Atölye bileşenlerini açan satır; Panel ve Bulanıklık sayfalarının üst bölümü."""

from gi.repository import Adw, Gdk, GLib

from .. import components, macos, profiles, settings, shell
from .common import action_button, confirm

SHELL = "org.gnome.shell"
MERGED = "atolye-merged"
STEP, STEPS = 100, 40  # durum değişikliği en çok 4 saniye beklenir (ms, adet)


class ComponentSwitch:
    """Bileşeni açar. Aynı işi yapan ayrı eklenti çalışıyorsa önce onu kapatır."""

    # GNOME Shell üst üste gelen açma ve kapama isteklerinden birini kaçırabiliyor.
    # Tüm satırların istekleri tek sıradan, her biri tamamlanınca yürür.
    queue = []

    def __init__(self, window, component, title, subtitle, on_status=None):
        self.row = Adw.SwitchRow(title=title, use_markup=False, sensitive=False,
                                 subtitle="GNOME Shell'e bağlanılıyor…")
        self.window, self.component = window, component
        self.idle_subtitle, self.on_status = subtitle, on_status
        self.status = components.Status(available=False)
        self.old = Adw.ActionRow(title=f"Ayrı {component.based_on} eklentisi hâlâ kurulu",
                                 subtitle="Artık gerekmiyor. Kaldırırsan ayarların silinmez.",
                                 visible=False)
        self.old.add_suffix(action_button("Kaldır", self._ask_remove))
        self.updating = False
        self.row.connect("notify::active", self._toggled)
        self.service = shell.ExtensionService(self._ready, self.reload)
        if settings.has_key(SHELL, "disable-user-extensions"):
            handler = settings.get_settings(SHELL).connect(
                "changed::disable-user-extensions", lambda *_: self.reload())
            self.row.connect(
                "destroy", lambda *_: settings.get_settings(SHELL).disconnect(handler))

    def _ready(self, service, error):
        self.service = service
        if error:
            self.row.set_subtitle(error)
        else:
            self.reload()

    def reload(self):
        if self.service.proxy:
            self.service.call("ListExtensions", None, (), self._listed)

    def _listed(self, result, error):
        if any(step[0] is self for step in self.queue):
            return  # İşlem bitince yeniden okunur; anahtar arada geri dönmesin.
        if error:
            self.row.set_subtitle(error)
            return
        disabled = settings.has_key(SHELL, "disable-user-extensions") and \
            settings.get_settings(SHELL).get_boolean("disable-user-extensions")
        self._apply(components.status(self.component, result[0], disabled))

    def _apply(self, status):
        self.status = status
        self.updating = True
        self.row.set_active(status.on)
        self.updating = False
        self.row.set_sensitive(status.available)
        self.row.set_subtitle(status.text or self.idle_subtitle)
        self.old.set_visible(status.removable)
        if self.on_status:
            self.on_status(status)

    def _toggled(self, *_):
        if self.updating:
            return
        if not self.row.get_active():
            steps = [("DisableExtension", self.component.uuid)]
        else:
            steps = [("EnableExtension", self.component.uuid)]
            if self.status.separate:
                steps.insert(0, ("DisableExtension", self.component.original))
        self.run(*steps)

    def run(self, *steps):
        """(yöntem, kimlik) adımlarını sıraya koyar."""
        self.queue.extend((self, *step) for step in steps)
        if len(self.queue) == len(steps):
            self._next()

    def _next(self):
        if self.queue:
            switch, method, uuid = self.queue[0]
            switch._start(method, uuid)

    def _start(self, method, uuid):
        def done(result, error):
            if error or not result[0]:
                self.window.toast(error or "GNOME Shell bu işlemi yapmadı")
                self.queue[:] = [step for step in self.queue if step[0] is not self]
                self.reload()
                self._next()
            else:
                self._settle(method == "EnableExtension", uuid, STEPS)
        self.service.call(method, "(s)", (uuid,), done)

    def _settle(self, enabling, uuid, left):
        """Eklenti istenen duruma gelince sıradaki adıma geçer."""
        def listed(result, _error):
            state = int(result[0].get(uuid, {}).get("state", 0)) if result else 0
            reached = state in (components.ACTIVE, components.ERROR) if enabling \
                else state in (0, 2, 3, 4, 6)
            if reached or left == 0:
                self.queue.pop(0)
                self.reload()
                self._next()
            else:
                GLib.timeout_add(STEP, lambda: self._settle(enabling, uuid, left - 1) and False)
        self.service.call("ListExtensions", None, (), listed)

    def _ask_remove(self):
        confirm(self.window, f"Ayrı {self.component.based_on} kaldırılsın mı?",
                f"Eklentinin dosyaları silinir. {self.component.title} aynı ayarlarla "
                "çalışmaya devam eder.", "Kaldır",
                lambda: self.run(("UninstallExtension", self.component.original)),
                destructive=True)


class ComponentPage(Adw.PreferencesPage):
    def __init__(self, window, component):
        super().__init__()
        self.window, self.component = window, component
        self.layout_rows = []
        # Panel kapalıyken öteki ayarlar işe yaramaz; bu bölümü pencere Görünüm'ün başına koyar.
        self.intro = group = Adw.PreferencesGroup()
        self.toggle = ComponentSwitch(window, component, f"{component.title} kullan",
                                      f"{component.based_on} temel alınmıştır", self._changed)
        group.add(self.toggle.row)
        self.preset = Adw.ActionRow(
            title="macOS masaüstü düzeni",
            subtitle="Üst çubuk, cam Dock, araç takımları ve sol pencere düğmelerini uygular")
        self.preset.add_suffix(action_button("Uygula", self._apply_macos, "suggested-action"))
        group.add(self.preset)
        group.add(self.toggle.old)
        self.all = Adw.ActionRow(title="Gelişmiş panel ayarları",
                                 subtitle="Dash to Panel'in tüm ayrıntılı seçenekleri",
                                 sensitive=False)
        self.all.add_suffix(action_button("Aç", self._open_all))

    def add_footer(self):
        footer = Adw.PreferencesGroup()
        footer.add(self.all)
        self.add(footer)

    def _apply_macos(self):
        try:
            profiles.backup()
        except (OSError, ValueError) as error:
            self.window.toast(str(error))
            return
        display = Gdk.Display.get_default()
        count = display.get_monitors().get_n_items() if display else 1
        try:
            macos.apply_preset(count)
        except OSError as error:
            self.window.toast(str(error))
            return
        if self.toggle.service.proxy:
            steps = []
            for comp in (components.PANEL, components.MAC, components.TOPBAR, components.START):
                steps.append(("EnableExtension", comp.uuid))
            self.toggle.run(*steps)
        self.window.toast("macOS düzeni uygulandı. Önceki ayarlar yedeklendi.")

    def _changed(self, status):
        self.all.set_sensitive(status.on)
        self._sync_layout()

    def set_layout_rows(self, rows):
        """Panellerin birleşik ya da ayrı oluşuna göre işe yaramayan satırlar gizlenir."""
        self.layout_rows = rows
        if rows:
            gsettings = settings.get_settings(components.PANEL.schema)
            handler = gsettings.connect(f"changed::{MERGED}", lambda *_: self._sync_layout())
            self.connect("destroy", lambda *_: gsettings.disconnect(handler))
            self._sync_layout()

    def _sync_layout(self):
        if self.layout_rows:
            merged = self.toggle.status.on and \
                settings.get_settings(components.PANEL.schema).get_boolean(MERGED)
            for panels, row in self.layout_rows:
                row.set_visible(merged == (panels == "merged"))

    def _open_all(self):
        self.toggle.service.call(
            "OpenExtensionPrefs", "(ssa{sv})", (self.component.uuid, "", {}),
            lambda _result, error: error and self.window.toast(error))
