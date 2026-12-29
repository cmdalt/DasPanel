// SPDX-License-Identifier: GPL-3.0-or-later
// Üst çubuktaki telefon simgesinin menüsü. Yeni seçenekler ACTIONS listesine eklenir.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as MessageTray from 'resource:///org/gnome/shell/ui/messageTray.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

import {actionItem, entryItem, messageItem, toggleItem} from './menu-items.js';

// Sık açılan klasörler: ad, simgeler, telefondaki olası yerleri (markaya göre değişir; ilk bulunan açılır).
const FOLDERS = [
    ['Kamera', ['camera-photo-symbolic'], ['DCIM/Camera', 'DCIM']],
    ['Ekran Görüntüleri', ['applets-screenshooter-symbolic', 'image-x-generic-symbolic'],
        ['DCIM/Screenshots', 'Pictures/Screenshots']],
    ['İndirilenler', ['folder-download-symbolic'], ['Download']],
    ['Resimler', ['folder-pictures-symbolic'], ['Pictures']],
    ['Belgeler', ['folder-documents-symbolic'], ['Documents']],
];

const FOLDER_LABELS = {
    Download: 'İndirilenler',
    Pictures: 'Resimler',
    Documents: 'Belgeler',
    Music: 'Müzik',
    Movies: 'Videolar',
};

let actionSource = null;
// Birden çok telefon varken en son açılan grup; menü yeniden açılınca açık gelir.
let openedPhone = null;

function ensureActionSource(icon) {
    if (!actionSource) {
        actionSource = new MessageTray.Source({title: 'Telefon', icon});
        actionSource.connect('destroy', () => (actionSource = null));
        Main.messageTray.add(actionSource);
    }
    return actionSource;
}

function notifyPhone(icon, title, body, actions = []) {
    const source = ensureActionSource(icon);
    const notification = new MessageTray.Notification({source, title, body});
    for (const [label, callback] of actions)
        notification.addAction(label, callback);
    source.addNotification(notification);
    return notification;
}

function uniquePath(dir, prefix, ext) {
    GLib.mkdir_with_parents(dir, 0o755);
    const stamp = GLib.DateTime.new_now_local().format('%Y%m%d-%H%M%S');
    let path = GLib.build_filenamev([dir, `${prefix}-${stamp}.${ext}`]);
    for (let index = 1; GLib.file_test(path, GLib.FileTest.EXISTS); index++)
        path = GLib.build_filenamev([dir, `${prefix}-${stamp}-${index}.${ext}`]);
    return path;
}

export function formatDuration(seconds) {
    const total = Math.max(0, Math.floor(seconds || 0));
    const mins = String(Math.floor(total / 60)).padStart(2, '0');
    const secs = String(total % 60).padStart(2, '0');
    return `${mins}:${secs}`;
}

function formatBytes(bytes) {
    if (!Number.isFinite(bytes) || bytes <= 0)
        return null;
    const gb = bytes / (1024 ** 3);
    if (gb >= 1)
        return `${gb.toFixed(1).replace('.', ',')} GB boş`;
    const mb = bytes / (1024 ** 2);
    return `${Math.round(mb)} MB boş`;
}

function formatStatus(info) {
    if (!info)
        return 'Durum okunuyor…';
    const parts = [];
    if (typeof info.battery === 'number')
        parts.push(`Pil %${info.battery}${info.charging ? ' ⚡' : ''}`);
    const space = formatBytes(info.storage_avail_bytes);
    if (space)
        parts.push(space);
    return parts.length ? parts.join(' · ') : 'Bağlı';
}

function phoneDisplayName(phones, phone) {
    return phones.label(phone) || `Telefon (${phone.split('-')[1] ?? phone})`;
}

function classifyClipboard(uriBytes, text) {
    if (uriBytes) {
        const raw = new TextDecoder().decode(uriBytes.toArray());
        const paths = [];
        for (const line of raw.split(/\r?\n/)) {
            const trimmed = line.trim();
            if (!trimmed || trimmed.startsWith('#') || !trimmed.startsWith('file://'))
                continue;
            try {
                const [path] = GLib.filename_from_uri(trimmed);
                if (path && GLib.file_test(path, GLib.FileTest.IS_REGULAR))
                    paths.push(path);
            } catch {
                // Geçersiz URI atlanır.
            }
        }
        if (paths.length)
            return {kind: 'files', paths, label: paths.length === 1 ? 'Panodaki Dosyayı Gönder' : `Panodaki ${paths.length} Dosyayı Gönder`};
    }
    const clean = (text || '').trim();
    if (!clean)
        return {kind: 'empty', value: '', label: 'Panodan Telefona Gönder'};
    if (/^https?:\/\/\S+$/i.test(clean))
        return {kind: 'url', value: clean, label: 'Panodaki Bağlantıyı Telefonda Aç'};
    const digits = clean.replace(/\D/g, '');
    if (/^[+\d][\d\s().-]{5,20}$/.test(clean) && digits.length >= 7)
        return {kind: 'dial', value: clean, label: 'Panodaki Numarayı Ara'};
    return {kind: 'text', value: clean.slice(0, 500), label: 'Panodaki Metni Telefona Yaz'};
}

function readClipboard() {
    const clipboard = St.Clipboard.get_default();
    return new Promise(resolve => {
        clipboard.get_content(St.ClipboardType.CLIPBOARD, 'text/uri-list', (_cb, bytes) => {
            if (bytes && bytes.get_size() > 0) {
                const classified = classifyClipboard(bytes, '');
                if (classified.kind === 'files') {
                    resolve(classified);
                    return;
                }
            }
            clipboard.get_text(St.ClipboardType.CLIPBOARD, (_cb2, text) => {
                resolve(classifyClipboard(null, text));
            });
        });
    });
}

// Her biri bir menü öğesi verir; phone telefonun ağdaki adıdır.
const ACTIONS = [
    ({phone, phones, icon}) => controlsItem(phones, phone, icon),
    ({phone, notifications}) => notificationsItem(notifications, phone),
    ({phone, phones, icon, openUri, settings}) => actionItem('Ekran Görüntüsü Al',
        Gio.ThemedIcon.new_from_names(['applets-screenshooter-symbolic', 'camera-photo-symbolic']),
        () => copyScreenshot(phones, phone, icon, openUri, settings)),
    ({phone, phones, icon, openUri}) => actionItem('Son Fotoğrafı Kopyala',
        Gio.ThemedIcon.new_from_names(['folder-pictures-symbolic', 'image-x-generic-symbolic']),
        () => copyLatestPhoto(phones, phone, icon, openUri)),
    ({phone, phones, openFiles, icon, settings}) => clipboardActionItem(
        phones, phone, openFiles, icon, settings),
    ({phone, phones, icon, openUri}) => {
        const recording = phones.isRecording(phone);
        const label = recording
            ? `Ekran Kaydını Durdur (${formatDuration(phones.recordingElapsedSeconds(phone))})`
            : 'Ekran Kaydı Başlat';
        return actionItem(label,
            Gio.ThemedIcon.new_from_names([
                recording ? 'media-playback-stop-symbolic' : 'camera-video-symbolic',
                'emblem-videos-symbolic',
            ]),
            () => toggleRecording(phones, phone, icon, openUri));
    },
    ({phone, phones}) => phones.hasScrcpy ? mirrorItem(phones, phone) : null,
    ({phone, phones, openFiles, icon, settings}) => actionItem('Dosya Gönder…',
        Gio.ThemedIcon.new_from_names(['document-send-symbolic', 'mail-send-symbolic']),
        () => sendFilesToPhone(phones, phone, openFiles, icon, [], settings)),
    ({phone, openFiles}) => actionItem('Dosya Yöneticisi', 'folder-symbolic', () => openFiles(phone)),
    () => new PopupMenu.PopupSeparatorMenuItem(),
    ...FOLDERS.map(([label, icons, folders]) => ({phone, openFiles}) => actionItem(label,
        Gio.ThemedIcon.new_from_names([...icons, 'folder-symbolic']), () => openFiles(phone, folders))),
    () => new PopupMenu.PopupSeparatorMenuItem(),
    ({phone, phones}) => actionItem('Bağlantıyı Kes',
        Gio.ThemedIcon.new_from_names(['network-offline-symbolic', 'media-eject-symbolic']),
        () => disconnectPhone(phones, phone)),
];

// Elle kesilen telefonda diğer eylemler gizlenir; her biri bağlantıyı yeniden kurardı.
const PAUSED_ACTIONS = [
    ({phone, phones}) => actionItem('Yeniden Bağlan',
        Gio.ThemedIcon.new_from_names(['network-wireless-symbolic', 'view-refresh-symbolic']),
        () => reconnectPhone(phones, phone)),
];

export function fillPhoneMenu(menu, phones, notifications, openFiles,
    icon = null, openUri = null, status = null, options = {}) {
    const notifyIcon = icon ?? Gio.ThemedIcon.new('phone-symbolic');
    const launchUri = openUri ?? (uri => Gio.AppInfo.launch_default_for_uri(
        uri, global.create_app_launch_context(0, -1)));
    const settings = options.settings ?? null;
    const expandPair = Boolean(options.expandPair);
    menu.box.add_style_class_name('atolye-mac-places');
    menu.box.add_style_class_name('atolye-mac-form');
    const {names} = phones;
    if (!names.length) {
        menu.addMenuItem(messageItem('Telefon bulunamadı',
            'Telefonda kablosuz hata ayıklamayı açın; ikisi de aynı ağda olmalı.'));
    }
    // Tek telefonun seçenekleri doğrudan görünür. Birden çok telefonda her biri kendi başlığının
    // altında durur ve aynı anda yalnızca biri açıktır; menü ekrana sığar.
    const grouped = names.length > 1;
    const groups = new Map();
    for (const phone of names) {
        const label = phoneDisplayName(phones, phone);
        const info = phones.status(phone);
        const section = new PopupMenu.PopupMenuSection();
        if (grouped) {
            section.addMenuItem(statusRow(phones, phone, null));
        }
        for (const create of phones.isPaused(phone) ? PAUSED_ACTIONS : ACTIONS) {
            const item = create({
                phone, phones, notifications, openFiles,
                icon: notifyIcon, openUri: launchUri, settings,
            });
            if (item instanceof PopupMenu.PopupMenuSection)
                section.addMenuItem(item);
            else if (item)
                section.addMenuItem(item);
        }
        if (grouped) {
            section.actor.add_style_class_name('atolye-phone-group');
            const batSuffix = typeof info?.battery === 'number'
                ? ` · %${info.battery}${info.charging ? '⚡' : ''}`
                : '';
            const [header, show] = toggleItem(`${label}${batSuffix}`,
                notifyIcon, visible => {
                    section.actor.visible = visible;
                    if (visible) {
                        for (const [other, showOther] of groups) {
                            if (other !== phone)
                                showOther(false);
                        }
                        openedPhone = phone;
                    } else if (openedPhone === phone) {
                        openedPhone = null;
                    }
                }, phone === openedPhone);
            header.label.add_style_class_name('atolye-form-title');
            groups.set(phone, show);
            menu.addMenuItem(header);
        } else {
            menu.addMenuItem(statusRow(phones, phone, label));
        }
        menu.addMenuItem(section);
    }
    menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
    // Bağlantı koparsa telefonda yazan adres buraya girilir; "adb connect" ile aynı işi yapar.
    const connect = entryItem({
        text: phones.address,
        hint: '192.168.1.20:37903',
        name: 'IP adresi ve bağlantı noktası',
        note: status ?? 'Telefonda Kablosuz hata ayıklama ekranında yazar.',
        submit: address => phones.connect(address),
        done: () => {
            menu.removeAll();
            fillPhoneMenu(menu, phones, notifications, openFiles, notifyIcon, launchUri,
                'Bağlandı.', {settings});
        },
    });
    const [toggle] = toggleItem('IP adresi ve bağlantı noktası', 'network-wireless-symbolic', visible => {
        connect.visible = visible;
        if (connect.mapped)
            connect.entry.grab_key_focus();
    }, status !== null);
    menu.addMenuItem(toggle);
    menu.addMenuItem(connect);

    const pair = pairItem(phones, () => {
        menu.removeAll();
        fillPhoneMenu(menu, phones, notifications, openFiles, notifyIcon, launchUri,
            'Eşleştirildi. Telefon birkaç saniye içinde görünecek.', {settings});
    });
    const [pairToggle] = toggleItem('Yeni Telefon Eşleştir',
        Gio.ThemedIcon.new_from_names(['dialog-password-symbolic', 'network-wireless-encrypted-symbolic']),
        visible => {
            pair.visible = visible;
            if (pair.mapped)
                pair.codeEntry.grab_key_focus();
        }, expandPair);
    menu.addMenuItem(pairToggle);
    menu.addMenuItem(pair);

    menu.addMenuItem(actionItem('Telefon Ayarları…', 'preferences-system-symbolic', () => {
        try {
            Gio.Subprocess.new(['atolye', '--page', 'phone'], Gio.SubprocessFlags.NONE);
        } catch (e) {
            Main.notifyError('Ayarlar açılamadı', e.message);
        }
    }));
}

function statusRow(phones, phone, title) {
    const item = new PopupMenu.PopupBaseMenuItem({
        activate: false,
        hover: false,
        style_class: 'atolye-form-message',
    });
    item.setOrnament(PopupMenu.Ornament.HIDDEN);
    const box = new St.BoxLayout({
        orientation: Clutter.Orientation.VERTICAL,
        x_expand: true,
    });
    if (title)
        box.add_child(new St.Label({text: title, style_class: 'atolye-form-title', x_expand: true}));
    const detail = new St.Label({
        text: phones.isPaused(phone) ? 'Bağlantı kesildi' : formatStatus(phones.status(phone)),
        style_class: 'atolye-form-text atolye-phone-status',
        x_expand: true,
    });
    box.add_child(detail);
    item.add_child(box);
    if (phones.isPaused(phone))
        return item;   // durumu sormak yeniden bağlanırdı

    let destroyed = false;
    item.connect('destroy', () => (destroyed = true));
    phones.refreshStatus(phone).then(info => {
        if (!destroyed && info)
            detail.text = formatStatus(info);
    }).catch(() => {
        if (!destroyed && !phones.status(phone))
            detail.text = 'Durum alınamadı';
    });
    return item;
}

// Hızlı uzaktan kontroller: ekran, medya, ses ve telefonu bul.
function controlsItem(phones, phone, icon) {
    const item = new PopupMenu.PopupBaseMenuItem({
        activate: false,
        hover: false,
        can_focus: false,
        style_class: 'atolye-form-connect',
    });
    item.setOrnament(PopupMenu.Ornament.HIDDEN);
    const row = new St.BoxLayout({
        style_class: 'atolye-phone-controls',
        x_expand: true,
        x_align: Clutter.ActorAlign.CENTER,
    });
    const buttons = [
        ['display-brightness-symbolic', 'Ekranı Uyandır', 'wake'],
        ['system-lock-screen-symbolic', 'Ekranı Kilitle', 'sleep'],
        ['media-playback-start-symbolic', 'Oynat / Duraklat', 'play-pause'],
        ['audio-volume-low-symbolic', 'Sesi Kıs', 'vol-down'],
        ['audio-volume-high-symbolic', 'Sesi Aç', 'vol-up'],
        ['alarm-symbolic', 'Telefonu Bul', 'ring'],
    ];
    for (const [iconName, label, action] of buttons) {
        const button = new St.Button({
            style_class: 'atolye-phone-ctrl-btn',
            accessible_name: label,
            can_focus: true,
            child: new St.Icon({icon_name: iconName, icon_size: 16}),
        });
        button.connect('clicked', () => {
            phones.control(phone, action).then(() => {
                if (action === 'ring')
                    notifyPhone(icon, 'Telefon çaldırılıyor', 'Telefonunuzda kısa bir uyarı başlatıldı.');
            }).catch(e => {
                Main.notifyError(label, e.message);
            });
        });
        row.add_child(button);
    }
    item.add_child(row);
    return item;
}

const TEXT_RESULTS = {
    plain: 'Metin yazıldı (ş, ğ, ı gibi harfler sadeleştirildi)',
    shared: 'Metin telefonda paylaşma ekranında açıldı',
};

function clipboardActionItem(phones, phone, openFiles, icon, settings) {
    let current = {kind: 'empty', value: '', label: 'Panodan Telefona Gönder'};
    const item = actionItem(current.label,
        Gio.ThemedIcon.new_from_names(['edit-paste-symbolic', 'send-to-symbolic']),
        async () => {
            const target = current.kind === 'empty' ? await readClipboard() : current;
            if (target.kind === 'empty') {
                notifyPhone(icon, 'Pano boş', 'Önce bir bağlantı, numara, dosya veya metin kopyalayın.');
                return;
            }
            try {
                if (target.kind === 'files') {
                    await sendFilesToPhone(phones, phone, openFiles, icon, target.paths, settings);
                } else if (target.kind === 'url') {
                    await phones.openUrl(phone, target.value);
                    notifyPhone(icon, 'Bağlantı telefonda açıldı', target.value);
                } else if (target.kind === 'dial') {
                    await phones.dial(phone, target.value);
                    notifyPhone(icon, 'Arama ekranı açıldı', target.value);
                } else if (target.kind === 'text') {
                    const result = await phones.typeText(phone, target.value);
                    notifyPhone(icon, TEXT_RESULTS[result] ?? 'Metin yazıldı', target.value);
                }
            } catch (e) {
                Main.notifyError('Panodan gönderilemedi', e.message);
            }
        });
    let destroyed = false;
    item.connect('destroy', () => (destroyed = true));
    readClipboard().then(detected => {
        if (destroyed)
            return;
        current = detected;
        item.label.text = detected.label;
    }).catch(() => {});
    return item;
}

// scrcpy yansıtma ve açılır seçenekler (ekran kapalı, web kamerası, sanal ekranda uygulama).
function mirrorItem(phones, phone) {
    const section = new PopupMenu.PopupMenuSection();
    section.addMenuItem(actionItem('Ekranı Yansıt',
        Gio.ThemedIcon.new_from_names(['video-display-symbolic', 'phone-symbolic']),
        () => mirrorPhone(phones, phone)));

    const sub = new PopupMenu.PopupMenuSection();
    sub.actor.add_style_class_name('atolye-phone-group');
    sub.addMenuItem(actionItem('Ekran Kapalı Yansıt',
        Gio.ThemedIcon.new_from_names(['night-light-symbolic', 'video-display-symbolic']),
        () => mirrorPhone(phones, phone, {screenOff: true})));
    const webcam = phones.webcamDevice();
    if (webcam) {
        sub.addMenuItem(actionItem('Web Kamerası Olarak Kullan',
            Gio.ThemedIcon.new_from_names(['camera-web-symbolic', 'camera-video-symbolic']),
            () => mirrorPhone(phones, phone, {webcam: true})));
    }

    const appsItem = new PopupMenu.PopupBaseMenuItem({
        activate: false,
        hover: false,
        can_focus: false,
        style_class: 'atolye-form-connect',
    });
    appsItem.setOrnament(PopupMenu.Ornament.HIDDEN);
    const appsBox = new St.BoxLayout({
        orientation: Clutter.Orientation.VERTICAL,
        x_expand: true,
    });
    const appsScroll = new St.ScrollView({
        style_class: 'atolye-phone-apps-list',
        hscrollbar_policy: St.PolicyType.NEVER,
        vscrollbar_policy: St.PolicyType.AUTOMATIC,
        x_expand: true,
        child: appsBox,
    });
    appsItem.add_child(appsScroll);
    let appsLoaded = false;
    let appsLoading = false;
    let destroyed = false;
    appsItem.connect('destroy', () => (destroyed = true));

    const loadApps = () => {
        if (appsLoaded || appsLoading)
            return;
        appsLoading = true;
        appsBox.destroy_all_children();
        appsBox.add_child(new St.Label({text: 'Uygulamalar yükleniyor…', style_class: 'atolye-form-text'}));
        phones.apps(phone).then(list => {
            if (destroyed)
                return;
            appsLoading = false;
            appsLoaded = true;
            appsBox.destroy_all_children();
            if (!list.length) {
                appsBox.add_child(new St.Label({text: 'Uygulama bulunamadı.', style_class: 'atolye-form-text'}));
                return;
            }
            for (const app of list) {
                const btn = new St.Button({
                    label: app.name,
                    style_class: 'atolye-phone-app-btn',
                    x_expand: true,
                    x_align: Clutter.ActorAlign.FILL,
                    can_focus: true,
                });
                btn.connect('clicked', () => mirrorPhone(phones, phone, {
                    app: app.package, appName: app.name,
                }));
                appsBox.add_child(btn);
            }
        }).catch(e => {
            if (destroyed)
                return;
            appsLoading = false;
            appsBox.destroy_all_children();
            appsBox.add_child(new St.Label({
                text: e.message || 'Uygulamalar alınamadı.',
                style_class: 'atolye-form-text',
            }));
        });
    };

    const [appsToggle] = toggleItem('Uygulama Yansıt (Sanal Ekran)',
        Gio.ThemedIcon.new_from_names(['view-app-grid-symbolic', 'applications-other-symbolic']),
        visible => {
            appsItem.visible = visible;
            if (visible)
                loadApps();
        }, false);
    sub.addMenuItem(appsToggle);
    sub.addMenuItem(appsItem);

    const [optToggle] = toggleItem('Yansıtma Seçenekleri',
        Gio.ThemedIcon.new_from_names(['preferences-desktop-display-symbolic', 'emblem-system-symbolic']),
        visible => {
            sub.actor.visible = visible;
        }, false);
    section.addMenuItem(optToggle);
    section.addMenuItem(sub);
    return section;
}

// Kablosuz eşleştirme: ağda bulunan eşleştirme servisi veya elle girilen IP:bağlantı noktası ve 6 haneli kod.
function pairItem(phones, done) {
    const item = new PopupMenu.PopupBaseMenuItem({
        activate: false,
        hover: false,
        can_focus: false,
        style_class: 'atolye-form-connect',
    });
    item.setOrnament(PopupMenu.Ornament.HIDDEN);
    const box = new St.BoxLayout({
        orientation: Clutter.Orientation.VERTICAL,
        x_expand: true,
        style_class: 'atolye-form-connect-box',
    });
    const foundPairing = phones.pairingNames.length > 0;
    const addressEntry = new St.Entry({
        hint_text: foundPairing ? 'Ağda bulundu (isteğe bağlı)' : '192.168.1.20:41235',
        accessible_name: 'Eşleştirme adresi',
        style_class: 'atolye-form-entry',
        can_focus: true,
        x_expand: true,
    });
    const codeEntry = new St.Entry({
        hint_text: '6 haneli kod',
        accessible_name: 'Eşleştirme kodu',
        style_class: 'atolye-form-entry',
        can_focus: true,
        x_expand: true,
    });
    const button = new St.Button({
        label: 'Eşleştir',
        style_class: 'atolye-form-button',
        can_focus: true,
    });
    const note = 'Telefonda "Eşleştirme koduyla cihaz eşleştir" ekranında yazar.';
    const status = new St.Label({text: note, style_class: 'atolye-form-text', x_expand: true});
    status.clutter_text.line_wrap = true;

    let busy = false, destroyed = false;
    item.connect('destroy', () => (destroyed = true));
    const submit = async () => {
        const target = addressEntry.text.trim() || phones.pairingNames[0] || '';
        const code = codeEntry.text.trim();
        if (busy || !code)
            return;
        busy = true;
        button.reactive = false;
        status.text = 'Eşleştiriliyor…';
        let error = null;
        try {
            await phones.pair(target, code);
        } catch (e) {
            error = e;
        }
        if (destroyed)
            return;
        busy = false;
        button.reactive = true;
        status.text = error ? error.message : note;
        if (!error)
            done();
    };
    addressEntry.clutter_text.connect('activate', () => codeEntry.grab_key_focus());
    codeEntry.clutter_text.connect('activate', () => submit());
    button.connect('clicked', () => submit());

    const row = new St.BoxLayout({style_class: 'atolye-form-connect-row', x_expand: true});
    row.add_child(codeEntry);
    row.add_child(button);
    box.add_child(addressEntry);
    box.add_child(row);
    box.add_child(status);
    item.add_child(box);
    item.codeEntry = codeEntry;
    return item;
}

// Telefonun ekranını panoya kopyalar; ayar açıksa doğrudan dosyaya da kaydeder.
async function copyScreenshot(phones, phone, icon, openUri, settings = null) {
    try {
        const image = await phones.screenshot(phone);
        if (!image)
            return;
        St.Clipboard.get_default().set_content(St.ClipboardType.CLIPBOARD, 'image/png', image);
        if (settings?.get_boolean('phone-screenshot-autosave')) {
            const saved = writeScreenshot(image);
            notifyPhone(icon, 'Ekran görüntüsü kopyalandı ve kaydedildi', saved.get_basename(),
                [['Aç', () => openUri(saved.get_uri())]]);
        } else {
            notifyPhone(icon, 'Ekran görüntüsü kopyalandı',
                'Telefonun ekranı panoda; Ctrl+V ile yapıştırın.',
                [['Kaydet', () => saveScreenshot(image, icon, openUri)]]);
        }
    } catch (e) {
        Main.notifyError('Ekran görüntüsü alınamadı', e.message);
    }
}

function writeScreenshot(image) {
    const pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES) ||
        GLib.get_home_dir();
    const dir = GLib.build_filenamev([pictures, 'Screenshots']);
    const path = uniquePath(dir, 'Telefon', 'png');
    const file = Gio.File.new_for_path(path);
    file.replace_contents(image.toArray(), null, false,
        Gio.FileCreateFlags.REPLACE_DESTINATION, null);
    return file;
}

function saveScreenshot(image, icon, openUri) {
    try {
        const file = writeScreenshot(image);
        notifyPhone(icon, 'Ekran görüntüsü kaydedildi', file.get_basename(),
            [['Aç', () => openUri(file.get_uri())]]);
    } catch (e) {
        Main.notifyError('Ekran görüntüsü kaydedilemedi', e.message);
    }
}

async function copyLatestPhoto(phones, phone, icon, openUri) {
    try {
        const info = await phones.latestPhoto(phone);
        const file = Gio.File.new_for_path(info.clipboard_path);
        const [ok, contents] = file.load_contents(null);
        if (!ok || !contents?.length)
            throw new Error('Fotoğraf okunamadı.');
        St.Clipboard.get_default().set_content(
            St.ClipboardType.CLIPBOARD, info.mime, new GLib.Bytes(contents));
        notifyPhone(icon, 'Son fotoğraf kopyalandı', info.name,
            [['Kaydet', () => saveLatestPhoto(info, icon, openUri)]]);
    } catch (e) {
        Main.notifyError('Son fotoğraf alınamadı', e.message);
    }
}

function saveLatestPhoto(info, icon, openUri) {
    try {
        const pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES) ||
            GLib.get_home_dir();
        const dot = info.name.lastIndexOf('.');
        const stem = dot > 0 ? info.name.slice(0, dot) : info.name;
        const ext = dot > 0 ? info.name.slice(dot + 1) : 'jpg';
        const destPath = uniquePath(pictures, stem, ext);
        const src = Gio.File.new_for_path(info.path);
        const dst = Gio.File.new_for_path(destPath);
        src.copy(dst, Gio.FileCopyFlags.OVERWRITE, null, null);
        notifyPhone(icon, 'Fotoğraf kaydedildi', dst.get_basename(),
            [['Aç', () => openUri(dst.get_uri())]]);
    } catch (e) {
        Main.notifyError('Fotoğraf kaydedilemedi', e.message);
    }
}

function toggleRecording(phones, phone, icon, openUri) {
    if (phones.isRecording(phone)) {
        phones.stopRecording(phone);
        return;
    }
    const videos = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_VIDEOS) ||
        GLib.get_home_dir();
    const dir = GLib.build_filenamev([videos, 'Screencasts']);
    const outputPath = uniquePath(dir, 'Telefon', 'mp4');
    notifyPhone(icon, 'Ekran kaydı başladı', 'Durdurmak için telefon menüsünü kullanın.');
    phones.startRecording(phone, outputPath).then(saved => {
        if (!saved)
            return;
        notifyPhone(icon, 'Ekran kaydı kaydedildi', GLib.path_get_basename(saved),
            [['Aç', () => openUri(GLib.filename_to_uri(saved, null))]]);
    }).catch(e => {
        Main.notifyError('Ekran kaydı alınamadı', e.message);
    });
}

async function mirrorPhone(phones, phone, options = {}) {
    try {
        await phones.mirror(phone, options);
    } catch (e) {
        Main.notifyError('Ekran yansıtılamadı', e.message);
    }
}

export async function sendFilesToPhone(phones, phone, openFiles, icon, paths = [], settings = null) {
    const dir = settings?.get_string('phone-send-dir') || 'Download';
    const folderLabel = FOLDER_LABELS[dir] || dir;
    let progressNotification = null;
    let lastUpdate = 0;
    try {
        const sent = await phones.sendFiles(phone, paths, {
            dir,
            onProgress: msg => {
                const now = GLib.get_monotonic_time();
                const done = msg.sent >= msg.size;
                if (!done && now - lastUpdate < 500000)
                    return;
                lastUpdate = now;
                const pct = msg.size > 0 ? Math.min(100, Math.round((msg.sent / msg.size) * 100)) : 100;
                const title = `Gönderiliyor (${msg.index}/${msg.total}) · %${pct}`;
                const body = msg.file;
                if (!progressNotification) {
                    const source = ensureActionSource(icon);
                    progressNotification = new MessageTray.Notification({source, title, body});
                    progressNotification.connect('destroy', () => (progressNotification = null));
                    source.addNotification(progressNotification);
                } else {
                    progressNotification.set({title, body});
                }
            },
        });
        progressNotification?.destroy(MessageTray.NotificationDestroyedReason.EXPIRED);
        if (!sent?.length)
            return;
        const title = sent.length === 1
            ? 'Dosya telefona gönderildi'
            : `${sent.length} dosya telefona gönderildi`;
        const body = sent.length === 1
            ? GLib.path_get_basename(sent[0])
            : `Dosyalar ${folderLabel} klasörüne kaydedildi.`;
        notifyPhone(icon, title, body,
            [[`${folderLabel} Klasörünü Aç`, () => openFiles(phone, [dir])]]);
    } catch (e) {
        progressNotification?.destroy(MessageTray.NotificationDestroyedReason.EXPIRED);
        Main.notifyError('Dosya gönderilemedi', e.message);
    }
}

async function reconnectPhone(phones, phone) {
    try {
        await phones.reconnect(phone);
    } catch (e) {
        Main.notifyError('Yeniden bağlanılamadı', e.message);
    }
}

async function disconnectPhone(phones, phone) {
    try {
        await phones.disconnect(phone);
    } catch (e) {
        Main.notifyError('Bağlantı kesilemedi', e.message);
    }
}

// Açıkken telefonun bildirimleri bilgisayarın bildirimleri arasında da görünür.
function notificationsItem(notifications, phone) {
    const item = new PopupMenu.PopupSwitchMenuItem(
        'Bildirimleri Göster', notifications.isEnabled(phone));
    item.setOrnament(PopupMenu.Ornament.HIDDEN);
    item.insert_child_below(new St.Icon({
        icon_name: 'view-reveal-symbolic',
        style_class: 'popup-menu-icon',
    }), item.label);
    item.activate = () => item.toggle();   // menü açık kalır
    item.connect('toggled', (_item, state) => notifications.setEnabled(phone, state));
    return item;
}
