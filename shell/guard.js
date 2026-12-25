// SPDX-License-Identifier: GPL-3.0-or-later
// Atölye bileşenlerinin ortak tabanı. Aynı işi yapan özgün eklenti açıkken bileşen
// bekler; özgün eklenti kapanınca devreye girer. İkisi hiçbir zaman birlikte çalışmaz.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {ExtensionState} from 'resource:///org/gnome/shell/misc/extensionUtils.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const BUSY_STATES = [
    ExtensionState.ACTIVE,
    ExtensionState.ACTIVATING,
    ExtensionState.DEACTIVATING,
];

function isInstalled(uuid) {
    return [GLib.get_user_data_dir(), ...GLib.get_system_data_dirs()].some(dir =>
        Gio.File.new_for_path(`${dir}/gnome-shell/extensions/${uuid}`).query_exists(null));
}

function isInUse(uuid) {
    const extension = Main.extensionManager.lookup(uuid);
    if (extension && BUSY_STATES.includes(extension.state))
        return true;
    if (extension?.state === ExtensionState.OUT_OF_DATE)
        return false;
    // Oturum açılırken özgün eklenti henüz yüklenmemiş olabilir; niyete bakılır.
    return global.settings.get_strv('enabled-extensions').includes(uuid) &&
        !global.settings.get_strv('disabled-extensions').includes(uuid) &&
        (extension !== undefined || isInstalled(uuid));
}

export class GuardedExtension extends Extension {
    enable() {
        this._wanted = true;
        this._watchId = Main.extensionManager.connect('extension-state-changed',
            (_manager, extension) => {
                if (extension.uuid === this.metadata['atolye-original'])
                    this._syncLogged();
            });
        return this._sync();
    }

    disable() {
        this._wanted = false;
        if (this._watchId)
            Main.extensionManager.disconnect(this._watchId);
        this._watchId = 0;
        this._sync();
    }

    _syncLogged() {
        try {
            this._sync()?.catch(e => logError(e, this.uuid));
        } catch (e) {
            logError(e, this.uuid);
        }
    }

    // Başlatma eşzamansız olabilir. Bitmeden gelen durdurma isteği bitişini bekler.
    _sync() {
        const run = this._wanted && !isInUse(this.metadata['atolye-original']);
        if (this._starting || run === !!this._running)
            return undefined;

        this._running = run;
        if (!run) {
            this._stopComponent();
            this._announce();
            return undefined;
        }
        const started = this._startComponent();
        if (!started?.then) {
            this._announce();
            return undefined;
        }
        this._starting = true;
        return started.finally(() => {
            this._starting = false;
            this._announce();
            this._syncLogged();
        });
    }

    // GNOME bir eklentiyi kapatırken ondan sonra açılmış olanları haber vermeden durdurup
    // yeniden başlatır. Panele bağlı bileşenler yeni paneli bu duyuruyla bulur.
    _announce() {
        Main.extensionManager.emit('atolye-component-changed', this);
    }
}
