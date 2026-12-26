// SPDX-License-Identifier: GPL-3.0-or-later
// İnternet radyosu: adres ve parça bilgisi yardımcıları ile çalan sürecin denetimi.
// GNOME Shell modüllerine bağlı değildir; gjs ile tek başına denenebilir.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';

export const MAX_STATIONS = 5;

export function isStreamUrl(url) {
    return /^https?:\/\/[^\s/]+/i.test(url);
}

export function isPlaylist(url) {
    return /\.(m3u|pls)$/i.test(url.split(/[?#]/)[0]);
}

/** .m3u ya da .pls içeriğindeki ilk yayın adresi; yoksa null. */
export function parsePlaylist(text) {
    for (const line of text.split(/\r?\n/)) {
        const url = line.trim().replace(/^File\d+\s*=\s*/i, '');
        if (isStreamUrl(url))
            return url;
    }
    return null;
}

/** "Sanatçı - Parça" başlığını böler. Yayının kendi adı parça sayılmaz. */
export function parseTitle(text, ...stationNames) {
    const full = (text ?? '').replace(/\s+/g, ' ').trim();
    const same = name => (name ?? '').trim().toLowerCase() === full.toLowerCase();
    if (!full || full === '-' || stationNames.some(same))
        return null;
    const at = full.indexOf(' - ');
    if (at <= 0 || !full.slice(at + 3).trim())
        return {title: full, artist: ''};
    return {title: full.slice(at + 3).trim(), artist: full.slice(0, at).trim()};
}

/** Aynı anda en çok bir yayın çalar. Değişiklikler onChange ile bildirilir. */
export class RadioPlayer {
    constructor(helperPath) {
        this._helperPath = helperPath;
        this._process = null;
        this.onChange = null;
        this._reset();
    }

    _reset() {
        this.state = 'stopped'; // stopped, connecting, playing, error
        this.url = '';
        this.stream = ''; // yayının bildirdiği istasyon adı
        this.title = '';
        this.error = '';
    }

    get active() {
        return this.state === 'connecting' || this.state === 'playing';
    }

    play(url, volume) {
        this._kill();
        this._reset();
        this.url = url;
        try {
            this._process = Gio.Subprocess.new(
                ['gjs', '-m', this._helperPath, url, String(volume)],
                Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE);
            this.state = 'connecting';
            this._read(this._process, new Gio.DataInputStream({
                base_stream: this._process.get_stdout_pipe(),
            }));
        } catch (e) {
            console.warn(`Atölye radyo: ${e.message}`);
            this.state = 'error';
            this.error = 'Radyo başlatılamadı';
        }
        this.onChange?.();
    }

    stop() {
        this._kill();
        this._reset();
        this.onChange?.();
    }

    setVolume(volume) {
        try {
            this._process?.get_stdin_pipe().write_all(`${volume}\n`, null);
        } catch (_e) {
            // Süreç o anda kapanmış; durum değişikliği okuma tarafından bildirilir
        }
    }

    _kill() {
        const process = this._process;
        this._process = null;
        process?.force_exit();
    }

    _read(process, output) {
        output.read_line_async(GLib.PRIORITY_DEFAULT, null, (_stream, result) => {
            let line = null;
            try {
                [line] = output.read_line_finish_utf8(result);
            } catch (e) {
                console.warn(`Atölye radyo: ${e.message}`);
            }
            if (process !== this._process)
                return; // Durdurulmuş ya da başka istasyona geçilmiş
            if (line === null) {
                this._process = null;
                if (this.state !== 'error') {
                    this.state = 'error';
                    this.error = 'Radyo beklenmedik biçimde durdu';
                    this.onChange?.();
                }
                return;
            }
            this._receive(line);
            this._read(process, output);
        });
    }

    _receive(line) {
        let message;
        try {
            message = JSON.parse(line);
        } catch (_e) {
            return;
        }
        if (message.error) {
            this.state = 'error';
            this.error = message.error;
        } else if (message.state) {
            this.state = message.state;
        } else if (message.title !== undefined) {
            this.title = message.title;
        } else if (message.station !== undefined) {
            this.stream = message.station;
        }
        this.onChange?.();
    }
}
