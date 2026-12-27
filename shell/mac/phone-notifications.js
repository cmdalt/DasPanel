// SPDX-License-Identifier: GPL-3.0-or-later
// Seçilen telefonların bildirimlerini bilgisayarın bildirimleri arasında gösterir.

import GLib from 'gi://GLib';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as MessageTray from 'resource:///org/gnome/shell/ui/messageTray.js';

const KEY = 'phone-notifications';
const INTERVAL = 10;   // saniye

// Telefon adı -> (bildirim anahtarı -> içeriği). Ekran kilitlenince eklenti kapanır;
// açılınca aynı bildirimler yeniden duyurulmasın diye modülde tutulur.
const seen = new Map();

export class PhoneNotifications {
    constructor(phones, settings, icon) {
        this._phones = phones;
        this._settings = settings;
        this._icon = icon;
        this._mirrors = new Map();
        this._timerId = 0;
        settings.connectObject(`changed::${KEY}`, () => this._sync(), this);
        this._sync();
    }

    isEnabled(phone) {
        return this._settings.get_strv(KEY).includes(phone);
    }

    setEnabled(phone, enabled) {
        const others = this._settings.get_strv(KEY).filter(name => name !== phone);
        this._settings.set_strv(KEY, enabled ? [...others, phone] : others);
        // Kullanıcı şimdi açtıysa sonucu bekler; hata yalnızca o zaman gösterilir.
        if (enabled)
            this._update(phone, true).catch(logError);
    }

    _sync() {
        const enabled = this._settings.get_strv(KEY);
        for (const [phone, mirror] of this._mirrors) {
            if (enabled.includes(phone))
                continue;
            mirror.destroy();
            this._mirrors.delete(phone);
            seen.delete(phone);
        }
        for (const phone of enabled) {
            if (this._mirrors.has(phone))
                continue;
            if (!seen.has(phone))
                seen.set(phone, new Map());
            this._mirrors.set(phone, new Mirror(seen.get(phone), this._icon));
        }
        if (this._mirrors.size && !this._timerId) {
            this._updateAll();
            this._timerId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, INTERVAL, () => {
                this._updateAll();
                return GLib.SOURCE_CONTINUE;
            });
        } else if (!this._mirrors.size) {
            this._stop();
        }
    }

    _updateAll() {
        for (const phone of this._mirrors.keys()) {
            // Ağda olmayan telefon aranmaz; dönünce kendiliğinden sürer.
            if (this._phones.names.includes(phone))
                this._update(phone).catch(logError);
        }
    }

    async _update(phone, report = false) {
        const mirror = this._mirrors.get(phone);
        if (!mirror)
            return;
        mirror.report ||= report;
        if (mirror.busy)
            return;
        mirror.busy = true;
        let list = null, error = null;
        try {
            list = await this._phones.notifications(phone);
        } catch (e) {
            error = e;
        }
        mirror.busy = false;
        // Beklerken kapatılmış olabilir.
        if (this._mirrors.get(phone) !== mirror)
            return;
        if (list)
            mirror.show(list);
        else if (mirror.report)
            Main.notifyError('Telefon bildirimleri alınamadı', error.message);
        mirror.report = false;
    }

    _stop() {
        if (this._timerId)
            GLib.source_remove(this._timerId);
        this._timerId = 0;
    }

    destroy() {
        this._stop();
        this._settings.disconnectObject(this);
        this._mirrors.forEach(mirror => mirror.destroy());
        this._mirrors.clear();
    }
}

// Bir telefonun bilgisayarda duran bildirimleri; her uygulama ayrı bir kaynaktır.
class Mirror {
    constructor(known, icon) {
        this._known = known;
        this._icon = icon;
        this._sources = new Map();
        this._shown = new Map();
        this.busy = false;
        this.report = false;
        // Kilitten önce duyurulmuş olanlar sessizce geri konur.
        this._restoring = known.size > 0;
    }

    show(list) {
        const keys = new Set(list.map(item => item.key));
        for (const key of [...this._known.keys()]) {
            if (keys.has(key))
                continue;
            this._known.delete(key);
            this._shown.get(key)?.destroy(MessageTray.NotificationDestroyedReason.EXPIRED);
        }
        // Liste yeniden eskiyedir; en yeni en son eklenir.
        for (const item of [...list].reverse())
            this._showItem(item);
        this._restoring = false;
    }

    _showItem({key, app, title, text, time, once}) {
        const content = JSON.stringify([title, text]);
        const previous = this._known.get(key);
        const same = previous?.content === content;
        // Aynı içerik zaten duruyor ya da bilgisayarda kapatılmış.
        if (same && (!this._restoring || previous.dismissed))
            return;
        this._known.set(key, {content, dismissed: false});

        // Telefon da yalnızca bir kez uyarıyorsa güncelleme sessiz kalır.
        const quiet = same || (previous !== undefined && once);
        const values = {
            title: title || text,
            body: title ? text : '',
            // Diğer alanlardan sonra atanmalı; yoksa GNOME şimdiki saati yazar.
            datetime: time
                ? GLib.DateTime.new_from_unix_local(Math.floor(time / 1000))
                : GLib.DateTime.new_now_local(),
        };
        const shown = this._shown.get(key);
        if (shown) {
            shown.set(values);
            if (!quiet)
                shown.acknowledged = false;
            return;
        }
        const source = this._source(app);
        const notification = new MessageTray.Notification({
            source, ...values, acknowledged: quiet,
        });
        this._shown.set(key, notification);
        notification.connect('destroy', (_notification, reason) => {
            this._shown.delete(key);
            const known = this._known.get(key);
            if (known && reason === MessageTray.NotificationDestroyedReason.DISMISSED)
                known.dismissed = true;
        });
        source.addNotification(notification);
    }

    _source(app) {
        let source = this._sources.get(app);
        if (!source) {
            source = new MessageTray.Source({title: app, icon: this._icon});
            source.connect('destroy', () => this._sources.delete(app));
            this._sources.set(app, source);
            Main.messageTray.add(source);
        }
        return source;
    }

    destroy() {
        for (const source of [...this._sources.values()])
            source.destroy(MessageTray.NotificationDestroyedReason.SOURCE_CLOSED);
    }
}
