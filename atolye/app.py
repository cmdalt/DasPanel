import sys

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Adw, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, VERSION  # noqa: E402
from .ui import rows  # noqa: E402
from .ui.window import Window  # noqa: E402


class Application(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)
        self.add_main_option("page", ord("p"), GLib.OptionFlags.NONE, GLib.OptionArg.STRING,
                             "Açılacak bölüm (örneğin extensions)", "AD")
        self.start_page = None
        about = Gio.SimpleAction.new("about", None)
        about.connect("activate", self._about)
        self.add_action(about)
        leave = Gio.SimpleAction.new("quit", None)
        leave.connect("activate", lambda *_: self.props.active_window
                      and self.props.active_window.close())
        self.add_action(leave)
        self.set_accels_for_action("app.quit", ["<Control>q"])

    def do_handle_local_options(self, options):
        value = options.lookup_value("page", GLib.VariantType.new("s"))
        self.start_page = value.get_string() if value else None
        return -1

    def do_startup(self):
        Adw.Application.do_startup(self)
        rows.load_css()

    def do_activate(self):
        window = self.props.active_window or Window(self)
        if self.start_page in [name for name, _ in window.names]:
            window.show_page(self.start_page)
        window.check_version()
        window.present()

    def _about(self, *_):
        about = Adw.AboutDialog(application_name="Atölye", application_icon=APP_ID, version=VERSION,
                        comments="Debian için GNOME özelleştirme ve geliştirme yardımcısı",
                        license_type=Gtk.License.GPL_3_0)
        about.add_acknowledgement_section("Panel ve bulanıklık", (
            "Dash to Panel: Jason DeRose, Charles Gagnon ve katkıcılar "
            "https://github.com/home-sweet-gnome/dash-to-panel",
            "Blur my Shell: aunetx ve katkıcılar https://github.com/aunetx/blur-my-shell"))
        about.present(self.props.active_window)


def main():
    return Application().run(sys.argv)
