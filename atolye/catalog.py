"""Uygulamanın yönettiği ayarların listesi.

Her ayar burada bir kez tanımlanır. Arayüz, profil ve sıfırlama özellikleri
bu listeyi kullanır, bu yüzden yeni bir ayar eklemek için tek satır yeterlidir.
Sistemdeki GNOME sürümünde bulunmayan anahtarlar arayüzde gösterilmez.
"""

from dataclasses import dataclass

from .components import GESTURES, MAC, PANEL as PANEL_COMPONENT, START, \
    TERMINAL, TOPBAR, USER_SCHEMA, WINDOWS
from .settings import LEFT_KEYS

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
TOPBAR_SCHEMA = TOPBAR.schema
MAC_SCHEMA = MAC.schema
START_SCHEMA = START.schema
TERMINAL_SCHEMA = TERMINAL.schema
GNOME_TERMINAL = "org.gnome.Terminal.Legacy.Settings"
USER = USER_SCHEMA

# Sol Ctrl, Alt ve Super tuşlarını değiştiren, listede sunulmayan xkb seçenekleri
LEFT_CONFLICTS = ("altwin:swap_alt_win", "altwin:ctrl_alt_win", "altwin:ctrl_win",
                  "altwin:alt_win", "altwin:meta_win", "altwin:left_meta_win",
                  "altwin:hyper_win", "ctrl:lctrl_meta")

# Üst çubuktaki öğeler: (ad, başlık)
BAR_ITEMS = (
    ("files", "Files"), ("devices", "Devices"), ("timer", "Timer"), ("github", "Github"),
    ("terminal", "Terminal"), ("battery", "Pil"), ("wifi", "Wi-Fi"),
    ("search", "Spotlight (Arama)"), ("clock", "Tarih ve saat"),
    ("control-center", "Denetim Merkezi"), ("shutdown", "Güç düğmesi"),
)


@dataclass(frozen=True)
class Item:
    kind: str  # switch, choice, spin, font, theme, accent, buttons, caps, xkb, xkb-switch, wallpaper,
    # text, photo, widget-photo, menu-icon, monitor-choice, monitor-spin, app-gap, bar-items,
    # bar-apps, stations
    schema: str
    key: str
    title: str
    subtitle: str = ""
    choices: tuple = ()  # choice: (değer, etiket) çiftleri
    range: tuple = ()  # spin: (en az, en çok, adım, ondalık basamak)
    theme_kind: str = ""  # theme: gtk, icons, cursors
    replaces: tuple = ()  # xkb: seçim değişince kaldırılacak, listede olmayan çakışan seçenekler
    fallback: object = None  # monitor-*: kayıtlı değer yokken kullanılan anahtar ya da değer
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
    Page("windows", "Windows", "focus-windows-symbolic", (
        Group("Başlık çubuğu", (
            Item("buttons", WM, "button-layout", "Düğme yerleşimi",
                 "Hemen uygulanır. Düğmelerin görünümü sayfanın altında tasarlanır."),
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
        ), switch=(WINDOWS, "Pencerelerin yerini ve boyutunu hatırla",
                   "Uygulamalar son bırakıldıkları yerde ve boyutta açılır")),
    )),
    Page("terminal", "Terminal", "utilities-terminal-symbolic", (
        Group("Şeffaflık ve Bulanıklık", (
            Item("spin", TERMINAL_SCHEMA, "opacity", "Opaklık (%)",
                 "100 tam opak, düşük değer daha şeffaf", range=(30, 100, 5, 0)),
            Item("spin", TERMINAL_SCHEMA, "unfocused-opacity",
                 "Arka plandaki terminal opaklığı (%)",
                 "Odakta olmayan terminal pencerelerinin saydamlığı", range=(30, 100, 5, 0)),
            switch(TERMINAL_SCHEMA, "blur", "Arka plan bulanıklığı (Blur)",
                   "Terminal arkasındaki masaüstü ve pencerelere buzlu cam efekti uygular"),
            Item("spin", TERMINAL_SCHEMA, "blur-radius", "Bulanıklık yoğunluğu",
                 "0 kapalı, yüksek değer daha yoğun buzlu cam", range=(0, 60, 2, 0)),
            Item("spin", TERMINAL_SCHEMA, "blur-brightness", "Arka plan parlaklığı",
                 "Düşük değer arka planı koyulaştırır, yazıları daha okunaklı yapar",
                 range=(0.2, 1.0, 0.05, 2)),
            switch(TERMINAL_SCHEMA, "blur-only-focused",
                   "Yalnızca etkin pencerede bulanıklık",
                   "Açıkken odak dışı terminallerin bulanıklığı kapatılır"),
            switch(TERMINAL_SCHEMA, "disable-in-fullscreen", "Tam ekranda opak yap",
                   "Tam ekran terminalde şeffaflık ve bulanıklığı geçici olarak kapatır"),
        ), switch=(TERMINAL, "Terminal şeffaflığı ve bulanıklık",
                   "Harici eklenti gerektirmeden terminal pencerelerine saydamlık ve buzlu cam uygular")),
        Group("GNOME Terminal", (
            choice(GNOME_TERMINAL, "theme-variant", "Tema",
                   ("system", "Sistem"),
                   ("dark", "Koyu"),
                   ("light", "Açık")),
            switch(GNOME_TERMINAL, "default-show-menubar", "Menü çubuğunu göster"),
            choice(GNOME_TERMINAL, "tab-position", "Sekme konumu",
                   ("top", "Üstte"),
                   ("bottom", "Altta")),
            choice(GNOME_TERMINAL, "tab-policy", "Sekme çubuğu",
                   ("automatic", "Gerektiğinde"),
                   ("always", "Her zaman")),
            choice(GNOME_TERMINAL, "new-terminal-mode", "Yeni terminal",
                   ("window", "Yeni pencerede"),
                   ("tab", "Yeni sekmede")),
            switch(GNOME_TERMINAL, "confirm-close", "Kapatırken sor"),
        )),
    )),
    Page("timex", "Timer", "alarm-symbolic", (
        Group("Genel", (
            switch(MAC_SCHEMA, "show-timex", "Üst çubukta Timer'ı göster",
                   "Klasör simgesinin yanında mola ve çalışma zamanlayıcısı"),
            Item("spin", MAC_SCHEMA, "timex-custom-minutes", "Varsayılan özel süre (dakika)",
                 "Menüdeki özel süre kutusunun başlangıç değeri", range=(1, 720, 1, 0)),
            Item("spin", MAC_SCHEMA, "timex-snooze-minutes", "Erteleme süresi (dakika)",
                 "Alarm çalarken erteleme ve süre ekleme miktarı", range=(1, 60, 1, 0)),
        ), "Üst çubuktaki Timer menüsünden hızlı geri sayım başlatabilirsiniz. "
           "Mac üst çubuğu bileşeni açıkken görünür."),
        Group("Şeffaflık", (
            switch(MAC_SCHEMA, "timex-transparent", "Şeffaf görünüm",
                   "Timer kadranının zeminini saydam yapar"),
            Item("spin", MAC_SCHEMA, "timex-opacity", "Kadran opaklığı (%)",
                 "0 tam şeffaf, 100 tam opak", range=(0, 100, 5, 0)),
        ), "Masaüstü Timer kartı ve menü kadranının saydamlığını ayarlar."),
        Group("Alarm ve Bildirim", (
            switch(MAC_SCHEMA, "timex-fullscreen", "Ekranı kapla",
                   "Süre bitince Timer kartı büyüyüp ekranı kaplar"),
            switch(MAC_SCHEMA, "timex-flash-bottom-panel", "Alt panel (Dock) kırmızı yanıp sönsün",
                   "Süre bitince alt panel alarm gibi kırmızı yanıp söner"),
            choice(MAC_SCHEMA, "timex-flash-speed", "Alt panelin yanıp sönme hızı",
                   ("slow", "Yavaş"),
                   ("normal", "Normal"),
                   ("fast", "Hızlı (Acil alarm)")),
            switch(MAC_SCHEMA, "timex-sound", "Alarm sesi çal",
                   "Süre dolunca sistem alarm sesi çalar"),
            switch(MAC_SCHEMA, "timex-sound-repeat", "Alarm sesini tekrarla",
                   "Alarm kapatılana kadar sesi aralıklarla tekrar çalar"),
            switch(MAC_SCHEMA, "timex-notify", "Masaüstü bildirimi göster",
                   "Süre bitince ekranda bildirim balonu gösterir"),
        )),
        Group("Süre Bitince Otomatik İşlem", (
            choice(MAC_SCHEMA, "timex-end-action", "Süre dolunca",
                   ("none", "Yalnızca alarm"),
                   ("logout-dialog", "Oturumu kapat bildirisi aç"),
                   ("poweroff-dialog", "Bilgisayarı kapat bildirisi aç"),
                   ("lock-screen", "Ekranı kilitle"),
                   ("suspend", "Uyku moduna geç"),
                   subtitle="Süre bittiğinde seçilen bildiri veya sistem işlemi çalışır"),
        )),
    )),
    Page("phone", "Telefon", "phone-symbolic", (
        Group("Bildirimler", (
            Item("spin", MAC_SCHEMA, "phone-notification-interval", "Yoklama sıklığı (saniye)",
                 "Telefon uykudayken pil korumak için aralık otomatik uzar", range=(5, 60, 5, 0)),
            switch(MAC_SCHEMA, "phone-otp-copy", "Doğrulama kodunu yakala",
                   "SMS ve bildirimlerdeki tek kullanımlık kodlar için Kodu Kopyala düğmesi gösterir"),
            switch(MAC_SCHEMA, "phone-low-battery-alert", "Düşük pil uyarısı",
                   "Telefonun pili %15'in altına düştüğünde masaüstü bildirimi gösterir"),
            switch(MAC_SCHEMA, "phone-dnd-sync", "Rahatsız Etme eşitleme",
                   "Bilgisayarın Rahatsız Etme modu değişince telefona da uygular"),
            Item("text", MAC_SCHEMA, "phone-muted-apps", "Sessize alınan uygulamalar"),
        ), "Sessize alınan uygulamaları virgülle ayırarak yazın (ör. Instagram, YouTube, com.whatsapp)."),
        Group("Dosya ve Ekran", (
            choice(MAC_SCHEMA, "phone-send-dir", "Varsayılan gönderim klasörü",
                   ("Download", "İndirilenler"),
                   ("Pictures", "Resimler"),
                   ("Documents", "Belgeler")),
            switch(MAC_SCHEMA, "phone-screenshot-autosave", "Ekran görüntüsünü otomatik kaydet",
                   "Panoya kopyalamanın yanında Screenshots klasörüne de kaydeder"),
        )),
        Group("Ekran Yansıtma (scrcpy)", (
            switch(MAC_SCHEMA, "phone-scrcpy-screen-off", "Yansıtırken telefon ekranını kapat",
                   "Gizlilik ve pil tasarrufu için telefon ekranını karartır"),
            switch(MAC_SCHEMA, "phone-scrcpy-audio", "Ses aktarımı",
                   "Telefon sesini bilgisayardan çalar (scrcpy 2.0+)"),
            switch(MAC_SCHEMA, "phone-scrcpy-stay-awake", "Telefonu uyanık tut",
                   "Yansıtma sürerken telefon ekran kilidine geçmez"),
        )),
    )),
    Page("widgets", "Widget", "view-grid-symbolic", (
        Group("Genel", (
            switch(MAC_SCHEMA, "show-widgets", "Masaüstünde widget'ları göster",
                   "Takvim, analog saat, fotoğraf, hava durumu, internet radyosu ve Timer kartları"),
            switch(MAC_SCHEMA, "widgets-locked", "Widget'ları kilitle",
                   "Açıkken taşıma ve boyutlandırma kapatılır; tıklamalar ilgili uygulamayı açar"),
            choice(MAC_SCHEMA, "widgets-position", "Varsayılan konum",
                   ("left", "Sol üst"), ("right", "Sağ üst"),
                   subtitle="Elle taşınmamış widget'ların başlangıç köşesi"),
        ), "Widget'ları masaüstünde sürükleyerek taşıyabilir, sağ alt köşeden "
           "tutarak boyutlandırabilirsiniz. Mac üst çubuğu bileşeni açıkken görünür."),
        Group("Takvim", (
            switch(MAC_SCHEMA, "show-widget-calendar", "Takvim widget'ını göster"),
            Item("spin", MAC_SCHEMA, "widget-calendar-size", "Boyut (piksel)",
                 "Genişlik ve yükseklik aynı oranda değişir", range=(120, 420, 10, 0)),
        )),
        Group("Analog Saat", (
            switch(MAC_SCHEMA, "show-widget-clock", "Analog saat widget'ını göster"),
            Item("spin", MAC_SCHEMA, "widget-clock-size", "Boyut (piksel)",
                 "Genişlik ve yükseklik aynı oranda değişir", range=(120, 420, 10, 0)),
        )),
        Group("Fotoğraf", (
            switch(MAC_SCHEMA, "show-widget-photo", "Fotoğraf widget'ını göster"),
            Item("widget-photo", MAC_SCHEMA, "widget-photo", "Fotoğraf kartı resmi"),
            Item("spin", MAC_SCHEMA, "widget-photo-width", "Genişlik (piksel)",
                 range=(140, 640, 10, 0)),
            Item("spin", MAC_SCHEMA, "widget-photo-height", "Yükseklik (piksel)",
                 range=(100, 480, 10, 0)),
        )),
        Group("Hava Durumu", (
            switch(MAC_SCHEMA, "show-widget-weather", "Hava durumu widget'ını göster"),
            Item("text", MAC_SCHEMA, "weather-postal-code", "Posta kodu"),
            choice(MAC_SCHEMA, "weather-country", "Ülke",
                   ("DE", "Almanya"), ("TR", "Türkiye"), ("AT", "Avusturya"),
                   ("CH", "İsviçre"), ("NL", "Hollanda"), ("BE", "Belçika"),
                   ("FR", "Fransa"), ("IT", "İtalya"), ("ES", "İspanya"),
                   ("GB", "Birleşik Krallık"), ("US", "ABD"),
                   subtitle="Türkiye'de tahmin, posta kodunun il merkezi için gösterilir"),
            choice(MAC_SCHEMA, "weather-days", "Tahmin süresi",
                   ("3", "3 gün"), ("7", "7 gün")),
            Item("spin", MAC_SCHEMA, "widget-weather-width", "Genişlik (piksel)",
                 "Yükseklik aynı oranda değişir", range=(240, 640, 10, 0)),
        ), "Posta kodu zippopotam.us ile konuma çevrilir, tahmin open-meteo.com'dan alınır. "
           "Posta kodu boşken internete bağlanılmaz."),
        Group("Timer", (
            switch(MAC_SCHEMA, "show-widget-timer", "Timer widget'ını göster",
                   "Süre kurulunca masaüstünde belirir, süre iptal edilince kaybolur"),
            Item("spin", MAC_SCHEMA, "widget-timer-size", "Boyut (piksel)",
                 "Genişlik ve yükseklik aynı oranda değişir", range=(120, 420, 10, 0)),
        )),
        Group("İnternet Radyosu", (
            switch(MAC_SCHEMA, "show-widget-radio", "İnternet radyosu widget'ını göster",
                   "Kapatınca çalan yayın da durur"),
            Item("stations", MAC_SCHEMA, "radio-stations", "İstasyonlar"),
            Item("spin", MAC_SCHEMA, "radio-volume", "Ses düzeyi (%)", range=(0, 100, 5, 0)),
            Item("spin", MAC_SCHEMA, "widget-radio-width", "Genişlik (piksel)",
                 "Yükseklik aynı oranda değişir", range=(260, 640, 10, 0)),
        ), "En çok 5 istasyon eklenir. Çalan parça, yayın bu bilgiyi gönderiyorsa görünür. "
           "Oynat düğmesine basılmadan yayına bağlanılmaz."),
    )),
    Page("input", "Input", "input-keyboard-symbolic", (
        Group("Klavye", (
            Item("caps", INPUT, "xkb-options", "Caps Lock tuşu"),
            # "Sol taraf" ile aynı seçenekleri yönetir; biri değişince diğeri de güncellenir.
            Item("xkb-switch", INPUT, "xkb-options", "Sol Ctrl ↔ Sol Alt",
                 "Sol Ctrl ve sol Alt tuşlarının yerini değiştirir",
                 choices=(("ctrl:swap_lalt_lctl", "Açık"),),
                 replaces=tuple(o for o in LEFT_KEYS if o) + LEFT_CONFLICTS),
        )),
        Group("Mac klavyesi", (
            Item("xkb", INPUT, "xkb-options", "Sol taraf", choices=(
                ("", "Varsayılan"),
                ("ctrl:swap_lwin_lctl", "⌘ Cmd ↔ ⌃ Ctrl"),
                ("altwin:swap_lalt_lwin", "⌘ Cmd ↔ ⌥ Option"),
                ("ctrl:swap_lalt_lctl", "⌥ Option ↔ ⌃ Ctrl"),
                ("ctrl:swap_lalt_lctl_lwin", "Üçünü kaydır"),
            ), replaces=LEFT_CONFLICTS),
            Item("xkb", INPUT, "xkb-options", "Sağ ⌘ Cmd", choices=(
                ("", "Varsayılan (Super)"),
                ("altwin:ctrl_rwin", "Ctrl"),
                ("ctrl:swap_rwin_rctl", "Sağ Ctrl ile yer değiştir"),
                ("lv3:rwin_switch", "AltGr"),
            )),
        ), "Cmd, Option ve Ctrl tuşlarının yerini değiştirir. "
           "Seçim hemen uygulanır ve bağlı tüm klavyeleri etkiler. "
           "Sağ ⌥ Option, @ ve # gibi işaretler için AltGr olarak kalır."),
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
)


# GNOME Shell bileşenlerinin sayfaları. Adı bir bileşenin adıyla aynı olan sayfa, o bileşenin
# sayfasıdır (ComponentPage); ötekiler yalnızca buradaki bölümleri gösterir.
COMPONENT_PAGES = (
    Page(PANEL_COMPONENT.name, "Dock", "view-dual-symbolic", (
        Group("Dock", (
            Item("monitor-spin", PANEL, "panel-sizes", "Boyut",
                 range=(36, 80, 2, 0), fallback="panel-size"),
            switch(PANEL, "animate-appicon-hover", "Büyütme",
                   "Fare üzerine gelince simgeler büyür"),
            Item("monitor-choice", PANEL, "panel-positions", "Ekrandaki konumu", choices=(
                ("BOTTOM", "Altta"), ("LEFT", "Solda"), ("RIGHT", "Sağda"),
            ), fallback="panel-position"),
            switch(PANEL, "intellihide", "Dock'u otomatik gizle ve göster",
                   "Yalnızca bir pencere Dock'un alanına girdiğinde gizlenir"),
            Item("spin", PANEL, "trans-panel-opacity", "Opaklık",
                 "0 zeminsiz, 1 opak", range=(0, 1, 0.05, 2)),
            switch(PANEL, "show-running-apps", "Açık uygulama göstergeleri",
                   "Çalışan uygulamaları Dock'ta göster"),
            switch(MAC_SCHEMA, "show-dock-extras", "İndirilenler ve Çöp Kutusu",
                   "Dock'un sağ tarafında göster"),
            switch(PANEL, "multi-monitors", "Tüm ekranlarda göster"),
        )),
        Group("Başlat Menüsü", (
            switch(START_SCHEMA, "show-recent", "Aramada son belgeleri göster"),
            switch(PANEL, "hide-overview-on-startup", "Oturum açılınca masaüstünü göster",
                   "Kapalıysa Etkinlikler görünümü açılır"),
        ), switch=(
            START, "Başlat menüsünü kullan",
            "Super tuşu ve Dock düğmesiyle sabitlenmiş uygulamaları açar")),
    )),
    Page("top-panel", "Top Panel", "focus-top-bar-symbolic", (
        Group("Üst Çubuk", (
            Item("spin", MAC_SCHEMA, "bar-opacity", "Üst çubuk opaklığı",
                 "0 zeminsiz, 1 opak", range=(0, 1, 0.05, 2)),
            Item("spin", MAC_SCHEMA, "menu-start", "Soldaki ilk öğenin boşluğu (piksel)",
                 "Ekranın sol kenarına uzaklık", range=(0, 100, 1, 0)),
            Item("spin", MAC_SCHEMA, "menu-spacing", "Menülerin arası (piksel)",
                 "Files, Devices, Timer ve Github arasındaki boşluk", range=(0, 60, 2, 0)),
            switch(MAC_SCHEMA, "show-phone", "Telefon",
                   "Telefonun bildirimleri ve dosyaları"),
            switch(MAC_SCHEMA, "show-github", "GitHub",
                   "GitHub depolarının listesi"),
            switch(MAC_SCHEMA, "show-terminal", "Terminal",
                   "Basınca terminal açar"),
            switch(MAC_SCHEMA, "show-wifi", "Wi-Fi"),
            switch(MAC_SCHEMA, "show-battery", "Pil"),
            switch(IFACE, "show-battery-percentage", "Pil yüzdesini göster"),
            switch(MAC_SCHEMA, "show-search", "Spotlight (Arama)"),
            switch(MAC_SCHEMA, "show-control-center", "Denetim Merkezi"),
            switch(MAC_SCHEMA, "show-shutdown", "Güç düğmesi",
                   "Kapalıyken Denetim Merkezi'nde durur"),
            Item("bar-apps", MAC_SCHEMA, "bar-apps", "Programlar",
                 "Basınca açılır; yerini ve sırasını alttaki listeden ayarla"),
            Item("bar-items", MAC_SCHEMA, "bar-items", "Öğelerin yeri ve sırası",
                 "Her öğe ve program solda, ortada ya da sağda durabilir", choices=BAR_ITEMS),
        ), switch=(MAC, "Mac üst çubuğunu kullan",
                   "Klasör menüsü, Timer, Spotlight ve Denetim Merkezi")),
        Group("Panel Simgeleri", tuple(
            Item("menu-icon", MAC_SCHEMA, f"menu-icon-{name}", title)
            for name, title in BAR_ITEMS
        ), "Hazır simgelerden seç ya da kendi SVG dosyanı ekle"),
        Group("Üst Çubuk Simge Aralığı", (
            Item("spin", TOPBAR_SCHEMA, "icon-spacing", "Durum simgelerinin arası (piksel)",
                 "0 iken simgeler bitişik durur", range=(0, 60, 1, 0)),
        ), switch=(TOPBAR, "Durum simgelerinin arasını ayarla",
                   "Saat, pil ve diğer simgeleri eşit aralıkla dizer")),
        Group("Saat ve Tarih", (
            switch(IFACE, "clock-show-weekday", "Haftanın gününü göster"),
            switch(IFACE, "clock-show-date", "Tarihi göster"),
            switch(IFACE, "clock-show-seconds", "Saniyeyi göster"),
            choice(IFACE, "clock-format", "Saat biçimi",
                   ("24h", "24 saat"), ("12h", "12 saat")),
        )),
    )),
)


def all_items():
    return [item for page in PAGES + COMPONENT_PAGES for group in page.groups for item in group.items]
