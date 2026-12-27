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

let actionSource = null;
// Birden çok telefon varken en son açılan grup; menü yeniden açılınca açık gelir.
let openedPhone = null;

function notifyPhone(icon, title, body, actions = []) {
    if (!actionSource) {
        actionSource = new MessageTray.Source({title: 'Telefon', icon});
        actionSource.connect('destroy', () => (actionSource = null));
        Main.messageTray.add(actionSource);
    }
    const notification = new MessageTray.Notification({source: actionSource, title, body});
    for (const [label, callback] of actions)
        notification.addAction(label, callback);
    actionSource.addNotification(notification);
}

function uniquePath(dir, prefix, ext) {
    GLib.mkdir_with_parents(dir, 0o755);
    const stamp = GLib.DateTime.new_now_local().format('%Y%m%d-%H%M%S');
    let path = GLib.build_filenamev([dir, `${prefix}-${stamp}.${ext}`]);
    for (let index = 1; GLib.file_test(path, GLib.FileTest.EXISTS); index++)
        path = GLib.build_filenamev([dir, `${prefix}-${stamp}-${index}.${ext}`]);
    return path;
}

// Her biri bir menü öğesi verir; phone telefonun ağdaki adıdır.
const ACTIONS = [
    ({phone, notifications}) => notificationsItem(notifications, phone),
    ({phone, phones, icon, openUri}) => actionItem('Ekran Görüntüsü Al',
        Gio.ThemedIcon.new_from_names(['applets-screenshooter-symbolic', 'camera-photo-symbolic']),
        () => copyScreenshot(phones, phone, icon, openUri)),
    ({phone, phones, icon, openUri}) => {
        const recording = phones.isRecording(phone);
        return actionItem(recording ? 'Ekran Kaydını Durdur' : 'Ekran Kaydı Başlat',
            Gio.ThemedIcon.new_from_names([
                recording ? 'media-playback-stop-symbolic' : 'camera-video-symbolic',
                'emblem-videos-symbolic',
            ]),
            () => toggleRecording(phones, phone, icon, openUri));
    },
    ({phone, phones}) => phones.hasScrcpy
        ? actionItem('Ekranı Yansıt',
            Gio.ThemedIcon.new_from_names(['video-display-symbolic', 'phone-symbolic']),
            () => mirrorPhone(phones, phone))
        : null,
    ({phone, phones, openFiles, icon}) => actionItem('Dosya Gönder…',
        Gio.ThemedIcon.new_from_names(['document-send-symbolic', 'mail-send-symbolic']),
        () => sendFilesToPhone(phones, phone, openFiles, icon)),
    ({phone, openFiles}) => actionItem('Dosya Yöneticisi', 'folder-symbolic', () => openFiles(phone)),
    () => new PopupMenu.PopupSeparatorMenuItem(),
    ...FOLDERS.map(([label, icons, folders]) => ({phone, openFiles}) => actionItem(label,
        Gio.ThemedIcon.new_from_names([...icons, 'folder-symbolic']), () => openFiles(phone, folders))),
    () => new PopupMenu.PopupSeparatorMenuItem(),
    ({phone, phones}) => actionItem('Bağlantıyı Kes',
        Gio.ThemedIcon.new_from_names(['network-offline-symbolic', 'media-eject-symbolic']),
        () => disconnectPhone(phones, phone)),
];

export function fillPhoneMenu(menu, phones, notifications, openFiles,
    icon = null, openUri = null, status = null) {
    const notifyIcon = icon ?? Gio.ThemedIcon.new('phone-symbolic');
    const launchUri = openUri ?? (uri => Gio.AppInfo.launch_default_for_uri(
        uri, global.create_app_launch_context(0, -1)));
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
        const label = phones.label(phone);
        const section = new PopupMenu.PopupMenuSection();
        for (const create of ACTIONS) {
            const item = create({phone, phones, notifications, openFiles, icon: notifyIcon, openUri: launchUri});
            if (item)
                section.addMenuItem(item);
        }
        if (grouped) {
            section.actor.add_style_class_name('atolye-phone-group');
            const [header, show] = toggleItem(label || `Telefon (${phone.split('-')[1] ?? phone})`,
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
        } else if (label) {
            menu.addMenuItem(messageItem(label));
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
            fillPhoneMenu(menu, phones, notifications, openFiles, notifyIcon, launchUri, 'Bağlandı.');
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
        fillPhoneMenu(menu, phones, notifications, openFiles, notifyIcon, launchUri, 'Eşleştirildi.');
    });
    const [pairToggle] = toggleItem('Yeni Telefon Eşleştir',
        Gio.ThemedIcon.new_from_names(['dialog-password-symbolic', 'network-wireless-encrypted-symbolic']),
        visible => {
            pair.visible = visible;
            if (pair.mapped)
                pair.codeEntry.grab_key_focus();
        }, false);
    menu.addMenuItem(pairToggle);
    menu.addMenuItem(pair);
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

// Telefonun ekranını panoya kopyalar; isterse bildirimden dosyaya kaydedilir.
async function copyScreenshot(phones, phone, icon, openUri) {
    try {
        const image = await phones.screenshot(phone);
        if (!image)
            return;
        St.Clipboard.get_default().set_content(St.ClipboardType.CLIPBOARD, 'image/png', image);
        notifyPhone(icon, 'Ekran görüntüsü kopyalandı',
            'Telefonun ekranı panoda; Ctrl+V ile yapıştırın.',
            [['Kaydet', () => saveScreenshot(image, icon, openUri)]]);
    } catch (e) {
        Main.notifyError('Ekran görüntüsü alınamadı', e.message);
    }
}

function saveScreenshot(image, icon, openUri) {
    try {
        const pictures = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES) ||
            GLib.get_home_dir();
        const dir = GLib.build_filenamev([pictures, 'Screenshots']);
        const path = uniquePath(dir, 'Telefon', 'png');
        const file = Gio.File.new_for_path(path);
        file.replace_contents(image.toArray(), null, false,
            Gio.FileCreateFlags.REPLACE_DESTINATION, null);
        notifyPhone(icon, 'Ekran görüntüsü kaydedildi', file.get_basename(),
            [['Aç', () => openUri(file.get_uri())]]);
    } catch (e) {
        Main.notifyError('Ekran görüntüsü kaydedilemedi', e.message);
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

async function mirrorPhone(phones, phone) {
    try {
        await phones.mirror(phone);
    } catch (e) {
        Main.notifyError('Ekran yansıtılamadı', e.message);
    }
}

async function sendFilesToPhone(phones, phone, openFiles, icon) {
    try {
        const sent = await phones.sendFiles(phone);
        if (!sent?.length)
            return;
        const title = sent.length === 1
            ? 'Dosya telefona gönderildi'
            : `${sent.length} dosya telefona gönderildi`;
        const body = sent.length === 1
            ? GLib.path_get_basename(sent[0])
            : 'Dosyalar İndirilenler klasörüne kaydedildi.';
        notifyPhone(icon, title, body,
            [['İndirilenleri Aç', () => openFiles(phone, ['Download'])]]);
    } catch (e) {
        Main.notifyError('Dosya gönderilemedi', e.message);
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
