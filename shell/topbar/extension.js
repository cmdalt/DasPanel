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
// Durum simgesi olmayan düğmeler: saat, Etkinlikler, eski uygulama menüsü ve Mac
// düzeninin soldaki düğmeleri.
const SKIPPED = ['dateMenu', 'activities', 'appMenu', 'atolye-mac-logo', 'atolye-mac-files'];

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
        this._boxes = new Set();
        // Alttaki panel sonradan açılabilir ya da ekran değişince yeniden kurulabilir.
        Main.extensionManager.connectObject('extension-state-changed',
            () => this._followPanels(), this);
        this._followPanels();
        this._apply();
    }

    disable() {
        this._settings.disconnectObject(this);
        this._settings = null;
        Main.extensionManager.disconnectObject(this);
        this._dtp?.disconnect(this._createdId);
        this._dtp = null;
        for (const box of this._boxes)
            box.disconnectObject(this);
        this._boxes = null;
        for (const button of this._marked) {
            button.disconnectObject(this);
            button.remove_style_class_name(STATUS_CLASS);
        }
        this._marked = null;
        this._unload();
    }

    // Atölye Panel (ya da Dash to Panel) panellerini kurunca haber verir.
    _followPanels() {
        const dtp = global.dashToPanel ?? null;
        if (dtp !== this._dtp) {
            this._dtp = dtp;
            this._createdId = dtp?.connect('panels-created', () => this._mark());
        }
        this._mark();
    }

    // GNOME'un üst çubuğu ve varsa ekranlardaki diğer paneller.
    _panels() {
        const others = (global.dashToPanel?.panels ?? []).map(({panel}) => panel);
        return new Set([Main.panel, ...others].filter(panel => panel?.statusArea));
    }

    _mark() {
        for (const panel of this._panels()) {
            for (const box of [panel._leftBox, panel._centerBox, panel._rightBox]) {
                if (!box || this._boxes.has(box))
                    continue;
                box.connectObject('child-added', () => this._mark(),
                    'destroy', () => this._boxes.delete(box), this);
                this._boxes.add(box);
            }
            for (const [name, button] of Object.entries(panel.statusArea)) {
                if (!button || SKIPPED.includes(name) || this._marked.has(button))
                    continue;
                button.add_style_class_name(STATUS_CLASS);
                button.connectObject('destroy', () => this._marked.delete(button), this);
                this._marked.add(button);
            }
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
