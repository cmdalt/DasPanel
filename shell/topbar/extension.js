// SPDX-License-Identifier: GPL-3.0-or-later
// Üst çubuktaki durum simgelerinin arasını eşitler. Sistem menüsündeki simgeler tek
// düğmenin içinde, diğer eklentilerin simgeleri ayrı düğmelerdedir; GNOME ikisine farklı
// boşluk verir. Burada boşluğun tamamı simgelerin iki yanına yarım yarım konur.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const STATUS_CLASS = 'atolye-status';
// Durum simgesi olmayan düğmeler: saat, Etkinlikler ve eski uygulama menüsü.
const SKIPPED = ['dateMenu', 'activities', 'appMenu'];

function css(gap) {
    const left = Math.floor(gap / 2);
    const right = gap - left;
    return `
.${STATUS_CLASS} {
    -natural-hpadding: 0 !important;
    -minimum-hpadding: 0 !important;
    border-left-width: 0 !important;
    border-right-width: 0 !important;
}
.${STATUS_CLASS} StBoxLayout { spacing: 0 !important; }
.${STATUS_CLASS} StIcon, .${STATUS_CLASS} StLabel {
    margin: 0 !important;
    padding: 0 ${right}px 0 ${left}px !important;
}
.${STATUS_CLASS} .power-status StLabel { padding-left: 0 !important; }
`;
}

export default class AtolyeTopBar extends Extension {
    enable() {
        this._settings = this.getSettings();
        this._settings.connectObject('changed::icon-spacing', () => this._apply(), this);
        this._marked = new Set();
        for (const box of [Main.panel._leftBox, Main.panel._centerBox, Main.panel._rightBox])
            box.connectObject('child-added', () => this._mark(), this);
        this._mark();
        this._apply();
    }

    disable() {
        this._settings.disconnectObject(this);
        this._settings = null;
        for (const box of [Main.panel._leftBox, Main.panel._centerBox, Main.panel._rightBox])
            box.disconnectObject(this);
        for (const button of this._marked) {
            button.disconnectObject(this);
            button.remove_style_class_name(STATUS_CLASS);
        }
        this._marked = null;
        this._unload();
    }

    _mark() {
        for (const [name, button] of Object.entries(Main.panel.statusArea)) {
            if (!button || SKIPPED.includes(name) || this._marked.has(button))
                continue;
            button.add_style_class_name(STATUS_CLASS);
            button.connectObject('destroy', () => this._marked.delete(button), this);
            this._marked.add(button);
        }
    }

    // Eski dosya, aynı değer yeniden yazılacak olsa bile önce kaldırılır.
    _apply() {
        this._unload();
        const gap = this._settings.get_int('icon-spacing');
        const folder = GLib.build_filenamev([GLib.get_user_runtime_dir(), 'atolye']);
        GLib.mkdir_with_parents(folder, 0o700);
        const file = Gio.File.new_for_path(`${folder}/topbar-${gap}.css`);
        file.replace_contents(css(gap), null, false, Gio.FileCreateFlags.NONE, null);
        St.ThemeContext.get_for_stage(global.stage).get_theme().load_stylesheet(file);
        this._file = file;
    }

    _unload() {
        if (!this._file)
            return;
        St.ThemeContext.get_for_stage(global.stage).get_theme().unload_stylesheet(this._file);
        this._file.delete(null);
        this._file = null;
    }
}
