"""Panel ve Bulanıklık sayfalarının üst bölümü: bileşeni açma ve ayrı eklentiden devralma."""

from gi.repository import Adw, GLib

from .. import components, settings, shell
from .common import action_button, confirm

SHELL = "org.gnome.shell"
STEP, STEPS = 100, 40  # durum değişikliği en çok 4 saniye beklenir (ms, adet)


class ComponentPage(Adw.PreferencesPage):
    # GNOME Shell üst üste gelen açma ve kapama isteklerinden birini kaçırabiliyor.
    # Tüm sayfaların istekleri tek sıradan, her biri tamamlanınca yürür.
    queue = []

    def __init__(self, window, component):
        super().__init__()
        self.window, self.component = window, component
        self.status = components.Status(available=False)
        self.updating = False
        group = Adw.PreferencesGroup()
        self.toggle = Adw.SwitchRow(title=f"{component.title} kullan", use_markup=False,
                                    subtitle="GNOME Shell'e bağlanılıyor…", sensitive=False)
        self.toggle.connect("notify::active", self._toggled)
        group.add(self.toggle)
        self.all = Adw.ActionRow(title="Tüm ayarlar",
                                 subtitle="Bu sayfada olmayan seçenekler", sensitive=False)
        self.all.add_suffix(action_button("Aç", self._open_all))
        group.add(self.all)
        self.old = Adw.ActionRow(title=f"Ayrı {component.based_on} eklentisi hâlâ kurulu",
                                 subtitle="Artık gerekmiyor. Kaldırırsan ayarların silinmez.",
                                 visible=False)
        self.old.add_suffix(action_button("Kaldır", self._ask_remove))
        group.add(self.old)
        self.add(group)
        self.service = shell.ExtensionService(self._ready, self.reload)
        if settings.has_key(SHELL, "disable-user-extensions"):
            handler = settings.get_settings(SHELL).connect(
                "changed::disable-user-extensions", lambda *_: self.reload())
            self.connect("destroy", lambda *_: settings.get_settings(SHELL).disconnect(handler))

    def _ready(self, service, error):
        self.service = service
        if error:
            self.toggle.set_subtitle(error)
        else:
            self.reload()

    def reload(self):
        if self.service.proxy:
            self.service.call("ListExtensions", None, (), self._listed)

    def _listed(self, result, error):
        if any(step[0] is self for step in self.queue):
            return  # İşlem bitince yeniden okunur; anahtar arada geri dönmesin.
        if error:
            self.toggle.set_subtitle(error)
            return
        disabled = settings.has_key(SHELL, "disable-user-extensions") and \
            settings.get_settings(SHELL).get_boolean("disable-user-extensions")
        self.show_status(components.status(self.component, result[0], disabled))

    def show_status(self, status):
        self.status = status
        self.updating = True
        self.toggle.set_active(status.on)
        self.updating = False
        self.toggle.set_sensitive(status.available)
        self.toggle.set_subtitle(status.text or f"{self.component.based_on} temel alınmıştır")
        self.all.set_sensitive(status.on)
        self.old.set_visible(status.removable)

    def _toggled(self, *_):
        if self.updating:
            return
        if not self.toggle.get_active():
            steps = [("DisableExtension", self.component.uuid)]
        else:
            steps = [("EnableExtension", self.component.uuid)]
            if self.status.separate:
                steps.insert(0, ("DisableExtension", self.component.original))
        self._run(*steps)

    def _run(self, *steps):
        """(yöntem, kimlik) adımlarını sıraya koyar."""
        self.queue.extend((self, *step) for step in steps)
        if len(self.queue) == len(steps):
            self._next()

    def _next(self):
        if self.queue:
            page, method, uuid = self.queue[0]
            page._start(method, uuid)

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

    def _open_all(self):
        self.service.call("OpenExtensionPrefs", "(ssa{sv})", (self.component.uuid, "", {}),
                          lambda _result, error: error and self.window.toast(error))

    def _ask_remove(self):
        confirm(self.window, f"Ayrı {self.component.based_on} kaldırılsın mı?",
                f"Eklentinin dosyaları silinir. {self.component.title} aynı ayarlarla "
                "çalışmaya devam eder.", "Kaldır",
                lambda: self._run(("UninstallExtension", self.component.original)),
                destructive=True)
