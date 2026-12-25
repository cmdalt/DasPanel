"""Uygulamanın yönettiği ayarların listesi.

Her ayar burada bir kez tanımlanır. Arayüz, profil ve sıfırlama özellikleri
bu listeyi kullanır, bu yüzden yeni bir ayar eklemek için tek satır yeterlidir.
Sistemdeki GNOME sürümünde bulunmayan anahtarlar arayüzde gösterilmez.
"""

from dataclasses import dataclass

from .components import BLUR as BLUR_COMPONENT, GESTURES, MAC, PANEL as PANEL_COMPONENT, START, \
    TOPBAR

IFACE = "org.gnome.desktop.interface"
WM = "org.gnome.desktop.wm.preferences"
MUTTER = "org.gnome.mutter"
TOUCHPAD = "org.gnome.desktop.peripherals.touchpad"
MOUSE = "org.gnome.desktop.peripherals.mouse"
INPUT = "org.gnome.desktop.input-sources"
BACKGROUND = "org.gnome.desktop.background"
SOUND = "org.gnome.desktop.sound"
SHELL = "org.gnome.shell"
PANEL = PANEL_COMPONENT.schema
BLUR = BLUR_COMPONENT.schema
TOPBAR_SCHEMA = TOPBAR.schema
MAC_SCHEMA = MAC.schema


@dataclass(frozen=True)
class Item:
    kind: str  # switch, choice, spin, font, theme, accent, buttons, caps, xkb, wallpaper,
    # monitor-choice, monitor-spin, effect, app-gap, order
    schema: str
    key: str
    title: str
    subtitle: str = ""
    choices: tuple = ()  # choice: (değer, etiket) çiftleri
    range: tuple = ()  # spin: (en az, en çok, adım, ondalık basamak)
    theme_kind: str = ""  # theme: gtk, icons, cursors
    replaces: tuple = ()  # xkb: seçim değişince kaldırılacak, listede olmayan çakışan seçenekler
    fallback: object = None  # monitor-*: kayıtlı değer yokken kullanılan anahtar ya da değer
    parameter: str = ""  # effect: bulanıklık efektinin parametresi
    panels: str = ""  # split: yalnızca üst ve alt panel ayrıyken, merged: birleşikken geçerli

    @property
    def id(self):
        return f"{self.schema} {self.key}"


@dataclass(frozen=True)
class Group:
    title: str
    items: tuple
    description: str = ""
    switch: tuple = ()  # grubun başındaki bileşen anahtarı: (bileşen, başlık, alt başlık)


@dataclass(frozen=True)
class Page:
    name: str
    title: str
    icon: str
    groups: tuple


def switch(schema, key, title, subtitle="", panels=""):
    return Item("switch", schema, key, title, subtitle, panels=panels)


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
    Page("desktop", "Masaüstü", "video-display-symbolic", (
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
        ), switch=(GESTURES, "Üç parmakla sürükle",
                   "Başlık çubuğunda pencereyi taşır, metnin üstünde metni seçer. "
                   "Çalışma alanı ve Etkinlikler hareketleri dört parmakla çalışır.")),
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


# GNOME Shell bileşenlerinin sayfaları. Her sayfanın adı bileşenin adıyla aynıdır.
COMPONENT_PAGES = (
    Page(PANEL_COMPONENT.name, "Panel", "view-dual-symbolic", (
        Group("Yerleşim", (
            switch(PANEL, "atolye-merged", "Üst ve alt paneli birleştir",
                   "Başlat, Files ve uygulamalar tek grup olur, saat ve simgeler sağda durur"),
            Item("monitor-choice", PANEL, "panel-positions", "Konum",
                 "Tek panel altta ya da üstte durabilir", choices=(
                     ("BOTTOM", "Altta"), ("TOP", "Üstte"), ("LEFT", "Solda"), ("RIGHT", "Sağda"),
                 ), fallback="panel-position"),
            Item("monitor-spin", PANEL, "panel-sizes", "Kalınlık (piksel)",
                 range=(16, 128, 2, 0), fallback="panel-size"),
            Item("monitor-choice", PANEL, "panel-lengths", "Uzunluk", choices=(
                (100, "Ekran boyunca"), (80, "%80"), (60, "%60"), (40, "%40"),
                (-1, "İçeriği kadar"),
            ), fallback=100, panels="split"),
            Item("monitor-choice", PANEL, "panel-anchors", "Hizalama",
                 "Panel ekran boyunca uzanmıyorsa geçerlidir", choices=(
                     ("START", "Başta"), ("MIDDLE", "Ortada"), ("END", "Sonda"),
                 ), fallback="MIDDLE", panels="split"),
            switch(PANEL, "multi-monitors", "Tüm ekranlarda göster"),
            switch(PANEL, "stockgs-keep-top-panel", "GNOME üst çubuğunu da göster", panels="split"),
        ), "Konum ve kalınlık tüm ekranlara uygulanır."),
        Group("Başlat, Files ve uygulamalar", (
            Item("choice", PANEL, "atolye-group-position", "Grubun yeri", choices=(
                ("left", "Solda"), ("center", "Ortada"), ("right", "Sağda"),
            ), panels="merged"),
            Item("order", MAC_SCHEMA, "group-order", "Grubun sırası", "Soldan sağa", choices=(
                ("start", "Başlat düğmesi"), ("files", "Files menüsü"), ("apps", "Uygulamalar"),
                ("extras", "İndirilenler ve çöp kutusu"),
            ), panels="merged"),
        ), "Tek panelde bunlar yan yana, tek grup olarak durur. Sıra, Mac düzeni açıkken geçerlidir."),
        Group("Düğmeler", (
            Item("spin", MAC_SCHEMA, "bar-height", "Üst panelin kalınlığı (piksel)",
                 range=(24, 64, 1, 0), panels="split"),
            switch(MAC_SCHEMA, "custom-opacity", "Üst panelin saydamlığını kendin ayarla",
                   panels="split"),
            Item("spin", MAC_SCHEMA, "bar-opacity", "Üst panelin opaklığı",
                 "0 tamamen saydam, 1 tamamen dolu", range=(0, 1, 0.05, 2), panels="split"),
            switch(MAC_SCHEMA, "show-start", "Başlat düğmesi"),
            switch(MAC_SCHEMA, "show-files", "Files menüsü"),
            switch(MAC_SCHEMA, "show-clock", "Tarih ve saat"),
            switch(MAC_SCHEMA, "show-wifi", "Wi-Fi düğmesi"),
            switch(MAC_SCHEMA, "show-sound", "Ses düğmesi"),
            switch(MAC_SCHEMA, "show-battery", "Pil düğmesi"),
            switch(MAC_SCHEMA, "show-control-center", "Denetim Merkezi"),
            switch(MAC_SCHEMA, "show-shutdown", "Kapatma düğmesi"),
            switch(MAC_SCHEMA, "clock-in-status", "Saati simgelerin yanına al",
                   "Kapalıyken tarih ve saat üst panelin ortasında durur", panels="split"),
            Item("order", MAC_SCHEMA, "status-order", "Sağdaki simgelerin sırası",
                 "Soldan sağa", choices=(
                     ("clock", "Tarih ve saat"), ("wifi", "Wi-Fi"), ("sound", "Ses"),
                     ("battery", "Pil"), ("control-center", "Denetim Merkezi"),
                     ("shutdown", "Kapatma"),
                 )),
        ), switch=(MAC, "Mac düzenini kullan",
                   "Başlat ve Files, sağda ayrı düğmeler, uygulamaların yanında "
                   "İndirilenler ve çöp kutusu")),
        Group("Başlat menüsü", (), switch=(
            START, "Başlat menüsünü kullan",
            "Super tuşu ve başlat düğmesiyle açılır, Atölye Panel açıkken çalışır")),
        Group("Simge aralığı", (
            Item("app-gap", PANEL, "appicon-margin", "Uygulama simgelerinin arası (piksel)",
                 "Daha da sıklaştırmak için “Simge iç boşluğu” değerini düşür",
                 range=(8, 80, 2, 0)),
            Item("spin", TOPBAR_SCHEMA, "icon-spacing", "Durum simgelerinin arası (piksel)",
                 "0 iken simgeler bitişik durur", range=(0, 60, 1, 0)),
        ), switch=(TOPBAR, "Durum simgelerinin arasını ayarla",
                   "Saat, pil ve ses gibi simgeleri eşit aralıkla dizer")),
        Group("Görünüm", (
            switch(PANEL, "trans-use-custom-opacity", "Saydamlığı kendin ayarla",
                   "Paneldeki bulanıklığın görünmesi için aç ve opaklığı düşür"),
            Item("spin", PANEL, "trans-panel-opacity", "Opaklık",
                 "0 tamamen saydam, 1 tamamen dolu", range=(0, 1, 0.05, 2)),
            Item("spin", PANEL, "panel-side-margins", "Yan boşluk", range=(0, 100, 2, 0)),
            Item("spin", PANEL, "panel-top-bottom-margins", "Üst ve alt boşluk",
                 range=(0, 100, 2, 0)),
            Item("spin", PANEL, "global-border-radius", "Köşe yuvarlaklığı",
                 range=(0, 5, 1, 0)),
            Item("spin", PANEL, "appicon-padding", "Simge iç boşluğu", range=(0, 32, 1, 0)),
        )),
        Group("Uygulamalar", (
            switch(PANEL, "show-favorites", "Sabitlenen uygulamaları göster"),
            switch(PANEL, "show-running-apps", "Çalışan uygulamaları göster"),
            switch(PANEL, "group-apps", "Aynı uygulamanın pencerelerini grupla"),
            switch(PANEL, "isolate-workspaces", "Yalnızca bu çalışma alanındakileri göster"),
            switch(PANEL, "show-window-previews", "Üzerine gelince pencere önizlemesi"),
            choice(PANEL, "click-action", "Çalışan uygulamaya tıklayınca",
                   ("CYCLE-MIN", "Pencereler arasında geç, sonra küçült"),
                   ("CYCLE", "Pencereler arasında geç"),
                   ("TOGGLE-SHOWPREVIEW", "Önizlemeleri göster"),
                   ("MINIMIZE", "Küçült"),
                   ("RAISE", "Öne getir"),
                   ("LAUNCH", "Yeni pencere aç"),
                   ("TOGGLE-CYCLE", "Aç ya da pencereler arasında geç"),
                   ("TOGGLE-SPREAD", "Pencereleri yan yana göster"),
                   ("QUIT", "Kapat")),
            choice(PANEL, "dot-style-focused", "Etkin uygulama işareti",
                   ("METRO", "Metro"), ("DOTS", "Noktalar"), ("SQUARES", "Kareler"),
                   ("DASHES", "Çizgiler"), ("SEGMENTED", "Parçalı"), ("SOLID", "Düz"),
                   ("CILIORA", "Ciliora")),
            choice(PANEL, "dot-position", "İşaretin yeri",
                   ("BOTTOM", "Altta"), ("TOP", "Üstte"), ("LEFT", "Solda"), ("RIGHT", "Sağda")),
        )),
        Group("Davranış", (
            switch(PANEL, "intellihide", "Paneli otomatik gizle"),
            switch(PANEL, "intellihide-hide-from-windows", "Yalnızca pencere üstüne gelince gizle"),
            switch(PANEL, "hide-overview-on-startup", "Oturum açılınca masaüstünü göster",
                   "Kapalıysa Etkinlikler görünümü açılır"),
        )),
        Group("Saat ve pil", (
            switch(IFACE, "clock-show-weekday", "Haftanın günü"),
            switch(IFACE, "clock-show-date", "Tarih"),
            switch(IFACE, "clock-show-seconds", "Saniye"),
            choice(IFACE, "clock-format", "Saat biçimi",
                   ("24h", "24 saat"), ("12h", "12 saat")),
            switch(IFACE, "show-battery-percentage", "Pil yüzdesi"),
        )),
    )),
    Page(BLUR_COMPONENT.name, "Bulanıklık", "weather-fog-symbolic", (
        Group("Efekt", (
            Item("effect", BLUR, "pipelines", "Bulanıklık gücü", range=(0, 200, 5, 0),
                 fallback=30, parameter="unscaled_radius"),
            Item("effect", BLUR, "pipelines", "Parlaklık", "1, arka planın kendi parlaklığıdır",
                 range=(0, 1, 0.05, 2), fallback=0.6, parameter="brightness"),
            switch(BLUR, "power-saver", "Güç tasarrufunda kapat"),
        ), "Güç ve parlaklık, bulanıklığın kullanıldığı her yere birden uygulanır."),
        Group("Nerede kullanılsın", (
            switch(f"{BLUR}.panel", "blur", "Panel"),
            switch(f"{BLUR}.overview", "blur", "Etkinlikler görünümü"),
            switch(f"{BLUR}.appfolder", "blur", "Uygulama klasörleri"),
            switch(f"{BLUR}.popup", "blur", "Menüler ve bildirimler"),
            switch(f"{BLUR}.lockscreen", "blur", "Kilit ekranı"),
            switch(f"{BLUR}.screenshot", "blur", "Ekran görüntüsü aracı"),
        )),
        Group("Panel", (
            switch(f"{BLUR}.panel", "static-blur", "Sabit bulanıklık",
                   "Açıkken yalnızca duvar kâğıdı, kapalıyken alttaki pencereler de bulanıklaşır"),
            Item("spin", f"{BLUR}.panel", "corner-radius", "Bulanıklığın köşe yuvarlaklığı",
                 "Köşeleri yuvarlak, boşluklu panel için (piksel)", range=(0, 50, 1, 0)),
            switch(f"{BLUR}.panel", "force-light-text", "Yazıları hep açık renk yap"),
        )),
        Group("Uygulama pencereleri", (
            switch(f"{BLUR}.applications", "blur", "Pencerelerin arkasını bulanıklaştır",
                   "Ekran kartını daha çok yorar"),
            switch(f"{BLUR}.applications", "enable-all", "Tüm uygulamalara uygula",
                   "Kapalıysa uygulamaları “Tüm ayarlar” penceresinden seçersin"),
            Item("spin", f"{BLUR}.applications", "opacity", "Pencere opaklığı",
                 "255 tamamen dolu", range=(25, 255, 5, 0)),
            switch(f"{BLUR}.applications", "dynamic-opacity", "Etkin pencereyi dolu göster"),
        )),
    )),
)


def all_items():
    return [item for page in PAGES + COMPONENT_PAGES for group in page.groups for item in group.items]
