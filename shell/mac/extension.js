// SPDX-License-Identifier: GPL-3.0-or-later
// Üst çubuğu ve Atölye Panel dock'unu macOS düzenine getirir.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';
import UPower from 'gi://UPowerGlib';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as MessageTray from 'resource:///org/gnome/shell/ui/messageTray.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import * as SystemActions from 'resource:///org/gnome/shell/misc/systemActions.js';
import * as DND from 'resource:///org/gnome/shell/ui/dnd.js';
import {InjectionManager} from 'resource:///org/gnome/shell/extensions/extension.js';
import {ExtensionState} from 'resource:///org/gnome/shell/misc/extensionUtils.js';

import {GuardedExtension} from './guard.js';
import {fromOldSettings, readLayout} from './bar-layout.js';
import {FrostedBar, FrostedMenus} from './frost.js';
import {GitHub} from './github.js';
import {fillGithubMenu} from './github-menu.js';
import {Phones} from './phone.js';
import {fillPhoneMenu, formatDuration, sendFilesToPhone} from './phone-menu.js';
import {PhoneNotifications} from './phone-notifications.js';
import {TimexTimer} from './timex.js';
import {DesktopWidgets} from './widgets.js';

// Atölye'nin içindekiler ve aynı işi yapan ayrı eklentiler.
const START_UUIDS = ['atolye-start@atolye.org', 'atolye-baslat@atolye.org'];
const PANEL_UUIDS = ['atolye-panel@atolye.org', 'dash-to-panel@jderose9.github.com'];
// 0.11.0'da kaldırılan bulanıklık bileşeni ve onun karartma payı
const OLD_BLUR = 'atolye-blur@atolye.org';
const OLD_BLUR_BRIGHTNESS = 0.6;

const FILES_APP = 'org.gnome.Nautilus.desktop';
// Kurulu olan ilki açılır.
const TERMINAL_APPS = ['org.gnome.Terminal.desktop', 'org.gnome.Ptyxis.desktop',
    'org.gnome.Console.desktop', 'debian-xterm.desktop'];

const LOGO = 'atolye-mac-logo';
const PHONE = 'atolye-mac-phone';
const TIMEX_MENU = 'atolye-mac-timex';
const GITHUB = 'atolye-mac-github';
const TERMINAL = 'atolye-mac-terminal';
const SEARCH = 'atolye-mac-search';
const WIFI = 'atolye-mac-wifi';
const POWER = 'atolye-mac-power';
const SHUTDOWN = 'atolye-mac-shutdown';

const BAR_ROLES = [LOGO, PHONE, TIMEX_MENU, GITHUB, TERMINAL];
const STATUS_ROLES = [WIFI, POWER, SEARCH, SHUTDOWN];

// bar-items ayarındaki adlar
const ITEMS = {
    'files': LOGO,
    'devices': PHONE,
    'timer': TIMEX_MENU,
    'github': GITHUB,
    'terminal': TERMINAL,
    'clock': 'dateMenu',
    'wifi': WIFI,
    'battery': POWER,
    'search': SEARCH,
    'control-center': 'quickSettings',
    'shutdown': SHUTDOWN,
};

// Eklenen programın çubuktaki adı; bar-items ayarında masaüstü dosyasının adıyla durur.
const appRole = id => `atolye-mac-program-${id}`;

// Mikrofon, kamera, konum ve ekran paylaşımı kullanılırken çubukta görünmeye devam eder.
const KEPT_INDICATORS = ['_remoteAccess', '_camera', '_volumeInput', '_location', '_unsafeMode'];

const BAR_KEYS = {
    [LOGO]: 'show-start',
    [PHONE]: 'show-phone',
    [GITHUB]: 'show-github',
    [TERMINAL]: 'show-terminal',
    dateMenu: 'show-clock',
};
const STATUS_KEYS = {
    [WIFI]: 'show-wifi',
    [POWER]: 'show-battery',
    [SEARCH]: 'show-search',
    [SHUTDOWN]: 'show-shutdown',
};

// Verilen eklentilerden çalışanları.
function running(uuids) {
    return uuids.map(uuid => Main.extensionManager.lookup(uuid))
        .filter(extension => extension?.state === ExtensionState.ACTIVE)
        .map(extension => extension.stateObj);
}

// Üst çubuk alttaki panelin içine alındıysa o panel.
function mergedPanel() {
    return global.dashToPanel?.panels?.find(panel => panel.isMerged) ?? null;
}

// Öğeleri ayardaki bölüme ve sıraya koyar. Başka eklentilerin öğeleri solda ve ortada
// bizimkilerin sağında, sağda ise solunda kalır.
function placeItems(settings) {
    const apps = settings.get_value('bar-apps').deepUnpack().map(([id]) => id);
    const layout = readLayout(settings.get_strv('bar-items'), apps);
    // Tek panelde ortada uygulamalar durur; saat oraya sığmaz.
    if (mergedPanel() && layout.center.includes('clock')) {
        layout.center = layout.center.filter(name => name !== 'clock');
        layout.right.unshift('clock');
    }
    const {_leftBox: left, _centerBox: center, _rightBox: right} = Main.panel;
    for (const [area, box] of Object.entries({left, center, right})) {
        const containers = layout[area]
            .map(name => Main.panel.statusArea[ITEMS[name] ?? appRole(name)]?.container).filter(Boolean);
        containers.forEach((container, index) => {
            if (container.get_parent() !== box) {
                container.get_parent()?.remove_child(container);
                box.add_child(container);
            }
            if (area === 'right')
                box.set_child_above_sibling(container, null);
            else if (box.get_child_at_index(index) !== container)
                box.set_child_at_index(container, index);
        });
    }
}

// Kullanıcının seçtiği simge: .svg ise kendi dosyası, yoksa hazır simge. Seçilmediyse null.
function chosenIcon(path, value) {
    const chosen = GLib.path_get_basename(value || '.');
    const file = chosen.endsWith('.svg')
        ? GLib.build_filenamev([GLib.get_user_data_dir(), 'atolye', 'simgeler', chosen])
        : `${path}/icons/${chosen}-symbolic.svg`;
    return GLib.file_test(file, GLib.FileTest.IS_REGULAR) ? Gio.icon_new_for_string(file) : null;
}

function followIcon(owner, path, settings, item, apply) {
    const sync = () => apply(chosenIcon(path, settings.get_string(`menu-icon-${item}`)));
    settings.connectObject(`changed::menu-icon-${item}`, sync, owner);
    sync();
}

// Kendiliğinden değişen göstergenin (pil, Wi-Fi) yerine seçilen sabit simge geçer.
function replaceLiveIcon(owner, path, settings, item, live) {
    const icon = new St.Icon({style_class: 'system-status-icon'});
    live.get_parent().insert_child_below(icon, live);
    followIcon(owner, path, settings, item, gicon => {
        icon.gicon = gicon;
        icon.visible = !!gicon;
        live.visible = !gicon;
    });
}

// Düğmelerin kendi görünürlüğü donanıma bağlı olabilir; bu yüzden kapsayıcıları gizlenir.
function applyVisibility(settings, keys) {
    for (const [role, key] of Object.entries(keys)) {
        const container = Main.panel.statusArea[role]?.container;
        if (container)
            container.visible = settings.get_boolean(key);
    }
}

function openUri(uri, app = null) {
    try {
        const context = global.create_app_launch_context(0, -1);
        if (app)
            app.launch_uris([uri], context);
        else
            Gio.AppInfo.launch_default_for_uri(uri, context);
    } catch (e) {
        Main.notifyError('Açılamadı', e.message);
    }
}

// Terminal açıksa bile yeni pencere açılır.
function openTerminal() {
    const system = Shell.AppSystem.get_default();
    const app = TERMINAL_APPS.map(id => system.lookup_app(id)).find(Boolean);
    if (!app) {
        Main.notifyError('Terminal açılamadı', 'Kurulu bir terminal uygulaması bulunamadı');
        return;
    }
    Main.overview.hide();
    if (app.can_open_new_window())
        app.open_new_window(-1);
    else
        app.activate();
}

// Menüsü olmayan düğme: tıklama, dokunma, Enter ve boşluk tuşu run'ı çalıştırır.
function onPress(button, run) {
    const press = () => {
        run();
        return Clutter.EVENT_STOP;
    };
    button.connect('button-press-event', press);
    button.connect('touch-event', (_actor, event) =>
        event.type() === Clutter.EventType.TOUCH_BEGIN ? press() : Clutter.EVENT_PROPAGATE);
    button.connect('key-press-event', (_actor, event) =>
        [Clutter.KEY_Return, Clutter.KEY_space].includes(event.get_key_symbol())
            ? press() : Clutter.EVENT_PROPAGATE);
}

// Çevrimiçi Hesaplar'da Dosyalar anahtarı açık olan Google hesaplarının sürücüleri.
function googleDrives() {
    return Gio.VolumeMonitor.get().get_volumes()
        .filter(volume => volume.get_activation_root()?.has_uri_scheme('google-drive'));
}

// Sürücü bağlı değilse önce bağlar, sonra Dosyalar'da açar.
function openVolume(volume, app) {
    const open = () => openUri(volume.get_activation_root().get_uri(), app);
    if (volume.get_mount()) {
        open();
        return;
    }
    volume.mount(Gio.MountMountFlags.NONE, null, null, (_volume, result) => {
        try {
            volume.mount_finish(result);
        } catch (e) {
            if (!e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.ALREADY_MOUNTED)) {
                Main.notifyError('Google Drive bağlanamadı', e.message);
                return;
            }
        }
        open();
    });
}

// Telefondaki dosyalar kopyalanmaz; klasör telefonu gösterir.
async function openPhone(phones, name, folders) {
    try {
        const path = await phones.mount(name, folders);
        if (path)
            openUri(GLib.filename_to_uri(path, null));
    } catch (e) {
        Main.notifyError('Telefon açılamadı', e.message);
    }
}

// Dosyalar uygulamasının kendi çevirisi; adlar onun kenar çubuğuyla aynı kalır.
function filesText(text) {
    return GLib.dgettext('nautilus', text);
}

function specialUri(directory) {
    const path = GLib.get_user_special_dir(directory);
    return path && path !== GLib.get_home_dir() ? GLib.filename_to_uri(path, null) : null;
}

// İçerik açılmadan önce yenilenir; sonra değişirse konum kayar.
function refillOnOpen(menu, fill) {
    fill(menu);
    const open = menu.open;
    menu.open = animate => {
        if (!menu.isOpen) {
            menu.removeAll();
            fill(menu);
        }
        open.call(menu, animate);
    };
}

// Üst çubuk

class TopBar {
    constructor(path, settings) {
        this._path = path;
        this._settings = settings;
        this._written = new Set();
        this._menuButtons = [];
        const panel = Main.panel;
        panel.add_style_class_name('atolye-mac-bar');
        this._frost = new FrostedBar();
        this._menuFrost = new FrostedMenus();

        // Sol üstteki klasör simgesi; klasörleri ve çöp kutusunu açar
        const logoIcon = new St.Icon({
            style_class: 'system-status-icon atolye-mac-logo',
        });
        this._addMenuWidget(LOGO, 0, logoIcon, menu => this._fillPlaces(menu), 'Files');
        // atolye-start uyumluluğu
        Main.panel.statusArea[LOGO].menuRow = () => ['search', 'settings', 'lock', 'shutdown'];

        // Klasörün yanındaki cihazlar simgesi; telefon simgesi menüde ve bildirimlerde kalır
        const phoneIcon = this._icon('atolye-mac-phone-symbolic', 'phone-symbolic');
        this._phoneGicon = phoneIcon;
        this._phoneRecTimerId = 0;
        this._expandPairOnce = false;
        this._pairingSource = null;
        this._phones = new Phones(
            settings,
            () => this._syncPhone(),
            () => this._notifyPairingReady());
        this._phoneNotifications = new PhoneNotifications(this._phones, settings, phoneIcon);
        this._phoneIcon = new St.Icon({
            style_class: 'system-status-icon atolye-mac-logo',
        });
        this._phoneRecLabel = new St.Label({
            style_class: 'atolye-phone-rec-label',
            y_align: Clutter.ActorAlign.CENTER,
            visible: false,
        });
        this._phoneBox = new St.BoxLayout({style_class: 'atolye-phone-box'});
        this._phoneBox.add_child(this._phoneIcon);
        this._phoneBox.add_child(this._phoneRecLabel);
        this._phoneButton = this._addMenuWidget(PHONE, 1, this._phoneBox, menu => {
            const expandPair = this._expandPairOnce;
            this._expandPairOnce = false;
            fillPhoneMenu(
                menu, this._phones, this._phoneNotifications,
                (name, folders) => openPhone(this._phones, name, folders),
                phoneIcon, openUri, null, {settings, expandPair});
        }, 'Devices');
        this._phoneButton._delegate = {
            handleDragOver: source => {
                if (source === Main.xdndHandler && this._phones.activeNames.length > 0)
                    return DND.DragMotionResult.COPY_DROP;
                return DND.DragMotionResult.CONTINUE;
            },
            acceptDrop: (source, actor) => {
                const phone = this._phones.activeNames[0];
                if (!phone || !actor?._uriList)
                    return false;
                const paths = [];
                for (const raw of String(actor._uriList).split(/\r?\n/)) {
                    const trimmed = raw.trim();
                    if (!trimmed.startsWith('file://'))
                        continue;
                    try {
                        const [path] = GLib.filename_from_uri(trimmed);
                        if (path && GLib.file_test(path, GLib.FileTest.IS_REGULAR))
                            paths.push(path);
                    } catch {
                        // Geçersiz URI atlanır.
                    }
                }
                if (!paths.length)
                    return false;
                sendFilesToPhone(
                    this._phones, phone,
                    (name, folders) => openPhone(this._phones, name, folders),
                    this._phoneGicon, paths, this._settings).catch(logError);
                return true;
            },
        };
        try {
            this._notifSettings = new Gio.Settings({schema_id: 'org.gnome.desktop.notifications'});
            this._notifSettings.connectObject('changed::show-banners', () => {
                if (!this._settings.get_boolean('phone-dnd-sync'))
                    return;
                const showBanners = this._notifSettings.get_boolean('show-banners');
                const action = showBanners ? 'dnd-off' : 'dnd-on';
                for (const phone of this._phones.activeNames)
                    this._phones.control(phone, action).catch(logError);
            }, this);
        } catch {
            this._notifSettings = null;
        }
        this._syncPhone();

        this._timex = new TimexTimer(this._path, this._settings);
        const timexBtn = this._addMenuWidget(
            TIMEX_MENU, 2, this._timex.actor, menu => this._timex.fillMenu(menu), 'Timer');
        this._timex.attach(timexBtn);
        this.timer = this._timex;

        // Zamanlayıcının yanındaki GitHub simgesi; depolar
        this._github = new GitHub(settings);
        const githubIcon = new St.Icon({style_class: 'system-status-icon atolye-mac-logo'});
        this._addMenuWidget(GITHUB, 3, githubIcon, menu => fillGithubMenu(menu, this._github, openUri), 'Github');

        this._addTerminal();

        this._followIcon(logoIcon, 'files', 'atolye-mac-folder-symbolic', 'folder-open-symbolic');
        this._followIcon(this._phoneIcon, 'devices', 'atolye-mac-devices-symbolic', 'computer-symbolic');
        this._followIcon(this._timex.icon, 'timer', 'atolye-mac-timer-symbolic', 'alarm-symbolic');
        this._followIcon(githubIcon, 'github', 'atolye-mac-github-symbolic', 'folder-remote-symbolic');
        this._followIcon(this._terminalIcon, 'terminal', 'atolye-menu-terminal-symbolic', 'utilities-terminal-symbolic');
        this._addClockIcon();
        this._apps = new Map(); // masaüstü dosyasının adı: {button, icon}
        this._syncApps();

        this.arrange();
        const appsChanged = () => {
            this._syncApps();
            this.arrange();
        };
        Shell.AppSystem.get_default().connectObject('installed-changed', appsChanged, this);
        // Kilit ekranından dönünce GNOME öğeleri kendi yerine koyar.
        Main.sessionMode.connectObject('updated', () => {
            this.arrange();
            this._timex?.syncSession();
        }, this);
        settings.connectObject(
            'changed', () => this._apply(),
            'changed::bar-items', () => this.arrange(),
            'changed::bar-apps', appsChanged,
            'changed::bar-height', () => this._applyStyle(),
            'changed::custom-opacity', () => this._applyStyle(),
            'changed::bar-opacity', () => this._applyStyle(),
            this);
        Main.overview.connectObject(
            'showing', () => this._applyStyle(),
            'hidden', () => this._applyStyle(), this);
        // GNOME açılışta ve Etkinlikler kapanınca çubuğun stilini siler; geri konur.
        panel.connectObject('notify::style', () => {
            if (this._style && !panel.get_style()?.includes(this._style))
                this._setStyle(this._style);
        }, this);

        this._quiet = new WeakSet();
        for (const box of [panel._leftBox, panel._centerBox, panel._rightBox]) {
            box.connectObject('child-added', (_box, child) => this._quieten(child), this);
            box.get_children().forEach(child => this._quieten(child));
        }
    }

    // Cihazlar simgesi ekran kaydı sürerken kırmızı ve sürelidir.
    _syncPhone() {
        const connected = this._phones.activeNames.length > 0;
        const rec = this._phones.activeRecording();
        if (rec) {
            this._phoneIcon.add_style_class_name('atolye-phone-recording');
            this._phoneRecLabel.text = formatDuration(this._phones.recordingElapsedSeconds(rec.name));
            this._phoneRecLabel.show();
            if (!this._phoneRecTimerId) {
                this._phoneRecTimerId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 1, () => {
                    const active = this._phones.activeRecording();
                    if (!active) {
                        this._phoneRecTimerId = 0;
                        this._phoneRecLabel.hide();
                        this._phoneIcon.remove_style_class_name('atolye-phone-recording');
                        return GLib.SOURCE_REMOVE;
                    }
                    this._phoneRecLabel.text = formatDuration(
                        this._phones.recordingElapsedSeconds(active.name));
                    return GLib.SOURCE_CONTINUE;
                });
            }
            this._phoneButton.accessible_name = 'Telefon (ekran kaydı sürüyor)';
        } else {
            this._stopPhoneRecTimer();
            this._phoneIcon.remove_style_class_name('atolye-phone-recording');
            this._phoneRecLabel.hide();
            this._phoneButton.accessible_name = connected ? 'Telefon (bağlı)' : 'Telefon';
        }
        this._phoneNotifications?.syncPhones();
    }

    _stopPhoneRecTimer() {
        if (this._phoneRecTimerId) {
            GLib.source_remove(this._phoneRecTimerId);
            this._phoneRecTimerId = 0;
        }
    }

    _notifyPairingReady() {
        if (!this._pairingSource) {
            this._pairingSource = new MessageTray.Source({title: 'Telefon', icon: this._phoneGicon});
            this._pairingSource.connect('destroy', () => (this._pairingSource = null));
            Main.messageTray.add(this._pairingSource);
        }
        const notification = new MessageTray.Notification({
            source: this._pairingSource,
            title: 'Yeni telefon eşleştirmeye hazır',
            body: 'Eşleştirme kodunu girmek için tıklayın.',
        });
        notification.addAction('Eşleştir', () => {
            this._expandPairOnce = true;
            this._phoneButton.menu.open(true);
        });
        this._pairingSource.addNotification(notification);
    }

    _followIcon(icon, menu, name, fallback) {
        followIcon(this, this._path, this._settings, menu,
            gicon => (icon.gicon = gicon ?? this._icon(name, fallback)));
    }

    // Saatin simgesi yoktur; seçilirse yazının soluna girer.
    _addClockIcon() {
        const display = Main.panel.statusArea.dateMenu?._clockDisplay;
        if (!display)
            return;
        this._clockIcon = new St.Icon({
            style_class: 'system-status-icon atolye-mac-logo',
        });
        display.get_parent().insert_child_below(this._clockIcon, display);
        followIcon(this, this._path, this._settings, 'clock', gicon => {
            this._clockIcon.gicon = gicon;
            this._clockIcon.visible = !!gicon;
        });
    }

    _icon(name, fallback) {
        const iconPath = `${this._path}/icons/${name}.svg`;
        if (GLib.file_test(iconPath, GLib.FileTest.EXISTS))
            return Gio.icon_new_for_string(iconPath);
        return Gio.ThemedIcon.new(fallback);
    }

    // Çubukta vurgu yoktur; açık menüdeki vurguyu da stylesheet kapatır.
    _quieten(container) {
        const button = container.get_first_child();
        if (!(button instanceof PanelMenu.ButtonBox) || !button.track_hover)
            return;
        button.track_hover = false;
        this._quiet.add(button);
    }

    // Çubukta önce simge, hemen sağında ad durur.
    _addMenuWidget(role, position, child, fill, title) {
        const button = new PanelMenu.Button(0, role);
        const box = new St.BoxLayout({style_class: 'atolye-mac-titled'});
        box.add_child(child);
        box.add_child(new St.Label({text: title, y_align: Clutter.ActorAlign.CENTER}));
        button.add_child(box);
        button.accessible_name = title;
        button.menu.setSourceAlignment(0);
        refillOnOpen(button.menu, fill);
        Main.panel.addToStatusArea(role, button, position, 'left');
        this._menuButtons.push(button);
        return button;
    }

    // Menüsü yoktur, basınca terminal açılır.
    _addTerminal() {
        const button = new PanelMenu.Button(0.5, 'Terminal', true);
        this._terminalIcon = new St.Icon({style_class: 'system-status-icon atolye-mac-logo'});
        button.add_child(this._terminalIcon);
        onPress(button, openTerminal);
        Main.panel.addToStatusArea(TERMINAL, button, 0, 'center');
    }

    // Kullanıcının eklediği programlar. Kaldırılmış programın düğmesi gösterilmez;
    // yeniden kurulursa kendi yerine döner.
    _syncApps() {
        const system = Shell.AppSystem.get_default();
        const wanted = new Map(this._settings.get_value('bar-apps').deepUnpack()
            .filter(([id]) => system.lookup_app(id)));
        for (const [id, {button}] of this._apps) {
            if (wanted.has(id))
                continue;
            this._apps.delete(id);
            button.destroy();
        }
        for (const [id, value] of wanted) {
            const app = system.lookup_app(id);
            if (!this._apps.has(id))
                this._apps.set(id, this._addApp(id, app.get_name()));
            this._apps.get(id).icon.gicon = chosenIcon(this._path, value) ?? app.get_icon();
        }
    }

    // Program açıksa penceresi öne gelir.
    _addApp(id, name) {
        const button = new PanelMenu.Button(0.5, name, true);
        const icon = new St.Icon({
            style_class: 'system-status-icon atolye-mac-logo',
            fallback_icon_name: 'application-x-executable-symbolic',
        });
        button.add_child(icon);
        onPress(button, () => {
            Main.overview.hide();
            Shell.AppSystem.get_default().lookup_app(id)?.activate();
        });
        Main.panel.addToStatusArea(appRole(id), button, 0, 'left');
        return {button, icon};
    }

    // Aradaki boşluğun yarısı her menünün iki yanına konur. Çubuğun solundaki ilk öğenin
    // solunda ekran kenarına uzaklık durur; öğe bir menüyse uzaklık düğmenin içindedir,
    // böylece köşe tıklanabilir kalır.
    spaceMenus() {
        const side = this._settings.get_int('menu-spacing') / 2;
        const start = this._settings.get_int('menu-start');
        const box = Main.panel._leftBox;
        const first = box.get_children().find(child => child.visible)?.get_first_child();
        for (const button of this._menuButtons) {
            const outer = button === first ? 0 : side;
            const style = `-natural-hpadding: ${outer}px; -minimum-hpadding: ${outer}px;`;
            button.get_first_child().set_style(button === first
                ? `padding-left: ${start}px; padding-right: ${side}px;` : null);
            if (button.get_style() === style)
                continue;
            button.set_style(style);
            button.queue_relayout(); // St bu özelliklerin değişmesini yerleşim değişikliği saymaz
        }
        box.set_style(this._menuButtons.includes(first) ? null : `padding-left: ${start}px;`);
    }

    // Dosyalar uygulamasının kenar çubuğu: aynı sıra, simgeler ve adlar.
    _fillPlaces(menu) {
        menu.box.add_style_class_name('atolye-mac-places');
        const add = (label, icons, activate) => {
            const item = menu.addAction(label, activate, Gio.ThemedIcon.new_from_names(icons));
            item.setOrnament(PopupMenu.Ornament.HIDDEN);
        };
        const files = Gio.DesktopAppInfo.new(FILES_APP);
        // Bu adreslerin sistemde kayıtlı bir açıcısı yok; yalnızca Dosyalar tanır.
        const addFiles = (label, icons, uri) => files && add(label, icons, () => openUri(uri, files));

        add(filesText('Home'), ['user-home-symbolic'],
            () => openUri(GLib.filename_to_uri(GLib.get_home_dir(), null)));
        addFiles(filesText('Recent'), ['document-open-recent-symbolic'], 'recent:///');
        addFiles(filesText('Starred'), ['starred-symbolic'], 'starred:///');
        addFiles(filesText('Network'), ['network-computer-symbolic', 'network-workgroup-symbolic'],
            'x-network-view:///');
        add(filesText('Trash'), ['user-trash-symbolic'], () => openUri('trash:///'));
        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        for (const [directory, icon] of [
            [GLib.UserDirectory.DIRECTORY_DOCUMENTS, 'folder-documents-symbolic'],
            [GLib.UserDirectory.DIRECTORY_MUSIC, 'folder-music-symbolic'],
            [GLib.UserDirectory.DIRECTORY_PICTURES, 'folder-pictures-symbolic'],
            [GLib.UserDirectory.DIRECTORY_VIDEOS, 'folder-videos-symbolic'],
            [GLib.UserDirectory.DIRECTORY_DOWNLOAD, 'folder-download-symbolic'],
        ]) {
            const uri = specialUri(directory);
            if (uri) {
                add(GLib.path_get_basename(GLib.get_user_special_dir(directory)),
                    [icon, 'folder-symbolic'], () => openUri(uri));
            }
        }

        const drives = files ? googleDrives() : [];
        if (drives.length)
            menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        for (const drive of drives) {
            add(drives.length > 1 ? `Google Drive (${drive.get_name()})` : 'Google Drive',
                ['folder-remote-symbolic'], () => openVolume(drive, files));
        }
    }

    arrange() {
        Main.panel.statusArea.activities?.container.hide();
        placeItems(this._settings);
        Main.messageTray.bannerAlignment = Clutter.ActorAlign.CENTER;
        this._timex?.syncPanels();
        this._apply();
    }

    _apply() {
        applyVisibility(this._settings, BAR_KEYS);
        const showTimex = this._settings.get_boolean('show-timex') && !mergedPanel();
        const timexContainer = Main.panel.statusArea[TIMEX_MENU]?.container;
        if (timexContainer)
            timexContainer.visible = showTimex;
        if (!showTimex && this._timex?.isAlarming)
            this._timex.stop();
        this.spaceMenus();
        this._applyStyle();
        this._syncStart(this._settings.get_boolean('show-start'));
    }

    // Tek panelde solda başlat düğmesi varken ortadaki eşi görünmez.
    _syncStart(shown) {
        const panel = mergedPanel();
        if (!panel || !!panel.startShown === shown)
            return;
        panel.startShown = shown;
        panel.updateElementPositions();
    }

    _applyStyle() {
        const rules = [];
        // Opaklık sıfırsa çubuğun zemini yoktur; bulanıklık da çizilmez.
        const bare = this._settings.get_boolean('custom-opacity') &&
            this._settings.get_double('bar-opacity') === 0;
        this._frost.shown = !bare && !mergedPanel() && !Main.overview.visible &&
            !Main.sessionMode.isLocked;
        if (mergedPanel()) {
            this._setStyle('');
            return;
        }
        rules.push(`height: ${this._settings.get_int('bar-height')}px`);
        if (this._settings.get_boolean('custom-opacity') &&
            !Main.overview.visible && !Main.sessionMode.isLocked) {
            const opacity = this._settings.get_double('bar-opacity').toFixed(2);
            rules.push(`background-color: rgba(18,20,26,${opacity})`);
        }
        this._setStyle(rules.join('; '));
    }

    _setStyle(style) {
        const panel = Main.panel;
        const split = text => (text ?? '').split(';').map(rule => rule.trim()).filter(Boolean);
        const own = split(this._style);
        const others = split(panel.get_style())
            .filter(rule => !own.includes(rule) && !this._written.has(rule));
        this._style = style;
        own.forEach(rule => this._written.add(rule));
        const target = [...others, ...split(style)].join('; ') || null;
        if (panel.get_style() !== target)
            panel.set_style(target);
    }

    destroy() {
        this._settings.disconnectObject(this);
        Main.overview.disconnectObject(this);
        Main.panel.disconnectObject(this);
        for (const box of [Main.panel._leftBox, Main.panel._centerBox, Main.panel._rightBox]) {
            box.disconnectObject(this);
            for (const button of box.get_children().map(child => child.get_first_child())) {
                if (this._quiet.has(button))
                    button.track_hover = true;
            }
        }
        this._stopPhoneRecTimer();
        this._notifSettings?.disconnectObject(this);
        this._notifSettings = null;
        this._frost.destroy();
        this._menuFrost.destroy();
        this._phoneNotifications.destroy();
        this._phones.destroy();
        this._github.destroy();
        this._timex?.destroy();
        this._timex = null;
        this.timer = null;
        this._setStyle('');
        Main.sessionMode.disconnectObject(this);
        BAR_ROLES.forEach(role => Main.panel.statusArea[role]?.destroy());
        Shell.AppSystem.get_default().disconnectObject(this);
        this._apps.forEach(({button}) => button.destroy());
        this._apps.clear();
        this._clockIcon?.destroy();
        this._clockIcon = null;
        Main.panel._leftBox.set_style(null);
        Main.panel.remove_style_class_name('atolye-mac-bar');
        Main.panel._updatePanel();
        mergedPanel()?._moveClock('_centerBox', '_rightBox');
        this._syncStart(false);
    }
}

// Durum simgeleri: Pil, Wi-Fi, Spotlight (Arama), Denetim Merkezi ve güç düğmesi.

// GNOME'un pil ve Wi-Fi simgesinin dolu karşılığı; karşılığı yoksa null, temanınki kalır.
function solidIcon(path, name) {
    const file = name
        ?.replace(/^battery-level-(\d+)(-charging)?(-charged)?-symbolic$/, 'atolye-battery-$1$2')
        .replace(/^network-wireless-signal-(\w+)-symbolic$/, 'atolye-wifi-$1');
    if (!file || file === name)
        return null;
    const iconPath = `${path}/icons/${file}-symbolic.svg`;
    return GLib.file_test(iconPath, GLib.FileTest.IS_REGULAR)
        ? Gio.icon_new_for_string(iconPath) : null;
}

class StatusButtons {
    // changed: bir simgenin görünürlüğü değişince çağrılır
    constructor(path, settings, changed) {
        this._path = path;
        this._settings = settings;
        this._changed = changed;
        this._injections = new InjectionManager();
        this._quick = Main.panel.statusArea.quickSettings;
        if (!this._quick || this._setup())
            return;
        // GNOME göstergeleri eşzamansız kurar; oturum açılırken henüz hazır olmayabilir.
        this._waitId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 200, () => {
            if (!this._setup())
                return GLib.SOURCE_CONTINUE;
            this._waitId = 0;
            return GLib.SOURCE_REMOVE;
        });
    }

    _setup() {
        const {_system: system, _backgroundApps: last} = this._quick;
        if (!system || !last)
            return false;
        this._system = system;

        this._setupWifi();

        const powerIcon = this._mirrorIcon(system._indicator);
        const power = this._addButton(POWER, 'Pil', powerIcon, menu => this._fillPower(menu));
        replaceLiveIcon(this, this._path, this._settings, 'battery', powerIcon);
        const percentage = new St.Label({y_expand: true, y_align: Clutter.ActorAlign.CENTER});
        for (const property of ['text', 'visible']) {
            system._percentageLabel.bind_property(property, percentage, property,
                GObject.BindingFlags.SYNC_CREATE);
        }
        const box = power.get_first_child();
        box.add_style_class_name('power-status');
        box.add_child(percentage);

        // Spotlight arama düğmesi
        const searchBtn = new PanelMenu.Button(0.5, 'Ara', true);
        searchBtn.add_child(this._icon('search', 'atolye-menu-search'));
        const openSearch = () => {
            if (!running(START_UUIDS).some(start => start.openSearch?.())) {
                Main.overview.show();
                Main.overview.searchEntry.grab_key_focus();
            }
            return Clutter.EVENT_STOP;
        };
        searchBtn.connect('button-press-event', openSearch);
        searchBtn.connect('touch-event', (_actor, event) =>
            event.type() === Clutter.EventType.TOUCH_BEGIN ? openSearch() : Clutter.EVENT_PROPAGATE);
        searchBtn.connect('key-press-event', (_actor, event) =>
            [Clutter.KEY_Return, Clutter.KEY_space].includes(event.get_key_symbol())
                ? openSearch() : Clutter.EVENT_PROPAGATE);
        Main.panel.addToStatusArea(SEARCH, searchBtn, -1, 'right');
        Main.wm.addKeybinding('search-shortcut', this._settings,
            Meta.KeyBindingFlags.IGNORE_AUTOREPEAT,
            Shell.ActionMode.NORMAL | Shell.ActionMode.OVERVIEW,
            () => openSearch());

        this._addButton(SHUTDOWN, 'Kapat ya da yeniden başlat', this._icon('shutdown', 'atolye-mac-power'),
            menu => this._fillShutdown(menu)).add_style_class_name('atolye-mac-shutdown');
        // GNOME'un Denetim Merkezi'ndeki kapatma düğmesi; menüsü sistem satırının menüsüdür.
        const {_systemItem: row} = system;
        this._shutdownItem = row.child.get_children()
            .find(child => child.menu && child.menu === row.menu) ?? null;
        this._shutdownItem?.connectObject('notify::visible', () => this._syncShutdown(), this);

        const kept = KEPT_INDICATORS.map(name => this._quick[name]).filter(Boolean);
        this._kept = kept;
        const indicators = this._quick._indicators;
        this._hidden = indicators.get_children().filter(child =>
            child._syncIndicatorsVisible && !kept.includes(child));
        for (const indicator of this._hidden) {
            indicator.connectObject('notify::visible', () => indicator.hide(), this);
            indicator.hide();
        }
        this._centerIcon = this._icon('control-center', 'atolye-control-center');
        indicators.add_child(this._centerIcon);
        for (const indicator of kept)
            indicator.connectObject('notify::visible', () => this._syncCenter(), this);

        this.arrange();
        Main.sessionMode.connectObject('updated', () => this.arrange(), this);
        this._settings.connectObject('changed', () => this._apply(),
            this);
        return true;
    }

    _icon(item, name) {
        const icon = new St.Icon({style_class: 'system-status-icon'});
        const standard = Gio.icon_new_for_string(`${this._path}/icons/${name}-symbolic.svg`);
        followIcon(this, this._path, this._settings, item, gicon => (icon.gicon = gicon ?? standard));
        return icon;
    }

    _apply() {
        applyVisibility(this._settings, STATUS_KEYS);
        this._syncCenter();
        this._syncShutdown();
        this._wifi?._sync();
    }

    // Düğme çubuktayken Denetim Merkezi'nde ikinci kez görünmez.
    _syncShutdown() {
        if (this._settings.get_boolean('show-shutdown'))
            this._shutdownItem?.hide();
        else
            this._shutdownItem?._sync();
    }

    // Kamera, mikrofon gibi uyarılar Denetim Merkezi kapalıyken de görünür.
    _syncCenter() {
        const show = this._settings.get_boolean('show-control-center');
        this._centerIcon.visible = show;
        this._quick.container.visible = show || this._kept.some(child => child.visible);
        this._changed();
    }

    _setupWifi() {
        const toggle = this._quick._network?._wirelessToggle;
        if (!toggle)
            return;
        this._wifi = toggle;
        const settings = this._settings;
        const icon = new St.Icon({style_class: 'system-status-icon'});
        toggle.bind_property_full('icon-name', icon, 'gicon', GObject.BindingFlags.SYNC_CREATE,
            (_binding, name) => [true, solidIcon(this._path, name) ?? Gio.ThemedIcon.new(name || 'network-wireless-symbolic')],
            null);
        const button = this._addButton(WIFI, 'Wi-Fi', icon, menu => this._fillWifi(menu));
        replaceLiveIcon(this, this._path, settings, 'wifi', icon);
        button.menu.connect('open-state-changed', (_menu, isOpen) => {
            if (isOpen && toggle._client)
                toggle._startScanning();
            else
                toggle._stopScanning();
        });
        button.visible = toggle.visible;
        this._injections.overrideMethod(toggle, '_sync', original => function (...args) {
            original.apply(this, args);
            button.visible = this.visible;
            if (settings.get_boolean('show-wifi'))
                this.hide();
        });
    }

    _fillWifi(menu) {
        const toggle = this._wifi;
        const client = toggle._client;
        if (!client)
            return;

        const power = new PopupMenu.PopupSwitchMenuItem('Wi-Fi', client.wireless_enabled);
        power.activate = () => power.toggle();
        power.setSensitive(toggle.reactive);
        power.connect('toggled', (_item, state) => (client.wireless_enabled = state));
        menu.addMenuItem(power);
        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem('Ağlar'));

        const section = new PopupMenu.PopupMenuSection();
        menu.addMenuItem(section);
        let shown = null;
        const sync = () => {
            const networks = !client.wireless_enabled ? [] : [...toggle._items.values()]
                .flatMap(device => [...device._itemSorter])
                .filter(item => item.visible)
                .map(item => item.network);
            if (shown?.length === networks.length && networks.every(net => shown.includes(net)))
                return;
            shown = networks;
            section.removeAll();
            networks.forEach(network => this._addNetwork(section, network));
            if (!networks.length) {
                section.addMenuItem(new PopupMenu.PopupMenuItem(
                    client.wireless_enabled ? 'Ağ aranıyor…' : 'Wi-Fi kapalı',
                    {reactive: false, can_focus: false}));
            }
        };
        let syncId = 0;
        const syncSoon = () => {
            syncId ||= GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
                syncId = 0;
                sync();
                return GLib.SOURCE_REMOVE;
            });
        };
        client.connectObject('notify::wireless-enabled', () => {
            power.setToggleState(client.wireless_enabled);
            syncSoon();
        }, section.actor);
        for (const device of toggle._items.keys()) {
            device.connectObject(
                'access-point-added', syncSoon,
                'access-point-removed', syncSoon,
                section.actor);
        }
        section.actor.connect('destroy', () => {
            if (syncId)
                GLib.source_remove(syncId);
        });
        sync();

        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        menu.addSettingsAction('Tüm ağlar', 'gnome-wifi-panel.desktop');
    }

    _addNetwork(section, network) {
        const item = new PopupMenu.PopupMenuItem(network.name);
        const signal = new St.Icon({style_class: 'popup-menu-icon'});
        item.insert_child_below(signal, item.label);
        item.label.x_expand = true;
        item.add_child(new St.Icon({
            icon_name: 'network-wireless-encrypted-symbolic',
            style_class: 'atolye-mac-lock',
            visible: network.secure,
        }));
        const syncActive = () => item.setOrnament(network.is_active
            ? PopupMenu.Ornament.CHECK : PopupMenu.Ornament.NONE);
        const syncSignal = () => (signal.icon_name = network.icon_name);
        network.connectObject(
            'notify::is-active', syncActive,
            'notify::icon-name', syncSignal, item);
        syncActive();
        syncSignal();
        item.connect('activate', () => {
            if (!network.is_active)
                network.activate();
        });
        section.addMenuItem(item);
    }

    _mirrorIcon(indicator) {
        const icon = new St.Icon({style_class: 'system-status-icon'});
        indicator.bind_property('fallback-icon-name', icon, 'fallback-icon-name',
            GObject.BindingFlags.SYNC_CREATE);
        indicator.bind_property_full('gicon', icon, 'gicon', GObject.BindingFlags.SYNC_CREATE,
            (_binding, gicon) => [true, solidIcon(this._path, gicon?.get_names?.()[0]) ?? gicon],
            null);
        return icon;
    }

    _addButton(role, name, icon, fill) {
        const button = new PanelMenu.Button(0.5, name);
        const box = new St.BoxLayout({style_class: 'panel-status-indicators-box'});
        box.add_child(icon);
        button.add_child(box);
        refillOnOpen(button.menu, fill);
        Main.panel.addToStatusArea(role, button, -1, 'right');
        return button;
    }

    arrange() {
        if (!this._centerIcon)
            return;
        placeItems(this._settings);
        this._apply();
    }

    _fillShutdown(menu) {
        menu.box.add_style_class_name('atolye-mac-session');
        const actions = SystemActions.getDefault();
        const add = (label, icon, property, activate) => {
            // Çizgi simgeler kendi renginde çizilir; '-symbolic' olsalar GNOME içlerini doldururdu.
            const item = menu.addAction(label, activate, Gio.icon_new_for_string(
                `${this._path}/icons/atolye-session-${icon}.svg`));
            item.setOrnament(PopupMenu.Ornament.HIDDEN);
            // İzinler sonradan gelebilir; menü açıkken de güncel kalır.
            actions.bind_property(property, item, 'visible', GObject.BindingFlags.SYNC_CREATE);
        };
        add('Uyku', 'sleep', 'can-suspend', () => actions.activateSuspend());
        add('Yeniden başlat…', 'restart', 'can-restart', () => actions.activateRestart());
        add('Kapat…', 'shutdown', 'can-power-off', () => actions.activatePowerOff());
        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        add('Oturumu kapat…', 'logout', 'can-logout', () => actions.activateLogout());
        add('Kullanıcı değiştir…', 'switch-user', 'can-switch-user', () => actions.activateSwitchUser());
        actions.forceUpdate();
    }

    _fillPower(menu) {
        const battery = this._system._systemItem.powerToggle._proxy;
        if (battery.IsPresent) {
            menu.addMenuItem(new PopupMenu.PopupMenuItem(this._batteryText(battery),
                {reactive: false, can_focus: false}));
        }

        const toggle = this._quick._powerProfiles?.quickSettingsItems[0];
        const profiles = toggle?._proxy.g_name_owner ? [...toggle._profileItems] : [];
        if (profiles.length) {
            menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem('Güç modu'));
            for (const [profile, source] of profiles) {
                this._addChoice(menu, source.label.text, profile === toggle._proxy.ActiveProfile,
                    () => (toggle._proxy.ActiveProfile = profile));
            }
        }
        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        menu.addSettingsAction('Güç ayarları', 'gnome-power-panel.desktop');
    }

    _addChoice(menu, label, checked, activate) {
        const item = menu.addAction(label, activate);
        item.setOrnament(checked ? PopupMenu.Ornament.CHECK : PopupMenu.Ornament.NONE);
    }

    _batteryText({Percentage, State, TimeToEmpty, TimeToFull}) {
        const time = seconds => {
            const minutes = Math.round(Number(seconds) / 60);
            const hours = Math.floor(minutes / 60);
            return hours ? `${hours} sa ${minutes % 60} dk` : `${minutes} dk`;
        };
        let state = '';
        if (State === UPower.DeviceState.FULLY_CHARGED)
            state = ' · dolu';
        else if (State === UPower.DeviceState.CHARGING)
            state = TimeToFull > 0 ? ` · ${time(TimeToFull)} sonra dolu` : ' · şarj oluyor';
        else if (TimeToEmpty > 0)
            state = ` · ${time(TimeToEmpty)} kaldı`;
        return `Pil %${Math.floor(Percentage)}${state}`;
    }

    destroy() {
        Main.wm.removeKeybinding('search-shortcut');
        if (this._waitId)
            GLib.source_remove(this._waitId);
        this._waitId = 0;
        Main.sessionMode.disconnectObject(this);
        this._settings.disconnectObject(this);
        this._injections.clear();
        for (const role of STATUS_ROLES)
            Main.panel.statusArea[role]?.destroy();
        if (!this._centerIcon)
            return;
        this._quick._indicators.get_children().forEach(child => child.disconnectObject(this));
        this._shutdownItem?.disconnectObject(this);
        this._shutdownItem?._sync();
        this._shutdownItem = null;
        this._centerIcon.destroy();
        this._quick.container.show();
        this._wifi?._sync();
        this._hidden.forEach(indicator => indicator._syncIndicatorsVisible());
    }
}

// Dock

class DockExtras {
    constructor(panel, settings) {
        this._panel = panel;
        this._settings = settings;
        this._cancellable = new Gio.Cancellable();
        this._icons = [];
        const vertical = !!panel.geom.vertical;

        this.actor = new St.BoxLayout({
            style_class: vertical
                ? 'atolye-mac-dock-extras atolye-mac-dock-extras-vertical'
                : 'atolye-mac-dock-extras',
            orientation: vertical ? Clutter.Orientation.VERTICAL : Clutter.Orientation.HORIZONTAL,
        });
        this._separator = new St.Widget({
            style_class: vertical ? 'atolye-mac-separator-vertical' : 'atolye-mac-separator',
            y_expand: !vertical,
            x_expand: vertical,
        });
        this.actor.add_child(this._separator);

        const downloads = specialUri(GLib.UserDirectory.DIRECTORY_DOWNLOAD);
        if (downloads)
            this._add('folder-download', 'İndirilenler', downloads);
        this._trash = this._add('user-trash', 'Çöp Kutusu', 'trash:///');

        panel._rightBox.add_child(this.actor);
        this.actor.visible = this._settings.get_boolean('show-dock-extras');
        this._settings.connectObject('changed::show-dock-extras', () => {
            if (!this.gone)
                this.actor.visible = this._settings.get_boolean('show-dock-extras');
        }, this);

        this.syncSize();
        this._followSpacing();
        this.actor.connect('notify::allocation', () => {
            this._sizeId ||= GLib.timeout_add(GLib.PRIORITY_DEFAULT, 200, () => {
                this._sizeId = 0;
                this.syncSize();
                return GLib.SOURCE_REMOVE;
            });
        });
        this.actor.connect('destroy', () => this._release());

        const trash = Gio.File.new_for_uri('trash:///');
        try {
            this._monitor = trash.monitor_directory(Gio.FileMonitorFlags.NONE, null);
            this._monitor.connect('changed', () => this._syncTrash(trash));
        } catch (e) {
            console.warn(`Atölye Mac: çöp kutusu izlenemiyor: ${e.message}`);
        }
        this._syncTrash(trash);
    }

    _add(iconName, name, uri) {
        const icon = new St.Icon({icon_name: iconName});
        this._icons.push(icon);
        const button = new St.Button({
            style_class: 'atolye-mac-dock-item',
            child: icon,
            accessible_name: name,
            can_focus: true,
            y_align: Clutter.ActorAlign.CENTER,
            x_align: Clutter.ActorAlign.CENTER,
        });
        button.connect('clicked', () => {
            Main.overview.hide();
            openUri(uri);
        });
        this.actor.add_child(button);
        return icon;
    }

    _followSpacing() {
        const [panel] = running(PANEL_UUIDS);
        if (!panel)
            return;
        this._panelSettings = panel.getSettings('org.gnome.shell.extensions.dash-to-panel');
        const vertical = !!this._panel.geom.vertical;
        const sync = () => {
            const side = 4 + this._panelSettings.get_int('appicon-margin') +
                this._panelSettings.get_int('appicon-padding');
            const style = vertical ? `padding: ${side}px 0;` : `padding: 0 ${side}px;`;
            this._icons.forEach(icon => icon.get_parent().set_style(style));
        };
        this._panelSettings.connectObject('changed::appicon-margin', sync,
            'changed::appicon-padding', sync,
            'changed::trans-use-custom-opacity', () => this._syncBare(),
            'changed::trans-panel-opacity', () => this._syncBare(), this);
        sync();
        this._syncBare();
    }

    syncSize() {
        const size = this._panel.taskbar?.iconSize;
        if (size && !this.gone)
            this._icons.forEach(icon => (icon.icon_size = size));
        // Çerçeve çizgisi yalnızca ekranın kenarlarından ayrık duran panelde olur.
        const {panel, isMerged, geom} = this._panel;
        if (!this.gone && (!isMerged || geom.dockMode))
            panel.add_style_class_name('atolye-mac-dock');
        else if (!this.gone)
            panel.remove_style_class_name('atolye-mac-dock');
        this._syncBare();
    }

    // Opaklık sıfırsa Dock'un zemini yoktur; çerçevesi ve gölgesi de çizilmez.
    _syncBare() {
        const settings = this._panelSettings;
        if (this.gone || !settings)
            return;
        if (settings.get_boolean('trans-use-custom-opacity') &&
            settings.get_double('trans-panel-opacity') === 0)
            this._panel.panel.add_style_class_name('atolye-mac-bare');
        else
            this._panel.panel.remove_style_class_name('atolye-mac-bare');
    }

    _syncTrash(trash) {
        trash.query_info_async('trash::item-count', Gio.FileQueryInfoFlags.NONE,
            GLib.PRIORITY_DEFAULT, this._cancellable, (file, result) => {
                try {
                    const count = file.query_info_finish(result)
                        .get_attribute_uint32('trash::item-count');
                    this._trash.icon_name = count ? 'user-trash-full' : 'user-trash';
                } catch (e) {
                    if (!e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                        console.warn(`Atölye Mac: çöp kutusu okunamadı: ${e.message}`);
                }
            });
    }

    _release() {
        this.gone = true;
        if (this._sizeId)
            GLib.source_remove(this._sizeId);
        this._sizeId = 0;
        this._settings.disconnectObject(this);
        this._panelSettings?.disconnectObject(this);
        this._cancellable.cancel();
        this._monitor?.cancel();
        this._monitor = null;
    }

    destroy() {
        if (this.gone)
            return;
        this._panel.panel.remove_style_class_name('atolye-mac-dock');
        this._panel.panel.remove_style_class_name('atolye-mac-bare');
        this.actor.destroy();
    }
}

export default class AtolyeMacExtension extends GuardedExtension {
    _startComponent() {
        this._settings = this.getSettings('org.gnome.shell.extensions.atolye-mac');
        this._moveOldSettings();
        this._topBar = new TopBar(this.path, this._settings);
        this._statusButtons = new StatusButtons(this.path, this._settings,
            () => this._topBar.spaceMenus());
        this._widgets = new DesktopWidgets(this._settings, this._topBar.timer);
        this._extras = [];
        this._panelWatchId = Main.extensionManager.connect('extension-state-changed',
            () => this._syncSoon());
        this._syncSoon();
    }

    // Eski sıra ve saat ayarı bir kez bar-items ayarına taşınır.
    _moveOldSettings() {
        const settings = this._settings;
        const old = ['status-order', 'clock-in-status'];
        if (old.every(key => settings.get_user_value(key) === null))
            return;
        if (settings.get_user_value('bar-items') === null) {
            settings.set_strv('bar-items', fromOldSettings(
                settings.get_strv('status-order'), settings.get_boolean('clock-in-status')));
        }
        old.forEach(key => settings.reset(key));
    }

    _stopComponent() {
        Main.extensionManager.disconnect(this._panelWatchId);
        if (this._syncId)
            GLib.source_remove(this._syncId);
        this._syncId = 0;
        this._detach();
        this._widgets?.destroy();
        this._widgets = null;
        this._statusButtons.destroy();
        this._statusButtons = null;
        this._topBar.destroy();
        this._topBar = null;
        this._settings = null;
    }

    _syncSoon() {
        this._syncPanels();
        this._syncsLeft = 10;
        this._syncId ||= GLib.timeout_add(GLib.PRIORITY_DEFAULT, 500, () => {
            this._syncPanels();
            if (--this._syncsLeft > 0)
                return GLib.SOURCE_CONTINUE;
            this._syncId = 0;
            return GLib.SOURCE_REMOVE;
        });
    }

    _syncPanels() {
        this._extras.forEach(extras => extras.syncSize());
        const source = global.dashToPanel ?? null;
        if (source === this._source)
            return;
        this._detach();
        this._source = source;
        if (!source) {
            this._arrange();
            return;
        }
        this._panelsId = source.connect('panels-created', () => this._attach());
        this._attach();
    }

    _attach() {
        this._extras.forEach(extras => extras.destroy());
        this._extras = (this._source.panels ?? [])
            .filter(panel => panel.panel !== Main.panel || panel.isMerged)
            .map(panel => new DockExtras(panel, this._settings));
        this._forgetBlur();
        this._arrange();
    }

    _forgetBlur() {
        const enabled = global.settings.get_strv('enabled-extensions');
        const [panel] = running(PANEL_UUIDS);
        if (!panel || !enabled.includes(OLD_BLUR))
            return;
        const settings = panel.getSettings('org.gnome.shell.extensions.dash-to-panel');
        const opacity = settings.get_boolean('trans-use-custom-opacity')
            ? settings.get_double('trans-panel-opacity') : 0;
        settings.set_double('trans-panel-opacity',
            Math.round((1 - (1 - opacity) * OLD_BLUR_BRIGHTNESS) * 20) / 20);
        settings.set_boolean('trans-use-custom-opacity', true);
        global.settings.set_strv('enabled-extensions',
            enabled.filter(uuid => uuid !== OLD_BLUR));
    }

    _arrange() {
        this._topBar.arrange();
        this._statusButtons.arrange();
    }

    _detach() {
        this._extras.forEach(extras => extras.destroy());
        this._extras = [];
        this._source?.disconnect(this._panelsId);
        this._source = null;
    }
}
