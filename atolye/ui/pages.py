"""Katalog dışındaki sayfalar: eklentiler, bakım, profiller, geliştirici."""

import shlex
import shutil
import threading

from gi.repository import Adw, Gio, GLib, Gtk

from .. import maintenance, profiles, scaffold, settings, shell
from .command import CommandDialog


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


def text_row(title, subtitle=""):
    """Başlık ve alt başlıktaki metni olduğu gibi gösterir (işaretleme yorumlanmaz)."""
    return Adw.ActionRow(use_markup=False, title=title, subtitle=subtitle)


def size_text(size):
    return GLib.format_size(size)


class ExtensionsPage(Adw.PreferencesPage):
    def __init__(self, window):
        super().__init__()
        self.window = window
        self.groups = []
        self.rows = {}
        self.top = Adw.PreferencesGroup()
        self.status = text_row("GNOME Shell'e bağlanılıyor…")
        self.top.add(self.status)
        self.add(self.top)
        self.service = shell.ExtensionService(self._ready, self.reload)

    def _ready(self, service, error):
        self.service = service
        if error:
            self.status.set_title("Eklentiler okunamadı")
            self.status.set_subtitle(error)
            return
        self.top.remove(self.status)
        self.master = Adw.SwitchRow(title="Eklentileri kullan",
                                    subtitle="Kapatınca tüm kullanıcı eklentileri durur")
        if self._bind_master():
            self.top.add(self.master)
        find = Adw.ActionRow(title="Yeni eklenti bul",
                             subtitle="Eklenti Yöneticisi ya da extensions.gnome.org")
        find.add_suffix(action_button("Aç", self._open_store))
        self.top.add(find)
        self.reload()

    def _bind_master(self):
        if not settings.has_key("org.gnome.shell", "disable-user-extensions"):
            return False
        settings.get_settings("org.gnome.shell").bind(
            "disable-user-extensions", self.master, "active",
            Gio.SettingsBindFlags.INVERT_BOOLEAN)
        return True

    def _open_store(self):
        app = Gio.DesktopAppInfo.new("com.mattjakeman.ExtensionManager.desktop") \
            if shutil.which("extension-manager") else None
        if app:
            app.launch([], None)
        else:
            Gtk.UriLauncher.new("https://extensions.gnome.org/").launch(self.window, None, None)

    def reload(self):
        self.service.call("ListExtensions", None, (), self._listed)

    def _listed(self, result, error):
        if error:
            self.window.toast(f"Eklentiler okunamadı: {error}")
            return
        for group in self.groups:
            self.remove(group)
        self.groups = []
        items = sorted(result[0].values(), key=lambda e: str(e.get("name", "")).casefold())
        for title, user in (("Kullanıcı eklentileri", True), ("Sistem eklentileri", False)):
            chosen = [e for e in items if (e.get("type") == shell.TYPE_USER) == user]
            if chosen or user:
                group = Adw.PreferencesGroup(title=title)
                for info in chosen:
                    group.add(self._row(info, user))
                if not chosen:
                    group.add(text_row("Kurulu eklenti yok"))
                self.add(group)
                self.groups.append(group)

    def _row(self, info, user):
        uuid, state = info["uuid"], int(info.get("state", 0))
        subtitle = uuid
        if state in (shell.ERROR, shell.OUT_OF_DATE):
            subtitle = f"{shell.STATES[state]}. {info.get('error', '')}".strip()
        row = text_row(str(info.get("name", uuid)), subtitle)
        row.set_tooltip_text(str(info.get("description", "")))
        if info.get("hasPrefs"):
            button = Gtk.Button(icon_name="emblem-system-symbolic", tooltip_text="Eklenti ayarları",
                                valign=Gtk.Align.CENTER, css_classes=["flat"])
            button.connect("clicked", lambda *_: self.service.call(
                "OpenExtensionPrefs", "(ssa{sv})", (uuid, "", {}), self._report))
            row.add_suffix(button)
        if user:
            button = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Kaldır",
                                valign=Gtk.Align.CENTER, css_classes=["flat"])
            button.connect("clicked", lambda *_: confirm(
                self.window, "Eklenti kaldırılsın mı?",
                f"{info.get('name', uuid)} ve dosyaları silinecek.", "Kaldır",
                lambda: self.service.call("UninstallExtension", "(s)", (uuid,), self._changed),
                destructive=True))
            row.add_suffix(button)
        toggle = Gtk.Switch(active=state == shell.ACTIVE, valign=Gtk.Align.CENTER,
                            sensitive=state != shell.OUT_OF_DATE)
        toggle.connect("notify::active", lambda s, _p: self.service.call(
            "EnableExtension" if s.get_active() else "DisableExtension",
            "(s)", (uuid,), self._changed))
        row.add_suffix(toggle)
        return row

    def _report(self, _result, error):
        if error:
            self.window.toast(error)

    def _changed(self, result, error):
        if error or not result[0]:
            self.window.toast(error or "GNOME Shell bu işlemi yapmadı")
        self.reload()


class MaintenancePage(Adw.PreferencesPage):
    def __init__(self, window):
        super().__init__()
        self.window = window
        group = Adw.PreferencesGroup(
            title="Bakım", description="Yönetici yetkisi gereken işlemler parola sorar.")
        for task in maintenance.available_tasks():
            row = Adw.ActionRow(title=task.title, subtitle=task.subtitle)
            row.add_suffix(action_button("Çalıştır", lambda t=task: self._ask(t)))
            group.add(row)
        self.thumbnails = Adw.ActionRow(title="Küçük resim önbelleğini temizle")
        self.thumbnails.add_suffix(action_button("Temizle", self._clear_thumbnails))
        group.add(self.thumbnails)
        self.add(group)
        self._measure()
        self.package_rows = {}
        if shutil.which("apt-cache"):
            packages = Adw.PreferencesGroup(title="Önerilen paketler",
                                            description="Debian depolarından kurulur.")
            for name, title, subtitle in maintenance.PACKAGES:
                row = Adw.ActionRow(title=title, subtitle=subtitle)
                button = action_button("Kur", lambda n=name, t=title: self._install(n, t))
                button.set_sensitive(False)
                row.add_suffix(button)
                packages.add(row)
                self.package_rows[name] = button
            self.add(packages)
            self._refresh_packages()

    def _measure(self):
        in_thread(lambda: maintenance.directory_size(maintenance.thumbnail_dir()),
                  lambda size: self.thumbnails.set_subtitle(size_text(size)))

    def _clear_thumbnails(self):
        def done(freed):
            if isinstance(freed, Exception):
                self.window.toast(f"Temizlenemedi: {freed}")
            else:
                self.window.toast(f"{size_text(freed)} boşaltıldı")
            self._measure()
        in_thread(maintenance.clear_thumbnails, done)

    def _run(self, title, argv):
        CommandDialog(title, argv, lambda _ok: self._refresh_packages()).present(self.window)

    def _ask(self, task):
        if not task.preview:
            confirm(self.window, task.title, f"Çalışacak komut:\n{shlex.join(task.argv)}",
                    "Çalıştır", lambda: self._run(task.title, task.argv))
            return

        def previewed(result):
            if result is None or isinstance(result, Exception):
                body = "Etkilenecek paketler hesaplanamadı."
            elif not any(result):
                self.window.toast("Yapılacak bir şey yok")
                return
            else:
                body = "\n\n".join(
                    f"{label} ({len(names)}): " + ", ".join(names[:25])
                    + (" …" if len(names) > 25 else "")
                    for label, names in zip(("Kurulacak", "Kaldırılacak"), result) if names)
            confirm(self.window, task.title, body, "Çalıştır",
                    lambda: self._run(task.title, task.argv),
                    destructive=task.name == "autoremove")
        in_thread(lambda: maintenance.preview(task), previewed)

    def _install(self, name, title):
        argv = maintenance.install_argv(name)
        confirm(self.window, f"{title} kurulsun mu?", f"Çalışacak komut:\n{shlex.join(argv)}",
                "Kur", lambda: self._run(title, argv))

    def _refresh_packages(self):
        if not self.package_rows:
            return
        labels = {"installed": "Kurulu", "available": "Kur", "missing": "Depoda yok"}

        def done(states):
            if isinstance(states, Exception):
                return
            for name, state in states.items():
                self.package_rows[name].set_label(labels[state])
                self.package_rows[name].set_sensitive(state == "available")
        in_thread(maintenance.package_states, done)


class ProfilesPage(Adw.PreferencesPage):
    def __init__(self, window):
        super().__init__()
        self.window = window
        group = Adw.PreferencesGroup(
            title="Profil", description="Bu uygulamadaki tüm ayarları tek dosyada taşır. "
                                        "Eklentiler ve paketler dahil değildir.")
        for title, subtitle, label, clicked in (
                ("Dışa aktar", "Ayarları bir dosyaya kaydeder", "Kaydet…", self._export),
                ("İçe aktar", "Önce mevcut ayarların yedeği alınır", "Aç…", self._import),
                ("Yedek al", "Şu anki ayarları listeye ekler", "Yedekle", self._backup)):
            row = Adw.ActionRow(title=title, subtitle=subtitle)
            row.add_suffix(action_button(label, clicked))
            group.add(row)
        reset = Adw.ActionRow(title="Varsayılanlara dön",
                              subtitle="Önce mevcut ayarların yedeği alınır")
        reset.add_suffix(action_button("Sıfırla", self._reset, "destructive-action"))
        group.add(reset)
        self.add(group)
        self.list = None
        self._refresh()

    def _refresh(self):
        if self.list:
            self.remove(self.list)
        self.list = Adw.PreferencesGroup(title="Yedekler")
        files = profiles.backups()
        for path in files[:20]:
            date, _, clock = path.stem.partition("_")
            row = text_row(f"{date} {clock[:8].replace('-', ':')}")
            row.add_suffix(action_button("Geri yükle", lambda p=path: self._ask_apply(p)))
            self.list.add(row)
        if not files:
            self.list.add(text_row("Henüz yedek yok"))
        self.add(self.list)

    def _guard(self, work):
        try:
            return work()
        except (OSError, ValueError) as error:
            self.window.toast(str(error))
            return None

    def _export(self):
        def finished(dialog, result):
            try:
                path = dialog.save_finish(result).get_path()
            except GLib.Error:
                return
            if path is None:
                self.window.toast("Yalnızca yerel klasörlere kaydedilebilir")
            elif self._guard(lambda: profiles.save(path)):
                self.window.toast("Profil kaydedildi")
        Gtk.FileDialog(title="Profili kaydet", initial_name="atolye-profili.json").save(
            self.window, None, finished)

    def _import(self):
        def finished(dialog, result):
            try:
                path = dialog.open_finish(result).get_path()
            except GLib.Error:
                return
            if path is None:
                self.window.toast("Yalnızca yerel dosyalar açılabilir")
            else:
                self._ask_apply(path)
        Gtk.FileDialog(title="Profil aç").open(self.window, None, finished)

    def _backup(self):
        if self._guard(profiles.backup):
            self.window.toast("Yedek alındı")
            self._refresh()

    def _ask_apply(self, path):
        values = self._guard(lambda: profiles.load(path))
        if values is not None:
            confirm(self.window, "Ayarlar uygulansın mı?",
                    f"{len(values)} ayar değişebilir. Önce mevcut ayarlar yedeklenir.",
                    "Uygula", lambda: self._apply(lambda: profiles.apply(values)))

    def _reset(self):
        confirm(self.window, "Varsayılanlara dönülsün mü?",
                "Bu uygulamadaki tüm ayarlar GNOME varsayılanına döner. "
                "Önce mevcut ayarlar yedeklenir.",
                "Sıfırla", lambda: self._apply(profiles.reset_all), destructive=True)

    def _apply(self, work):
        # Yedek alınamazsa hiçbir ayar değiştirilmez.
        if self._guard(profiles.backup) is None:
            return
        applied, skipped = work()
        message = f"{applied} ayar uygulandı"
        if skipped:
            message += f", {len(skipped)} ayar bu sistemde geçersiz olduğu için atlandı"
        self.window.toast(message)
        self._refresh()


class DeveloperPage(Adw.PreferencesPage):
    def __init__(self, window, shell_major):
        super().__init__()
        self.window = window
        self.shell_major = shell_major
        group = Adw.PreferencesGroup(title="Yeni eklenti",
                                     description="Çalışmaya hazır bir GNOME Shell eklentisi oluşturur.")
        self.name = Adw.EntryRow(title="Ad")
        self.uuid = Adw.EntryRow(title="Kimlik (ad@alan)")
        self.about = Adw.EntryRow(title="Açıklama")
        self.template = Adw.ComboRow(title="Şablon", model=Gtk.StringList.new(
            [label for _, label in scaffold.TEMPLATES]))
        for row in (self.name, self.uuid, self.about, self.template):
            group.add(row)
        create = Adw.ActionRow(title="Eklentiyi oluştur",
                               subtitle="~/.local/share/gnome-shell/extensions")
        create.add_suffix(action_button("Oluştur", self._create, "suggested-action"))
        group.add(create)
        self.add(group)

        tools = Adw.PreferencesGroup(title="Deneme ve hata ayıklama")
        for title, subtitle, label, clicked in (
                ("Deneme oturumu", "Pencere içinde ayrı bir GNOME Shell açar", "Başlat", self._nested),
                ("Eklenti klasörü", "Dosyalar uygulamasında açar", "Aç", self._folder),
                ("Son GNOME Shell günlükleri", "Bu açılıştaki son 200 satır", "Göster", self._logs)):
            row = Adw.ActionRow(title=title, subtitle=subtitle)
            row.add_suffix(action_button(label, clicked))
            tools.add(row)
        self.add(tools)

    def _create(self):
        major = self.shell_major()
        if major is None:
            self.window.toast("GNOME Shell sürümü bulunamadı")
            return
        template = scaffold.TEMPLATES[self.template.get_selected()][0]
        try:
            path = scaffold.create(self.name.get_text(), self.uuid.get_text().strip(),
                                   self.about.get_text(), template, major)
        except (OSError, ValueError) as error:
            self.window.toast(str(error))
            return
        dialog = Adw.AlertDialog(
            heading="Eklenti oluşturuldu",
            body=f"{path}\n\nGNOME Shell yeni eklentiyi oturumu kapatıp açınca ya da "
                 "deneme oturumunda görür.")
        dialog.add_response("close", "Kapat")
        dialog.add_response("open", "Klasörü aç")
        dialog.connect("response", lambda _d, answer: self._open(path) if answer == "open" else None)
        dialog.present(self.window)

    def _open(self, path):
        Gtk.FileLauncher.new(Gio.File.new_for_path(str(path))).launch(self.window, None, None)

    def _folder(self):
        path = scaffold.extensions_dir()
        path.mkdir(parents=True, exist_ok=True)
        self._open(path)

    def _nested(self):
        argv = shell.nested_argv(self.shell_major())
        missing = next((name for name in argv[:2] if not shutil.which(name)), None)
        if missing:
            self.window.toast(f"{missing} bulunamadı")
            return
        try:
            Gio.Subprocess.new(argv, Gio.SubprocessFlags.NONE)
        except GLib.Error as error:
            self.window.toast(error.message)

    def _logs(self):
        CommandDialog("GNOME Shell günlükleri", (
            "journalctl", "--user", "-b", "-n", "200", "--no-pager", "-o", "short",
            "_COMM=gnome-shell"), lambda _ok: None).present(self.window)
