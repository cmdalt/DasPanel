// SPDX-License-Identifier: GPL-3.0-or-later
// İnternet radyosu kartının içeriği: çalan parça, istasyon düğmeleri ve ses.

import Cairo from 'cairo';
import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import Pango from 'gi://Pango';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as Slider from 'resource:///org/gnome/shell/ui/slider.js';

import {MAX_STATIONS, RadioPlayer, isStreamUrl, parseTitle} from './radio.js';

const BARS = 5;
const BAR_INTERVAL = 120; // ms
const VOLUME_SETTLE = 400; // ms; sürükleme bitince kaydedilir

// Ekran kilitlenince eklenti kapanır, kilit açılınca yeniden açılır. Oynatıcı
// modülde durduğu için müzik bu arada kesilmez.
let sharedPlayer = null;

export class RadioCard {
    constructor(settings, onLayout) {
        this._settings = settings;
        this._onLayout = onLayout;
        this._styles = []; // [aktör, oran => stil]
        this._icons = []; // [simge, temel boyut]
        this._pills = [];
        this._ratio = 1;
        this._shown = false;
        this._barTimer = 0;
        this._volumeId = 0;
        this._syncingVolume = false;

        sharedPlayer ??= new RadioPlayer(GLib.build_filenamev([
            GLib.path_get_dirname(GLib.filename_from_uri(import.meta.url)[0]), 'radio-player.js']));
        this._player = sharedPlayer;
        this._player.onChange = () => this._sync();

        this.actor = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            x_expand: true,
            y_expand: true,
        });
        this._buildHeader();
        this._pillRow = new St.BoxLayout({x_expand: true, y_expand: true, y_align: Clutter.ActorAlign.CENTER});
        this._styles.push([this._pillRow, r => `spacing: ${Math.round(5 * r)}px;`]);
        this.actor.add_child(this._pillRow);
        this._buildVolume();

        settings.connectObject(
            'changed::radio-stations', () => this._onStationsChanged(),
            'changed::radio-volume', () => this._onVolumeSetting(),
            this);
        this._buildPills();
        this._sync();
    }

    _label(styleClass, fontSize, params = {}, extra = () => '') {
        const label = new St.Label({style_class: styleClass, ...params});
        label.clutter_text.ellipsize = Pango.EllipsizeMode.END;
        this._styles.push([label, r => `font-size: ${(fontSize * r).toFixed(1)}px; ${extra(r)}`]);
        return label;
    }

    _buildHeader() {
        const header = new St.BoxLayout({x_expand: true});
        this._styles.push([header, r => `spacing: ${Math.round(12 * r)}px;`]);

        this._bars = new St.DrawingArea({x_expand: true, y_expand: true});
        // Çizim alanı kendi zeminini boyamaz; renkli kare dıştaki kutudur
        const art = new St.Bin({
            style_class: 'atolye-widget-radio-art',
            child: this._bars,
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._bars.connect('repaint', area => this._drawBars(area));
        this._styles.push([art, r => {
            const size = Math.round(58 * r);
            return `width: ${size}px; height: ${size}px; border-radius: ${Math.round(13 * r)}px;`;
        }]);
        header.add_child(art);

        const info = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            x_expand: true,
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._stationLabel = this._label('atolye-widget-radio-station', 10);
        this._titleLabel = this._label('atolye-widget-radio-title', 13.5, {},
            r => `max-height: ${Math.round(37 * r)}px;`);
        this._titleLabel.clutter_text.line_wrap = true;
        this._titleLabel.clutter_text.line_wrap_mode = Pango.WrapMode.WORD_CHAR;
        this._artistLabel = this._label('atolye-widget-radio-artist', 11);
        info.add_child(this._stationLabel);
        info.add_child(this._titleLabel);
        info.add_child(this._artistLabel);
        header.add_child(info);

        this._playIcon = new St.Icon({icon_name: 'media-playback-start-symbolic'});
        this._icons.push([this._playIcon, 18]);
        this._playButton = new St.Button({
            style_class: 'atolye-widget-radio-play',
            child: this._playIcon,
            can_focus: false, // masaüstü kartı klavye odağını pencereden almasın
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._styles.push([this._playButton, r => {
            const size = Math.round(40 * r);
            return `width: ${size}px; height: ${size}px; border-radius: ${size}px;`;
        }]);
        this._playButton.connect('clicked', () => this._toggle());
        header.add_child(this._playButton);
        this.actor.add_child(header);
    }

    _buildVolume() {
        const row = new St.BoxLayout({x_expand: true});
        // Sağdaki boşluk, köşedeki boyutlandırma tutamacına ayrılır
        this._styles.push([row, r => `spacing: ${Math.round(8 * r)}px; padding-right: ${Math.round(18 * r)}px;`]);
        this._volumeIcon = new St.Icon({
            style_class: 'atolye-widget-radio-volume-icon',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._icons.push([this._volumeIcon, 13]);
        row.add_child(this._volumeIcon);
        this._slider = new Slider.Slider(this._settings.get_int('radio-volume') / 100);
        this._slider.add_style_class_name('atolye-widget-radio-slider');
        this._slider.accessible_name = 'Radyo sesi';
        this._slider.can_focus = false;
        this._slider.x_expand = true;
        this._slider.connect('notify::value', () => this._onSlider());
        row.add_child(this._slider);
        this.actor.add_child(row);
        this._syncVolumeIcon();
    }

    /** [[ad, adres], …]; geçersiz adresler atlanır. */
    _stations() {
        return this._settings.get_value('radio-stations').deepUnpack()
            .filter(([, url]) => isStreamUrl(url)).slice(0, MAX_STATIONS);
    }

    get hasStations() {
        return this._stations().length > 0;
    }

    _buildPills() {
        this._pillRow.destroy_all_children();
        this._pills = this._stations().map(([name, url]) => {
            const label = new St.Label({text: name, x_align: Clutter.ActorAlign.CENTER});
            label.clutter_text.ellipsize = Pango.EllipsizeMode.END;
            const button = new St.Button({
                style_class: 'atolye-widget-radio-pill',
                child: label,
                accessible_name: name,
                can_focus: false,
                x_expand: true,
            });
            button.connect('clicked', () => this._play(url));
            this._pillRow.add_child(button);
            return {button, url};
        });
        // Tek istasyonda seçim gerekmez; satırın yeri düzen kaymasın diye durur
        const choice = this._pills.length > 1;
        this._pillRow.opacity = choice ? 255 : 0;
        this._pills.forEach(({button}) => (button.reactive = choice));
        this._stylePills();
    }

    _stylePills() {
        const r = this._ratio;
        for (const {button} of this._pills) {
            button.set_style(`font-size: ${(10 * r).toFixed(1)}px; border-radius: ${Math.round(12 * r)}px; ` +
                `padding: ${Math.round(4 * r)}px ${Math.round(5 * r)}px;`);
        }
    }

    setRatio(ratio) {
        this._ratio = ratio;
        for (const [actor, style] of this._styles)
            actor.set_style(style(ratio));
        for (const [icon, size] of this._icons)
            icon.icon_size = Math.round(size * ratio);
        this._stylePills();
    }

    /** Çalan, yoksa son seçilen, o da yoksa ilk istasyon. */
    _current() {
        const stations = this._stations();
        const url = this._player.url || this._settings.get_string('radio-station');
        const index = Math.max(0, stations.findIndex(station => station[1] === url));
        return stations[index] ? {index, name: stations[index][0], url: stations[index][1]} : null;
    }

    _play(url) {
        this._settings.set_string('radio-station', url);
        this._player.play(url, this._settings.get_int('radio-volume'));
    }

    _toggle() {
        if (this._player.active) {
            this._player.stop();
            return;
        }
        const current = this._current();
        if (current)
            this._play(current.url);
    }

    _onStationsChanged() {
        this._buildPills();
        if (this._player.url && !this._stations().some(([, url]) => url === this._player.url))
            this._player.stop();
        this._sync();
    }

    _onSlider() {
        this._syncVolumeIcon();
        if (this._syncingVolume)
            return;
        this._player.setVolume(Math.round(this._slider.value * 100));
        if (this._volumeId)
            GLib.source_remove(this._volumeId);
        this._volumeId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, VOLUME_SETTLE, () => {
            this._volumeId = 0;
            this._saveVolume();
            return GLib.SOURCE_REMOVE;
        });
    }

    _saveVolume() {
        this._settings.set_int('radio-volume', Math.round(this._slider.value * 100));
    }

    _onVolumeSetting() {
        const volume = this._settings.get_int('radio-volume');
        if (this._volumeId || volume === Math.round(this._slider.value * 100))
            return;
        this._syncingVolume = true;
        this._slider.value = volume / 100;
        this._syncingVolume = false;
        this._player.setVolume(volume);
    }

    _syncVolumeIcon() {
        const value = this._slider.value;
        const level = value <= 0 ? 'muted' : value < 0.34 ? 'low' : value < 0.67 ? 'medium' : 'high';
        this._volumeIcon.icon_name = `audio-volume-${level}-symbolic`;
    }

    _texts(current) {
        if (!current)
            return ['İnternet radyosu', 'İstasyon yok', 'Eklemek için karta tıklayın'];
        const {state, stream, title, error} = this._player;
        if (state === 'connecting')
            return [current.name, 'Bağlanıyor…', ''];
        if (state === 'error')
            return [current.name, error, 'Oynata basıp yeniden deneyin'];
        if (state === 'playing') {
            const track = parseTitle(title, stream, current.name);
            return [`Canlı · ${current.name}`, track?.title ?? 'Canlı yayın', track?.artist ?? ''];
        }
        return ['İnternet radyosu', current.name, 'Dinlemeye hazır'];
    }

    _sync() {
        const current = this._current();
        const [station, title, artist] = this._texts(current);
        this._stationLabel.text = station;
        this._titleLabel.text = title;
        this._artistLabel.text = artist;
        this._artistLabel.visible = artist !== '';

        const {active} = this._player;
        this._playButton.visible = current !== null;
        this._playButton.accessible_name = active ? 'Durdur' : 'Oynat';
        this._playIcon.icon_name = active
            ? 'media-playback-stop-symbolic' : 'media-playback-start-symbolic';
        this._pills.forEach(({button, url}) => {
            if (url === current?.url)
                button.add_style_pseudo_class('checked');
            else
                button.remove_style_pseudo_class('checked');
        });
        this._onLayout(current?.index ?? 0);
        this._syncBars();
    }

    /** enabled: widget ayarlarda açık. shown: o anda masaüstünde görünüyor. */
    setVisible(enabled, shown) {
        this._shown = shown;
        // Kart kapatılınca durdurma düğmesi de kaybolur; müzik arkada çalmasın
        if (!enabled && this._player.url)
            this._player.stop();
        this._syncBars();
    }

    _syncBars() {
        const run = this._shown && this._player.state === 'playing' &&
            St.Settings.get().enable_animations;
        if (run && !this._barTimer) {
            this._barTimer = GLib.timeout_add(GLib.PRIORITY_LOW, BAR_INTERVAL, () => {
                this._bars.queue_repaint();
                return GLib.SOURCE_CONTINUE;
            });
        } else if (!run && this._barTimer) {
            GLib.source_remove(this._barTimer);
            this._barTimer = 0;
        }
        this._bars.queue_repaint();
    }

    _drawBars(area) {
        const cr = area.get_context();
        const [w, h] = area.get_surface_size();
        const playing = this._player.state === 'playing';
        const time = GLib.get_monotonic_time() / 1e6;
        const step = w * 0.62 / (BARS - 0.45);
        const barWidth = step * 0.55;
        cr.setLineCap(Cairo.LineCap.ROUND);
        cr.setLineWidth(barWidth);
        cr.setSourceRGBA(1, 1, 1, playing ? 0.95 : 0.5);
        for (let i = 0; i < BARS; i++) {
            // Farklı hızlardaki iki dalga, tekrarı belli etmeyen bir hareket verir
            const wave = playing
                ? 0.5 + 0.3 * Math.sin(time * (3.1 + i * 0.7) + i * 1.9) + 0.2 * Math.sin(time * 7.3 + i * 2.6)
                : 0;
            const half = h * (0.02 + 0.24 * wave);
            const x = w * 0.19 + barWidth / 2 + i * step;
            cr.moveTo(x, h / 2 - half);
            cr.lineTo(x, h / 2 + half);
            cr.stroke();
        }
        cr.$dispose();
    }

    destroy() {
        if (this._barTimer)
            GLib.source_remove(this._barTimer);
        this._barTimer = 0;
        if (this._volumeId) {
            GLib.source_remove(this._volumeId);
            this._volumeId = 0;
            this._saveVolume();
        }
        this._settings.disconnectObject(this);
        this._player.onChange = null;
        if (!Main.sessionMode.isLocked)
            this._player.stop();
    }
}
