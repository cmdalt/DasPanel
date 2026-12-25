// SPDX-License-Identifier: GPL-3.0-or-later
// Üst çubuğu ve Atölye Panel dock'unu macOS düzenine getirir.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import St from 'gi://St';
import UPower from 'gi://UPowerGlib';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import * as SystemActions from 'resource:///org/gnome/shell/misc/systemActions.js';
import {Slider} from 'resource:///org/gnome/shell/ui/slider.js';
import {getMixerControl} from 'resource:///org/gnome/shell/ui/status/volume.js';
import {InjectionManager} from 'resource:///org/gnome/shell/extensions/extension.js';
import {ExtensionState} from 'resource:///org/gnome/shell/misc/extensionUtils.js';

import {GuardedExtension} from './guard.js';

// Atölye'nin içindekiler ve aynı işi yapan ayrı eklentiler.
const START_UUIDS = ['atolye-start@atolye.org', 'atolye-baslat@atolye.org'];
const PANEL_UUIDS = ['atolye-panel@atolye.org', 'dash-to-panel@jderose9.github.com'];
const ROLES = ['logo', 'files'].map(name => `atolye-mac-${name}`);
const [LOGO, FILES] = ROLES;
const WIFI = 'atolye-mac-wifi';
const SOUND = 'atolye-mac-sound';
const POWER = 'atolye-mac-power';
const SHUTDOWN = 'atolye-mac-shutdown';
// status-order ayarındaki adlar
const ORDER = {
    'clock': 'dateMenu',
    'wifi': WIFI,
    'sound': SOUND,
    'battery': POWER,
    'control-center': 'quickSettings',
    'shutdown': SHUTDOWN,
};
// group-order ayarındaki adlar; apps panelin kendi uygulama listesidir
const GROUP = {'start': LOGO, 'files': FILES};
const GROUP_NAMES = ['start', 'files', 'apps', 'extras'];
const STATUS_ROLES = [WIFI, SOUND, POWER, SHUTDOWN];
// Mikrofon, kamera, konum ve ekran paylaşımı kullanılırken çubukta görünmeye devam eder.
const KEPT_INDICATORS = ['_remoteAccess', '_camera', '_volumeInput', '_location', '_unsafeMode'];

// Üst paneldeki öğelerin Atölye'den açılıp kapatılan ayarları.
const LEFT_KEYS = {[LOGO]: 'show-start', [FILES]: 'show-files', dateMenu: 'show-clock'};
const STATUS_KEYS = {
    [WIFI]: 'show-wifi',
    [SOUND]: 'show-sound',
    [POWER]: 'show-battery',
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

// Ayardaki sıra; adı geçmeyenler varsayılan sırayla sona kalır.
function order(settings, key, names) {
    return [...new Set([...settings.get_strv(key), ...names])].filter(name => names.includes(name));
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

// İçerik açılmadan önce yenilenir; sonra değişirse konum ve bulanıklık kayar.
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
    constructor(settings) {
        this._settings = settings;
        this._written = new Set();
        const panel = Main.panel;
        panel.add_style_class_name('atolye-mac-bar');

        this._addButton(LOGO, 0, 'left', 'Başlat', new St.Icon({
            icon_name: 'view-app-grid-symbolic', style_class: 'atolye-mac-logo',
        }), () => this._openStart());
        this._addMenu(FILES, 1, 'Files', menu => this._fillFiles(menu));

        this.arrange();
        // Kilit ekranından dönünce GNOME öğeleri kendi yerine koyar.
        Main.sessionMode.connectObject('updated', () => this.arrange(), this);
        settings.connectObject('changed', () => this._apply(),
            'changed::clock-in-status', () => this.arrange(),
            'changed::group-order', () => this.arrangeGroup(), this);
        Main.overview.connectObject(
            'showing', () => this._applyStyle(),
            'hidden', () => this._applyStyle(), this);
        // GNOME açılışta ve Etkinlikler kapanınca çubuğun stilini siler; geri konur.
        panel.connectObject('notify::style', () => {
            if (this._style && !panel.get_style()?.includes(this._style))
                this._setStyle(this._style);
        }, this);

        // Bulanıklığın köşe yuvarlaklığı dock ile ortak; ekrana yapışık çubukta düz kalmalı.
        Main.layoutManager.panelBox.connectObject('child-added',
            () => this._straightenSoon(), this);
        this._straightenSoon();

        this._quiet = new WeakSet();
        for (const box of [panel._leftBox, panel._centerBox, panel._rightBox]) {
            box.connectObject('child-added', (_box, child) => this._quieten(child), this);
            box.get_children().forEach(child => this._quieten(child));
        }
    }

    // Çubukta üzerine gelince vurgu yoktur. Düğme yine de her geçişte stilini değiştirip
    // bulanık zeminle birlikte yeniden çizilir; imleç izlenmeyince bunların hiçbiri olmaz.
    _quieten(container) {
        const button = container.get_first_child();
        if (!(button instanceof PanelMenu.ButtonBox) || !button.track_hover)
            return;
        button.track_hover = false;
        this._quiet.add(button);
    }

    // Kendi menüsü olmayan, basınca bir iş yapan düğme.
    _addButton(role, position, box, name, child, callback) {
        const button = new PanelMenu.Button(0, name, true);
        button.add_child(child);
        const run = () => {
            callback();
            return Clutter.EVENT_STOP;
        };
        button.connect('button-press-event', run);
        button.connect('touch-event', (_actor, event) =>
            event.type() === Clutter.EventType.TOUCH_BEGIN ? run() : Clutter.EVENT_PROPAGATE);
        button.connect('key-press-event', (_actor, event) =>
            [Clutter.KEY_Return, Clutter.KEY_space].includes(event.get_key_symbol())
                ? run() : Clutter.EVENT_PROPAGATE);
        Main.panel.addToStatusArea(role, button, position, box);
    }

    // Menünün kendisi Atölye Başlat'ındır; o kapalıysa uygulama ızgarası açılır.
    _openStart() {
        if (!running(START_UUIDS).some(start => start.toggleStartMenu?.()))
            Main.overview.showApps();
    }

    _addMenu(role, position, name, fill) {
        const button = new PanelMenu.Button(0, name);
        button.add_child(new St.Label({text: name, y_align: Clutter.ActorAlign.CENTER}));
        const {menu} = button;
        // Menü düğmenin ortasından değil, sol kenarından başlar.
        menu.setSourceAlignment(0);
        refillOnOpen(menu, fill);
        Main.panel.addToStatusArea(role, button, position, 'left');
    }

    arrange() {
        const {activities, dateMenu} = Main.panel.statusArea;
        activities?.container.hide();
        // Tarih, başka bir eklenti yerini değiştirmiş olsa da seçilen yerde durur. Tek
        // panelde ortada uygulamalar olduğu için her zaman simgelerin yanındadır.
        const box = this._settings.get_boolean('clock-in-status') || mergedPanel()
            ? Main.panel._rightBox : Main.panel._centerBox;
        if (dateMenu && dateMenu.container.get_parent() !== box) {
            dateMenu.container.get_parent()?.remove_child(dateMenu.container);
            box.add_child(dateMenu.container);
        }
        Main.messageTray.bannerAlignment = Clutter.ActorAlign.CENTER;
        this.arrangeGroup();
        this._apply();
    }

    // Tek panelde uygulamaların solundakiler sol kutuda, sağındakiler orta kutudadır. Paneller
    // ayrıyken hepsi üst çubuğun solunda, İndirilenler ve çöp kutusu alttaki paneldedir.
    arrangeGroup() {
        const merged = mergedPanel();
        const names = order(this._settings, 'group-order', GROUP_NAMES);
        const apps = names.indexOf('apps');
        const extras = merged?.atolyeExtras;
        names.forEach((name, index) => {
            const actor = name === 'extras' ? !extras?.gone && extras?.actor
                : Main.panel.statusArea[GROUP[name]]?.container;
            if (!actor)
                return;
            const box = merged && index > apps ? Main.panel._centerBox : Main.panel._leftBox;
            if (actor.get_parent() !== box) {
                actor.get_parent()?.remove_child(actor);
                box.add_child(actor);
            }
            box.set_child_above_sibling(actor, null);
        });
        if (extras && !extras.gone)
            extras.setBefore(names.indexOf('extras') < apps);
    }

    _apply() {
        applyVisibility(this._settings, LEFT_KEYS);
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

    // Kalınlık değiştirilmediyse temanınki kalır. Etkinlikler görünümünde ve kilit
    // ekranında arka planı GNOME belirler. Tek panelde ikisi de Atölye Panel'in ayarıdır.
    _applyStyle() {
        const rules = [];
        if (mergedPanel()) {
            this._setStyle('');
            return;
        }
        if (this._settings.get_user_value('bar-height'))
            rules.push(`height: ${this._settings.get_int('bar-height')}px`);
        if (this._settings.get_boolean('custom-opacity') &&
            !Main.overview.visible && !Main.sessionMode.isLocked) {
            const opacity = this._settings.get_double('bar-opacity').toFixed(2);
            rules.push(`background-color: rgba(0,0,0,${opacity})`);
        }
        this._setStyle(rules.join('; '));
    }

    // Bulanıklık bileşeni de aynı stile yazar; yalnızca buradan eklenen bölüm değişir.
    // Panel ayrılırken eskiden sakladığı stili geri koyar; önceden yazılanlar da atılır.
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

    _straightenSoon() {
        this._straightenId ||= GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._straightenId = 0;
            this._setBlurRadius(blur => mergedPanel()?.geom.dockMode
                ? blur._atolyeMacRadius.call(blur) : 0);
            return GLib.SOURCE_REMOVE;
        });
    }

    _setBlurRadius(getRadius) {
        for (const group of Main.layoutManager.panelBox.get_children()) {
            for (const blur of group.get_children()) {
                if (blur.name !== 'bms-panel-blurred-widget' || !blur.getRadius)
                    continue;
                blur._atolyeMacRadius ??= blur.getRadius;
                blur.getRadius = getRadius ? () => getRadius(blur) : blur._atolyeMacRadius;
                blur.updateCorners?.();
            }
        }
    }

    _fillFiles(menu) {
        const add = (label, uri) => uri && menu.addAction(label, () => openUri(uri));
        add('Ev klasörü', GLib.filename_to_uri(GLib.get_home_dir(), null));
        add('Masaüstü', specialUri(GLib.UserDirectory.DIRECTORY_DESKTOP));
        add('Belgeler', specialUri(GLib.UserDirectory.DIRECTORY_DOCUMENTS));
        add('İndirilenler', specialUri(GLib.UserDirectory.DIRECTORY_DOWNLOAD));
        add('Resimler', specialUri(GLib.UserDirectory.DIRECTORY_PICTURES));
        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        add('Çöp kutusu', 'trash:///');
    }

    destroy() {
        if (this._straightenId)
            GLib.source_remove(this._straightenId);
        this._setBlurRadius(null);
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
        this._setStyle('');
        Main.layoutManager.panelBox.disconnectObject(this);
        Main.sessionMode.disconnectObject(this);
        ROLES.forEach(role => Main.panel.statusArea[role]?.destroy());
        Main.panel.remove_style_class_name('atolye-mac-bar');
        Main.panel._updatePanel();
        mergedPanel()?._moveClock('_centerBox', '_rightBox');
        this._syncStart(false);
    }
}

// Wi-Fi, ses, pil ve kapatma, sistem menüsünden ayrılıp kendi menüsü olan düğmeler olur.
// Sistem menüsünde kalanlar tek bir Denetim Merkezi simgesinin altında durur.
// Durum GNOME'un kendi göstergelerinden okunur; onlar yalnızca çubukta gizlenir.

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
        const {_volumeOutput: volume, _system: system, _backgroundApps: last} = this._quick;
        if (!volume || !system || !last)
            return false;
        this._volume = volume;
        this._system = system;

        this._setupWifi();

        const sound = this._addButton(SOUND, 'Ses', this._mirrorIcon(volume._indicator), menu => this._fillSound(menu));
        volume._indicator.bind_property('visible', sound, 'visible', GObject.BindingFlags.SYNC_CREATE);
        sound.connect('scroll-event', (_actor, event) =>
            volume._handleScrollEvent(volume._output, event));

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

        this._addButton(SHUTDOWN, 'Kapat', new St.Icon({
            icon_name: 'system-shutdown-symbolic', style_class: 'system-status-icon',
        }), menu => this._fillShutdown(menu));
        // Aynı düğme sistem menüsünde ikinci kez görünmesin.
        this._shutdownItem = system._systemItem.child.get_children()
            .find(child => child.menu && child.menu === system._systemItem.menu);
        this._shutdownItem?.connectObject('notify::visible',
            () => this._hideShutdownItem(), this);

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
        // Üst panelden kaldırılan Wi-Fi ve kapatma düğmeleri Denetim Merkezi'ne döner.
        this._wifi?._sync();
        this._shutdownItem?._sync();
        this._hideShutdownItem();
    }

    _hideShutdownItem() {
        if (this._settings.get_boolean('show-shutdown'))
            this._shutdownItem?.hide();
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
        // Wi-Fi donanımı yoksa düğme de görünmez; sistem menüsündeki eşi hep gizli kalır.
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
        // Açıp kapatınca menü kapanmasın.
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
            // Yalnızca sıra değiştiyse liste yenilenmez; satırlar imlecin altında kaymasın.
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
            return; // GNOME göstergeleri henüz kurmadı
        const box = Main.panel._rightBox;
        for (const name of order(this._settings, 'status-order', Object.keys(ORDER))) {
            const container = Main.panel.statusArea[ORDER[name]]?.container;
            if (container?.get_parent() === box)
                box.set_child_above_sibling(container, null);
        }
        this._apply();
    }

    _fillSound(menu) {
        const output = this._volume._output;
        const item = new PopupMenu.PopupBaseMenuItem({
            activate: false, hover: false, style_class: 'atolye-mac-volume',
        });
        const icon = new St.Icon({style_class: 'popup-menu-icon'});
        const mute = new St.Button({child: icon, can_focus: true, accessible_name: 'Sesi kapat/aç'});
        mute.connect('clicked', () => output.emit('icon-clicked'));
        const slider = new Slider(0);
        slider.x_expand = true;
        slider.accessible_name = 'Ses düzeyi';
        // Asıl iş GNOME'un kendi kaydırıcısında; buradaki onunla birlikte hareket eder.
        const bindings = [
            output.bind_property('icon-name', icon, 'icon-name', GObject.BindingFlags.SYNC_CREATE),
            output.slider.bind_property('maximum-value', slider, 'maximum-value',
                GObject.BindingFlags.SYNC_CREATE),
            output.slider.bind_property('value', slider, 'value',
                GObject.BindingFlags.SYNC_CREATE | GObject.BindingFlags.BIDIRECTIONAL),
        ];
        slider.connect('drag-begin', () => output.slider.emit('drag-begin'));
        slider.connect('drag-end', () => output.slider.emit('drag-end'));
        item.connect('destroy', () => bindings.forEach(binding => binding.unbind()));
        item.add_child(mute);
        item.add_child(slider);
        menu.addMenuItem(item);

        const control = getMixerControl();
        const sink = control.get_default_sink();
        const active = sink ? control.lookup_device_from_stream(sink)?.get_id() : null;
        const devices = [...output._deviceItems.keys()]
            .map(id => [id, control.lookup_output_id(id)])
            .filter(([, device]) => device);
        if (devices.length) {
            menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem('Çıkış'));
            for (const [id, {description, origin}] of devices) {
                this._addChoice(menu, origin ? `${description} – ${origin}` : description,
                    id === active, () => {
                        const device = control.lookup_output_id(id);
                        if (device)
                            control.change_output(device);
                    });
            }
        }
        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        menu.addSettingsAction('Ses ayarları', 'gnome-sound-panel.desktop');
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

    _fillShutdown(menu) {
        const actions = SystemActions.getDefault();
        actions.forceUpdate();
        // İzinler eşzamansız gelir; menü açıkken değişirse öğe kendiliğinden görünür.
        const add = (label, property, activate) => actions.bind_property(property,
            menu.addAction(label, activate), 'visible', GObject.BindingFlags.SYNC_CREATE);
        add('Kilitle', 'can-lock-screen', () => actions.activateLockScreen());
        add('Uyku', 'can-suspend', () => actions.activateSuspend());
        add('Yeniden başlat…', 'can-restart', () => actions.activateRestart());
        add('Kapat…', 'can-power-off', () => actions.activatePowerOff());
        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        add('Oturumu kapat…', 'can-logout', () => actions.activateLogout());
        add('Kullanıcı değiştir…', 'can-switch-user', () => actions.activateSwitchUser());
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
        this._shutdownItem?.disconnectObject(this);
        this._shutdownItem?._sync();
        this._hidden.forEach(indicator => indicator._syncIndicatorsVisible());
    }
}

// Menü açıkken ve imleç panelin üzerindeyken ekran parça parça değil bütün olarak çizilir;
// bulanık çubukta parça parça çizim bozulma bırakabiliyor. Pili yormamak için ikisi de
// bitince normale dönülür.

class FullRedraw {
    constructor() {
        // Açık menüler ve üzerinde imleç olan paneller
        this._reasons = new Set();
        this._panels = new Set();
        this._injections = new InjectionManager();
        const self = this;
        const proto = PopupMenu.PopupMenu.prototype;
        this._injections.overrideMethod(proto, 'open', original => function (...args) {
            self._hold(this);
            original.apply(this, args);
            if (!this.isOpen)
                self._release(this);
        });
        this._injections.overrideMethod(proto, 'close', original => function (...args) {
            original.apply(this, args);
            self._release(this);
        });
    }

    // Uygulama simgelerinin vurgusu da bulanık panelin üstünde değişir.
    watch(panels) {
        this._unwatch();
        for (const panel of panels) {
            this._panels.add(panel);
            panel.connectObject(
                'enter-event', () => this._hold(panel),
                'leave-event', () => this._release(panel),
                'destroy', () => {
                    this._panels.delete(panel);
                    this._release(panel);
                }, this);
        }
    }

    _unwatch() {
        for (const panel of this._panels) {
            panel.disconnectObject(this);
            this._release(panel);
        }
        this._panels.clear();
    }

    _hold(reason) {
        this._reasons.add(reason);
        this._sync();
    }

    _release(reason) {
        if (this._reasons.delete(reason))
            this._sync();
    }

    _sync() {
        if (this._offId)
            GLib.source_remove(this._offId);
        this._offId = 0;
        if (this._reasons.size) {
            this._set(true);
            return;
        }
        // Kapanma animasyonu bitene kadar beklenir.
        this._offId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 500, () => {
            this._offId = 0;
            this._set(false);
            return GLib.SOURCE_REMOVE;
        });
    }

    _set(on) {
        if (on === !!this._on)
            return;
        this._on = on;
        const flag = Clutter.DrawDebugFlag.DISABLE_CLIPPED_REDRAWS;
        if (on)
            Clutter.add_debug_flags(0, flag, 0);
        else
            Clutter.remove_debug_flags(0, flag, 0);
        global.stage.queue_redraw();
    }

    destroy() {
        this._injections.clear();
        this._unwatch();
        if (this._offId)
            GLib.source_remove(this._offId);
        this._offId = 0;
        this._reasons.clear();
        this._set(false);
    }
}

// Dock

class DockExtras {
    constructor(panel) {
        this._panel = panel;
        this._cancellable = new Gio.Cancellable();
        this._icons = [];

        this.actor = new St.BoxLayout({style_class: 'atolye-mac-dock-extras'});
        this.actor.add_child(new St.Widget({style_class: 'atolye-mac-separator', y_expand: true}));
        const downloads = specialUri(GLib.UserDirectory.DIRECTORY_DOWNLOAD);
        if (downloads)
            this._add('folder-download', 'İndirilenler', downloads);
        this._trash = this._add('user-trash', 'Çöp kutusu', 'trash:///');
        // Tek panelde sağ kutu üst çubuğunkidir; yeri grubun sırasından gelir (arrangeGroup).
        if (panel.isMerged)
            panel.atolyeExtras = this;
        (panel.isMerged ? panel._centerBox : panel._rightBox).add_child(this.actor);
        this.syncSize();
        this._followSpacing();
        // Panel simge boyutunu yerleşimden sonra hesaplar.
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

    // Ayırıcı çizgi hep uygulamaların tarafında durur.
    setBefore(before) {
        const line = this.actor.get_children().find(child => child.has_style_class_name('atolye-mac-separator'));
        this.actor.set_child_at_index(line, before ? -1 : 0);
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
        });
        button.connect('clicked', () => {
            Main.overview.hide();
            openUri(uri);
        });
        this.actor.add_child(button);
        return icon;
    }

    // İndirilenler ve çöp kutusu, uygulama simgeleriyle aynı aralıkta durur. Panel her
    // simgenin iki yanına kenar payı, iç boşluk ve işaretler için 4 piksel koyar.
    _followSpacing() {
        const [panel] = running(PANEL_UUIDS);
        if (!panel)
            return;
        this._panelSettings = panel.getSettings('org.gnome.shell.extensions.dash-to-panel');
        const sync = () => {
            const side = 4 + this._panelSettings.get_int('appicon-margin') +
                this._panelSettings.get_int('appicon-padding');
            this._icons.forEach(icon => icon.get_parent().set_style(`padding: 0 ${side}px;`));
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
        this._panelSettings?.disconnectObject(this);
        this._cancellable.cancel();
        this._monitor?.cancel();
        this._monitor = null;
    }

    destroy() {
        if (this.gone)
            return;
        this._panel.panel.remove_style_class_name('atolye-mac-dock');
        delete this._panel.atolyeExtras;
        this.actor.destroy();
    }
}

export default class AtolyeMacExtension extends GuardedExtension {
    _startComponent() {
        this._fullRedraw = new FullRedraw();
        const settings = this.getSettings('org.gnome.shell.extensions.atolye-mac');
        this._topBar = new TopBar(settings);
        this._statusButtons = new StatusButtons(this.path, settings);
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
        this._statusButtons.destroy();
        this._statusButtons = null;
        this._topBar.destroy();
        this._topBar = null;
        this._fullRedraw.destroy();
        this._fullRedraw = null;
    }

    // GNOME bir eklentiyi kapatırken sonrakileri haber vermeden yeniden başlatır; panel de
    // eşzamansız açılır. Bu yüzden her değişiklikten sonra birkaç saniye yeniden bakılır.
    // _sync ve _watchId adları guard.js'de kullanılır.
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
            // Özgün Dash to Panel üst çubuğun yerini aldıysa onu dock'a çevirme.
            .filter(panel => (panel.panel !== Main.panel || panel.isMerged) && !panel.geom.vertical)
            .map(panel => new DockExtras(panel));
        this._fullRedraw.watch((this._source.panels ?? []).map(panel => panel.panel));
        this._arrange();
    }

    // Paneller birleşince ya da ayrılınca saatin yeri ve çubuğun stili değişir.
    _arrange() {
        this._topBar.arrange();
        this._statusButtons.arrange();
    }

    _detach() {
        this._extras.forEach(extras => extras.destroy());
        this._extras = [];
        this._fullRedraw.watch([]);
        this._source?.disconnect(this._panelsId);
        this._source = null;
    }
}
