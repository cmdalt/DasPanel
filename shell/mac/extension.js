// SPDX-License-Identifier: GPL-3.0-or-later
// Üst çubuğu ve Atölye Panel dock'unu macOS düzenine getirir.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Meta from 'gi://Meta';
import Pango from 'gi://Pango';
import Shell from 'gi://Shell';
import St from 'gi://St';
import UPower from 'gi://UPowerGlib';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import * as SystemActions from 'resource:///org/gnome/shell/misc/systemActions.js';
import {InjectionManager} from 'resource:///org/gnome/shell/extensions/extension.js';
import {ExtensionState} from 'resource:///org/gnome/shell/misc/extensionUtils.js';

import {GuardedExtension} from './guard.js';
import {TimexTimer} from './timex.js';
import {DesktopWidgets, openWidgetSettings} from './widgets.js';

// Atölye'nin içindekiler ve aynı işi yapan ayrı eklentiler.
const START_UUIDS = ['atolye-start@atolye.org', 'atolye-baslat@atolye.org'];
const PANEL_UUIDS = ['atolye-panel@atolye.org', 'dash-to-panel@jderose9.github.com'];
// 0.11.0'da kaldırılan bulanıklık bileşeni ve onun karartma payı
const OLD_BLUR = 'atolye-blur@atolye.org';
const OLD_BLUR_BRIGHTNESS = 0.6;

const LOGO = 'atolye-mac-logo';
const APP_MENU = 'atolye-mac-app';
const FILE_MENU = 'atolye-mac-file';
const VIEW_MENU = 'atolye-mac-view';
const GO_MENU = 'atolye-mac-go';
const WINDOW_MENU = 'atolye-mac-window';
const TIMEX_MENU = 'atolye-mac-timex';
const SEARCH = 'atolye-mac-search';
const WIFI = 'atolye-mac-wifi';
const POWER = 'atolye-mac-power';

const LEFT_ROLES = [LOGO, APP_MENU, FILE_MENU, VIEW_MENU, GO_MENU, WINDOW_MENU, TIMEX_MENU];
const APP_MENU_ROLES = [APP_MENU, FILE_MENU, VIEW_MENU, GO_MENU, WINDOW_MENU];
const STATUS_ROLES = [WIFI, POWER, SEARCH];

// status-order ayarındaki adlar
const ORDER = {
    'clock': 'dateMenu',
    'wifi': WIFI,
    'battery': POWER,
    'search': SEARCH,
    'control-center': 'quickSettings',
};
const DEFAULT_STATUS_ORDER = ['battery', 'wifi', 'search', 'control-center', 'clock'];

// Mikrofon, kamera, konum ve ekran paylaşımı kullanılırken çubukta görünmeye devam eder.
const KEPT_INDICATORS = ['_remoteAccess', '_camera', '_volumeInput', '_location', '_unsafeMode'];

const LEFT_KEYS = {
    [LOGO]: 'show-start',
    dateMenu: 'show-clock',
};
const STATUS_KEYS = {
    [WIFI]: 'show-wifi',
    [POWER]: 'show-battery',
    [SEARCH]: 'show-search',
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

// Ayardaki sıra; adı geçmeyenler varsayılan sırada kendinden önce gelenin yanına girer.
function order(settings, key, names) {
    const known = [...new Set(settings.get_strv(key))].filter(name => names.includes(name));
    names.forEach((name, index) => {
        if (!known.includes(name))
            known.splice(index ? known.indexOf(names[index - 1]) + 1 : 0, 0, name);
    });
    return known;
}

// Düğmelerin kendi görünürlüğü donanıma bağlı olabilir; bu yüzden kapsayıcıları gizlenir.
function applyVisibility(settings, keys) {
    for (const [role, key] of Object.entries(keys)) {
        const container = Main.panel.statusArea[role]?.container;
        if (container)
            container.visible = settings.get_boolean(key);
    }
}

function openUri(uri) {
    try {
        Gio.AppInfo.launch_default_for_uri(uri, global.create_app_launch_context(0, -1));
    } catch (e) {
        Main.notifyError('Açılamadı', e.message);
    }
}

function specialUri(directory) {
    const path = GLib.get_user_special_dir(directory);
    return path && path !== GLib.get_home_dir() ? GLib.filename_to_uri(path, null) : null;
}

function launchAppId(id) {
    Main.overview.hide();
    Shell.AppSystem.get_default().lookup_app(id)?.activate();
}

function launchTerminal() {
    Main.overview.hide();
    for (const id of ['org.gnome.Terminal.desktop', 'org.gnome.Console.desktop', 'ptyxis.desktop']) {
        const app = Shell.AppSystem.get_default().lookup_app(id);
        if (app) {
            app.open_new_window(-1);
            return;
        }
    }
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
        this._tracker = Shell.WindowTracker.get_default();
        const panel = Main.panel;
        panel.add_style_class_name('atolye-mac-bar');

        // Sol üst sistem logosu ve macOS sistem menüsü
        const logoIcon = new St.Icon({
            gicon: this._logoGIcon(),
            style_class: 'system-status-icon atolye-mac-logo',
        });
        this._addMenuWidget(LOGO, 0, logoIcon, menu => this._fillSystem(menu));
        // atolye-start uyumluluğu
        Main.panel.statusArea[LOGO].menuRow = () => ['search', 'settings', 'lock', 'shutdown'];

        // Etkin uygulama menüsü
        this._appLabel = new St.Label({
            text: 'Masaüstü',
            style_class: 'atolye-mac-app-label',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._appLabel.clutter_text.ellipsize = Pango.EllipsizeMode.END;
        this._addMenuWidget(APP_MENU, 1, this._appLabel, menu => this._fillApp(menu));

        // İşlevsel macOS üst menüleri
        this._addMenu(FILE_MENU, 2, 'Dosya', menu => this._fillFile(menu));
        this._addMenu(VIEW_MENU, 3, 'Görünüm', menu => this._fillView(menu));
        this._addMenu(GO_MENU, 4, 'Git', menu => this._fillGo(menu));
        this._addMenu(WINDOW_MENU, 5, 'Pencere', menu => this._fillWindow(menu));

        this._timex = new TimexTimer(this._settings, () => this._applyStyle());
        const timexBtn = this._addMenuWidget(
            TIMEX_MENU, 6, this._timex.label, menu => this._timex.fillMenu(menu));
        this._timex.attach(timexBtn);

        this._tracker.connectObject('notify::focus-app', () => this._syncAppLabel(), this);
        global.display.connectObject('notify::focus-window', () => this._syncAppLabel(), this);
        this._syncAppLabel();

        this.arrange();
        // Kilit ekranından dönünce GNOME öğeleri kendi yerine koyar.
        Main.sessionMode.connectObject('updated', () => {
            this.arrange();
            this._timex?.syncSession();
        }, this);
        settings.connectObject(
            'changed', () => this._apply(),
            'changed::clock-in-status', () => this.arrange(),
            'changed::bar-height', () => this._applyStyle(),
            'changed::custom-opacity', () => this._applyStyle(),
            'changed::bar-opacity', () => this._applyStyle(),
            'changed::show-app-menus', () => this._apply(),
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

    _logoGIcon() {
        const iconPath = `${this._path}/icons/atolye-mac-logo-symbolic.svg`;
        if (GLib.file_test(iconPath, GLib.FileTest.EXISTS))
            return Gio.icon_new_for_string(iconPath);
        return Gio.ThemedIcon.new('start-here-symbolic');
    }

    // Çubukta üzerine gelince vurgu yoktur; açık menüde ince vurgu stylesheet'ten gelir.
    _quieten(container) {
        const button = container.get_first_child();
        if (!(button instanceof PanelMenu.ButtonBox) || !button.track_hover)
            return;
        button.track_hover = false;
        this._quiet.add(button);
    }

    _addMenuWidget(role, position, child, fill) {
        const button = new PanelMenu.Button(0, role);
        button.add_child(child);
        button.menu.setSourceAlignment(0);
        refillOnOpen(button.menu, fill);
        Main.panel.addToStatusArea(role, button, position, 'left');
        return button;
    }

    _addMenu(role, position, name, fill) {
        const label = new St.Label({text: name, y_align: Clutter.ActorAlign.CENTER});
        label.clutter_text.ellipsize = Pango.EllipsizeMode.NONE;
        return this._addMenuWidget(role, position, label, fill);
    }

    _focusedApp() {
        return this._tracker?.focus_app ?? null;
    }

    _focusedWindow() {
        return global.display.get_focus_window() ?? null;
    }

    _syncAppLabel() {
        const app = this._focusedApp();
        this._appLabel.text = app ? app.get_name() : 'Masaüstü';
    }

    _fillSystem(menu) {
        const actions = SystemActions.getDefault();
        actions.forceUpdate();
        const addAction = (label, property, activate) => {
            const item = menu.addAction(label, activate);
            actions.bind_property(property, item, 'visible', GObject.BindingFlags.SYNC_CREATE);
        };

        menu.addAction('Bu Bilgisayar Hakkında', () => launchAppId('org.gnome.Settings.desktop'));
        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        menu.addAction('Sistem Ayarları…', () => launchAppId('org.gnome.Settings.desktop'));
        menu.addAction('Atölye…', () => launchAppId('org.atolye.Atolye.desktop'));
        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        menu.addAction('Uygulamalar', () => {
            if (!running(START_UUIDS).some(start => start.toggleStartMenu?.()))
                Main.overview.showApps();
        });
        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        addAction('Uyku', 'can-suspend', () => actions.activateSuspend());
        addAction('Yeniden Başlat…', 'can-restart', () => actions.activateRestart());
        addAction('Kapat…', 'can-power-off', () => actions.activatePowerOff());
        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        addAction('Ekranı Kilitle', 'can-lock-screen', () => actions.activateLockScreen());
        addAction('Oturumu Kapat…', 'can-logout', () => actions.activateLogout());
    }

    _fillApp(menu) {
        const app = this._focusedApp();
        if (app) {
            if (app.can_open_new_window()) {
                menu.addAction('Yeni Pencere', () => {
                    Main.overview.hide();
                    app.open_new_window(-1);
                });
            }
            const win = this._focusedWindow();
            if (win?.can_minimize())
                menu.addAction('Gizle', () => win.minimize());
            menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
            menu.addAction(`${app.get_name()} Uygulamasından Çık`, () => app.request_quit());
        } else {
            menu.addAction('Dosyaları Aç', () => openUri(GLib.filename_to_uri(GLib.get_home_dir(), null)));
            menu.addAction('Dock ve Top Panel Ayarları…', () => launchAppId('org.atolye.Atolye.desktop'));
        }
    }

    _fillFile(menu) {
        menu.addAction('Yeni Dosya Penceresi', () => openUri(GLib.filename_to_uri(GLib.get_home_dir(), null)));
        menu.addAction('Yeni Uçbirim', () => launchTerminal());
        const win = this._focusedWindow();
        if (win?.can_close()) {
            menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
            menu.addAction('Etkin Pencereyi Kapat', () => win.delete(global.get_current_time()));
        }
    }

    _fillView(menu) {
        const widgetsItem = new PopupMenu.PopupSwitchMenuItem(
            "Masaüstü Widget'ları", this._settings.get_boolean('show-widgets'));
        widgetsItem.connect('toggled', (_item, state) =>
            this._settings.set_boolean('show-widgets', state));
        menu.addMenuItem(widgetsItem);

        const lockWidgetsItem = new PopupMenu.PopupSwitchMenuItem(
            "Widget'ları Kilitle", this._settings.get_boolean('widgets-locked'));
        lockWidgetsItem.connect('toggled', (_item, state) =>
            this._settings.set_boolean('widgets-locked', state));
        menu.addMenuItem(lockWidgetsItem);

        menu.addAction('Widget Ayarları…', () => openWidgetSettings());

        const [panelExt] = running(PANEL_UUIDS);
        if (panelExt) {
            const pSettings = panelExt.getSettings('org.gnome.shell.extensions.dash-to-panel');
            const autoHide = new PopupMenu.PopupSwitchMenuItem(
                "Dock'u Otomatik Gizle", pSettings.get_boolean('intellihide'));
            autoHide.connect('toggled', (_item, state) => {
                if (state && !pSettings.get_boolean('intellihide-hide-from-windows') &&
                    !pSettings.get_boolean('intellihide-hide-from-monitor-windows')) {
                    pSettings.set_boolean('intellihide-hide-from-windows', true);
                    pSettings.set_string('intellihide-behaviour', 'ALL_WINDOWS');
                }
                pSettings.set_boolean('intellihide', state);
            });
            menu.addMenuItem(autoHide);
        }

        const win = this._focusedWindow();
        if (win) {
            menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
            const fsLabel = win.is_fullscreen() ? 'Tam Ekrandan Çık' : 'Tam Ekran';
            menu.addAction(fsLabel, () => {
                if (win.is_fullscreen())
                    win.unmake_fullscreen();
                else
                    win.make_fullscreen();
            });
        }
    }

    _fillGo(menu) {
        const add = (label, uri) => uri && menu.addAction(label, () => openUri(uri));
        add('Ev Klasörü', GLib.filename_to_uri(GLib.get_home_dir(), null));
        add('Masaüstü', specialUri(GLib.UserDirectory.DIRECTORY_DESKTOP));
        add('Belgeler', specialUri(GLib.UserDirectory.DIRECTORY_DOCUMENTS));
        add('İndirilenler', specialUri(GLib.UserDirectory.DIRECTORY_DOWNLOAD));
        add('Resimler', specialUri(GLib.UserDirectory.DIRECTORY_PICTURES));
        add('Müzik', specialUri(GLib.UserDirectory.DIRECTORY_MUSIC));
        add('Videolar', specialUri(GLib.UserDirectory.DIRECTORY_VIDEOS));
        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        add('Çöp Kutusu', 'trash:///');
    }

    _fillWindow(menu) {
        const win = this._focusedWindow();
        if (win) {
            if (win.can_minimize())
                menu.addAction('Küçült', () => win.minimize());
            if (win.can_maximize()) {
                const max = win.get_maximized() === Meta.MaximizeFlags.BOTH;
                menu.addAction(max ? 'Geri Yükle' : 'Büyüt', () => {
                    if (max)
                        win.unmaximize(Meta.MaximizeFlags.BOTH);
                    else
                        win.maximize(Meta.MaximizeFlags.BOTH);
                });
            }
            if (win.get_maximized() === 0) {
                menu.addAction('Ekranda Ortala', () => {
                    const area = Main.layoutManager.getWorkAreaForMonitor(win.get_monitor());
                    const rect = win.get_frame_rect();
                    win.move_frame(true,
                        Math.round(area.x + (area.width - rect.width) / 2),
                        Math.round(area.y + (area.height - rect.height) / 2));
                });
            }
            menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        }
        menu.addAction('Tüm Pencereleri Göster', () => Main.overview.toggle());
    }

    arrange() {
        const {activities, dateMenu} = Main.panel.statusArea;
        activities?.container.hide();
        // macOS düzeninde tarih ve saat sağdaki durum simgelerinin en sağında durur.
        const box = this._settings.get_boolean('clock-in-status') || mergedPanel()
            ? Main.panel._rightBox : Main.panel._centerBox;
        if (dateMenu && dateMenu.container.get_parent() !== box) {
            dateMenu.container.get_parent()?.remove_child(dateMenu.container);
            box.add_child(dateMenu.container);
        }
        Main.messageTray.bannerAlignment = Clutter.ActorAlign.CENTER;
        this._timex?.syncPanels();
        this._apply();
    }

    _apply() {
        applyVisibility(this._settings, LEFT_KEYS);
        const showMenus = this._settings.get_boolean('show-app-menus') && !mergedPanel();
        for (const role of APP_MENU_ROLES) {
            const container = Main.panel.statusArea[role]?.container;
            if (container)
                container.visible = showMenus;
        }
        const showTimex = this._settings.get_boolean('show-timex') && !mergedPanel();
        const timexContainer = Main.panel.statusArea[TIMEX_MENU]?.container;
        if (timexContainer)
            timexContainer.visible = showTimex;
        if (!showTimex && this._timex?.isAlarming)
            this._timex.stop();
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
        if (mergedPanel()) {
            this._setStyle('');
            return;
        }
        rules.push(`height: ${this._settings.get_int('bar-height')}px`);
        const alarmRules = this._timex?.topPanelAlarmRules ?? [];
        if (alarmRules.length) {
            rules.push(...alarmRules);
        } else if (this._settings.get_boolean('custom-opacity') &&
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
        this._tracker.disconnectObject(this);
        global.display.disconnectObject(this);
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
        this._timex?.destroy();
        this._timex = null;
        this._setStyle('');
        Main.sessionMode.disconnectObject(this);
        LEFT_ROLES.forEach(role => Main.panel.statusArea[role]?.destroy());
        Main.panel.remove_style_class_name('atolye-mac-bar');
        Main.panel._updatePanel();
        mergedPanel()?._moveClock('_centerBox', '_rightBox');
        this._syncStart(false);
    }
}

// Sağ üst durum simgeleri: Pil, Wi-Fi, Spotlight (Arama), Denetim Merkezi ve Tarih/Saat.

class StatusButtons {
    constructor(path, settings) {
        this._path = path;
        this._settings = settings;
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

        const power = this._addButton(POWER, 'Pil', this._mirrorIcon(system._indicator),
            menu => this._fillPower(menu));
        const percentage = new St.Label({y_expand: true, y_align: Clutter.ActorAlign.CENTER});
        for (const property of ['text', 'visible']) {
            system._percentageLabel.bind_property(property, percentage, property,
                GObject.BindingFlags.SYNC_CREATE);
        }
        const box = power.get_first_child();
        box.add_style_class_name('power-status');
        box.add_child(percentage);

        // Sağ üst Spotlight arama düğmesi
        const searchBtn = new PanelMenu.Button(0.5, 'Ara', true);
        searchBtn.add_child(new St.Icon({
            icon_name: 'edit-find-symbolic',
            style_class: 'system-status-icon',
        }));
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

        const kept = KEPT_INDICATORS.map(name => this._quick[name]).filter(Boolean);
        this._kept = kept;
        const indicators = this._quick._indicators;
        this._hidden = indicators.get_children().filter(child =>
            child._syncIndicatorsVisible && !kept.includes(child));
        for (const indicator of this._hidden) {
            indicator.connectObject('notify::visible', () => indicator.hide(), this);
            indicator.hide();
        }
        this._centerIcon = new St.Icon({
            gicon: Gio.icon_new_for_string(
                `${this._path}/icons/atolye-control-center-symbolic.svg`),
            style_class: 'system-status-icon',
        });
        indicators.add_child(this._centerIcon);
        for (const indicator of kept)
            indicator.connectObject('notify::visible', () => this._syncCenter(), this);

        this.arrange();
        Main.sessionMode.connectObject('updated', () => this.arrange(), this);
        this._settings.connectObject('changed', () => this._apply(),
            'changed::clock-in-status', () => this.arrange(),
            'changed::status-order', () => this.arrange(), this);
        return true;
    }

    _apply() {
        applyVisibility(this._settings, STATUS_KEYS);
        this._syncCenter();
        this._wifi?._sync();
    }

    // Kamera, mikrofon gibi uyarılar Denetim Merkezi kapalıyken de görünür.
    _syncCenter() {
        const show = this._settings.get_boolean('show-control-center');
        this._centerIcon.visible = show;
        this._quick.container.visible = show || this._kept.some(child => child.visible);
    }

    _setupWifi() {
        const toggle = this._quick._network?._wirelessToggle;
        if (!toggle)
            return;
        this._wifi = toggle;
        const settings = this._settings;
        const icon = new St.Icon({style_class: 'system-status-icon'});
        toggle.bind_property('icon-name', icon, 'icon-name', GObject.BindingFlags.SYNC_CREATE);
        const button = this._addButton(WIFI, 'Wi-Fi', icon, menu => this._fillWifi(menu));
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
        for (const property of ['gicon', 'fallback-icon-name'])
            indicator.bind_property(property, icon, property, GObject.BindingFlags.SYNC_CREATE);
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
        const box = Main.panel._rightBox;
        for (const name of order(this._settings, 'status-order', DEFAULT_STATUS_ORDER)) {
            const container = Main.panel.statusArea[ORDER[name]]?.container;
            if (container?.get_parent() === box)
                box.set_child_above_sibling(container, null);
        }
        this._apply();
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
            'changed::appicon-padding', sync, this);
        sync();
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
        this.actor.destroy();
    }
}

export default class AtolyeMacExtension extends GuardedExtension {
    _startComponent() {
        this._settings = this.getSettings('org.gnome.shell.extensions.atolye-mac');
        this._topBar = new TopBar(this.path, this._settings);
        this._statusButtons = new StatusButtons(this.path, this._settings);
        this._widgets = new DesktopWidgets(this._settings);
        this._extras = [];
        this._panelWatchId = Main.extensionManager.connect('extension-state-changed',
            () => this._syncSoon());
        this._syncSoon();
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
