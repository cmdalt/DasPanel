// SPDX-License-Identifier: GPL-3.0-or-later
// Üst çubuk için Timex mola/çalışma zamanlayıcısı ve kırmızı çubuk alarmı.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Pango from 'gi://Pango';
import Shell from 'gi://Shell';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import * as SystemActions from 'resource:///org/gnome/shell/misc/systemActions.js';

const PRESET_MINUTES = [5, 10, 15, 25, 30, 45, 60];
const MIN_MINUTES = 1;
const MAX_MINUTES = 720;
const MIN_SNOOZE_MINUTES = 1;
const MAX_SNOOZE_MINUTES = 60;
const ALARM_CLASS = 'atolye-timex-alarm';
const ALARM_PULSE_CLASS = 'atolye-timex-alarm-pulse';
const DOCK_ALARM_CLASS = 'atolye-timex-dock-alarm';
const DOCK_ALARM_PULSE_CLASS = 'atolye-timex-dock-alarm-pulse';
const DOCK_HOLD_FLAG = 8;
const DOCK_ALARM_STYLE_BRIGHT = 'background-color: rgba(224, 36, 36, 0.94); transition-duration: 180ms;';
const DOCK_ALARM_STYLE_PULSE = 'background-color: rgba(115, 14, 22, 0.88); transition-duration: 180ms;';
const TOP_ALARM_RULES_BRIGHT = [
    'background-color: rgba(224, 36, 36, 0.96)',
    'background-image: none',
    'box-shadow: 0 2px 14px rgba(224, 36, 36, 0.65)',
    'transition-duration: 180ms',
];
const TOP_ALARM_RULES_PULSE = [
    'background-color: rgba(115, 14, 22, 0.88)',
    'background-image: none',
    'box-shadow: 0 2px 8px rgba(115, 14, 22, 0.48)',
    'transition-duration: 180ms',
];
const FLASH_SPEED_MS = {
    slow: 950,
    normal: 550,
    fast: 280,
};
const ALARM_SOUND_REPEAT_MS = 4000;
const END_ACTION_LABELS = {
    'logout-dialog': 'Oturumu kapat bildirisi aç',
    'poweroff-dialog': 'Bilgisayarı kapat bildirisi aç',
    'lock-screen': 'Ekranı kilitle',
    'suspend': 'Uyku moduna geç',
};

export function formatRemaining(totalSeconds) {
    const s = Math.max(0, Math.floor(totalSeconds));
    const hours = Math.floor(s / 3600);
    const minutes = Math.floor((s % 3600) / 60);
    const seconds = s % 60;
    const mm = String(minutes).padStart(2, '0');
    const ss = String(seconds).padStart(2, '0');
    return hours > 0 ? `${hours}:${mm}:${ss}` : `${mm}:${ss}`;
}

export class TimexTimer {
    constructor(settings, onAlarmChange) {
        this._settings = settings;
        this._onAlarmChange = onAlarmChange;
        this._state = 'idle'; // 'idle' | 'running' | 'paused' | 'alarm'
        this._totalSeconds = 0;
        this._remainingSeconds = 0;
        this._endTimeUs = 0;
        this._tickId = 0;
        this._pulseId = 0;
        this._pulseIntervalMs = 0;
        this._pulseOn = false;
        this._soundId = 0;
        this._bottomAlarmPanels = new Map();
        this._button = null;
        this._menu = null;
        this._menuStatusLabel = null;

        this.label = new St.Label({
            text: 'Timex',
            style_class: 'atolye-timex-label',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this.label.clutter_text.ellipsize = Pango.EllipsizeMode.NONE;

        this._settings.connectObject(
            'changed::timex-flash-top-panel', () => this._syncAlarmState(),
            'changed::timex-flash-bottom-panel', () => this._syncAlarmState(),
            'changed::timex-flash-speed', () => this._syncAlarmState(),
            'changed::timex-sound', () => this._syncSoundRepeat(),
            'changed::timex-sound-repeat', () => this._syncSoundRepeat(),
            this);
    }

    get isAlarming() {
        return this._state === 'alarm';
    }

    get isTopPanelAlarming() {
        return this._state === 'alarm' &&
            Boolean(this._settings?.get_boolean('timex-flash-top-panel'));
    }

    get topPanelAlarmRules() {
        if (!this.isTopPanelAlarming || Main.sessionMode.isLocked)
            return [];
        return this._pulseOn ? TOP_ALARM_RULES_PULSE : TOP_ALARM_RULES_BRIGHT;
    }

    attach(button) {
        this._button = button;
        this._menu = button.menu;
        button.menu.connectObject('open-state-changed', (_menu, isOpen) => {
            if (!isOpen)
                this._menuStatusLabel = null;
        }, this);
        this._syncLabel();
    }

    start(seconds) {
        const total = Math.round(Number(seconds));
        if (!Number.isFinite(total) || total < 1)
            return;
        this._clearAlarmVisuals();
        this._stopTick();
        try {
            SystemActions.getDefault().forceUpdate();
        } catch {
            // Sistem eylemleri okunamazsa süre yine başlar
        }
        this._totalSeconds = total;
        this._remainingSeconds = total;
        this._endTimeUs = GLib.get_monotonic_time() + total * 1_000_000;
        this._state = 'running';
        this._startTick();
        this._syncLabel();
        this._onAlarmChange?.();
    }

    pause() {
        if (this._state !== 'running')
            return;
        this._remainingSeconds = Math.max(
            0, Math.ceil((this._endTimeUs - GLib.get_monotonic_time()) / 1_000_000));
        this._stopTick();
        this._state = 'paused';
        this._syncLabel();
    }

    resume() {
        if (this._state !== 'paused' || this._remainingSeconds <= 0)
            return;
        this._endTimeUs = GLib.get_monotonic_time() + this._remainingSeconds * 1_000_000;
        this._state = 'running';
        this._startTick();
        this._syncLabel();
    }

    togglePause() {
        if (this._state === 'running')
            this.pause();
        else if (this._state === 'paused')
            this.resume();
    }

    addMinutes(minutes) {
        const delta = Math.round(Number(minutes) * 60);
        if (!Number.isFinite(delta) || delta <= 0)
            return;
        if (this._state === 'running') {
            this._endTimeUs += delta * 1_000_000;
            this._totalSeconds += delta;
            this._remainingSeconds = Math.max(
                0, Math.ceil((this._endTimeUs - GLib.get_monotonic_time()) / 1_000_000));
            this._syncLabel();
        } else if (this._state === 'paused') {
            this._remainingSeconds += delta;
            this._totalSeconds += delta;
            this._syncLabel();
        } else {
            this.start(delta);
        }
    }

    stop() {
        this._stopTick();
        this._clearAlarmVisuals();
        this._state = 'idle';
        this._totalSeconds = 0;
        this._remainingSeconds = 0;
        this._endTimeUs = 0;
        this._syncLabel();
        this._onAlarmChange?.();
    }

    _startTick() {
        this._stopTick();
        this._tickId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 500, () => this._tick());
    }

    _stopTick() {
        if (this._tickId) {
            GLib.source_remove(this._tickId);
            this._tickId = 0;
        }
    }

    _tick() {
        const left = Math.max(
            0, Math.ceil((this._endTimeUs - GLib.get_monotonic_time()) / 1_000_000));
        if (left <= 0) {
            this._tickId = 0;
            this._triggerAlarm();
            return GLib.SOURCE_REMOVE;
        }
        if (left !== this._remainingSeconds) {
            this._remainingSeconds = left;
            this._syncLabel();
        }
        return GLib.SOURCE_CONTINUE;
    }

    _triggerAlarm() {
        this._remainingSeconds = 0;
        this._state = 'alarm';
        this._syncLabel();
        this._applyAlarmVisuals();
        this._onAlarmChange?.();

        if (this._settings.get_boolean('timex-sound')) {
            this._playAlarmSound();
            this._syncSoundRepeat();
        }

        const action = this._settings.get_string('timex-end-action');

        if (this._settings.get_boolean('timex-notify')) {
            try {
                const mins = Math.max(1, Math.round(this._totalSeconds / 60));
                let body = `${mins} dakikalık süre doldu. Kısa bir ara ver.`;
                if (action === 'logout-dialog')
                    body = `${mins} dakikalık süre doldu. Oturumu kapatma bildirisi açıldı.`;
                else if (action === 'poweroff-dialog')
                    body = `${mins} dakikalık süre doldu. Bilgisayarı kapatma bildirisi açıldı.`;
                else if (action === 'lock-screen')
                    body = `${mins} dakikalık süre doldu. Ekran kilitleniyor.`;
                else if (action === 'suspend')
                    body = `${mins} dakikalık süre doldu. Uyku moduna geçiliyor.`;
                Main.notify('Timex — Mola Zamanı!', body);
            } catch {
                // Bildirim gösterilemezse çubuk alarmı yine aktif kalır
            }
        }

        if (this._menu?.isOpen) {
            this._menu.removeAll();
            this.fillMenu(this._menu);
        }

        this._triggerEndAction(action);
    }

    _playAlarmSound() {
        try {
            global.display.get_sound_player()?.play_from_theme(
                'alarm-clock-elapsed', 'Timex mola alarmı', null);
        } catch {
            // Ses teması yoksa sessizce devam et
        }
    }

    _syncSoundRepeat() {
        const shouldRepeat = this._state === 'alarm' &&
            !Main.sessionMode.isLocked &&
            this._settings?.get_boolean('timex-sound') &&
            this._settings?.get_boolean('timex-sound-repeat');
        if (!shouldRepeat) {
            this._stopSoundRepeat();
            return;
        }
        if (!this._soundId) {
            this._soundId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, ALARM_SOUND_REPEAT_MS, () => {
                if (this._state !== 'alarm' || Main.sessionMode.isLocked ||
                    !this._settings?.get_boolean('timex-sound') ||
                    !this._settings?.get_boolean('timex-sound-repeat')) {
                    this._soundId = 0;
                    return GLib.SOURCE_REMOVE;
                }
                this._playAlarmSound();
                return GLib.SOURCE_CONTINUE;
            });
        }
    }

    _stopSoundRepeat() {
        if (this._soundId) {
            GLib.source_remove(this._soundId);
            this._soundId = 0;
        }
    }

    _triggerEndAction(action) {
        if (!action || action === 'none')
            return;
        try {
            const actions = SystemActions.getDefault();
            actions.forceUpdate();
            if (action === 'logout-dialog' && actions.can_logout)
                actions.activateLogout();
            else if (action === 'poweroff-dialog' && actions.can_power_off)
                actions.activatePowerOff();
            else if (action === 'lock-screen' && actions.can_lock_screen)
                actions.activateLockScreen();
            else if (action === 'suspend' && actions.can_suspend)
                actions.activateSuspend();
        } catch {
            // Sistem eylemi desteklenmiyorsa sessizce devam et
        }
    }

    _getBottomPanels() {
        return (global.dashToPanel?.panels ?? []).filter(
            p => p && (p.panel !== Main.panel || p.isMerged));
    }

    _syncAlarmState() {
        if (this._state === 'alarm') {
            this._applyAlarmVisuals();
            this._onAlarmChange?.();
        }
    }

    _stopPulseTimer() {
        if (this._pulseId) {
            GLib.source_remove(this._pulseId);
            this._pulseId = 0;
        }
        this._pulseIntervalMs = 0;
    }

    _clearTopAlarmClasses() {
        Main.panel.remove_style_class_name(ALARM_CLASS);
        Main.panel.remove_style_class_name(ALARM_PULSE_CLASS);
    }

    _restoreBottomPanel(dtpPanel, entry) {
        if (entry?.destroyId) {
            try {
                dtpPanel.disconnect(entry.destroyId);
            } catch {
                // Panel zaten yok edilmiş olabilir
            }
        }
        try {
            dtpPanel.remove_style_class_name(DOCK_ALARM_CLASS);
            dtpPanel.remove_style_class_name(DOCK_ALARM_PULSE_CLASS);
            dtpPanel.panel?.remove_style_class_name(DOCK_ALARM_CLASS);
            dtpPanel.panel?.remove_style_class_name(DOCK_ALARM_PULSE_CLASS);
            dtpPanel.intellihide?.release?.(DOCK_HOLD_FLAG);
            if (dtpPanel.dynamicTransparency?.updateExternalStyle)
                dtpPanel.dynamicTransparency.updateExternalStyle();
            else
                dtpPanel.set_style(entry?.prevStyle || null);
        } catch {
            // Yok edilmiş panel aktörlerini yoksay
        }
        this._bottomAlarmPanels.delete(dtpPanel);
    }

    _clearBottomAlarmPanels() {
        for (const [dtpPanel, entry] of [...this._bottomAlarmPanels.entries()])
            this._restoreBottomPanel(dtpPanel, entry);
    }

    _applyPulseFrame(flashTop, flashBottom) {
        if (flashTop) {
            Main.panel.add_style_class_name(ALARM_CLASS);
            if (this._pulseOn)
                Main.panel.add_style_class_name(ALARM_PULSE_CLASS);
            else
                Main.panel.remove_style_class_name(ALARM_PULSE_CLASS);
            this._onAlarmChange?.();
        } else {
            this._clearTopAlarmClasses();
        }

        if (flashBottom) {
            const currentPanels = this._getBottomPanels();
            const currentSet = new Set(currentPanels);
            for (const [dtpPanel, entry] of [...this._bottomAlarmPanels.entries()]) {
                if (!currentSet.has(dtpPanel))
                    this._restoreBottomPanel(dtpPanel, entry);
            }

            const inlineStyle = this._pulseOn ? DOCK_ALARM_STYLE_PULSE : DOCK_ALARM_STYLE_BRIGHT;
            for (const dtpPanel of currentPanels) {
                if (!this._bottomAlarmPanels.has(dtpPanel)) {
                    const prevStyle = dtpPanel.get_style();
                    const destroyId = dtpPanel.connect('destroy', () => {
                        this._bottomAlarmPanels.delete(dtpPanel);
                    });
                    this._bottomAlarmPanels.set(dtpPanel, {prevStyle, destroyId});
                    try {
                        dtpPanel.intellihide?.revealAndHold?.(DOCK_HOLD_FLAG);
                    } catch {
                        // Gizleme API'si yoksa yoksay
                    }
                }
                dtpPanel.add_style_class_name(DOCK_ALARM_CLASS);
                dtpPanel.panel?.add_style_class_name(DOCK_ALARM_CLASS);
                if (this._pulseOn) {
                    dtpPanel.add_style_class_name(DOCK_ALARM_PULSE_CLASS);
                    dtpPanel.panel?.add_style_class_name(DOCK_ALARM_PULSE_CLASS);
                } else {
                    dtpPanel.remove_style_class_name(DOCK_ALARM_PULSE_CLASS);
                    dtpPanel.panel?.remove_style_class_name(DOCK_ALARM_PULSE_CLASS);
                }
                dtpPanel.set_style(inlineStyle);
            }
        } else {
            this._clearBottomAlarmPanels();
        }
    }

    _applyAlarmVisuals() {
        if (this._state !== 'alarm' || Main.sessionMode.isLocked) {
            this._clearAlarmVisuals();
            return;
        }

        const flashTop = this._settings.get_boolean('timex-flash-top-panel');
        const flashBottom = this._settings.get_boolean('timex-flash-bottom-panel');
        const speedKey = this._settings.get_string('timex-flash-speed');
        const intervalMs = FLASH_SPEED_MS[speedKey] ?? FLASH_SPEED_MS.normal;

        if (!flashTop)
            this._clearTopAlarmClasses();
        if (!flashBottom)
            this._clearBottomAlarmPanels();

        if (!flashTop && !flashBottom) {
            this._stopPulseTimer();
            this._pulseOn = false;
            return;
        }

        this._applyPulseFrame(flashTop, flashBottom);

        if (this._pulseId && this._pulseIntervalMs !== intervalMs)
            this._stopPulseTimer();

        if (!this._pulseId) {
            this._pulseIntervalMs = intervalMs;
            this._pulseId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, intervalMs, () => {
                if (this._state !== 'alarm' || Main.sessionMode.isLocked) {
                    this._pulseId = 0;
                    this._pulseIntervalMs = 0;
                    this._onAlarmChange?.();
                    return GLib.SOURCE_REMOVE;
                }
                this._pulseOn = !this._pulseOn;
                this._applyPulseFrame(
                    this._settings.get_boolean('timex-flash-top-panel'),
                    this._settings.get_boolean('timex-flash-bottom-panel'));
                return GLib.SOURCE_CONTINUE;
            });
        }
    }

    _clearAlarmVisuals() {
        this._stopPulseTimer();
        this._pulseOn = false;
        this._clearTopAlarmClasses();
        this._clearBottomAlarmPanels();
        this._stopSoundRepeat();
    }

    syncSession() {
        this._applyAlarmVisuals();
        this._syncSoundRepeat();
        this._onAlarmChange?.();
    }

    syncPanels() {
        if (this._state === 'alarm')
            this._applyAlarmVisuals();
    }

    _syncLabel() {
        if (this._state === 'idle')
            this.label.text = 'Timex';
        else if (this._state === 'running')
            this.label.text = `Timex ${formatRemaining(this._remainingSeconds)}`;
        else if (this._state === 'paused')
            this.label.text = `Timex ⏸ ${formatRemaining(this._remainingSeconds)}`;
        else
            this.label.text = 'Timex · Mola!';

        if (this._button) {
            this._button.remove_style_class_name('atolye-timex-active');
            this._button.remove_style_class_name('atolye-timex-paused');
            this._button.remove_style_class_name('atolye-timex-ringing');
            if (this._state === 'running')
                this._button.add_style_class_name('atolye-timex-active');
            else if (this._state === 'paused')
                this._button.add_style_class_name('atolye-timex-paused');
            else if (this._state === 'alarm')
                this._button.add_style_class_name('atolye-timex-ringing');
        }

        if (this._menuStatusLabel) {
            if (this._state === 'running')
                this._menuStatusLabel.text = `Kalan süre: ${formatRemaining(this._remainingSeconds)}`;
            else if (this._state === 'paused')
                this._menuStatusLabel.text = `Duraklatıldı: ${formatRemaining(this._remainingSeconds)}`;
        }
    }

    fillMenu(menu) {
        this._menuStatusLabel = null;
        const snoozeMins = Math.min(MAX_SNOOZE_MINUTES, Math.max(MIN_SNOOZE_MINUTES,
            this._settings.get_int('timex-snooze-minutes')));

        if (this._state === 'alarm') {
            const header = new PopupMenu.PopupMenuItem(
                'Süre doldu — Mola zamanı!', {reactive: false, can_focus: false});
            header.add_style_class_name('atolye-timex-alarm-header');
            menu.addMenuItem(header);
            menu.addAction('Alarmı Kapat', () => this.stop());
            menu.addAction(`+${snoozeMins} dk Ertele`, () => this.start(snoozeMins * 60));
            try {
                const actions = SystemActions.getDefault();
                actions.forceUpdate();
                if (actions.can_logout)
                    menu.addAction('Oturumu Kapat…', () => actions.activateLogout());
            } catch {
                // Sistem eylemleri kullanılamıyorsa atla
            }
            menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem('Yeni Süre Başlat'));
        } else if (this._state === 'running' || this._state === 'paused') {
            const text = this._state === 'running'
                ? `Kalan süre: ${formatRemaining(this._remainingSeconds)}`
                : `Duraklatıldı: ${formatRemaining(this._remainingSeconds)}`;
            const statusItem = new PopupMenu.PopupMenuItem(text, {reactive: false, can_focus: false});
            statusItem.add_style_class_name('atolye-timex-status');
            this._menuStatusLabel = statusItem.label;
            menu.addMenuItem(statusItem);
            menu.addAction(this._state === 'running' ? 'Duraklat' : 'Devam Et', () => this.togglePause());
            menu.addAction(`+${snoozeMins} dk Ekle`, () => this.addMinutes(snoozeMins));
            menu.addAction('Durdur ve Sıfırla', () => this.stop());
            menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem('Yeni Süre Başlat'));
        } else {
            menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem('Mola Zamanlayıcısı'));
        }

        for (const mins of PRESET_MINUTES) {
            const item = menu.addAction(`${mins} dk`, () => this.start(mins * 60));
            if ((this._state === 'running' || this._state === 'paused') &&
                this._totalSeconds === mins * 60)
                item.setOrnament(PopupMenu.Ornament.DOT);
        }

        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem('Özel Süre'));
        const customItem = new PopupMenu.PopupBaseMenuItem({reactive: false, can_focus: false});
        const row = new St.BoxLayout({
            style_class: 'atolye-timex-custom-row',
            x_expand: true,
            y_align: Clutter.ActorAlign.CENTER,
        });

        let value = Math.min(MAX_MINUTES, Math.max(MIN_MINUTES,
            this._settings.get_int('timex-custom-minutes')));

        const minusBtn = new St.Button({
            label: '−',
            style_class: 'atolye-timex-step-btn',
            can_focus: true,
        });
        const entry = new St.Entry({
            text: String(value),
            hint_text: 'dk',
            style_class: 'atolye-timex-entry',
            can_focus: true,
        });
        const unitLabel = new St.Label({
            text: 'dk',
            style_class: 'atolye-timex-unit',
            y_align: Clutter.ActorAlign.CENTER,
        });
        const plusBtn = new St.Button({
            label: '+',
            style_class: 'atolye-timex-step-btn',
            can_focus: true,
        });
        const startBtn = new St.Button({
            label: 'Başlat',
            style_class: 'atolye-timex-start-btn',
            can_focus: true,
        });

        const readMinutes = () => {
            const parsed = Number.parseInt(entry.text.trim(), 10);
            if (!Number.isFinite(parsed))
                return value;
            return Math.min(MAX_MINUTES, Math.max(MIN_MINUTES, parsed));
        };
        const setMinutes = next => {
            value = Math.min(MAX_MINUTES, Math.max(MIN_MINUTES, next));
            entry.text = String(value);
        };
        const startCustom = () => {
            const mins = readMinutes();
            value = mins;
            this._settings.set_int('timex-custom-minutes', mins);
            this.start(mins * 60);
            menu.close();
        };

        minusBtn.connect('clicked', () => setMinutes(readMinutes() - 1));
        plusBtn.connect('clicked', () => setMinutes(readMinutes() + 1));
        entry.clutter_text.connect('activate', startCustom);
        startBtn.connect('clicked', startCustom);

        row.add_child(minusBtn);
        row.add_child(entry);
        row.add_child(unitLabel);
        row.add_child(plusBtn);
        row.add_child(startBtn);
        customItem.add_child(row);
        menu.addMenuItem(customItem);

        menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        const soundItem = new PopupMenu.PopupSwitchMenuItem(
            'Alarm sesi', this._settings.get_boolean('timex-sound'));
        soundItem.connect('toggled', (_item, state) =>
            this._settings.set_boolean('timex-sound', state));
        menu.addMenuItem(soundItem);

        const endAction = this._settings.get_string('timex-end-action');
        if (endAction !== 'none' && END_ACTION_LABELS[endAction]) {
            const hintItem = new PopupMenu.PopupMenuItem(
                `Süre bitince: ${END_ACTION_LABELS[endAction]}`,
                {reactive: false, can_focus: false});
            hintItem.add_style_class_name('atolye-timex-hint');
            menu.addMenuItem(hintItem);
        }

        menu.addAction('Timex Ayarları…', () => {
            Main.overview.hide();
            try {
                Gio.Subprocess.new(['atolye', '--page', 'timex'], Gio.SubprocessFlags.NONE);
            } catch {
                Shell.AppSystem.get_default().lookup_app('org.atolye.Atolye.desktop')?.activate();
            }
        });
    }

    destroy() {
        this._settings?.disconnectObject(this);
        this._menu?.disconnectObject(this);
        this._stopTick();
        this._clearAlarmVisuals();
        this._menuStatusLabel = null;
        this._menu = null;
        this._button = null;
        this._settings = null;
        this._onAlarmChange = null;
    }
}
