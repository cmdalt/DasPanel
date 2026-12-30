// SPDX-License-Identifier: GPL-3.0-or-later
// Üst çubuk için Timer mola/çalışma zamanlayıcısı ve süre dolunca çalan alarm.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Pango from 'gi://Pango';
import Shell from 'gi://Shell';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import * as SystemActions from 'resource:///org/gnome/shell/misc/systemActions.js';

import {TimerAlarm} from './timer-alarm.js';
import {packTimer, unpackTimer} from './timer-state.js';
import {TimerView, dialOpacity} from './timer-view.js';

const PRESET_MINUTES = [5, 10, 15, 25, 30, 45, 60];
const MIN_MINUTES = 1;
const MAX_MINUTES = 720;
const MIN_SNOOZE_MINUTES = 1;
const MAX_SNOOZE_MINUTES = 60;
const DOCK_ALARM_CLASS = 'atolye-timex-dock-alarm';
const DOCK_ALARM_PULSE_CLASS = 'atolye-timex-dock-alarm-pulse';
const DOCK_HOLD_FLAG = 8;
const DOCK_ALARM_STYLE_BRIGHT = 'background-color: rgba(224, 36, 36, 0.94); transition-duration: 180ms;';
const DOCK_ALARM_STYLE_PULSE = 'background-color: rgba(115, 14, 22, 0.88); transition-duration: 180ms;';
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

export class TimexTimer {
    constructor(path, settings) {
        this._settings = settings;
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
        this._view = null;
        this._logoutItem = null;
        this._watchers = new Set();
        this._cardRect = null;
        this._alarm = new TimerAlarm({
            snoozeMinutes: () => this._snoozeMinutes,
            snooze: () => this.start(this._snoozeMinutes * 60),
            stop: () => this.stop(),
            opacity: () => this.opacity,
        });

        // Çubukta yalnızca kronometre simgesi durur; kalan süre menüdedir, yazı alarmda çıkar.
        this.actor = new St.BoxLayout({
            style_class: 'atolye-timex-box',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this.icon = new St.Icon({
            gicon: Gio.icon_new_for_string(`${path}/icons/atolye-mac-timer-symbolic.svg`),
            style_class: 'system-status-icon atolye-timex-icon',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this.actor.add_child(this.icon);
        this.label = new St.Label({
            style_class: 'atolye-timex-label',
            y_align: Clutter.ActorAlign.CENTER,
            visible: false,
        });
        this.label.clutter_text.ellipsize = Pango.EllipsizeMode.NONE;
        this.actor.add_child(this.label);

        this._settings.connectObject(
            'changed::timex-fullscreen', () => this._syncAlarmState(),
            'changed::timex-flash-bottom-panel', () => this._syncAlarmState(),
            'changed::timex-flash-speed', () => this._syncAlarmState(),
            'changed::timex-sound', () => this._syncSoundRepeat(),
            'changed::timex-sound-repeat', () => this._syncSoundRepeat(),
            'changed::timex-transparent', () => this._syncAppearance(),
            'changed::timex-opacity', () => this._syncAppearance(),
            this);
    }

    get opacity() {
        return dialOpacity(this._settings);
    }

    _syncAppearance() {
        this._view?.sync();
        this._alarm.sync();
        this._watchers.forEach(callback => callback());
    }

    get snapshot() {
        return {
            state: this._state,
            total: this._totalSeconds,
            remaining: this._remainingSeconds,
        };
    }

    // Süre ya da durum her değiştiğinde çağrılır; dönen işlev izlemeyi bırakır.
    watch(callback) {
        this._watchers.add(callback);
        return () => this._watchers.delete(callback);
    }

    // Masaüstü kartının ekrandaki yerini veren işlev; kart görünmüyorsa null döndürür.
    setCardRect(getRect) {
        this._cardRect = getRect;
    }

    get _snoozeMinutes() {
        return Math.min(MAX_SNOOZE_MINUTES, Math.max(MIN_SNOOZE_MINUTES,
            this._settings.get_int('timex-snooze-minutes')));
    }

    // Kart masaüstünde yoksa üst çubuktaki kronometre simgesinden büyür.
    _showAlarm() {
        this._menu?.close(false);
        const [x, y] = this.actor.get_transformed_position();
        const [width, height] = this.actor.get_transformed_size();
        this._alarm.show(this.snapshot, this._cardRect?.() ?? {x, y, width, height});
    }

    // Masaüstü kartına tıklanınca: alarmı susturur, yoksa Timer menüsünü açar.
    activate() {
        if (this._state === 'alarm')
            this.stop();
        else if (this._button?.mapped)
            this._menu.toggle();
        else
            this.togglePause();
    }

    get isAlarming() {
        return this._state === 'alarm';
    }

    attach(button) {
        this._button = button;
        this._menu = button.menu;
        button.accessible_name = 'Timer';
        this._restore();
        this._syncLabel();
    }

    // Sayaç her değiştiğinde saklanır; oturum nasıl kapanırsa kapansın sonraki oturumda sürer.
    _save(state = this._state) {
        const remainingMs = state === 'running'
            ? Math.max(0, (this._endTimeUs - GLib.get_monotonic_time()) / 1000)
            : this._remainingSeconds * 1000;
        this._settings.set_value('timex-saved', new GLib.Variant('(sxx)',
            packTimer(state, remainingMs, this._totalSeconds, Date.now())));
    }

    _restore() {
        const saved = unpackTimer(
            this._settings.get_value('timex-saved').deepUnpack().map((value, i) => i ? Number(value) : value),
            Date.now());
        if (!saved)
            return;
        if (saved.state === 'expired') {
            // Oturum yeni açılmışken alarm çalınmaz, bitiş işlemi (kapatma, uyku) yapılmaz.
            this._save();
            if (this._settings.get_boolean('timex-notify')) {
                Main.notify('Timer — Süre doldu',
                    `${Math.max(1, Math.round(saved.total / 60))} dakikalık süre siz yokken doldu.`);
            }
            return;
        }
        this._totalSeconds = saved.total;
        this._remainingSeconds = Math.ceil(saved.remainingMs / 1000);
        this._state = saved.state;
        if (saved.state === 'running') {
            this._endTimeUs = GLib.get_monotonic_time() + Math.round(saved.remainingMs * 1000);
            this._startTick();
        }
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
        this._save();
        this._startTick();
        this._syncLabel();
    }

    pause() {
        if (this._state !== 'running')
            return;
        this._remainingSeconds = Math.max(
            0, Math.ceil((this._endTimeUs - GLib.get_monotonic_time()) / 1_000_000));
        this._stopTick();
        this._state = 'paused';
        this._save();
        this._syncLabel();
    }

    resume() {
        if (this._state !== 'paused' || this._remainingSeconds <= 0)
            return;
        this._endTimeUs = GLib.get_monotonic_time() + this._remainingSeconds * 1_000_000;
        this._state = 'running';
        this._save();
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
            this._save();
            this._syncLabel();
        } else if (this._state === 'paused') {
            this._remainingSeconds += delta;
            this._totalSeconds += delta;
            this._save();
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
        this._save();
        this._syncLabel();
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
        this._save('idle');   // çalan alarm sonraki oturuma taşınmaz
        this._state = 'alarm';
        this._syncLabel();
        this._applyAlarmVisuals();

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
                Main.notify('Timer — Mola Zamanı!', body);
            } catch {
                // Bildirim gösterilemezse çubuk alarmı yine aktif kalır
            }
        }

        this._triggerEndAction(action);
    }

    _playAlarmSound() {
        try {
            global.display.get_sound_player()?.play_from_theme(
                'alarm-clock-elapsed', 'Timer mola alarmı', null);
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
        if (this._state === 'alarm')
            this._applyAlarmVisuals();
    }

    _stopPulseTimer() {
        if (this._pulseId) {
            GLib.source_remove(this._pulseId);
            this._pulseId = 0;
        }
        this._pulseIntervalMs = 0;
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

    _applyPulseFrame(flashBottom) {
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
            this._alarm.destroy();
            this._clearAlarmVisuals();
            return;
        }

        if (this._settings.get_boolean('timex-fullscreen'))
            this._showAlarm();
        else
            this._alarm.hide();

        const flashBottom = this._settings.get_boolean('timex-flash-bottom-panel');
        const speedKey = this._settings.get_string('timex-flash-speed');
        const intervalMs = FLASH_SPEED_MS[speedKey] ?? FLASH_SPEED_MS.normal;

        this._applyPulseFrame(flashBottom);
        if (!flashBottom) {
            this._stopPulseTimer();
            this._pulseOn = false;
            return;
        }

        if (this._pulseId && this._pulseIntervalMs !== intervalMs)
            this._stopPulseTimer();

        if (!this._pulseId) {
            this._pulseIntervalMs = intervalMs;
            this._pulseId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, intervalMs, () => {
                if (this._state !== 'alarm' || Main.sessionMode.isLocked) {
                    this._pulseId = 0;
                    this._pulseIntervalMs = 0;
                    return GLib.SOURCE_REMOVE;
                }
                this._pulseOn = !this._pulseOn;
                this._applyPulseFrame(this._settings.get_boolean('timex-flash-bottom-panel'));
                return GLib.SOURCE_CONTINUE;
            });
        }
    }

    _clearAlarmVisuals() {
        this._stopPulseTimer();
        this._pulseOn = false;
        this._alarm.hide();
        this._clearBottomAlarmPanels();
        this._stopSoundRepeat();
    }

    syncSession() {
        this._applyAlarmVisuals();
        this._syncSoundRepeat();
    }

    syncPanels() {
        if (this._state === 'alarm')
            this._applyAlarmVisuals();
    }

    _syncLabel() {
        const ringing = this._state === 'alarm';
        this.label.text = ringing ? 'Mola!' : '';
        this.label.visible = ringing;
        if (ringing)
            this._button?.add_style_class_name('atolye-timex-ringing');
        else
            this._button?.remove_style_class_name('atolye-timex-ringing');

        if (this._menu?.isOpen)
            this._syncMenu();
        this._watchers.forEach(callback => callback());
    }

    _syncMenu() {
        this._view?.sync();
        if (this._logoutItem)
            this._logoutItem.visible = this._state === 'alarm';
    }

    fillMenu(menu) {
        menu.box.add_style_class_name('atolye-timer-menu');
        const section = new PopupMenu.PopupMenuSection();
        const more = new PopupMenu.PopupMenuSection();
        const view = new TimerView({
            getState: () => this.snapshot,
            getOpacity: () => this.opacity,
            presets: PRESET_MINUTES,
            minutes: Math.min(MAX_MINUTES, Math.max(MIN_MINUTES,
                this._settings.get_int('timex-custom-minutes'))),
            maxMinutes: MAX_MINUTES,
            stepMinutes: this._snoozeMinutes,
            actions: {
                start: minutes => this.start(minutes * 60),
                startCustom: minutes => {
                    this._settings.set_int('timex-custom-minutes', minutes);
                    this.start(minutes * 60);
                },
                restart: () => this.start(this._totalSeconds),
                add: minutes => this.addMinutes(minutes),
                stop: () => this.stop(),
                togglePause: () => this.togglePause(),
                more: () => (more.actor.visible = !more.actor.visible),
            },
        });
        this._view = view;
        this._logoutItem = null;
        view.actor.connect('destroy', () => {
            if (this._view === view) {
                this._view = null;
                this._logoutItem = null;
            }
        });
        section.box.add_child(view.actor);
        menu.addMenuItem(section);

        try {
            const actions = SystemActions.getDefault();
            actions.forceUpdate();
            if (actions.can_logout)
                this._logoutItem = menu.addAction('Oturumu Kapat…', () => actions.activateLogout());
        } catch {
            // Sistem eylemleri kullanılamıyorsa atla
        }

        this._fillMore(more);
        more.actor.visible = false;
        menu.addMenuItem(more);
        this._syncMenu();
    }

    // Üç nokta düğmesinin açtığı satırlar
    _fillMore(menu) {
        const soundItem = new PopupMenu.PopupSwitchMenuItem(
            'Alarm sesi', this._settings.get_boolean('timex-sound'));
        soundItem.connect('toggled', (_item, state) =>
            this._settings.set_boolean('timex-sound', state));
        menu.addMenuItem(soundItem);

        const transparentItem = new PopupMenu.PopupSwitchMenuItem(
            'Şeffaf görünüm', this._settings.get_boolean('timex-transparent'));
        transparentItem.connect('toggled', (_item, state) =>
            this._settings.set_boolean('timex-transparent', state));
        menu.addMenuItem(transparentItem);

        const endAction = this._settings.get_string('timex-end-action');
        if (endAction !== 'none' && END_ACTION_LABELS[endAction]) {
            const hintItem = new PopupMenu.PopupMenuItem(
                `Süre bitince: ${END_ACTION_LABELS[endAction]}`,
                {reactive: false, can_focus: false});
            hintItem.add_style_class_name('atolye-timex-hint');
            menu.addMenuItem(hintItem);
        }

        menu.addAction('Timer Ayarları…', () => {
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
        // Bilgisayar uyuduysa sayaç durmuştu; bitiş anı güncel kalan süreyle yenilenir.
        if (this._state === 'running')
            this._save();
        this._stopTick();
        this._alarm.destroy();
        this._clearAlarmVisuals();
        this._cardRect = null;
        this._watchers.clear();
        this._view = null;
        this._logoutItem = null;
        this._menu = null;
        this._button = null;
        this._settings = null;
    }
}
