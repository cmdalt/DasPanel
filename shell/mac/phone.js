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
// Elle kesilen telefonlar; kullanıcı yeniden bağlanana kadar kendiliğinden bağlanılmaz.
const paused = new Set();
// Okunabilir cihaz adları: hizmet adı -> model/pazar adı.
const labels = new Map();
const labelPending = new Set();
// Sürüp giden ekran kayıtları: hizmet adı -> {process, path, startedAt}.
const recordings = new Map();
// Son bilinen cihaz durumları: hizmet adı -> {battery, charging, storage_total_bytes, storage_avail_bytes, awake, updatedAt}.
const statuses = new Map();
// Yüklü uygulama önbelleği: hizmet adı -> {list, updatedAt}.
const appsCache = new Map();
// Bu oturumda bildirimi gösterilmiş eşleştirme servisleri.
const seenPairing = new Set();

const APPS_CACHE_MS = 60 * 1000;

// Aynı telefon seri numarasıyla (adb-SERİ) ya da ağdaki adıyla (adb-SERİ-xxxx) anılabilir.
const samePhone = (a, b) => a === b || a.startsWith(`${b}-`) || b.startsWith(`${a}-`);

export class Phones {
    // changed, bağlı telefonlar veya durum değişince; onPairingFound, yeni eşleştirme isteği görülünce çağrılır.
    constructor(settings, changed, onPairingFound = null) {
        this._settings = settings;
        this._changed = changed;
        this._onPairingFound = onPairingFound;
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
                    if (signal === 'ItemNew') {
                        this._pairingNames.add(name);
                        if (!seenPairing.has(name)) {
                            seenPairing.add(name);
                            this._onPairingFound?.(name);
                        }
                    } else {
                        this._pairingNames.delete(name);
                        seenPairing.delete(name);
                    }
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

    // Elle kesilmemiş, kendiliğinden bağlanılabilecek telefonlar
    get activeNames() {
        return this.names.filter(name => !this.isPaused(name));
    }

    isPaused(name) {
        return [...paused].some(other => samePhone(other, name));
    }

    _resume(name) {
        for (const other of [...paused]) {
            if (samePhone(other, name))
                paused.delete(other);
        }
    }

    get pairingNames() {
        return [...this._pairingNames].sort();
    }

    get hasScrcpy() {
        return Boolean(GLib.find_program_in_path('scrcpy'));
    }

    webcamDevice() {
        const base = Gio.File.new_for_path('/sys/devices/virtual/video4linux');
        if (!base.query_exists(null))
            return null;
        try {
            const enumerator = base.enumerate_children(
                'standard::name', Gio.FileQueryInfoFlags.NONE, null);
            let info;
            while ((info = enumerator.next_file(null)) !== null) {
                const name = info.get_name();
                if (name.startsWith('video')) {
                    const dev = `/dev/${name}`;
                    if (GLib.file_test(dev, GLib.FileTest.EXISTS)) {
                        enumerator.close(null);
                        return dev;
                    }
                }
            }
            enumerator.close(null);
        } catch {
            return null;
        }
        return null;
    }

    label(name) {
        return labels.get(name) ?? null;
    }

    status(name) {
        return statuses.get(name) ?? null;
    }

    updateStatus(name, partial) {
        if (!partial)
            return null;
        const previous = statuses.get(name) ?? {};
        const next = {...previous};
        for (const [key, value] of Object.entries(partial)) {
            if (value !== undefined && value !== null)
                next[key] = value;
        }
        next.updatedAt = Date.now();
        statuses.set(name, next);
        this._changed?.();
        return next;
    }

    async refreshStatus(name) {
        const data = JSON.parse(await this._runFor(name, ['--status', name]));
        return this.updateStatus(name, data);
    }

    isRecording(name) {
        return recordings.has(name);
    }

    recordingElapsedSeconds(name) {
        const entry = recordings.get(name);
        if (!entry)
            return 0;
        return Math.max(0, Math.floor((GLib.get_monotonic_time() - entry.startedAt) / 1000000));
    }

    activeRecording() {
        for (const [name, entry] of recordings)
            return {name, startedAt: entry.startedAt};
        return null;
    }

    // En son elle bağlanılan adres
    get address() {
        return this._settings.get_string('phone-address');
    }

    async _fetchLabel(name) {
        if (labels.has(name) || labelPending.has(name) || this.isPaused(name))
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
        this._resume(name);
        this._settings.set_string('phone-address', address);
        this._fetchLabel(name);
        this._changed?.();
    }

    // Elle kesilen, ağda hâlâ görünen telefona yeniden bağlanır.
    async reconnect(name) {
        await this._runFor(name, ['--address', name]);
        this._resume(name);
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

    // Seçilen yerel dosyaları telefona hedef klasöre ilerleme bildirerek gönderir.
    async sendFiles(name, paths = [], options = {}) {
        if (this._sending.has(name))
            return [];
        this._sending.add(name);
        const dir = options.dir || this._settings.get_string('phone-send-dir') || 'Download';
        const args = [HELPER, '--send', '--progress', '--dir', dir, name, ...paths];
        const cancellable = new Gio.Cancellable();
        try {
            const process = Gio.Subprocess.new(args,
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE);
            const stdout = new Gio.DataInputStream({base_stream: process.get_stdout_pipe()});
            const stderr = process.get_stderr_pipe();
            let errText = '';
            const drainErr = async () => {
                const decoder = new TextDecoder();
                while (true) {
                    const bytes = await new Promise((resolve, reject) => {
                        stderr.read_bytes_async(4096, GLib.PRIORITY_DEFAULT, cancellable,
                            (stream, result) => {
                                try {
                                    resolve(stream.read_bytes_finish(result));
                                } catch (e) {
                                    reject(e);
                                }
                            });
                    }).catch(() => null);
                    if (!bytes || bytes.get_size() === 0)
                        break;
                    errText += decoder.decode(bytes.toArray());
                }
            };
            const errPromise = drainErr();
            let files = [];
            while (true) {
                const line = await new Promise((resolve, reject) => {
                    stdout.read_line_async(GLib.PRIORITY_DEFAULT, cancellable,
                        (stream, result) => {
                            try {
                                resolve(stream.read_line_finish_utf8(result)[0]);
                            } catch (e) {
                                reject(e);
                            }
                        });
                });
                if (line === null)
                    break;
                if (!line.trim())
                    continue;
                let msg = null;
                try {
                    msg = JSON.parse(line);
                } catch {
                    continue;
                }
                if (msg.type === 'progress')
                    options.onProgress?.(msg);
                else if (msg.type === 'done' && Array.isArray(msg.files))
                    files = msg.files;
            }
            await new Promise((resolve, reject) => {
                process.wait_async(null, (_proc, result) => {
                    try {
                        resolve(process.wait_finish(result));
                    } catch (e) {
                        reject(e);
                    }
                });
            });
            await errPromise;
            if (!process.get_successful())
                throw new Error(errText.trim() || 'Dosya gönderilemedi.');
            if (manual.has(name))
                manual.set(name, 0);
            return files;
        } finally {
            cancellable.cancel();
            this._sending.delete(name);
        }
    }

    async latestPhoto(name) {
        return JSON.parse(await this._runFor(name, ['--latest-photo', name]));
    }

    async openUrl(name, url) {
        await this._runFor(name, ['--open-url', name, url]);
    }

    async dial(name, number) {
        await this._runFor(name, ['--dial', name, number]);
    }

    // Sonuç: 'typed', 'plain' (harfler sadeleştirildi) ya da 'shared' (paylaşma ekranı açıldı).
    async typeText(name, text) {
        return (await this._runFor(name, ['--type-text', name, text])).trim();
    }

    async control(name, action) {
        await this._runFor(name, ['--control', name, action]);
    }

    async apps(name) {
        const cached = appsCache.get(name);
        if (cached && Date.now() - cached.updatedAt < APPS_CACHE_MS)
            return cached.list;
        const list = JSON.parse(await this._runFor(name, ['--apps', name]));
        appsCache.set(name, {list, updatedAt: Date.now()});
        return list;
    }

    // Sürekli bildirim izleyicisi; tek süreçte bildirim, pil ve ekran durumunu akıtır.
    watchNotifications(name, interval, onEvent, onExit) {
        const cancellable = new Gio.Cancellable();
        let stopped = false;
        let process = null;
        try {
            process = Gio.Subprocess.new(
                [HELPER, '--watch-notifications', name, '--interval', String(interval)],
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE);
        } catch (e) {
            onExit?.(e.message);
            return {stop() {}};
        }
        const stdout = new Gio.DataInputStream({base_stream: process.get_stdout_pipe()});
        const stderr = process.get_stderr_pipe();
        let errText = '';
        const readStderr = () => {
            stderr.read_bytes_async(4096, GLib.PRIORITY_DEFAULT, cancellable, (stream, result) => {
                try {
                    const bytes = stream.read_bytes_finish(result);
                    if (bytes && bytes.get_size() > 0) {
                        errText += new TextDecoder().decode(bytes.toArray());
                        readStderr();
                    }
                } catch {
                    // İptal edildi veya kapandı.
                }
            });
        };
        const readNext = () => {
            stdout.read_line_async(GLib.PRIORITY_DEFAULT, cancellable, (stream, result) => {
                let line = null;
                try {
                    [line] = stream.read_line_finish_utf8(result);
                } catch {
                    if (!stopped)
                        onExit?.(errText.trim() || null);
                    return;
                }
                if (line === null) {
                    if (!stopped)
                        onExit?.(errText.trim() || null);
                    return;
                }
                if (line.trim()) {
                    try {
                        onEvent?.(JSON.parse(line));
                    } catch {
                        // Bozuk satır atlanır.
                    }
                }
                if (!stopped)
                    readNext();
            });
        };
        readStderr();
        readNext();
        return {
            stop() {
                if (stopped)
                    return;
                stopped = true;
                cancellable.cancel();
                try {
                    process.send_signal(15);
                } catch {
                    // Süreç zaten bitmiş olabilir.
                }
            },
        };
    }

    // Bağlı klasörü kaldırır ve adb bağlantısını sonlandırır. İzleyici bağlantıyı geri
    // kurmasın diye önce o durdurulur.
    async disconnect(name) {
        if (recordings.has(name))
            this.stopRecording(name);
        paused.add(name);
        this._changed?.();
        try {
            await this._run(['--disconnect', name]);
        } catch (e) {
            this._resume(name);
            this._changed?.();
            throw e;
        }
        manual.delete(name);
        statuses.delete(name);
        appsCache.delete(name);
        this._changed?.();
    }

    // Kuruluysa scrcpy ile ekranı ayrı pencerede, sanal ekranda veya web kamerası olarak açar.
    async mirror(name, options = {}) {
        const serial = (await this._runFor(name, ['--address', name])).trim();
        const argv = [
            'scrcpy', '-s', serial,
            '--window-title', options.appName || this.label(name) || 'Telefon',
        ];
        if (options.webcam) {
            const device = this.webcamDevice();
            if (!device)
                throw new Error('Sanal kamera (v4l2loopback) bulunamadı.');
            argv.push('--video-source=camera', `--v4l2-sink=${device}`, '--no-audio', '--no-playback');
        } else {
            const screenOff = options.screenOff ?? this._settings.get_boolean('phone-scrcpy-screen-off');
            const stayAwake = options.stayAwake ?? this._settings.get_boolean('phone-scrcpy-stay-awake');
            const audio = options.audio ?? this._settings.get_boolean('phone-scrcpy-audio');
            if (screenOff)
                argv.push('--turn-screen-off');
            if (stayAwake)
                argv.push('--stay-awake');
            if (!audio)
                argv.push('--no-audio');
            if (options.app)
                argv.push('--new-display', `--start-app=${options.app}`);
        }
        Gio.Subprocess.new(argv, Gio.SubprocessFlags.NONE);
    }

    // Ekran kaydını başlatır; kayıt durunca veya 180 sn dolunca dosya yolunu verir.
    async startRecording(name, outputPath) {
        if (recordings.has(name))
            return null;
        const process = Gio.Subprocess.new([HELPER, '--record', name, outputPath],
            Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_PIPE);
        recordings.set(name, {process, path: outputPath, startedAt: GLib.get_monotonic_time()});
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
