// SPDX-License-Identifier: GPL-3.0-or-later
// Üst çubuk menülerinin ortak öğeleri: komut, ileti, açılır başlık ve yazı alanı.

import Clutter from 'gi://Clutter';
import Pango from 'gi://Pango';
import St from 'gi://St';

import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

export function actionItem(label, icon, activate) {
    const item = new PopupMenu.PopupImageMenuItem(label, icon);
    item.setOrnament(PopupMenu.Ornament.HIDDEN);
    item.connect('activate', activate);
    return item;
}

function wrappedLabel(text, styleClass) {
    const label = new St.Label({text, style_class: styleClass, x_expand: true});
    label.clutter_text.line_wrap = true;
    label.clutter_text.line_wrap_mode = Pango.WrapMode.WORD_CHAR;
    label.clutter_text.ellipsize = Pango.EllipsizeMode.NONE;
    return label;
}

export function messageItem(title, ...lines) {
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
    box.add_child(wrappedLabel(title, 'atolye-form-title'));
    for (const line of lines.filter(Boolean))
        box.add_child(wrappedLabel(line, 'atolye-form-text'));
    item.add_child(box);
    return item;
}

// Altındaki öğeleri açıp kapatan başlık; menü açık kalır. [öğe, göster(görünür)] döndürür.
export function toggleItem(label, icon, changed, expanded) {
    const item = actionItem(label, icon, () => {});
    item.label.x_expand = true;
    const arrow = new St.Icon({style_class: 'popup-menu-icon'});
    item.add_child(arrow);
    const show = visible => {
        expanded = visible;
        arrow.icon_name = visible ? 'pan-down-symbolic' : 'pan-end-symbolic';
        changed(visible);
    };
    show(expanded);
    item.activate = () => show(!expanded);
    return [item, show];
}

// Yazı alanı ve Bağlan düğmesi. submit(yazı) hata atarsa iletisi altta görünür, yoksa done() çağrılır.
// isSecret(yazı) doğruysa yazı noktalarla gizlenir.
export function entryItem({text, hint, name, note, submit, done, isSecret = null}) {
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
    const entry = new St.Entry({
        text,
        hint_text: hint,
        accessible_name: name,
        style_class: 'atolye-form-entry',
        can_focus: true,
        x_expand: true,
    });
    const button = new St.Button({
        label: 'Bağlan',
        style_class: 'atolye-form-button',
        can_focus: true,
    });
    const status = wrappedLabel(note, 'atolye-form-text');

    let busy = false, destroyed = false;
    item.connect('destroy', () => (destroyed = true));
    const connect = async () => {
        const value = entry.text.trim();
        if (busy || !value)
            return;
        busy = true;
        button.reactive = false;
        status.text = 'Bağlanıyor…';
        let error = null;
        try {
            await submit(value);
        } catch (e) {
            error = e;
        }
        // Beklerken menü kapatılıp yeniden açılmış olabilir.
        if (destroyed)
            return;
        busy = false;
        button.reactive = true;
        status.text = error ? error.message : note;
        if (!error)
            done();
    };
    if (isSecret) {
        entry.clutter_text.connect('text-changed', () => {
            entry.clutter_text.set_password_char(isSecret(entry.text.trim()) ? '●' : '\0');
        });
    }
    entry.clutter_text.connect('activate', () => connect());
    button.connect('clicked', () => connect());

    const row = new St.BoxLayout({style_class: 'atolye-form-connect-row', x_expand: true});
    row.add_child(entry);
    row.add_child(button);
    box.add_child(row);
    box.add_child(status);
    item.add_child(box);
    item.entry = entry;
    return item;
}
