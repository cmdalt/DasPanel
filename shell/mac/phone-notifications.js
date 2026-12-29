// SPDX-License-Identifier: GPL-3.0-or-later
// Seçilen telefonların bildirimlerini bilgisayarın bildirimleri arasında gösterir.
// Tek bir kalıcı izleyici süreciyle bildirimleri, pil durumunu ve doğrulama kodlarını işler.

import GLib from 'gi://GLib';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as MessageTray from 'resource:///org/gnome/shell/ui/messageTray.js';

const KEY = 'phone-notifications';
const INTERVAL_KEY = 'phone-notification-interval';
const MUTED_KEY = 'phone-muted-apps';
const LOW_BATTERY_THRESHOLD = 15;
const LOW_BATTERY_RESET = 20;
const BACKOFF_STEPS = [5, 10, 20];

// Telefon adı -> (bildirim anahtarı -> içeriği). Ekran kilitlenince eklenti kapanır;
// açılınca aynı bildirimler yeniden duyurulmasın diye modülde tutulur.
const seen = new Map();
// Düşük pil bildirimi verilmiş telefonlar (şarj olana veya %20 üstüne çıkana kadar yinelenmez).
const lowBatteryNotified = new Set();

function parseMutedApps(raw) {
    return (raw || '')
        .split(',')
        .map(part => part.trim().toLowerCase())
        .filter(Boolean);
}

function isMuted(item, muted) {
    if (!muted.length)
        return false;
    const app = (item.app || '').toLowerCase();
    const pkg = (item.package || '').toLowerCase();
    return muted.some(token => app === token || pkg === token ||
        (pkg && pkg.includes(token)) || (app && app === token));
}

export class PhoneNotifications {
    constructor(phones, settings, icon) {
        this._phones = phones;
        this._settings = settings;
        this._icon = icon;
        this._mirrors = new Map();
        this._watchers = new Map();
        this._alertSource = null;
        settings.connectObject(
            `changed::${KEY}`, () => this._sync(),
            `changed::${INTERVAL_KEY}`, () => this._restartWatchers(),
            `changed::${MUTED_KEY}`, () => this._applyMutedFilter(),
            this);
        this._sync();
    }

    isEnabled(phone) {
        return this._settings.get_strv(KEY).includes(phone);
    }

    setEnabled(phone, enabled) {
        const others = this._settings.get_strv(KEY).filter(name => name !== phone);
        this._settings.set_strv(KEY, enabled ? [...others, phone] : others);
        if (enabled) {
            const mirror = this._mirrors.get(phone);
            if (mirror)
                mirror.report = true;
            this._ensureWatcher(phone, true);
        }
    }

    syncPhones() {
        const online = this._phones.activeNames;
        for (const [phone, mirror] of this._mirrors) {
            if (online.includes(phone)) {
                this._ensureWatcher(phone, false);
            } else {
                this._stopWatcher(phone);
                mirror.report = false;
            }
        }
    }

    _sync() {
        const enabled = this._settings.get_strv(KEY);
        for (const [phone, mirror] of this._mirrors) {
            if (enabled.includes(phone))
                continue;
            this._stopWatcher(phone);
            mirror.destroy();
            this._mirrors.delete(phone);
            seen.delete(phone);
            lowBatteryNotified.delete(phone);
        }
        for (const phone of enabled) {
            if (!this._mirrors.has(phone)) {
                if (!seen.has(phone))
                    seen.set(phone, new Map());
                this._mirrors.set(phone, new Mirror(
                    phone, seen.get(phone), this._icon, this._phones, this._settings));
            }
            if (this._phones.activeNames.includes(phone))
                this._ensureWatcher(phone, false);
        }
    }

    _restartWatchers() {
        for (const phone of [...this._watchers.keys()])
            this._stopWatcher(phone);
        this.syncPhones();
    }

    _applyMutedFilter() {
        const muted = parseMutedApps(this._settings.get_string(MUTED_KEY));
        for (const mirror of this._mirrors.values())
            mirror.applyMuted(muted);
    }

    _interval() {
        return Math.max(5, Math.min(60, this._settings.get_int(INTERVAL_KEY) || 10));
    }

    _ensureWatcher(phone, forceReport) {
        if (!this._mirrors.has(phone) || !this._phones.activeNames.includes(phone))
            return;
        const mirror = this._mirrors.get(phone);
        if (forceReport)
            mirror.report = true;
        const existing = this._watchers.get(phone);
        if (existing?.handle)
            return;
        if (existing?.retryId) {
            GLib.source_remove(existing.retryId);
            existing.retryId = 0;
        }
        const state = existing ?? {handle: null, retryId: 0, backoffIndex: 0};
        this._watchers.set(phone, state);
        const interval = this._interval();
        state.handle = this._phones.watchNotifications(
            phone,
            interval,
            msg => this._onMessage(phone, state, msg),
            errText => this._onExit(phone, state, errText));
    }

    _onMessage(phone, state, msg) {
        const mirror = this._mirrors.get(phone);
        if (!mirror || this._watchers.get(phone) !== state)
            return;
        if (msg?.type === 'update') {
            state.backoffIndex = 0;
            this._phones.updateStatus(phone, {
                battery: msg.battery,
                charging: msg.charging,
                awake: msg.awake,
            });
            this._checkLowBattery(phone, msg.battery, msg.charging);
            const muted = parseMutedApps(this._settings.get_string(MUTED_KEY));
            const filtered = Array.isArray(msg.notifications)
                ? msg.notifications.filter(item => !isMuted(item, muted))
                : [];
            mirror.show(filtered);
            mirror.report = false;
        } else if (msg?.type === 'error' && mirror.report) {
            Main.notifyError('Telefon bildirimleri alınamadı', msg.message || 'Bağlantı hatası.');
            mirror.report = false;
        }
    }

    _onExit(phone, state, errText) {
        if (this._watchers.get(phone) !== state)
            return;
        state.handle = null;
        const mirror = this._mirrors.get(phone);
        if (!mirror || !this._phones.activeNames.includes(phone))
            return;
        if (mirror.report && errText) {
            Main.notifyError('Telefon bildirimleri alınamadı', errText);
            mirror.report = false;
        }
        const delay = BACKOFF_STEPS[Math.min(state.backoffIndex, BACKOFF_STEPS.length - 1)];
        state.backoffIndex += 1;
        state.retryId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, delay, () => {
            state.retryId = 0;
            if (this._watchers.get(phone) === state && this._mirrors.has(phone) &&
                this._phones.activeNames.includes(phone))
                this._ensureWatcher(phone, false);
            return GLib.SOURCE_REMOVE;
        });
    }

    _stopWatcher(phone) {
        const state = this._watchers.get(phone);
        if (!state)
            return;
        this._watchers.delete(phone);
        if (state.retryId) {
            GLib.source_remove(state.retryId);
            state.retryId = 0;
        }
        state.handle?.stop();
        state.handle = null;
    }

    _checkLowBattery(phone, battery, charging) {
        if (typeof battery !== 'number')
            return;
        if (charging || battery >= LOW_BATTERY_RESET) {
            lowBatteryNotified.delete(phone);
            return;
        }
        if (!this._settings.get_boolean('phone-low-battery-alert'))
            return;
        if (battery <= LOW_BATTERY_THRESHOLD && !lowBatteryNotified.has(phone)) {
            lowBatteryNotified.add(phone);
            const name = this._phones.label(phone) || 'Telefon';
            if (!this._alertSource) {
                this._alertSource = new MessageTray.Source({title: 'Telefon', icon: this._icon});
                this._alertSource.connect('destroy', () => (this._alertSource = null));
                Main.messageTray.add(this._alertSource);
            }
            const notification = new MessageTray.Notification({
                source: this._alertSource,
                title: 'Telefon pili düşük',
                body: `${name}: %${battery} pil kaldı.`,
            });
            this._alertSource.addNotification(notification);
        }
    }

    destroy() {
        this._settings.disconnectObject(this);
        for (const phone of [...this._watchers.keys()])
            this._stopWatcher(phone);
        this._mirrors.forEach(mirror => mirror.destroy());
        this._mirrors.clear();
    }
}

// Bir telefonun bilgisayarda duran bildirimleri; her uygulama ayrı bir kaynaktır.
class Mirror {
    constructor(phone, known, icon, phones, settings) {
        this._phone = phone;
        this._known = known;
        this._icon = icon;
        this._phones = phones;
        this._settings = settings;
        this._sources = new Map();
        this._shown = new Map();
        this._meta = new Map();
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
            this._meta.delete(key);
            this._shown.get(key)?.destroy(MessageTray.NotificationDestroyedReason.EXPIRED);
        }
        // Liste yeniden eskiyedir; en yeni en son eklenir.
        for (const item of [...list].reverse())
            this._showItem(item);
        this._restoring = false;
    }

    applyMuted(muted) {
        if (!muted.length)
            return;
        for (const [key, item] of [...this._meta]) {
            if (!isMuted(item, muted))
                continue;
            this._known.delete(key);
            this._meta.delete(key);
            this._shown.get(key)?.destroy(MessageTray.NotificationDestroyedReason.EXPIRED);
        }
    }

    _showItem(item) {
        const {key, app, title, text, time, once, otp, call} = item;
        this._meta.set(key, item);
        const content = JSON.stringify([title, text, otp || '', Boolean(call)]);
        const previous = this._known.get(key);
        const same = previous?.content === content;
        // Aynı içerik zaten duruyor ya da bilgisayarda kapatılmış.
        if (same && (!this._restoring || previous.dismissed))
            return;
        const actionsChanged = previous && previous.actionsSig !== `${otp || ''}|${Boolean(call)}`;
        this._known.set(key, {
            content,
            actionsSig: `${otp || ''}|${Boolean(call)}`,
            dismissed: false,
        });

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
        let shown = this._shown.get(key);
        if (shown && !actionsChanged) {
            shown.set(values);
            if (!quiet)
                shown.acknowledged = false;
            return;
        }
        if (shown && actionsChanged) {
            shown.destroy(MessageTray.NotificationDestroyedReason.EXPIRED);
            shown = null;
        }
        const source = this._source(app);
        const notification = new MessageTray.Notification({
            source, ...values, acknowledged: quiet,
        });
        if (otp && this._settings.get_boolean('phone-otp-copy')) {
            notification.addAction(`Kodu Kopyala (${otp})`, () => {
                St.Clipboard.get_default().set_text(St.ClipboardType.CLIPBOARD, otp);
            });
        }
        if (call) {
            notification.addAction('Sessize Al', () => {
                this._phones.control(this._phone, 'call-silence').catch(logError);
            });
            notification.addAction('Reddet', () => {
                this._phones.control(this._phone, 'call-reject').catch(logError);
            });
        }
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
