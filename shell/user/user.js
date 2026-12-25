// SPDX-License-Identifier: GPL-3.0-or-later
// Kullanıcı fotoğrafı. Başlat menüsü ve Mac düzeni aynı dosyayı kendi kopyasından kullanır.

import AccountsService from 'gi://AccountsService';
import GLib from 'gi://GLib';

import {Avatar} from 'resource:///org/gnome/shell/ui/userWidget.js';

export const USER_SCHEMA = 'org.atolye.shell.user';

// Atölye'de seçilen fotoğraf; seçilmediyse ya da dosyası yoksa hesabın fotoğrafı, o da
// yoksa genel kullanıcı simgesi. İki eklentide yüklendiği için GObject sınıfı tanımlamaz.
export class UserPhoto {
    constructor(settings, styleClass, size) {
        this._settings = settings;
        this._user = AccountsService.UserManager.get_default().get_user(GLib.get_user_name());
        this.actor = new Avatar({get_icon_file: () => this._file()}, {styleClass, iconSize: size});
        const update = () => this.actor.update();
        settings.connectObject('changed::photo', update, this.actor);
        this._user.connectObject('notify::is-loaded', update, 'changed', update, this.actor);
        update();
    }

    get name() {
        return (this._user.is_loaded && this._user.get_real_name()) || GLib.get_user_name();
    }

    // Ad sonradan yüklenir ve değişebilir.
    connectName(actor, callback) {
        this._user.connectObject('notify::is-loaded', callback, 'changed', callback, actor);
        callback();
    }

    setSize(size) {
        if (this.actor._iconSize === size)
            return;
        this.actor._iconSize = size;
        this.actor.update();
    }

    _file() {
        const name = this._settings.get_string('photo');
        const path = name && GLib.build_filenamev(
            [GLib.get_user_data_dir(), 'atolye', 'kullanici', GLib.path_get_basename(name)]);
        return path && GLib.file_test(path, GLib.FileTest.EXISTS) ? path : this._user.get_icon_file();
    }
}
