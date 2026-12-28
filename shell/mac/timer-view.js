// SPDX-License-Identifier: GPL-3.0-or-later
// Timer menüsünün içeriği: çentikli kadran, denetim düğmeleri ve hazır süreler.

import Cairo from 'cairo';
import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import St from 'gi://St';

export const DIAL_SIZE = 276;
const TICKS = 60;
const TICK_COLOR = [0.37, 0.37, 0.88];
const ALARM_COLOR = [0.88, 0.16, 0.2];
const OFF_COLOR = [0.8, 0.8, 0.84];
const GLOW_COLOR = [0.72, 0.74, 1];
// Buzlu cam üstündeki kadran
const GLASS_TICK_COLOR = [1, 1, 1];
const GLASS_ALARM_COLOR = [1, 0.45, 0.45];

function formatDial(totalSeconds) {
    const hours = Math.floor(totalSeconds / 3600);
    const minutes = Math.floor((totalSeconds % 3600) / 60);
    const seconds = String(totalSeconds % 60).padStart(2, '0');
    return hours > 0
        ? `${hours}:${String(minutes).padStart(2, '0')}:${seconds}` : `${minutes}:${seconds}`;
}

function formatTotal(totalSeconds) {
    const minutes = Math.round(totalSeconds / 60);
    const hours = Math.floor(minutes / 60);
    return [hours && `${hours} sa`, (minutes % 60 || !hours) && `${minutes % 60} dk`]
        .filter(Boolean).join(' ');
}

// Kadranın ortasındaki yazılar; menü ve masaüstü kartı aynısını gösterir.
export function dialTexts({state, total, remaining}) {
    return {
        total: state === 'idle' ? 'Süre' : formatTotal(total),
        time: formatDial(remaining),
        end: state === 'running'
            ? GLib.DateTime.new_now_local().add_seconds(remaining).format('%H:%M')
            : {idle: 'dakika', paused: 'Duraklatıldı', alarm: 'Mola zamanı!'}[state],
    };
}

function paintFace(cr, state) {
    // Kadranın arkasındaki yumuşak ışık
    const half = DIAL_SIZE / 2;
    const glow = new Cairo.RadialGradient(0, 24, 40, 0, 24, half - 24);
    const glowColor = state === 'alarm' ? ALARM_COLOR : GLOW_COLOR;
    glow.addColorStopRGBA(0, ...glowColor, 0.5);
    glow.addColorStopRGBA(1, ...glowColor, 0);
    cr.setSource(glow);
    cr.rectangle(-half, -half, DIAL_SIZE, DIAL_SIZE);
    cr.fill();

    const face = new Cairo.LinearGradient(0, -100, 0, 100);
    face.addColorStopRGBA(0, 1, 1, 1, 1);
    face.addColorStopRGBA(1, 0.95, 0.95, 1, 1);
    cr.arc(0, 0, 102, 0, 2 * Math.PI);
    cr.setSource(face);
    cr.fillPreserve();
    cr.setSourceRGBA(1, 1, 1, 1);
    cr.setLineWidth(1.5);
    cr.stroke();
}

export function paintDial(area, {state, total, remaining}, glass = false) {
    const cr = area.get_context();
    const [width, height] = area.get_surface_size();
    const scale = Math.min(width, height) / DIAL_SIZE;
    cr.translate(width / 2, height / 2);
    cr.scale(scale, scale);
    const color = state === 'alarm'
        ? glass ? GLASS_ALARM_COLOR : ALARM_COLOR
        : glass ? GLASS_TICK_COLOR : TICK_COLOR;

    if (glass) {
        cr.arc(0, 0, 102, 0, 2 * Math.PI);
        cr.setSourceRGBA(1, 1, 1, 0.10);
        cr.fill();
    } else {
        paintFace(cr, state);
    }

    // Süre azaldıkça çentikler tepeden başlayıp saat yönünün tersine söner.
    const lit = state === 'idle' || state === 'alarm' || !total
        ? TICKS : Math.ceil(TICKS * remaining / total);
    cr.setLineWidth(3.2);
    for (let i = 0; i < TICKS; i++) {
        const angle = i * 2 * Math.PI / TICKS - Math.PI / 2;
        const alpha = state === 'paused' ? 0.5 : 1;
        cr.setSourceRGBA(...i < lit || glass ? color : OFF_COLOR,
            i < lit ? alpha : glass ? 0.22 : 1);
        cr.moveTo(Math.cos(angle) * 118, Math.sin(angle) * 118);
        cr.lineTo(Math.cos(angle) * 128, Math.sin(angle) * 128);
        cr.stroke();
    }
    cr.$dispose();
}

// getState: {state, total, remaining} döndürür, state 'idle' | 'running' | 'paused' | 'alarm'.
export class TimerView {
    constructor({getState, presets, minutes, maxMinutes, stepMinutes, actions}) {
        this._getState = getState;
        this._actions = actions;
        this._maxMinutes = maxMinutes;
        this._minutes = minutes;

        this.actor = new St.BoxLayout({
            style_class: 'atolye-timer',
            orientation: Clutter.Orientation.VERTICAL,
        });
        this.actor.add_child(this._buildToolbar(stepMinutes));
        this.actor.add_child(this._buildDial());
        this.actor.add_child(this._buildButtons(stepMinutes));
        this.actor.add_child(this._buildPresets(presets));
        this.sync();
    }

    _button(props, activate) {
        const button = new St.Button({can_focus: true, ...props});
        button.connect('clicked', activate);
        return button;
    }

    _iconButton(icon, name, activate) {
        return this._button({
            style_class: 'atolye-timer-tool',
            accessible_name: name,
            child: new St.Icon({icon_name: icon}),
        }, activate);
    }

    _buildToolbar(stepMinutes) {
        const bar = new St.BoxLayout({
            style_class: 'atolye-timer-toolbar',
            x_align: Clutter.ActorAlign.END,
            x_expand: true,
        });
        this._restart = this._iconButton('view-refresh-symbolic', 'Baştan başlat', () => {
            this._actions.restart();
            this._primary.grab_key_focus();
        });
        bar.add_child(this._restart);
        bar.add_child(this._iconButton('list-add-symbolic', `${stepMinutes} dakika ekle`, () => {
            if (this._getState().state === 'idle')
                this._setMinutes(this._readMinutes() + stepMinutes);
            else
                this._actions.add(stepMinutes);
        }));
        bar.add_child(this._iconButton('view-more-symbolic', 'Diğer seçenekler',
            () => this._actions.more()));
        return bar;
    }

    _buildDial() {
        const dial = new St.Widget({
            layout_manager: new Clutter.BinLayout(),
            x_align: Clutter.ActorAlign.CENTER,
        });
        this._area = new St.DrawingArea({
            style: `width: ${DIAL_SIZE}px; height: ${DIAL_SIZE}px;`,
        });
        this._area.connect('repaint', area => paintDial(area, this._getState(), true));
        dial.add_child(this._area);

        const center = new St.BoxLayout({
            style_class: 'atolye-timer-center',
            orientation: Clutter.Orientation.VERTICAL,
            x_expand: true,
            y_expand: true,
            x_align: Clutter.ActorAlign.CENTER,
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._total = new St.Label({
            style_class: 'atolye-timer-caption',
            x_align: Clutter.ActorAlign.CENTER,
        });
        this._time = new St.Label({
            style_class: 'atolye-timer-time',
            x_align: Clutter.ActorAlign.CENTER,
        });

        // Süre çalışmıyorken dakika buradan seçilir.
        this._picker = new St.BoxLayout({
            style_class: 'atolye-timer-picker',
            x_align: Clutter.ActorAlign.CENTER,
        });
        this._entry = new St.Entry({
            style_class: 'atolye-timer-entry',
            text: String(this._minutes),
            accessible_name: 'Süre (dakika)',
            can_focus: true,
        });
        this._entry.clutter_text.set({
            x_expand: true,
            x_align: Clutter.ActorAlign.CENTER,
        });
        this._entry.clutter_text.connect('activate', () => this._startCustom());
        const step = (label, name, delta) => this._button({
            label,
            accessible_name: name,
            style_class: 'atolye-timer-step',
            y_align: Clutter.ActorAlign.CENTER,
        }, () => this._setMinutes(this._readMinutes() + delta));
        this._picker.add_child(step('−', 'Bir dakika azalt', -1));
        this._picker.add_child(this._entry);
        this._picker.add_child(step('+', 'Bir dakika artır', 1));

        const end = new St.BoxLayout({
            style_class: 'atolye-timer-end',
            x_align: Clutter.ActorAlign.CENTER,
        });
        this._bell = new St.Icon({
            icon_name: 'preferences-system-notifications-symbolic',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._end = new St.Label({
            style_class: 'atolye-timer-caption',
            y_align: Clutter.ActorAlign.CENTER,
        });
        end.add_child(this._bell);
        end.add_child(this._end);

        for (const child of [this._total, this._time, this._picker, end])
            center.add_child(child);
        dial.add_child(center);
        return dial;
    }

    _buildButtons(stepMinutes) {
        const row = new St.BoxLayout({
            style_class: 'atolye-timer-buttons',
            x_align: Clutter.ActorAlign.CENTER,
        });
        this._snoozeText = `+${stepMinutes} dk Ertele`;
        this._secondary = this._button({style_class: 'atolye-timer-button'}, () => {
            // Düğme birazdan gizlenebilir; klavye odağı menüde kalsın.
            this._primary.grab_key_focus();
            if (this._getState().state === 'alarm')
                this._actions.start(stepMinutes);
            else
                this._actions.stop();
        });
        this._primary = this._button({
            style_class: 'atolye-timer-button atolye-timer-primary',
        }, () => {
            const {state} = this._getState();
            if (state === 'idle')
                this._startCustom();
            else if (state === 'alarm')
                this._actions.stop();
            else
                this._actions.togglePause();
        });
        row.add_child(this._secondary);
        row.add_child(this._primary);
        return row;
    }

    _buildPresets(presets) {
        const box = new St.BoxLayout({
            style_class: 'atolye-timer-presets',
            orientation: Clutter.Orientation.VERTICAL,
        });
        box.add_child(new St.Label({
            text: 'Hızlı başlat (dakika)',
            style_class: 'atolye-timer-presets-title',
            x_align: Clutter.ActorAlign.CENTER,
        }));
        const row = new St.BoxLayout({
            style_class: 'atolye-timer-preset-row',
            x_align: Clutter.ActorAlign.CENTER,
        });
        this._presets = presets.map(minutes => {
            const button = this._button({
                label: String(minutes),
                accessible_name: `${minutes} dakika başlat`,
                style_class: 'atolye-timer-preset',
            }, () => this._actions.start(minutes));
            row.add_child(button);
            return [minutes, button];
        });
        box.add_child(row);
        return box;
    }

    _clamp(minutes) {
        return Math.min(this._maxMinutes, Math.max(1, minutes));
    }

    _readMinutes() {
        const parsed = Number.parseInt(this._entry.text.trim(), 10);
        return Number.isFinite(parsed) ? this._clamp(parsed) : this._minutes;
    }

    _setMinutes(minutes) {
        this._minutes = this._clamp(minutes);
        this._entry.text = String(this._minutes);
    }

    _startCustom() {
        this._setMinutes(this._readMinutes());
        this._primary.grab_key_focus();
        this._actions.startCustom(this._minutes);
    }

    sync() {
        const {state, total, remaining} = this._getState();
        const texts = dialTexts({state, total, remaining});
        const idle = state === 'idle';
        const alarm = state === 'alarm';

        this._picker.visible = idle;
        this._time.visible = !idle;
        this._total.text = texts.total;
        this._time.text = texts.time;
        if (remaining >= 3600)
            this._time.add_style_class_name('atolye-timer-time-long');
        else
            this._time.remove_style_class_name('atolye-timer-time-long');

        this._bell.visible = state === 'running';
        this._end.text = texts.end;

        this._restart.reactive = !idle;
        this._restart.can_focus = !idle;
        this._restart.opacity = idle ? 90 : 255;
        this._primary.label = {
            idle: 'Başlat', running: 'Duraklat', paused: 'Devam Et', alarm: 'Alarmı Kapat',
        }[state];
        this._secondary.visible = !idle;
        this._secondary.label = alarm ? this._snoozeText : 'İptal';

        for (const [minutes, button] of this._presets) {
            if (!idle && !alarm && total === minutes * 60)
                button.add_style_pseudo_class('checked');
            else
                button.remove_style_pseudo_class('checked');
        }
        this._area.queue_repaint();
    }
}
