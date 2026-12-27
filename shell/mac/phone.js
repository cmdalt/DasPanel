// SPDX-License-Identifier: GPL-3.0-or-later
// Ağda kablosuz hata ayıklaması açık Android telefonları izler, klasör olarak bağlar,
// bildirimlerini okur ve ekran görüntüsünü alır.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

const HELPER = '/usr/libexec/atolye-phone';
const AVAHI = 'org.freedesktop.Avahi';
const BROWSER = 'org.freedesktop.Avahi.ServiceBrowser';
const SERVICE_TYPE = '_adb-tls-connect._tcp';
const PAIRING_SERVICE_TYPE = '_adb-tls-pairing._tcp';
const IPV4 = 0;
const MAX_FAILURES = 3;

// Elle bağlanan telefonlar: ad -> art arda başarısız deneme sayısı. Ekran kilitlenince
// eklenti kapanır; açılınca telefon menüde kalsın diye modülde tutulur.
const manual = new Map();
// Oturum boyunca ağda görülen adlar; elle bağlanan telefon bunlardan tanınır.
const known = new Set();
// Okunabilir cihaz adları: hizmet adı -> model/pazar adı.
const labels = new Map();
const labelPending = new Set();
// Sürüp giden ekran kayıtları: hizmet adı -> {process, path}.
const recordings = new Map();

export class Phones {
    // changed, bağlı telefonlar değişince çağrılır.
    constructor(settings, changed) {
        this._settings = settings;
        this._changed = changed;
        this._names = new Set();
        this._pairingNames = new Set();
        this._busy = new Set();
        this._capturing = new Set();
        this._sending = new Set();
        this._cancellable = new Gio.Cancellable();
        this._signalId = 0;
        this._watchId = 0;
        if (!GLib.file_test(HELPER, GLib.FileTest.IS_EXECUTABLE) ||
            !GLib.find_program_in_path('adb'))
            return;
        // Avahi ilk sonuçları yanıtla birlikte yollar; önce dinlemeye başlanır.
        this._signalId = Gio.DBus.system.signal_subscribe(AVAHI, BROWSER, null, null, null,
            Gio.DBusSignalFlags.NONE, (_bus, _sender, _path, _iface, signal, parameters) => {
                if (signal !== 'ItemNew' && signal !== 'ItemRemove')
                    return;
                const [, , name, type] = parameters.deepUnpack();
                if (type === SERVICE_TYPE) {
                    if (signal === 'ItemNew') {
                        this._names.add(name);
                        known.add(name);
                        this._fetchLabel(name);
                    } else {
                        this._names.delete(name);
                    }
                    this._changed?.();
                } else if (type === PAIRING_SERVICE_TYPE) {
                    if (signal === 'ItemNew')
                        this._pairingNames.add(name);
                    else
                        this._pairingNames.delete(name);
                    this._changed?.();
                }
            });
        this._watchId = Gio.bus_watch_name(Gio.BusType.SYSTEM, AVAHI, Gio.BusNameWatcherFlags.NONE,
            () => this._browse(), () => {
                this._names.clear();
                this._pairingNames.clear();
                this._changed?.();
            });
    }

    get names() {
        const found = [...this._names];
        // Seri numarasıyla adlandırılan telefon ağda da görününce iki kez listelenmez.
        const added = [...manual.keys()].filter(name =>
            !found.some(other => other === name || other.startsWith(`${name}-`)));
        return [...found, ...added].sort();
    }

    get pairingNames() {
        return [...this._pairingNames].sort();
    }

    get hasScrcpy() {
        return Boolean(GLib.find_program_in_path('scrcpy'));
    }

    label(name) {
        return labels.get(name) ?? null;
    }

    isRecording(name) {
        return recordings.has(name);
    }

    // En son elle bağlanılan adres
    get address() {
        return this._settings.get_string('phone-address');
    }

    async _fetchLabel(name) {
        if (labels.has(name) || labelPending.has(name))
            return;
        labelPending.add(name);
        try {
            const text = (await this._run(['--label', name])).trim();
            if (text) {
                labels.set(name, text);
                this._changed?.();
            }
        } catch {
            // Telefon henüz yetkilendirilmemiş veya ulaşılamıyor olabilir.
        } finally {
            labelPending.delete(name);
        }
    }

    // "IP:bağlantı noktası" adresine bağlanır; telefon ağda aranmasa da menüde görünür.
    async connect(address) {
        const names = new Set([...this._names, ...known,
            ...this._settings.get_strv('phone-notifications')]);
        const name = (await this._run(['--connect', address, ...names])).trim();
        manual.set(name, 0);
        this._settings.set_string('phone-address', address);
        this._fetchLabel(name);
        this._changed?.();
    }

    async pair(target, code) {
        return (await this._run(['--pair', target, code])).trim();
    }

    _browse() {
        for (const serviceType of [SERVICE_TYPE, PAIRING_SERVICE_TYPE]) {
            Gio.DBus.system.call(AVAHI, '/', 'org.freedesktop.Avahi.Server', 'ServiceBrowserNew',
                new GLib.Variant('(iissu)', [-1, IPV4, serviceType, 'local', 0]),
                null, Gio.DBusCallFlags.NONE, -1, this._cancellable, (bus, result) => {
                    try {
                        bus.call_finish(result);
                    } catch (e) {
                        if (!e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                            console.warn(`Atölye: telefonlar aranamadı: ${e.message}`);
                    }
                });
        }
    }

    // Telefonu bağlar; hazır olunca klasörün yolunu verir.
    // folders verilirse telefonda bulunan ilkinin yolunu verir, hiçbiri yoksa hata atar.
    async mount(name, folders = []) {
        if (this._busy.has(name))
            return null;
        this._busy.add(name);
        try {
            const root = (await this._runFor(name, [name])).trim();
            if (!folders.length)
                return root;
            for (const folder of folders) {
                const path = GLib.build_filenamev([root, folder]);
                if (await this._isFolder(path))
                    return path;
            }
            throw new Error('Bu klasör telefonda yok.');
        } finally {
            this._busy.delete(name);
        }
    }

    // Yanıt ağdan gelir; kabuk donmasın diye beklenmeden sorulur.
    _isFolder(path) {
        return new Promise((resolve, reject) => {
            Gio.File.new_for_path(path).query_info_async('standard::type',
                Gio.FileQueryInfoFlags.NONE, GLib.PRIORITY_DEFAULT, this._cancellable,
                (file, result) => {
                    try {
                        const info = file.query_info_finish(result);
                        resolve(info.get_file_type() === Gio.FileType.DIRECTORY);
                    } catch (e) {
                        if (e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
                            resolve(false);
                        else
                            reject(e);
                    }
                });
        });
    }

    // Yeniden eskiye: [{key, app, title, text, time, once}]; time milisaniyedir, bilinmiyorsa 0.
    async notifications(name) {
        return JSON.parse(await this._runFor(name, ['--notifications', name]));
    }

    // Ekranın PNG görüntüsünü GLib.Bytes olarak verir; önceki istek sürüyorsa null.
    async screenshot(name) {
        if (this._capturing.has(name))
            return null;
        this._capturing.add(name);
        try {
            return await this._runFor(name, ['--screenshot', name], true);
        } finally {
            this._capturing.delete(name);
        }
    }

    // Seçilen yerel dosyaları telefona /sdcard/Download altına gönderir.
    async sendFiles(name, paths = []) {
        if (this._sending.has(name))
            return [];
        this._sending.add(name);
        try {
            return JSON.parse(await this._runFor(name, ['--send', name, ...paths]));
        } finally {
            this._sending.delete(name);
        }
    }

    // Bağlı klasörü kaldırır ve adb bağlantısını sonlandırır.
    async disconnect(name) {
        if (recordings.has(name))
            this.stopRecording(name);
        await this._run(['--disconnect', name]);
        manual.delete(name);
        labels.delete(name);
        this._changed?.();
    }

    // Kuruluysa scrcpy ile ekranı ayrı pencerede yansıtır.
    async mirror(name) {
        const serial = (await this._runFor(name, ['--address', name])).trim();
        Gio.Subprocess.new(
            ['scrcpy', '-s', serial, '--window-title', this.label(name) || 'Telefon'],
            Gio.SubprocessFlags.NONE);
    }

    // Ekran kaydını başlatır; kayıt durunca veya 180 sn dolunca dosya yolunu verir.
    async startRecording(name, outputPath) {
        if (recordings.has(name))
            return null;
        const process = Gio.Subprocess.new([HELPER, '--record', name, outputPath],
            Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE);
        recordings.set(name, {process, path: outputPath});
        this._changed?.();
        try {
            const [, error] = await new Promise((resolve, reject) => {
                process.communicate_async(null, null, (_process, result) => {
                    try {
                        resolve(process.communicate_finish(result).slice(1));
                    } catch (e) {
                        reject(e);
                    }
                });
            });
            if (!process.get_successful())
                throw new Error(new TextDecoder().decode(error.toArray()).trim());
            return outputPath;
        } finally {
            recordings.delete(name);
            this._changed?.();
        }
    }

    stopRecording(name) {
        const entry = recordings.get(name);
        if (entry)
            entry.process.send_signal(15);
    }

    // Elle bağlanan telefon art arda yanıt vermezse listeden düşer.
    async _runFor(name, args, binary = false) {
        try {
            const output = await this._run(args, binary);
            if (manual.has(name))
                manual.set(name, 0);
            return output;
        } catch (e) {
            if (manual.has(name)) {
                const failures = manual.get(name) + 1;
                if (failures < MAX_FAILURES) {
                    manual.set(name, failures);
                } else {
                    manual.delete(name);
                    this._changed?.();
                }
            }
            throw e;
        }
    }

    // Çıktıyı metin, binary ise GLib.Bytes olarak verir.
    async _run(args, binary = false) {
        const process = Gio.Subprocess.new([HELPER, ...args],
            Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE);
        const [output, error] = await new Promise((resolve, reject) => {
            process.communicate_async(null, null, (_process, result) => {
                try {
                    resolve(process.communicate_finish(result).slice(1));
                } catch (e) {
                    reject(e);
                }
            });
        });
        const text = bytes => new TextDecoder().decode(bytes.toArray());
        if (!process.get_successful())
            throw new Error(text(error).trim());
        return binary ? output : text(output);
    }

    destroy() {
        this._changed = null;
        this._cancellable.cancel();
        if (this._signalId)
            Gio.DBus.system.signal_unsubscribe(this._signalId);
        if (this._watchId)
            Gio.bus_unwatch_name(this._watchId);
        this._signalId = this._watchId = 0;
        this._names.clear();
        this._pairingNames.clear();
    }
}
