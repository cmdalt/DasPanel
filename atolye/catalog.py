"""Uygulamanın yönettiği ayarların listesi.

Her ayar burada bir kez tanımlanır. Arayüz, profil ve sıfırlama özellikleri
bu listeyi kullanır, bu yüzden yeni bir ayar eklemek için tek satır yeterlidir.
Sistemdeki GNOME sürümünde bulunmayan anahtarlar arayüzde gösterilmez.
"""

from dataclasses import dataclass

IFACE = "org.gnome.desktop.interface"
WM = "org.gnome.desktop.wm.preferences"
MUTTER = "org.gnome.mutter"
TOUCHPAD = "org.gnome.desktop.peripherals.touchpad"
MOUSE = "org.gnome.desktop.peripherals.mouse"
INPUT = "org.gnome.desktop.input-sources"
BACKGROUND = "org.gnome.desktop.background"
SOUND = "org.gnome.desktop.sound"
SHELL = "org.gnome.shell"


@dataclass(frozen=True)
class Item:
    kind: str  # switch, choice, spin, font, theme, accent, buttons, caps, xkb, wallpaper
    schema: str
    key: str
    title: str
    subtitle: str = ""
    choices: tuple = ()  # choice: (değer, etiket) çiftleri
    range: tuple = ()  # spin: (en az, en çok, adım, ondalık basamak)
    theme_kind: str = ""  # theme: gtk, icons, cursors
    replaces: tuple = ()  # xkb: seçim değişince kaldırılacak, listede olmayan çakışan seçenekler

    @property
    def id(self):
        return f"{self.schema} {self.key}"


@dataclass(frozen=True)
class Group:
    title: str
    items: tuple
    description: str = ""


@dataclass(frozen=True)
class Page:
    name: str
    title: str
    icon: str
    groups: tuple


def switch(schema, key, title, subtitle=""):
    return Item("switch", schema, key, title, subtitle)


def choice(schema, key, title, *choices, subtitle=""):
    return Item("choice", schema, key, title, subtitle, choices=choices)


PAGES = (
    Page("appearance", "Görünüm", "applications-graphics-symbolic", (
        Group("Renkler", (
            choice(IFACE, "color-scheme", "Renk düzeni",
                   ("default", "Varsayılan"),
                   ("prefer-dark", "Koyu"),
                   ("prefer-light", "Açık")),
            Item("accent", IFACE, "accent-color", "Vurgu rengi"),
        )),
        Group("Arka plan", (
            Item("wallpaper", BACKGROUND, "picture-uri", "Açık düzen resmi"),
            Item("wallpaper", BACKGROUND, "picture-uri-dark", "Koyu düzen resmi"),
            choice(BACKGROUND, "picture-options", "Yerleşim",
                   ("zoom", "Yakınlaştır"),
                   ("scaled", "Sığdır"),
                   ("stretched", "Uzat"),
                   ("centered", "Ortala"),
                   ("wallpaper", "Döşe"),
                   ("spanned", "Ekranlara yay"),
                   ("none", "Yok")),
        )),
        Group("Temalar", (
            Item("theme", IFACE, "icon-theme", "Simge teması", theme_kind="icons"),
            Item("theme", IFACE, "cursor-theme", "İmleç teması", theme_kind="cursors"),
            Item("spin", IFACE, "cursor-size", "İmleç boyutu", range=(16, 96, 8, 0)),
            Item("theme", IFACE, "gtk-theme", "Eski uygulama teması",
                 "Yalnızca GTK 3 uygulamalarını etkiler", theme_kind="gtk"),
        ), "Yeni temaları ~/.local/share/themes ve ~/.local/share/icons "
           "klasörlerine koyabilirsiniz."),
    )),
    Page("fonts", "Yazı tipleri", "font-x-generic-symbolic", (
        Group("Yazı tipleri", (
            Item("font", IFACE, "font-name", "Arayüz"),
            Item("font", IFACE, "document-font-name", "Belge"),
            Item("font", IFACE, "monospace-font-name", "Sabit genişlikli"),
        )),
        Group("Görüntüleme", (
            Item("spin", IFACE, "text-scaling-factor", "Metin ölçeği",
                 range=(0.5, 3.0, 0.05, 2)),
            choice(IFACE, "font-antialiasing", "Kenar yumuşatma",
                   ("grayscale", "Gri tonlama"),
                   ("rgba", "Alt piksel (LCD)"),
                   ("none", "Kapalı")),
            choice(IFACE, "font-hinting", "İnce ayar (hinting)",
                   ("none", "Kapalı"), ("slight", "Hafif"),
                   ("medium", "Orta"), ("full", "Tam")),
        )),
    )),
    Page("desktop", "Üst çubuk ve masaüstü", "video-display-symbolic", (
        Group("Üst çubuk", (
            switch(IFACE, "clock-show-weekday", "Haftanın günü"),
            switch(IFACE, "clock-show-date", "Tarih"),
            switch(IFACE, "clock-show-seconds", "Saniye"),
            choice(IFACE, "clock-format", "Saat biçimi",
                   ("24h", "24 saat"), ("12h", "12 saat")),
            switch(IFACE, "show-battery-percentage", "Pil yüzdesi"),
        )),
        Group("Davranış", (
            switch(IFACE, "enable-animations", "Animasyonlar"),
            switch(IFACE, "enable-hot-corners", "Etkin köşe",
                   "Sol üst köşe etkinlikler görünümünü açar"),
            switch(SOUND, "event-sounds", "Olay sesleri"),
            switch(SOUND, "allow-volume-above-100-percent",
                   "Sesi %100 üzerine çıkarma"),
        )),
        Group("Çalışma alanları", (
            switch(MUTTER, "dynamic-workspaces", "Dinamik çalışma alanları",
                   "Gerektikçe eklenir, boşalınca kaldırılır"),
            Item("spin", WM, "num-workspaces", "Sabit çalışma alanı sayısı",
                 "Dinamik çalışma alanları kapalıyken geçerlidir",
                 range=(1, 36, 1, 0)),
            switch(MUTTER, "workspaces-only-on-primary",
                   "Yalnızca birincil ekranda"),
        )),
    )),
    Page("windows", "Pencereler", "focus-windows-symbolic", (
        Group("Başlık çubuğu", (
            Item("buttons", WM, "button-layout", "Pencere düğmeleri"),
            choice(WM, "action-double-click-titlebar", "Çift tıklama",
                   ("toggle-maximize", "Ekranı kapla"),
                   ("toggle-maximize-horizontally", "Yatay büyüt"),
                   ("toggle-maximize-vertically", "Dikey büyüt"),
                   ("minimize", "Simge durumuna küçült"),
                   ("none", "Hiçbir şey yapma")),
            choice(WM, "action-middle-click-titlebar", "Orta tıklama",
                   ("none", "Hiçbir şey yapma"),
                   ("minimize", "Simge durumuna küçült"),
                   ("toggle-maximize", "Ekranı kapla"),
                   ("lower", "Arkaya gönder")),
        )),
        Group("Yerleşim ve odak", (
            switch(MUTTER, "center-new-windows", "Yeni pencereleri ortala"),
            switch(MUTTER, "edge-tiling", "Kenara döşeme",
                   "Pencereyi ekran kenarına sürükleyince yarım ekran yapar"),
            switch(MUTTER, "attach-modal-dialogs",
                   "İletişim pencerelerini ana pencereye bağla"),
            choice(WM, "focus-mode", "Odaklama",
                   ("click", "Tıklayınca"),
                   ("sloppy", "Fare üzerine gelince"),
                   ("mouse", "Fareyi izle, boşlukta bırak")),
        )),
    )),
    Page("input", "Klavye ve fare", "input-keyboard-symbolic", (
        Group("Klavye", (
            Item("caps", INPUT, "xkb-options", "Caps Lock tuşu"),
        )),
        Group("Dokunmatik yüzey", (
            switch(TOUCHPAD, "tap-to-click", "Dokunarak tıklama"),
            switch(TOUCHPAD, "natural-scroll", "Doğal kaydırma"),
            switch(TOUCHPAD, "disable-while-typing", "Yazarken devre dışı bırak"),
            choice(TOUCHPAD, "click-method", "Sağ tıklama yöntemi",
                   ("default", "Donanım varsayılanı"),
                   ("fingers", "İki parmakla"),
                   ("areas", "Sağ alt köşeyle"),
                   ("none", "Kapalı")),
        )),
        Group("Fare", (
            switch(MOUSE, "natural-scroll", "Doğal kaydırma"),
            choice(MOUSE, "accel-profile", "İvme",
                   ("default", "Varsayılan"),
                   ("flat", "Sabit (ivmesiz)"),
                   ("adaptive", "Uyarlanır")),
            switch(IFACE, "gtk-enable-primary-paste",
                   "Orta tıklamayla yapıştırma"),
        )),
    )),
    Page("mac", "Mac klavyesi", "preferences-desktop-keyboard-shortcuts-symbolic", (
        Group("Tuşların yerini değiştir", (
            Item("xkb", INPUT, "xkb-options", "Sol taraf", choices=(
                ("", "Varsayılan"),
                ("ctrl:swap_lwin_lctl", "⌘ Cmd ↔ ⌃ Ctrl"),
                ("altwin:swap_lalt_lwin", "⌘ Cmd ↔ ⌥ Option"),
                ("ctrl:swap_lalt_lctl", "⌥ Option ↔ ⌃ Ctrl"),
                ("ctrl:swap_lalt_lctl_lwin", "Üçünü kaydır"),
            ), replaces=("altwin:swap_alt_win", "altwin:ctrl_alt_win", "altwin:ctrl_win",
                         "altwin:alt_win", "altwin:meta_win", "altwin:left_meta_win",
                         "altwin:hyper_win", "ctrl:lctrl_meta")),
            Item("xkb", INPUT, "xkb-options", "Sağ ⌘ Cmd", choices=(
                ("", "Varsayılan (Super)"),
                ("altwin:ctrl_rwin", "Ctrl"),
                ("ctrl:swap_rwin_rctl", "Sağ Ctrl ile yer değiştir"),
                ("lv3:rwin_switch", "AltGr"),
            )),
        ), "Seçim hemen uygulanır ve bağlı tüm klavyeleri etkiler. "
           "Sağ ⌥ Option, @ ve # gibi işaretler için AltGr olarak kalır."),
    )),
)


def all_items():
    return [item for page in PAGES for group in page.groups for item in group.items]
