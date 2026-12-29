// SPDX-License-Identifier: GPL-3.0-or-later
// Timer menüsünün içeriği: dairesel kadran, denetim düğmeleri ve hazır süreler.

import Cairo from 'cairo';
import Clutter from 'gi://Clutter';
import GLib from 'gi://GLib';
import St from 'gi://St';

export const DIAL_SIZE = 276;
const OUTER_RADIUS = 130;
const FACE_RADIUS = 108;
const CHANNEL_WIDTH = OUTER_RADIUS - FACE_RADIUS;
const ARC_RADIUS = (OUTER_RADIUS + FACE_RADIUS) / 2;
const ARC_WIDTH = 11.5;
const TICK_OUTER = 102;
const TICK_MAJOR_INNER = 90;
const TICK_MINOR_INNER = 95.5;
const TICKS = 60;
const KNOB_RADIUS = 9.0;
const KNOB_HALO_RADIUS = 19.0;
const ARC_SEGMENTS = 120;

const GREEN_STOPS = [
    [0.00, 0.16, 0.72, 0.53, 0.94],
    [0.28, 0.12, 0.80, 0.45, 0.98],
    [0.58, 0.19, 0.90, 0.48, 1.00],
    [0.82, 0.46, 0.98, 0.64, 1.00],
    [1.00, 0.78, 1.00, 0.85, 1.00],
];

const ALARM_STOPS = [
    [0.00, 0.80, 0.16, 0.22, 0.92],
    [0.38, 0.94, 0.24, 0.28, 0.98],
    [0.75, 1.00, 0.44, 0.42, 1.00],
    [1.00, 1.00, 0.78, 0.76, 1.00],
];

function sampleStops(stops, t) {
    const clamped = Math.max(0, Math.min(1, t));
    for (let i = 1; i < stops.length; i++) {
        if (clamped <= stops[i][0]) {
            const a = stops[i - 1];
            const b = stops[i];
            const u = (clamped - a[0]) / (b[0] - a[0]);
            return [
                a[1] + (b[1] - a[1]) * u,
                a[2] + (b[2] - a[2]) * u,
                a[3] + (b[3] - a[3]) * u,
                a[4] + (b[4] - a[4]) * u,
            ];
        }
    }
    const last = stops[stops.length - 1];
    return [last[1], last[2], last[3], last[4]];
}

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

export function dialOpacity(settings) {
    if (!settings?.get_boolean('timex-transparent'))
        return 1;
    return Math.max(0, Math.min(1, settings.get_int('timex-opacity') / 100));
}

export function paintDial(area, {state, total, remaining}, opacity = 1) {
    const cr = area.get_context();
    const [width, height] = area.get_surface_size();
    if (width <= 0 || height <= 0) {
        cr.$dispose();
        return;
    }
    const scale = Math.min(width, height) / DIAL_SIZE;
    cr.translate(width / 2, height / 2);
    cr.scale(scale, scale);

    const bgAlpha = Math.max(0, Math.min(1, Number.isFinite(opacity) ? opacity : 1));
    const alarm = state === 'alarm';
    let progress;
    let overallAlpha;
    if (state === 'idle') {
        progress = 0;
        overallAlpha = 0;
    } else if (alarm) {
        progress = 1;
        overallAlpha = 1;
    } else {
        progress = total > 0 ? Math.max(0, Math.min(1, remaining / total)) : 0;
        overallAlpha = state === 'paused' ? 0.55 : 1;
    }
    const startAngle = -Math.PI / 2;
    const sweep = progress * 2 * Math.PI;
    const endAngle = startAngle + sweep;

    // 1. Ambient outer glow (only full 360° glow on alarm so elapsed area stays crisp)
    if (alarm) {
        const glow = new Cairo.RadialGradient(0, 0, FACE_RADIUS, 0, 0, 137.5);
        glow.addColorStopRGBA(0, 1, 0.24, 0.28, 0);
        glow.addColorStopRGBA(0.55, 1, 0.24, 0.28, 0.30);
        glow.addColorStopRGBA(1, 1, 0.24, 0.28, 0);
        cr.setSource(glow);
        cr.arc(0, 0, 137.5, 0, 2 * Math.PI);
        cr.fill();
    }

    // 2. Outer recessed bezel channel, unfilled glass groove, and crisp outer rim
    if (bgAlpha > 0.005) {
        cr.arc(0, 0, ARC_RADIUS, 0, 2 * Math.PI);
        cr.setSourceRGBA(0.047, 0.067, 0.082, 0.90 * bgAlpha);
        cr.setLineWidth(CHANNEL_WIDTH);
        cr.stroke();
    }

    if (progress < 0.998) {
        const elStart = progress <= 0 ? 0 : endAngle;
        const elEnd = progress <= 0 ? 2 * Math.PI : startAngle + 2 * Math.PI;
        cr.setLineCap(Cairo.LineCap.BUTT);
        cr.arc(0, 0, ARC_RADIUS, elStart, elEnd);
        cr.setSourceRGBA(1, 1, 1, 0.065 + 0.04 * (1 - bgAlpha));
        cr.setLineWidth(ARC_WIDTH);
        cr.stroke();
    }

    cr.arc(0, 0, OUTER_RADIUS, 0, 2 * Math.PI);
    cr.setSourceRGBA(1, 1, 1, 0.14 + 0.04 * (1 - bgAlpha));
    cr.setLineWidth(1.1);
    cr.stroke();

    // 3. Inner circular face, subtle channel shadow, and crisp inner border
    if (bgAlpha > 0.005) {
        const face = new Cairo.RadialGradient(0, -8, 0, 0, 0, FACE_RADIUS);
        face.addColorStopRGBA(0.0, 0.102, 0.129, 0.153, 0.96 * bgAlpha);
        face.addColorStopRGBA(0.70, 0.078, 0.102, 0.122, 0.98 * bgAlpha);
        face.addColorStopRGBA(1.0, 0.059, 0.078, 0.094, 0.99 * bgAlpha);
        cr.setSource(face);
        cr.arc(0, 0, FACE_RADIUS, 0, 2 * Math.PI);
        cr.fill();

        cr.arc(0, 0, FACE_RADIUS + 0.8, 0, 2 * Math.PI);
        cr.setSourceRGBA(0, 0, 0, 0.30 * bgAlpha);
        cr.setLineWidth(1.4);
        cr.stroke();
    }

    cr.arc(0, 0, FACE_RADIUS, 0, 2 * Math.PI);
    cr.setSourceRGBA(1, 1, 1, 0.16);
    cr.setLineWidth(1.1);
    cr.stroke();

    // 4. 60 uniform timepiece radial tick marks
    cr.setLineCap(Cairo.LineCap.ROUND);
    for (let i = 0; i < TICKS; i++) {
        const angle = (i / TICKS) * 2 * Math.PI - Math.PI / 2;
        const major = i % 5 === 0;
        const r0 = major ? TICK_MAJOR_INNER : TICK_MINOR_INNER;
        cr.setLineWidth(major ? 2.2 : 1.15);

        if (alarm) {
            if (major)
                cr.setSourceRGBA(1, 0.82, 0.82, 0.78);
            else
                cr.setSourceRGBA(1, 0.76, 0.76, 0.30);
        } else if (state === 'paused') {
            if (major)
                cr.setSourceRGBA(0.89, 0.92, 0.94, 0.56);
            else
                cr.setSourceRGBA(0.78, 0.82, 0.86, 0.20);
        } else if (major) {
            cr.setSourceRGBA(0.89, 0.92, 0.94, 0.76);
        } else {
            cr.setSourceRGBA(0.78, 0.82, 0.86, 0.30);
        }
        cr.moveTo(Math.cos(angle) * r0, Math.sin(angle) * r0);
        cr.lineTo(Math.cos(angle) * TICK_OUTER, Math.sin(angle) * TICK_OUTER);
        cr.stroke();
    }

    // 5. Active progress arc with soft glow & luminous white leading knob
    if (progress > 0) {
        const stops = alarm ? ALARM_STOPS : GREEN_STOPS;
        const roundedCap = progress < 0.985;

        cr.pushGroup();

        // Soft ambient glow behind active arc (full sweep to avoid any mid-arc step)
        cr.setLineCap(roundedCap ? Cairo.LineCap.ROUND : Cairo.LineCap.BUTT);
        cr.arc(0, 0, ARC_RADIUS, startAngle, endAngle);
        if (alarm)
            cr.setSourceRGBA(1, 0.28, 0.30, 0.16);
        else
            cr.setSourceRGBA(0.14, 0.92, 0.48, 0.15);
        cr.setLineWidth(ARC_WIDTH + 10);
        cr.stroke();

        cr.arc(0, 0, ARC_RADIUS, startAngle, endAngle);
        if (alarm)
            cr.setSourceRGBA(1, 0.44, 0.44, 0.18);
        else
            cr.setSourceRGBA(0.32, 0.98, 0.60, 0.18);
        cr.setLineWidth(ARC_WIDTH + 4.5);
        cr.stroke();

        // Smooth multi-stop angular gradient arc kept strictly within [startAngle, endAngle]
        if (sweep > 0.002) {
            const capAngle = (ARC_WIDTH / 2) / ARC_RADIUS;
            const pad = roundedCap
                ? Math.min(capAngle + 0.02, Math.max(0, (2 * Math.PI - sweep) * 0.45))
                : 0;

            cr.pushGroup();
            cr.setOperator(Cairo.Operator.SOURCE);
            cr.setAntialias(Cairo.Antialias.NONE);
            const steps = Math.max(24, Math.ceil(ARC_SEGMENTS * progress));
            for (let k = 0; k < steps; k++) {
                const base0 = startAngle + (k / steps) * sweep;
                const base1 = startAngle + ((k + 1) / steps) * sweep;
                const a0 = k === 0 ? base0 - pad : base0;
                const a1 = k === steps - 1 ? base1 + pad : base1 + 0.008;
                const [r, g, b, a] = sampleStops(stops, (k + 0.5) / steps);
                cr.setSourceRGBA(r, g, b, a);
                cr.moveTo(0, 0);
                cr.arc(0, 0, ARC_RADIUS + ARC_WIDTH, a0, a1);
                cr.closePath();
                cr.fill();
            }
            cr.setAntialias(Cairo.Antialias.DEFAULT);
            cr.setOperator(Cairo.Operator.DEST_IN);
            cr.setSourceRGBA(1, 1, 1, 1);
            cr.setLineCap(roundedCap ? Cairo.LineCap.ROUND : Cairo.LineCap.BUTT);
            cr.setLineWidth(ARC_WIDTH);
            cr.arc(0, 0, ARC_RADIUS, startAngle, endAngle);
            cr.stroke();
            cr.popGroupToSource();
            cr.setOperator(Cairo.Operator.OVER);
            cr.paint();
        }

        // Leading white knob + soft mint bloom halo + subtle mint edge ring
        const headX = Math.cos(endAngle) * ARC_RADIUS;
        const headY = Math.sin(endAngle) * ARC_RADIUS;
        const halo = new Cairo.RadialGradient(
            headX, headY, KNOB_RADIUS * 0.4, headX, headY, KNOB_HALO_RADIUS);
        if (alarm) {
            halo.addColorStopRGBA(0, 1, 0.85, 0.85, 0.72);
            halo.addColorStopRGBA(0.48, 1, 0.45, 0.45, 0.30);
            halo.addColorStopRGBA(1, 1, 0.45, 0.45, 0);
        } else {
            halo.addColorStopRGBA(0, 0.80, 1.00, 0.88, 0.76);
            halo.addColorStopRGBA(0.48, 0.34, 0.99, 0.62, 0.34);
            halo.addColorStopRGBA(1, 0.34, 0.99, 0.62, 0);
        }
        cr.setSource(halo);
        cr.arc(headX, headY, KNOB_HALO_RADIUS, 0, 2 * Math.PI);
        cr.fill();

        cr.arc(headX, headY, KNOB_RADIUS + 1.0, 0, 2 * Math.PI);
        if (alarm)
            cr.setSourceRGBA(1, 0.56, 0.56, 0.48);
        else
            cr.setSourceRGBA(0.47, 1.00, 0.69, 0.45);
        cr.fill();

        cr.arc(headX, headY, KNOB_RADIUS, 0, 2 * Math.PI);
        cr.setSourceRGBA(1, 1, 1, 1);
        cr.fill();

        cr.popGroupToSource();
        cr.setOperator(Cairo.Operator.OVER);
        cr.paintWithAlpha(overallAlpha);
    }

    cr.$dispose();
}

// getState: {state, total, remaining} döndürür, state 'idle' | 'running' | 'paused' | 'alarm'.
export class TimerView {
    constructor({getState, getOpacity = () => 1, presets, minutes, maxMinutes, stepMinutes, actions}) {
        this._getState = getState;
        this._getOpacity = getOpacity;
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
        this._area.connect('repaint', area => paintDial(area, this._getState(), this._getOpacity()));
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
            style_class: 'atolye-timer-pill',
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
