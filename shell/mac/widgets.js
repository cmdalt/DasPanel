// SPDX-License-Identifier: GPL-3.0-or-later
// macOS tarzı taşınabilir ve boyutlandırılabilir masaüstü widget'ları:
// Takvim, Analog Saat, Fotoğraf, Hava Durumu ve İnternet Radyosu kartı.

import Cairo from 'cairo';
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import Pango from 'gi://Pango';
import Shell from 'gi://Shell';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {RadioCard} from './radio-card.js';
import {TimerCard} from './timer-card.js';
import {WeatherClient, WeatherError, describe, isCancelled} from './weather.js';

const CARD_SIZE = 158;
const PHOTO_WIDTH = 330;
const PHOTO_HEIGHT = 158;
const MIN_CARD_SIZE = 120;
const MAX_CARD_SIZE = 420;
const MIN_PHOTO_WIDTH = 140;
const MAX_PHOTO_WIDTH = 640;
const MIN_PHOTO_HEIGHT = 100;
const MAX_PHOTO_HEIGHT = 480;
const WEATHER_WIDTH = 330;
const WEATHER_HEIGHT = 158;
const MIN_WEATHER_WIDTH = 240;
const MAX_WEATHER_WIDTH = 640;
const WEATHER_REFRESH = 30 * 60; // sn
const WEATHER_RETRY = 5 * 60; // sn
const WEATHER_SETTLE = 500; // ms; ülke ve posta kodu art arda değişince tek istek yapılır
const WEATHER_ICONS = Gio.File.new_for_uri(import.meta.url).get_parent().get_child('icons');
const RADIO_WIDTH = 330;
const RADIO_HEIGHT = 158;
const MIN_RADIO_WIDTH = 260;
const MAX_RADIO_WIDTH = 640;
const RADIO_TONES = 5;
const HANDLE_SIZE = 22;
const MARGIN = 24;
const ROW_GAP = 14;
const RADIUS = 22;

function clamp(value, min, max) {
    return Math.max(min, Math.min(max, value));
}

function roundedRect(cr, x, y, w, h, r) {
    const crR = Math.min(r, w / 2, h / 2);
    cr.newSubPath();
    cr.arc(x + w - crR, y + crR, crR, -Math.PI / 2, 0);
    cr.arc(x + w - crR, y + h - crR, crR, 0, Math.PI / 2);
    cr.arc(x + crR, y + h - crR, crR, Math.PI / 2, Math.PI);
    cr.arc(x + crR, y + crR, crR, Math.PI, (3 * Math.PI) / 2);
    cr.closePath();
}

function openDesktopApp(desktopId, fallbackToggleClock = false) {
    const app = Shell.AppSystem.get_default().lookup_app(desktopId);
    if (app) {
        app.activate();
        return;
    }
    if (fallbackToggleClock)
        Main.panel.statusArea.dateMenu?.menu?.toggle();
}

export function openWidgetSettings() {
    Main.overview.hide();
    const bin = GLib.find_program_in_path('atolye');
    if (bin) {
        try {
            Gio.Subprocess.new([bin, '--page', 'widgets'], Gio.SubprocessFlags.NONE);
            return;
        } catch (_e) {
            // Varsayılan uygulama açılışına dön
        }
    }
    openDesktopApp('org.atolye.Atolye.desktop');
}

function weatherHeight(width) {
    return Math.round(width * WEATHER_HEIGHT / WEATHER_WIDTH);
}

function radioHeight(width) {
    return Math.round(width * RADIO_HEIGHT / RADIO_WIDTH);
}

function widgetPhotoPath(filename) {
    if (!filename)
        return null;
    const base = GLib.path_get_basename(filename);
    if (!base || base === '.' || base === '..')
        return null;
    const path = GLib.build_filenamev([GLib.get_user_data_dir(), 'atolye', 'widgets', base]);
    return GLib.file_test(path, GLib.FileTest.IS_REGULAR) ? path : null;
}

function scaledRadius(w, h) {
    const ratio = Math.min(w, h) / CARD_SIZE;
    return Math.round(RADIUS * clamp(ratio, 0.72, 1.6));
}

export class DesktopWidgets {
    constructor(settings, timer) {
        this._settings = settings;
        this._timer = timer;
        this._clockTimer = 0;
        this._midnightTimer = 0;
        this._repositionId = 0;
        this._saving = false;
        this._interaction = null;
        this._grab = null;
        this._hoverCursorSet = false;
        this._lockedPressCard = null;
        this._currentDateKey = '';

        this._calMonthLabel = null;
        this._calWeekRow = null;
        this._calHeadLabels = [];
        this._calDayLabels = [];
        this._calTodayLabel = null;
        this._photoInner = null;
        this._photoIsCustom = false;

        this._weatherClient = new WeatherClient();
        this._weatherCancellable = null;
        this._weatherTimer = 0;
        this._weatherSettleId = 0;
        this._weatherPlace = null;
        this._weatherData = null;
        this._weatherTime = 0; // son başarılı güncelleme (ms)
        this._weatherError = '';
        this._weatherStyles = []; // [aktör, oran => stil]
        this._weatherIcons = []; // [simge, temel boyut]

        this._cards = {};

        // Takvim kartı
        this._calendarBody = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            x_expand: true,
            y_expand: true,
            clip_to_allocation: true,
        });
        this._calendar = this._createCard(
            'calendar',
            'atolye-widget-calendar',
            'Takvim',
            this._calendarBody,
            () => openDesktopApp('org.gnome.Calendar.desktop', true)
        );

        // Analog saat kartı
        this._clockArea = new St.DrawingArea({
            x_expand: true,
            y_expand: true,
        });
        this._clockArea.connect('repaint', area => this._drawClock(area));
        this._clock = this._createCard(
            'clock',
            'atolye-widget-clock',
            'Saat',
            this._clockArea,
            () => openDesktopApp('org.gnome.clocks.desktop', true)
        );

        // Fotoğraf kartı
        this._photoHost = new St.Bin({
            x_expand: true,
            y_expand: true,
            x_align: Clutter.ActorAlign.FILL,
            y_align: Clutter.ActorAlign.FILL,
        });
        this._photo = this._createCard(
            'photo',
            'atolye-widget-photo',
            'Fotoğraf',
            this._photoHost,
            () => this._openPhoto()
        );

        // Hava durumu kartı
        this._weatherBody = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            x_expand: true,
            y_expand: true,
        });
        this._weather = this._createCard(
            'weather',
            'atolye-widget-weather',
            'Hava durumu',
            this._weatherBody,
            () => this._openWeather()
        );

        // İnternet radyosu kartı
        this._radioCard = new RadioCard(this._settings, index => this._setRadioTone(index));
        this._radio = this._createCard(
            'radio',
            'atolye-widget-radio',
            'İnternet radyosu',
            this._radioCard.actor,
            () => openWidgetSettings()
        );
        this._setRadioTone(this._radioTone);

        // Timer kartı; yalnızca süre kuruluyken görünür
        this._timerCard = new TimerCard(() => this._timer.snapshot, () => this._timer.opacity);
        this._timerActor = this._createCard(
            'timer',
            'atolye-widget-timer',
            'Timer',
            this._timerCard.actor,
            () => this._timer.activate()
        );
        this._unwatchTimer = this._timer.watch(() => this._syncTimerCard());
        this._timer.setCardRect(() => {
            if (!this._timerActor.mapped)
                return null;
            const [x, y] = this._timerActor.get_transformed_position();
            const [width, height] = this._timerActor.get_transformed_size();
            return {x, y, width, height};
        });

        Main.layoutManager.connectObject(
            'monitors-changed', () => this._schedulePosition(),
            this);
        global.display.connectObject(
            'workareas-changed', () => this._schedulePosition(),
            this);
        Main.sessionMode.connectObject('updated', () => {
            if (Main.sessionMode.isLocked)
                this._cancelInteraction();
            this._syncTimers();
        }, this);
        Gio.NetworkMonitor.get_default().connectObject('network-changed', (_m, available) => {
            // Bağlantı ya da uyku sonrası eskimiş veriyi yeniler
            if (available && this._weatherTimer && this._weatherIsStale())
                this._queueWeather();
        }, this);
        Main.overview.connectObject(
            'showing', () => {
                this._cancelInteraction();
                this._syncVisibility();
            },
            'hidden', () => this._syncVisibility(),
            this);

        // Fare bir kart düğmesinin üstündeyken kapanan kabuk çöküyordu; kartlar önce kaldırılır
        global.connectObject('shutdown', () => this.destroy(), this);

        this._settings.connectObject(
            'changed::show-widgets', () => this._apply(),
            'changed::show-widget-calendar', () => this._apply(),
            'changed::show-widget-clock', () => this._apply(),
            'changed::show-widget-photo', () => this._apply(),
            'changed::show-widget-weather', () => this._apply(),
            'changed::weather-postal-code', () => this._onWeatherPlaceChanged(),
            'changed::weather-country', () => this._onWeatherPlaceChanged(),
            'changed::weather-days', () => this._buildWeather(),
            'changed::widget-weather-width', () => this._onSizeSettingChanged(),
            'changed::widget-weather-x', () => this._onPosSettingChanged(),
            'changed::widget-weather-y', () => this._onPosSettingChanged(),
            'changed::show-widget-radio', () => this._apply(),
            'changed::widget-radio-width', () => this._onSizeSettingChanged(),
            'changed::widget-radio-x', () => this._onPosSettingChanged(),
            'changed::widget-radio-y', () => this._onPosSettingChanged(),
            'changed::show-widget-timer', () => this._apply(),
            'changed::widget-timer-size', () => this._onSizeSettingChanged(),
            'changed::widget-timer-x', () => this._onPosSettingChanged(),
            'changed::widget-timer-y', () => this._onPosSettingChanged(),
            'changed::widgets-locked', () => this._onLockedChanged(),
            'changed::widget-photo', () => this._updatePhoto(),
            'changed::widgets-position', () => this._schedulePosition(),
            'changed::widget-calendar-size', () => this._onSizeSettingChanged(),
            'changed::widget-clock-size', () => this._onSizeSettingChanged(),
            'changed::widget-photo-width', () => this._onSizeSettingChanged(),
            'changed::widget-photo-height', () => this._onSizeSettingChanged(),
            'changed::widget-calendar-x', () => this._onPosSettingChanged(),
            'changed::widget-calendar-y', () => this._onPosSettingChanged(),
            'changed::widget-clock-x', () => this._onPosSettingChanged(),
            'changed::widget-clock-y', () => this._onPosSettingChanged(),
            'changed::widget-photo-x', () => this._onPosSettingChanged(),
            'changed::widget-photo-y', () => this._onPosSettingChanged(),
            this);

        this._buildCalendar();
        this._updatePhoto();
        this._buildWeather();
        this._apply();
    }

    _createCard(id, styleClass, accessibleName, content, onClick) {
        const actor = new St.Widget({
            style_class: `atolye-widget-card ${styleClass}`,
            layout_manager: new Clutter.BinLayout(),
            reactive: true,
            track_hover: true,
            accessible_name: accessibleName,
        });
        actor.add_child(content);

        const handle = new St.DrawingArea({
            style_class: 'atolye-widget-resize-handle',
            reactive: true,
            track_hover: true,
            x_expand: true,
            y_expand: true,
            x_align: Clutter.ActorAlign.END,
            y_align: Clutter.ActorAlign.END,
            opacity: 0,
        });
        handle.connect('repaint', area => this._drawResizeHandle(area));
        actor.add_child(handle);

        const card = {id, actor, handle, content, onClick};
        this._cards[id] = card;

        actor.connect('notify::hover', () => this._syncHandleState(card));
        handle.connect('notify::hover', () => {
            this._syncHandleState(card);
            this._syncHoverCursor();
        });

        handle.connect('button-press-event', (_a, event) => {
            if (event.get_button() !== 1)
                return Clutter.EVENT_PROPAGATE;
            if (this._isLocked())
                return Clutter.EVENT_PROPAGATE;
            return this._beginInteraction(card, event, 'resize');
        });

        actor.connect('button-press-event', (_a, event) => {
            if (event.get_button() !== 1)
                return Clutter.EVENT_PROPAGATE;
            if (this._isLocked()) {
                this._lockedPressCard = card;
                return Clutter.EVENT_STOP;
            }
            const mode = this._isPointInResizeCorner(actor, event) ? 'resize' : 'move';
            return this._beginInteraction(card, event, mode);
        });

        actor.connect('button-release-event', (_a, event) => {
            if (event.get_button() !== 1 || !this._isLocked())
                return Clutter.EVENT_PROPAGATE;
            const pressed = this._lockedPressCard === card;
            this._lockedPressCard = null;
            if (pressed) {
                card.onClick();
                return Clutter.EVENT_STOP;
            }
            return Clutter.EVENT_PROPAGATE;
        });

        actor.connect('leave-event', () => {
            if (this._lockedPressCard === card)
                this._lockedPressCard = null;
        });

        Main.layoutManager._backgroundGroup.add_child(actor);
        return actor;
    }

    _scaleFactor() {
        return St.ThemeContext.get_for_stage(global.stage).scale_factor || 1;
    }

    _isLocked() {
        return this._settings.get_boolean('widgets-locked');
    }

    _isPointInResizeCorner(actor, event) {
        const [stageX, stageY] = event.get_coords();
        const [ok, lx, ly] = actor.transform_stage_point(stageX, stageY);
        if (!ok)
            return false;
        const zone = HANDLE_SIZE * this._scaleFactor();
        return lx >= actor.width - zone && ly >= actor.height - zone;
    }

    _syncHandleState(card) {
        const locked = this._isLocked();
        const scale = this._scaleFactor();
        const hSize = Math.round(HANDLE_SIZE * scale);
        card.handle.set_size(hSize, hSize);
        card.handle.visible = !locked;
        if (locked) {
            card.handle.opacity = 0;
            return;
        }
        const active = this._interaction?.card === card && this._interaction?.mode === 'resize';
        const show = active || card.actor.hover || card.handle.hover;
        card.handle.ease({
            opacity: show ? 225 : 0,
            duration: 120,
            mode: Clutter.AnimationMode.EASE_OUT_QUAD,
        });
    }

    _syncAllHandles() {
        for (const card of Object.values(this._cards))
            this._syncHandleState(card);
        this._syncHoverCursor();
    }

    _syncHoverCursor() {
        if (this._interaction?.active)
            return;
        const shouldResize = !this._isLocked() &&
            Object.values(this._cards).some(card => card.actor.visible && card.handle.hover);
        if (shouldResize) {
            global.display.set_cursor(Meta.Cursor.SE_RESIZE);
            this._hoverCursorSet = true;
        } else if (this._hoverCursorSet) {
            global.display.set_cursor(Meta.Cursor.DEFAULT);
            this._hoverCursorSet = false;
        }
    }

    _drawResizeHandle(area) {
        const cr = area.get_context();
        const [w, h] = area.get_surface_size();
        if (w <= 0 || h <= 0) {
            cr.$dispose();
            return;
        }
        const scale = Math.min(w, h) / HANDLE_SIZE;
        cr.save();
        cr.scale(scale, scale);

        // Yumuşak köşe gölgesi ile açık/koyu yüzeyde görünür boyutlandırma tutamacı
        cr.setLineCap(Cairo.LineCap.ROUND);

        // Koyu alt çizgiler (açık takvim kartında okunaklılık için)
        cr.setSourceRGBA(0, 0, 0, 0.34);
        cr.setLineWidth(2.6);
        cr.moveTo(9, 17);
        cr.lineTo(17, 9);
        cr.stroke();
        cr.moveTo(13.5, 17);
        cr.lineTo(17, 13.5);
        cr.stroke();

        // Açık üst çizgiler (koyu fotoğraf ve saat kartında okunaklılık için)
        cr.setSourceRGBA(1, 1, 1, 0.88);
        cr.setLineWidth(1.5);
        cr.moveTo(9, 17);
        cr.lineTo(17, 9);
        cr.stroke();
        cr.moveTo(13.5, 17);
        cr.lineTo(17, 13.5);
        cr.stroke();

        cr.restore();
        cr.$dispose();
    }

    _onLockedChanged() {
        if (this._isLocked())
            this._cancelInteraction();
        this._syncAllHandles();
    }

    _onSizeSettingChanged() {
        if (this._saving)
            return;
        this._applySizes();
        this._schedulePosition();
    }

    _onPosSettingChanged() {
        if (this._saving)
            return;
        this._schedulePosition();
    }

    _apply() {
        this._applySizes();
        this._syncVisibility();
        this._syncAllHandles();
        this._syncTimers();
        this._schedulePosition();
    }

    _applySizes() {
        const calSize = clamp(this._settings.get_int('widget-calendar-size'), MIN_CARD_SIZE, MAX_CARD_SIZE);
        const clkSize = clamp(this._settings.get_int('widget-clock-size'), MIN_CARD_SIZE, MAX_CARD_SIZE);
        const photoW = clamp(this._settings.get_int('widget-photo-width'), MIN_PHOTO_WIDTH, MAX_PHOTO_WIDTH);
        const photoH = clamp(this._settings.get_int('widget-photo-height'), MIN_PHOTO_HEIGHT, MAX_PHOTO_HEIGHT);

        this._applyCalendarSize(calSize);
        this._applyClockSize(clkSize);
        this._applyPhotoSize(photoW, photoH);
        this._applyWeatherSize(this._weatherWidth());
        this._applyRadioSize(this._radioWidth());
        this._applyTimerSize(this._timerSize());
    }

    _applyCalendarSize(logicalSize) {
        const scale = this._scaleFactor();
        const size = Math.round(logicalSize * scale);
        const ratio = logicalSize / CARD_SIZE;
        const radius = scaledRadius(logicalSize, logicalSize);

        const padTop = Math.round(13 * ratio);
        const padSide = Math.round(14 * ratio);
        const padBottom = Math.round(12 * ratio);
        this._calendar.set_size(size, size);
        this._calendar.set_style(
            `border-radius: ${radius}px; padding: ${padTop}px ${padSide}px ${padBottom}px ${padSide}px;`
        );

        if (this._calMonthLabel) {
            const fontSize = (10 * ratio).toFixed(1);
            const padB = Math.round(6 * ratio);
            const padL = Math.round(3 * ratio);
            this._calMonthLabel.set_style(`font-size: ${fontSize}px; padding: 0 0 ${padB}px ${padL}px;`);
        }
        if (this._calWeekRow) {
            const padB = Math.round(3 * ratio);
            this._calWeekRow.set_style(`padding-bottom: ${padB}px;`);
        }
        const headFont = (9 * ratio).toFixed(1);
        const dayFont = (9.5 * ratio).toFixed(1);
        const minCell = Math.round(17 * ratio);
        for (const label of this._calHeadLabels)
            label.set_style(`font-size: ${headFont}px; min-width: ${minCell}px; min-height: ${minCell}px;`);
        for (const label of this._calDayLabels)
            label.set_style(`font-size: ${dayFont}px; min-width: ${minCell}px; min-height: ${minCell}px;`);
    }

    _applyClockSize(logicalSize) {
        const scale = this._scaleFactor();
        const size = Math.round(logicalSize * scale);
        const radius = scaledRadius(logicalSize, logicalSize);
        this._clock.set_size(size, size);
        this._clock.set_style(`border-radius: ${radius}px;`);
        this._clockArea.queue_repaint();
    }

    _timerSize() {
        return clamp(this._settings.get_int('widget-timer-size'), MIN_CARD_SIZE, MAX_CARD_SIZE);
    }

    _applyTimerSize(logicalSize) {
        const size = Math.round(logicalSize * this._scaleFactor());
        this._timerActor.set_size(size, size);
        this._timerActor.set_style(`border-radius: ${Math.round(logicalSize / 2)}px;`);
        this._timerCard.setSize(logicalSize);
    }

    _timerShown() {
        return this._settings.get_boolean('show-widgets') && !Main.overview.visible &&
            this._settings.get_boolean('show-widget-timer') &&
            this._timer.snapshot.state !== 'idle';
    }

    _syncTimerCard() {
        const shown = this._timerShown();
        if (!shown && this._interaction?.card.id === 'timer')
            this._cancelInteraction();
        this._timerCard.sync();
        if (this._timerActor.visible !== shown) {
            this._timerActor.visible = shown;
            this._syncHoverCursor();
        }
    }

    _applyPhotoSize(logicalW, logicalH) {
        const scale = this._scaleFactor();
        const w = Math.round(logicalW * scale);
        const h = Math.round(logicalH * scale);
        const radius = scaledRadius(logicalW, logicalH);
        this._photo.set_size(w, h);
        this._photo.set_style(`border-radius: ${radius}px;`);
        if (this._photoInner) {
            if (this._photoIsCustom) {
                const path = widgetPhotoPath(this._settings.get_string('widget-photo'));
                if (path) {
                    const uri = Gio.File.new_for_path(path).get_uri();
                    this._photoInner.set_style(
                        `background-image: url("${uri}"); background-size: cover; ` +
                        `background-position: center; border-radius: ${radius}px;`
                    );
                }
            } else {
                this._photoInner.queue_repaint();
            }
        }
    }

    _syncVisibility() {
        const enabled = this._settings.get_boolean('show-widgets') && !Main.overview.visible;
        this._calendar.visible = enabled && this._settings.get_boolean('show-widget-calendar');
        this._clock.visible = enabled && this._settings.get_boolean('show-widget-clock');
        this._photo.visible = enabled && this._settings.get_boolean('show-widget-photo');
        this._weather.visible = enabled && this._settings.get_boolean('show-widget-weather');
        this._radio.visible = enabled && this._settings.get_boolean('show-widget-radio');
        this._radioCard.setVisible(
            this._settings.get_boolean('show-widgets') && this._settings.get_boolean('show-widget-radio'),
            this._radio.visible);
        this._timerActor.visible = this._timerShown();
    }

    _syncTimers() {
        const showClock = this._settings.get_boolean('show-widgets') &&
            this._settings.get_boolean('show-widget-clock') &&
            !Main.sessionMode.isLocked;
        if (showClock && !this._clockTimer) {
            this._clockArea.queue_repaint();
            this._clockTimer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 1, () => {
                this._clockArea.queue_repaint();
                return GLib.SOURCE_CONTINUE;
            });
        } else if (!showClock && this._clockTimer) {
            GLib.source_remove(this._clockTimer);
            this._clockTimer = 0;
        }

        const showCal = this._settings.get_boolean('show-widgets') &&
            this._settings.get_boolean('show-widget-calendar');
        if (showCal && !this._midnightTimer) {
            this._scheduleMidnight();
        } else if (!showCal && this._midnightTimer) {
            GLib.source_remove(this._midnightTimer);
            this._midnightTimer = 0;
        }

        const showWeather = this._settings.get_boolean('show-widgets') &&
            this._settings.get_boolean('show-widget-weather') &&
            this._settings.get_string('weather-postal-code').trim() !== '' &&
            !Main.sessionMode.isLocked;
        if (!showWeather)
            this._stopWeather();
        else if (!this._weatherTimer && !this._weatherCancellable && !this._weatherSettleId)
            this._weatherIsStale() ? this._refreshWeather() : this._scheduleWeather(WEATHER_REFRESH);
    }

    _scheduleMidnight() {
        if (this._midnightTimer) {
            GLib.source_remove(this._midnightTimer);
            this._midnightTimer = 0;
        }
        const now = new Date();
        const nextMidnight = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1, 0, 0, 2);
        const seconds = Math.max(5, Math.ceil((nextMidnight.getTime() - now.getTime()) / 1000));
        this._midnightTimer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, seconds, () => {
            this._midnightTimer = 0;
            this._buildCalendar();
            this._applyCalendarSize(
                clamp(this._settings.get_int('widget-calendar-size'), MIN_CARD_SIZE, MAX_CARD_SIZE)
            );
            this._scheduleMidnight();
            return GLib.SOURCE_REMOVE;
        });
    }

    _schedulePosition() {
        if (this._repositionId)
            return;
        this._repositionId = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._repositionId = 0;
            this._position();
            return GLib.SOURCE_REMOVE;
        });
    }

    _workAreaForRect(x, y, w, h) {
        const monitors = Main.layoutManager.monitors;
        const cx = x + w / 2;
        const cy = y + h / 2;
        let index = Main.layoutManager.primaryIndex;
        for (let i = 0; i < monitors.length; i++) {
            const m = monitors[i];
            if (cx >= m.x && cx < m.x + m.width && cy >= m.y && cy < m.y + m.height) {
                index = i;
                break;
            }
        }
        if (index < 0 || !monitors[index])
            return null;
        return Main.layoutManager.getWorkAreaForMonitor(index);
    }

    _clampPosition(x, y, w, h) {
        const area = this._workAreaForRect(x, y, w, h);
        if (!area)
            return [Math.round(x), Math.round(y)];
        const maxX = Math.max(area.x, area.x + area.width - w);
        const maxY = Math.max(area.y, area.y + area.height - h);
        return [
            Math.round(clamp(x, area.x, maxX)),
            Math.round(clamp(y, area.y, maxY)),
        ];
    }

    _position() {
        const index = Main.layoutManager.primaryIndex;
        if (index < 0 || !Main.layoutManager.monitors[index])
            return;
        const area = Main.layoutManager.getWorkAreaForMonitor(index);
        const scale = this._scaleFactor();
        const margin = Math.round(MARGIN * scale);
        const gap = Math.round(ROW_GAP * scale);
        const right = this._settings.get_string('widgets-position') === 'right';

        const showCal = this._settings.get_boolean('show-widget-calendar');
        const showClk = this._settings.get_boolean('show-widget-clock');

        const calW = Math.round(clamp(this._settings.get_int('widget-calendar-size'), MIN_CARD_SIZE, MAX_CARD_SIZE) * scale);
        const clkW = Math.round(clamp(this._settings.get_int('widget-clock-size'), MIN_CARD_SIZE, MAX_CARD_SIZE) * scale);
        const photoW = Math.round(clamp(this._settings.get_int('widget-photo-width'), MIN_PHOTO_WIDTH, MAX_PHOTO_WIDTH) * scale);
        const photoH = Math.round(clamp(this._settings.get_int('widget-photo-height'), MIN_PHOTO_HEIGHT, MAX_PHOTO_HEIGHT) * scale);

        const weatherW = Math.round(this._weatherWidth() * scale);
        const weatherH = Math.round(weatherHeight(this._weatherWidth()) * scale);

        const radioW = Math.round(this._radioWidth() * scale);
        const radioH = Math.round(radioHeight(this._radioWidth()) * scale);

        const topY = area.y + margin;
        const topH = (showCal && showClk) ? Math.max(calW, clkW)
            : (showCal ? calW : (showClk ? clkW : 0));
        const photoY = topH > 0 ? topY + topH + gap : topY;
        const weatherY = this._settings.get_boolean('show-widget-photo')
            ? photoY + photoH + gap : photoY;
        const radioY = this._settings.get_boolean('show-widget-weather')
            ? weatherY + weatherH + gap : weatherY;

        // Timer geçici olduğundan sütuna girmez; taşınana kadar ekranın ortasında açılır.
        const timerW = Math.round(this._timerSize() * scale);
        const timerX = area.x + (area.width - timerW) / 2;
        const timerY = area.y + (area.height - timerW) / 2;

        let defCalX, defClkX, defPhotoX, defWeatherX, defRadioX;
        if (right) {
            const rightEdge = area.x + area.width - margin;
            defClkX = rightEdge - clkW;
            defCalX = rightEdge - (showClk ? clkW + gap : 0) - calW;
            defPhotoX = rightEdge - photoW;
            defWeatherX = rightEdge - weatherW;
            defRadioX = rightEdge - radioW;
        } else {
            const leftEdge = area.x + margin;
            defCalX = leftEdge;
            defClkX = leftEdge + (showCal ? calW + gap : 0);
            defPhotoX = leftEdge;
            defWeatherX = leftEdge;
            defRadioX = leftEdge;
        }

        const specs = [
            {id: 'calendar', actor: this._calendar, w: calW, h: calW, defX: defCalX, defY: topY},
            {id: 'clock', actor: this._clock, w: clkW, h: clkW, defX: defClkX, defY: topY},
            {id: 'photo', actor: this._photo, w: photoW, h: photoH, defX: defPhotoX, defY: photoY},
            {id: 'weather', actor: this._weather, w: weatherW, h: weatherH, defX: defWeatherX, defY: weatherY},
            {id: 'radio', actor: this._radio, w: radioW, h: radioH, defX: defRadioX, defY: radioY},
            {id: 'timer', actor: this._timerActor, w: timerW, h: timerW, defX: timerX, defY: timerY},
        ];

        for (const spec of specs) {
            if (this._interaction?.card.id === spec.id)
                continue;
            const savedX = this._settings.get_int(`widget-${spec.id}-x`);
            const savedY = this._settings.get_int(`widget-${spec.id}-y`);
            const rawX = savedX >= 0 ? savedX * scale : spec.defX;
            const rawY = savedY >= 0 ? savedY * scale : spec.defY;
            const [cx, cy] = this._clampPosition(rawX, rawY, spec.w, spec.h);
            spec.actor.set_position(cx, cy);
        }
    }

    _beginInteraction(card, event, mode) {
        this._cancelInteraction();
        const grab = Main.pushModal(global.stage, {actionMode: Shell.ActionMode.POPUP});
        if (!grab)
            return Clutter.EVENT_PROPAGATE;
        this._grab = grab;

        const [startX, startY] = event.get_coords();
        const [origX, origY] = card.actor.get_position();
        const scale = this._scaleFactor();

        this._interaction = {
            card,
            mode,
            startX,
            startY,
            origX,
            origY,
            origW: card.actor.width,
            origH: card.actor.height,
            scale,
            active: false,
        };

        global.stage.connectObject(
            'captured-event', (_actor, ev) => this._onCapturedEvent(ev),
            this);
        return Clutter.EVENT_STOP;
    }

    _onCapturedEvent(event) {
        const it = this._interaction;
        if (!it)
            return Clutter.EVENT_PROPAGATE;

        const type = event.type();
        if (type === Clutter.EventType.KEY_PRESS) {
            if (event.get_key_symbol() === Clutter.KEY_Escape) {
                this._cancelInteraction();
                return Clutter.EVENT_STOP;
            }
            return Clutter.EVENT_PROPAGATE;
        }

        if (type === Clutter.EventType.MOTION || type === Clutter.EventType.TOUCH_UPDATE) {
            this._onInteractionMotion(event);
            return Clutter.EVENT_STOP;
        }

        if (type === Clutter.EventType.BUTTON_RELEASE || type === Clutter.EventType.TOUCH_END) {
            this._finishInteraction();
            return Clutter.EVENT_STOP;
        }

        return Clutter.EVENT_PROPAGATE;
    }

    _onInteractionMotion(event) {
        const it = this._interaction;
        if (!it)
            return;

        const [stageX, stageY] = event.get_coords();
        const dx = stageX - it.startX;
        const dy = stageY - it.startY;
        const scale = it.scale;

        if (!it.active) {
            const threshold = it.mode === 'resize'
                ? 3
                : Math.max(6, St.Settings.get().drag_threshold) * scale;
            if (Math.hypot(dx, dy) < threshold)
                return;
            it.active = true;
            const parent = it.card.actor.get_parent();
            parent?.set_child_above_sibling(it.card.actor, null);
            it.card.actor.add_style_class_name('atolye-widget-active');
            global.display.set_cursor(
                it.mode === 'resize' ? Meta.Cursor.SE_RESIZE : Meta.Cursor.MOVE
            );
            this._hoverCursorSet = false;
            this._syncHandleState(it.card);
        }

        if (it.mode === 'move') {
            const [cx, cy] = this._clampPosition(it.origX + dx, it.origY + dy, it.origW, it.origH);
            it.card.actor.set_position(cx, cy);
            return;
        }

        // Boyutlandırma modu
        const area = this._workAreaForRect(it.origX, it.origY, it.origW, it.origH);
        const maxAreaW = area ? Math.max(100, (area.x + area.width - it.origX) / scale) : MAX_PHOTO_WIDTH;
        const maxAreaH = area ? Math.max(100, (area.y + area.height - it.origY) / scale) : MAX_PHOTO_HEIGHT;

        if (['calendar', 'clock', 'timer'].includes(it.card.id)) {
            const deltaLogical = (dx + dy) / 2 / scale;
            const origLogical = it.origW / scale;
            const maxSquare = Math.min(MAX_CARD_SIZE, Math.floor(Math.min(maxAreaW, maxAreaH)));
            const minSquare = Math.min(MIN_CARD_SIZE, maxSquare);
            const newSize = Math.round(clamp(origLogical + deltaLogical, minSquare, maxSquare));
            it.newSize = newSize;
            if (it.card.id === 'calendar')
                this._applyCalendarSize(newSize);
            else if (it.card.id === 'timer')
                this._applyTimerSize(newSize);
            else
                this._applyClockSize(newSize);
        } else if (it.card.id === 'weather') {
            // Oran sabit: genişlik ve yükseklik birlikte değişir
            const aspect = WEATHER_WIDTH / WEATHER_HEIGHT;
            const delta = (dx + dy * aspect) / 2 / scale;
            const maxW = Math.min(MAX_WEATHER_WIDTH, Math.floor(Math.min(maxAreaW, maxAreaH * aspect)));
            const minW = Math.min(MIN_WEATHER_WIDTH, maxW);
            it.newW = Math.round(clamp(it.origW / scale + delta, minW, maxW));
            this._applyWeatherSize(it.newW);
        } else if (it.card.id === 'radio') {
            const aspect = RADIO_WIDTH / RADIO_HEIGHT;
            const delta = (dx + dy * aspect) / 2 / scale;
            const maxW = Math.min(MAX_RADIO_WIDTH, Math.floor(Math.min(maxAreaW, maxAreaH * aspect)));
            const minW = Math.min(MIN_RADIO_WIDTH, maxW);
            it.newW = Math.round(clamp(it.origW / scale + delta, minW, maxW));
            this._applyRadioSize(it.newW);
        } else {
            const origWLogical = it.origW / scale;
            const origHLogical = it.origH / scale;
            const maxW = Math.min(MAX_PHOTO_WIDTH, Math.floor(maxAreaW));
            const maxH = Math.min(MAX_PHOTO_HEIGHT, Math.floor(maxAreaH));
            const minW = Math.min(MIN_PHOTO_WIDTH, maxW);
            const minH = Math.min(MIN_PHOTO_HEIGHT, maxH);
            const newW = Math.round(clamp(origWLogical + dx / scale, minW, maxW));
            const newH = Math.round(clamp(origHLogical + dy / scale, minH, maxH));
            it.newW = newW;
            it.newH = newH;
            this._applyPhotoSize(newW, newH);
        }
    }

    _releaseInteraction() {
        const it = this._interaction;
        this._interaction = null;

        global.stage.disconnectObject(this);
        if (this._grab) {
            Main.popModal(this._grab);
            this._grab = null;
        }
        if (it) {
            it.card.actor.remove_style_class_name('atolye-widget-active');
            global.display.set_cursor(Meta.Cursor.DEFAULT);
            this._hoverCursorSet = false;
            this._syncHandleState(it.card);
        }
        return it;
    }

    _finishInteraction() {
        const it = this._releaseInteraction();
        if (!it)
            return;

        if (!it.active) {
            if (it.mode === 'move')
                it.card.onClick();
            this._syncHoverCursor();
            return;
        }

        const scale = it.scale;
        this._saving = true;
        try {
            if (it.mode === 'move') {
                const [x, y] = it.card.actor.get_position();
                this._settings.set_int(`widget-${it.card.id}-x`, Math.max(0, Math.round(x / scale)));
                this._settings.set_int(`widget-${it.card.id}-y`, Math.max(0, Math.round(y / scale)));
            } else if (it.card.id === 'calendar' && it.newSize) {
                this._settings.set_int('widget-calendar-size', it.newSize);
            } else if (it.card.id === 'clock' && it.newSize) {
                this._settings.set_int('widget-clock-size', it.newSize);
            } else if (it.card.id === 'timer' && it.newSize) {
                this._settings.set_int('widget-timer-size', it.newSize);
            } else if (it.card.id === 'photo' && it.newW && it.newH) {
                this._settings.set_int('widget-photo-width', it.newW);
                this._settings.set_int('widget-photo-height', it.newH);
            } else if (it.card.id === 'weather' && it.newW) {
                this._settings.set_int('widget-weather-width', it.newW);
            } else if (it.card.id === 'radio' && it.newW) {
                this._settings.set_int('widget-radio-width', it.newW);
            }
        } finally {
            this._saving = false;
        }
        this._syncHoverCursor();
    }

    _cancelInteraction() {
        if (!this._interaction && !this._grab)
            return;
        const it = this._releaseInteraction();
        if (!it || !it.active)
            return;
        if (it.mode === 'move') {
            it.card.actor.set_position(it.origX, it.origY);
        } else {
            this._applySizes();
            this._schedulePosition();
        }
    }

    _buildCalendar() {
        const now = new Date();
        const dateKey = `${now.getFullYear()}-${now.getMonth()}-${now.getDate()}`;
        this._currentDateKey = dateKey;
        this._calendarBody.destroy_all_children();
        this._calHeadLabels = [];
        this._calDayLabels = [];
        this._calTodayLabel = null;

        const monthName = new Intl.DateTimeFormat(undefined, {month: 'long'})
            .format(now).toLocaleUpperCase();
        this._calMonthLabel = new St.Label({
            text: monthName,
            style_class: 'atolye-widget-cal-month',
        });
        this._calendarBody.add_child(this._calMonthLabel);

        // Pazartesi başlangıçlı haftanın günleri
        const weekRow = new St.BoxLayout({style_class: 'atolye-widget-cal-weekdays'});
        this._calWeekRow = weekRow;
        const narrowFmt = new Intl.DateTimeFormat(undefined, {weekday: 'narrow'});
        for (let i = 0; i < 7; i++) {
            const sample = new Date(2024, 0, 1 + i); // 2024-01-01 Pazartesi
            const cls = i >= 5 ? 'atolye-widget-cal-day atolye-widget-cal-weekend'
                : 'atolye-widget-cal-day';
            const headLabel = new St.Label({
                text: narrowFmt.format(sample).toLocaleUpperCase(),
                style_class: `${cls} atolye-widget-cal-head`,
                x_expand: true,
                x_align: Clutter.ActorAlign.CENTER,
                y_align: Clutter.ActorAlign.CENTER,
            });
            this._calHeadLabels.push(headLabel);
            weekRow.add_child(headLabel);
        }
        this._calendarBody.add_child(weekRow);

        const year = now.getFullYear();
        const month = now.getMonth();
        const today = now.getDate();
        const firstDay = (new Date(year, month, 1).getDay() + 6) % 7; // Pzt=0..Paz=6
        const daysInMonth = new Date(year, month + 1, 0).getDate();
        const totalCells = firstDay + daysInMonth;
        const rows = Math.ceil(totalCells / 7);

        const grid = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            style_class: 'atolye-widget-cal-grid',
            y_expand: true,
        });
        for (let r = 0; r < rows; r++) {
            const row = new St.BoxLayout({
                style_class: 'atolye-widget-cal-row',
                y_expand: true,
            });
            for (let c = 0; c < 7; c++) {
                const cell = r * 7 + c;
                const day = cell - firstDay + 1;
                const valid = day >= 1 && day <= daysInMonth;
                const isToday = valid && day === today;
                const isWeekend = c >= 5;
                let cls = 'atolye-widget-cal-day';
                if (isWeekend)
                    cls += ' atolye-widget-cal-weekend';
                if (isToday)
                    cls += ' atolye-widget-cal-today';
                const label = new St.Label({
                    text: valid ? String(day) : '',
                    style_class: cls,
                    x_align: Clutter.ActorAlign.CENTER,
                    y_align: Clutter.ActorAlign.CENTER,
                });
                this._calDayLabels.push(label);
                if (isToday)
                    this._calTodayLabel = label;
                const slot = new St.Bin({
                    child: label,
                    x_expand: true,
                    x_align: Clutter.ActorAlign.CENTER,
                    y_align: Clutter.ActorAlign.CENTER,
                });
                row.add_child(slot);
            }
            grid.add_child(row);
        }
        this._calendarBody.add_child(grid);
    }

    _drawClock(area) {
        const cr = area.get_context();
        const [w, h] = area.get_surface_size();
        if (w <= 0 || h <= 0) {
            cr.$dispose();
            return;
        }
        const sx = w / CARD_SIZE;
        const sy = h / CARD_SIZE;
        cr.save();
        cr.scale(sx, sy);

        const cx = CARD_SIZE / 2;
        const cy = CARD_SIZE / 2;
        const r = CARD_SIZE / 2 - 12;

        // Beyaz saat kadranı
        cr.arc(cx, cy, r, 0, Math.PI * 2);
        cr.setSourceRGBA(1, 1, 1, 0.96);
        cr.fill();

        // İnce kenar gölgesi
        cr.arc(cx, cy, r, 0, Math.PI * 2);
        cr.setSourceRGBA(0, 0, 0, 0.08);
        cr.setLineWidth(1);
        cr.stroke();

        // 60 dakika çizgisi
        for (let i = 0; i < 60; i++) {
            const angle = (i * Math.PI) / 30 - Math.PI / 2;
            const major = i % 5 === 0;
            const inner = r - (major ? 7 : 4.5);
            const outer = r - 2.2;
            cr.moveTo(cx + Math.cos(angle) * inner, cy + Math.sin(angle) * inner);
            cr.lineTo(cx + Math.cos(angle) * outer, cy + Math.sin(angle) * outer);
            cr.setSourceRGBA(0, 0, 0, major ? 0.78 : 0.3);
            cr.setLineWidth(major ? 1.5 : 0.9);
            cr.setLineCap(Cairo.LineCap.ROUND);
            cr.stroke();
        }

        // Rakamlar 1-12
        cr.selectFontFace('Sans', Cairo.FontSlant.NORMAL, Cairo.FontWeight.BOLD);
        cr.setFontSize(13.5);
        cr.setSourceRGBA(0.08, 0.08, 0.1, 1);
        const nr = r - 18.5;
        for (let n = 1; n <= 12; n++) {
            const angle = (n * Math.PI) / 6 - Math.PI / 2;
            const text = String(n);
            const ext = cr.textExtents(text);
            const xBearing = ext.xBearing ?? ext.x_bearing ?? 0;
            const yBearing = ext.yBearing ?? ext.y_bearing ?? 0;
            const tx = cx + Math.cos(angle) * nr - (ext.width / 2 + xBearing);
            const ty = cy + Math.sin(angle) * nr - (ext.height / 2 + yBearing);
            cr.moveTo(tx, ty);
            cr.showText(text);
        }

        const now = new Date();
        const sec = now.getSeconds();
        const min = now.getMinutes() + sec / 60;
        const hr = (now.getHours() % 12) + min / 60;

        // Akrep
        const hAngle = (hr * Math.PI) / 6 - Math.PI / 2;
        cr.setLineCap(Cairo.LineCap.ROUND);
        cr.setSourceRGBA(0.07, 0.07, 0.09, 1);
        cr.setLineWidth(4.4);
        cr.moveTo(cx - Math.cos(hAngle) * 8, cy - Math.sin(hAngle) * 8);
        cr.lineTo(cx + Math.cos(hAngle) * 34, cy + Math.sin(hAngle) * 34);
        cr.stroke();

        // Yelkovan
        const mAngle = (min * Math.PI) / 30 - Math.PI / 2;
        cr.setLineWidth(3.1);
        cr.moveTo(cx - Math.cos(mAngle) * 10, cy - Math.sin(mAngle) * 10);
        cr.lineTo(cx + Math.cos(mAngle) * 52, cy + Math.sin(mAngle) * 52);
        cr.stroke();

        // Turuncu saniye ibresi
        const sAngle = (sec * Math.PI) / 30 - Math.PI / 2;
        cr.setSourceRGBA(1.0, 0.584, 0.0, 1);
        cr.setLineWidth(1.5);
        cr.moveTo(cx - Math.cos(sAngle) * 12, cy - Math.sin(sAngle) * 12);
        cr.lineTo(cx + Math.cos(sAngle) * 57, cy + Math.sin(sAngle) * 57);
        cr.stroke();

        // Merkez pim
        cr.arc(cx, cy, 4, 0, Math.PI * 2);
        cr.setSourceRGBA(0.08, 0.08, 0.1, 1);
        cr.fill();
        cr.arc(cx, cy, 2, 0, Math.PI * 2);
        cr.setSourceRGBA(1.0, 0.584, 0.0, 1);
        cr.fill();

        cr.restore();
        cr.$dispose();
    }

    _updatePhoto() {
        this._photoHost.child?.destroy();
        this._photoInner = null;
        const path = widgetPhotoPath(this._settings.get_string('widget-photo'));
        const photoW = clamp(this._settings.get_int('widget-photo-width'), MIN_PHOTO_WIDTH, MAX_PHOTO_WIDTH);
        const photoH = clamp(this._settings.get_int('widget-photo-height'), MIN_PHOTO_HEIGHT, MAX_PHOTO_HEIGHT);
        const radius = scaledRadius(photoW, photoH);

        if (path) {
            const uri = Gio.File.new_for_path(path).get_uri();
            const bin = new St.Bin({
                x_expand: true,
                y_expand: true,
                style: `background-image: url("${uri}"); background-size: cover; ` +
                    `background-position: center; border-radius: ${radius}px;`,
            });
            this._photoIsCustom = true;
            this._photoInner = bin;
            this._photoHost.set_child(bin);
        } else {
            const area = new St.DrawingArea({
                x_expand: true,
                y_expand: true,
            });
            area.connect('repaint', a => this._drawDefaultPhoto(a));
            this._photoIsCustom = false;
            this._photoInner = area;
            this._photoHost.set_child(area);
        }
    }

    _drawDefaultPhoto(area) {
        const cr = area.get_context();
        const [w, h] = area.get_surface_size();
        if (w <= 0 || h <= 0) {
            cr.$dispose();
            return;
        }
        const scale = this._scaleFactor();
        const logicalW = w / scale;
        const logicalH = h / scale;
        const r = scaledRadius(logicalW, logicalH) * scale;

        cr.save();
        roundedRect(cr, 0, 0, w, h, r);
        cr.clip();

        // Oranı koruyarak "cover" ölçekleme (esnetme olmadan)
        const coverScale = Math.max(w / PHOTO_WIDTH, h / PHOTO_HEIGHT);
        const drawW = PHOTO_WIDTH * coverScale;
        const drawH = PHOTO_HEIGHT * coverScale;
        cr.translate((w - drawW) / 2, (h - drawH) / 2);
        cr.scale(coverScale, coverScale);

        // Gökyüzü
        const sky = new Cairo.LinearGradient(0, 0, 0, PHOTO_HEIGHT * 0.65);
        sky.addColorStopRGBA(0, 0.62, 0.80, 0.90, 1);
        sky.addColorStopRGBA(1, 0.87, 0.93, 0.95, 1);
        cr.setSource(sky);
        cr.rectangle(0, 0, PHOTO_WIDTH, PHOTO_HEIGHT);
        cr.fill();

        // Turkuaz deniz
        const sea = new Cairo.LinearGradient(0, PHOTO_HEIGHT * 0.66, 0, PHOTO_HEIGHT);
        sea.addColorStopRGBA(0, 0.04, 0.45, 0.47, 1);
        sea.addColorStopRGBA(0.55, 0.08, 0.56, 0.53, 1);
        sea.addColorStopRGBA(1, 0.05, 0.38, 0.39, 1);
        cr.setSource(sea);
        cr.rectangle(0, PHOTO_HEIGHT * 0.66, PHOTO_WIDTH, PHOTO_HEIGHT * 0.34);
        cr.fill();

        // Uzak falez
        cr.moveTo(0, 92);
        cr.curveTo(45, 76, 85, 62, 130, 58);
        cr.curveTo(175, 54, 215, 42, 265, 50);
        cr.curveTo(295, 55, 315, 68, PHOTO_WIDTH, 76);
        cr.lineTo(PHOTO_WIDTH, 112);
        cr.lineTo(0, 112);
        cr.closePath();
        const rock = new Cairo.LinearGradient(0, 44, 0, 112);
        rock.addColorStopRGBA(0, 0.68, 0.65, 0.58, 1);
        rock.addColorStopRGBA(0.45, 0.50, 0.48, 0.43, 1);
        rock.addColorStopRGBA(1, 0.28, 0.30, 0.27, 1);
        cr.setSource(rock);
        cr.fill();

        // Kaya katmanları ve gölgeler
        cr.setSourceRGBA(0.18, 0.19, 0.18, 0.32);
        cr.setLineWidth(2);
        cr.moveTo(15, 84);
        cr.curveTo(90, 74, 170, 68, 310, 86);
        cr.stroke();
        cr.moveTo(40, 96);
        cr.curveTo(130, 88, 220, 90, 325, 98);
        cr.stroke();

        // Üstteki çam ağaçları silueti
        const trees = [
            [18, 86, 18], [38, 79, 22], [62, 72, 25], [88, 66, 20],
            [115, 61, 24], [146, 56, 28], [176, 51, 22], [204, 46, 29],
            [236, 47, 24], [268, 52, 22], [295, 61, 18], [316, 70, 15],
        ];
        for (const [tx, ty, th] of trees) {
            cr.moveTo(tx, ty - th);
            cr.lineTo(tx - th * 0.48, ty + 4);
            cr.lineTo(tx + th * 0.48, ty + 4);
            cr.closePath();
            cr.setSourceRGBA(0.12 + (tx % 5) * 0.015, 0.26 + (tx % 4) * 0.02, 0.16, 0.94);
            cr.fill();
        }

        // Deniz mağarası gölgesi
        cr.moveTo(160, 112);
        cr.curveTo(170, 84, 214, 80, 226, 112);
        cr.closePath();
        cr.setSourceRGBA(0.06, 0.13, 0.13, 0.72);
        cr.fill();

        // Su yüzeyinde ince ışık yansımaları
        cr.setSourceRGBA(0.75, 0.95, 0.92, 0.28);
        cr.setLineWidth(1.5);
        for (const [rx, ry, rw] of [[24, 120, 48], [92, 132, 64], [186, 122, 54], [250, 138, 56], [42, 146, 42]]) {
            cr.moveTo(rx, ry);
            cr.lineTo(rx + rw, ry);
            cr.stroke();
        }

        cr.restore();
        cr.$dispose();
    }

    _openPhoto() {
        const path = widgetPhotoPath(this._settings.get_string('widget-photo'));
        const uri = path
            ? Gio.File.new_for_path(path).get_uri()
            : GLib.filename_to_uri(
                GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_PICTURES) || GLib.get_home_dir(),
                null);
        try {
            Gio.AppInfo.launch_default_for_uri(uri, global.create_app_launch_context(0, -1));
        } catch (e) {
            Main.notifyError('Fotoğraf açılamadı', e.message);
        }
    }

    _radioWidth() {
        return clamp(this._settings.get_int('widget-radio-width'), MIN_RADIO_WIDTH, MAX_RADIO_WIDTH);
    }

    _applyRadioSize(logicalW) {
        const scale = this._scaleFactor();
        const logicalH = radioHeight(logicalW);
        const ratio = logicalW / RADIO_WIDTH;
        this._radio.set_size(Math.round(logicalW * scale), Math.round(logicalH * scale));
        this._radio.set_style(
            `border-radius: ${scaledRadius(logicalW, logicalH)}px; ` +
            `padding: ${Math.round(14 * ratio)}px ${Math.round(16 * ratio)}px ${Math.round(12 * ratio)}px;`);
        this._radioCard.setRatio(ratio);
    }

    // Her istasyonun kendi zemin rengi vardır
    _setRadioTone(index) {
        this._radioTone = index;
        for (let i = 0; i < RADIO_TONES; i++)
            this._radio?.remove_style_class_name(`atolye-widget-radio-tone-${i}`);
        this._radio?.add_style_class_name(`atolye-widget-radio-tone-${index % RADIO_TONES}`);
    }

    _weatherWidth() {
        return clamp(this._settings.get_int('widget-weather-width'), MIN_WEATHER_WIDTH, MAX_WEATHER_WIDTH);
    }

    _applyWeatherSize(logicalW) {
        const scale = this._scaleFactor();
        const logicalH = weatherHeight(logicalW);
        const ratio = logicalW / WEATHER_WIDTH;
        this._weather.set_size(Math.round(logicalW * scale), Math.round(logicalH * scale));
        this._weather.set_style(
            `border-radius: ${scaledRadius(logicalW, logicalH)}px; ` +
            `padding: ${Math.round(13 * ratio)}px ${Math.round(16 * ratio)}px;`);
        for (const [actor, style] of this._weatherStyles)
            actor.set_style(style(ratio));
        for (const [icon, size] of this._weatherIcons)
            icon.icon_size = Math.round(size * ratio);
    }

    _weatherLabel(text, styleClass, fontSize, params = {}) {
        const label = new St.Label({text, style_class: styleClass, ...params});
        this._weatherStyles.push([label, r => `font-size: ${(fontSize * r).toFixed(1)}px;`]);
        return label;
    }

    _buildWeather() {
        this._weatherBody.destroy_all_children();
        this._weatherStyles = [];
        this._weatherIcons = [];

        const data = this._weatherData;
        if (data)
            this._fillWeather(data);
        else
            this._fillWeatherMessage();
        this._applyWeatherSize(this._interaction?.card.id === 'weather' && this._interaction.newW
            ? this._interaction.newW : this._weatherWidth());
    }

    _weatherIcon(name, size, params = {}) {
        const icon = new St.Icon({
            gicon: new Gio.FileIcon({file: WEATHER_ICONS.get_child(`atolye-weather-${name}.svg`)}),
            ...params,
        });
        this._weatherIcons.push([icon, size]);
        return icon;
    }

    _fillWeatherMessage() {
        const hasCode = this._settings.get_string('weather-postal-code').trim() !== '';
        const text = !hasCode ? 'Posta kodunu girmek için tıklayın'
            : this._weatherError || 'Yükleniyor…';
        const box = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            x_expand: true,
            y_expand: true,
            y_align: Clutter.ActorAlign.CENTER,
        });
        const centered = {x_align: Clutter.ActorAlign.CENTER};
        box.add_child(this._weatherIcon('sun-cloud', 52, centered));
        box.add_child(this._weatherLabel(text, 'atolye-widget-weather-text', 12, centered));
        this._weatherBody.add_child(box);
    }

    _fillWeather(data) {
        const body = new St.BoxLayout({x_expand: true, y_expand: true});
        this._weatherStyles.push([body, r => `spacing: ${Math.round(14 * r)}px;`]);
        body.add_child(this._weatherNow(data));
        body.add_child(this._weatherDays(data));
        this._weatherBody.add_child(body);
    }

    /** Sol taraf: büyük simge, sıcaklık, açıklama ve yer */
    _weatherNow(data) {
        const now = describe(data.code, data.isDay);
        const left = new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL, y_expand: true});
        this._weatherStyles.push([left, r => `width: ${Math.round(118 * r)}px;`]);
        // Yan yana dururlar: açıklama üç satıra çıkınca simge yukarıda yer kaplayıp şehri karttan taşırmaz
        const top = new St.BoxLayout({x_expand: true, y_expand: true});
        top.add_child(this._weatherLabel(
            `${Math.round(data.temperature)}°`, 'atolye-widget-weather-now', 25,
            {x_expand: true, y_expand: true, y_align: Clutter.ActorAlign.END}));
        top.add_child(this._weatherIcon(now.icon, 50, {y_align: Clutter.ActorAlign.START}));
        left.add_child(top);

        const updated = new Date(this._weatherTime)
            .toLocaleTimeString('tr', {hour: '2-digit', minute: '2-digit'});
        const text = this._weatherLabel(
            this._weatherError ? `${now.text} · ${updated} verisi` : data.outlook ?? now.text,
            'atolye-widget-weather-text', 11.5);
        text.clutter_text.line_wrap = true;
        text.clutter_text.ellipsize = Pango.EllipsizeMode.NONE;
        left.add_child(text);

        const place = new St.BoxLayout({style_class: 'atolye-widget-weather-place'});
        this._weatherStyles.push([place,
            r => `spacing: ${Math.round(3 * r)}px; margin-top: ${Math.round(3 * r)}px;`]);
        place.add_child(this._weatherIcon('pin-symbolic', 11, {y_align: Clutter.ActorAlign.CENTER}));
        place.add_child(this._weatherLabel(this._weatherPlace.name, '', 11));
        left.add_child(place);
        return left;
    }

    /** Sağ taraf: her gün bir satır; gündüz ve gece simgesi, en yüksek ve en düşük sıcaklık */
    _weatherDays(data) {
        const days = data.days.slice(0, Number(this._settings.get_string('weather-days')));
        const list = new St.BoxLayout({
            orientation: Clutter.Orientation.VERTICAL,
            x_expand: true,
            y_expand: true,
        });
        const middle = {y_align: Clutter.ActorAlign.CENTER};
        const fontSize = days.length > 4 ? 11 : 12.5;
        const iconSize = days.length > 4 ? 17 : 23;
        const weekday = new Intl.DateTimeFormat('tr', {weekday: 'short'});
        days.forEach((day, i) => {
            const [y, m, d] = day.date.split('-').map(Number);
            const name = weekday.format(new Date(y, m - 1, d));
            const sky = describe(day.code);
            const night = describe(day.nightCode, false);
            if (i > 0)
                list.add_child(new St.Widget({style_class: 'atolye-widget-weather-line', x_expand: true}));
            const row = new St.BoxLayout({
                x_expand: true,
                y_expand: true,
                accessible_name: `${name}: ${sky.text}, gece ${night.text}`,
            });
            row.add_child(this._weatherLabel(
                name, 'atolye-widget-weather-day', fontSize, {...middle, x_expand: true}));
            const icons = new St.BoxLayout(middle);
            this._weatherStyles.push([icons, r => `spacing: ${Math.round(5 * r)}px;`]);
            icons.add_child(this._weatherIcon(sky.icon, iconSize));
            icons.add_child(this._weatherIcon(night.icon, iconSize));
            row.add_child(icons);
            for (const [value, width] of [[day.max, 40], [day.min, 30]]) {
                const label = new St.Label({
                    text: `${Math.round(value)}°`, style_class: 'atolye-widget-weather-temp', ...middle,
                });
                this._weatherStyles.push([label, r =>
                    `font-size: ${(fontSize * r).toFixed(1)}px; width: ${Math.round(width * r)}px;`]);
                row.add_child(label);
            }
            list.add_child(row);
        });
        return list;
    }

    _weatherIsStale() {
        return !this._weatherData || this._weatherError !== '' ||
            Date.now() - this._weatherTime >= WEATHER_REFRESH * 1000;
    }

    _onWeatherPlaceChanged() {
        this._stopWeather();
        this._weatherPlace = null;
        this._weatherData = null;
        this._weatherError = '';
        this._buildWeather();
        this._queueWeather();
    }

    _queueWeather() {
        if (this._weatherSettleId)
            GLib.source_remove(this._weatherSettleId);
        this._weatherSettleId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, WEATHER_SETTLE, () => {
            this._weatherSettleId = 0;
            this._stopWeather();
            this._syncTimers();
            return GLib.SOURCE_REMOVE;
        });
    }

    _stopWeather() {
        this._weatherCancellable?.cancel();
        this._weatherCancellable = null;
        if (this._weatherTimer)
            GLib.source_remove(this._weatherTimer);
        this._weatherTimer = 0;
        if (this._weatherSettleId)
            GLib.source_remove(this._weatherSettleId);
        this._weatherSettleId = 0;
    }

    _scheduleWeather(seconds) {
        this._weatherTimer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, seconds, () => {
            this._weatherTimer = 0;
            this._refreshWeather();
            return GLib.SOURCE_REMOVE;
        });
    }

    async _refreshWeather() {
        const cancellable = new Gio.Cancellable();
        this._weatherCancellable = cancellable;
        let retry = WEATHER_REFRESH;
        try {
            const place = this._weatherPlace ?? await this._weatherClient.locate(
                this._settings.get_string('weather-country'),
                this._settings.get_string('weather-postal-code'), cancellable);
            const data = await this._weatherClient.forecast(place, cancellable);
            if (cancellable.is_cancelled())
                return;
            this._weatherPlace = place;
            this._weatherData = data;
            this._weatherTime = Date.now();
            this._weatherError = '';
        } catch (e) {
            if (cancellable.is_cancelled() || isCancelled(e))
                return;
            if (!(e instanceof WeatherError))
                console.warn(`Atölye hava durumu: ${e.message}`);
            this._weatherError = e instanceof WeatherError ? e.message : 'Hava durumu alınamadı';
            retry = WEATHER_RETRY;
        }
        this._weatherCancellable = null;
        this._scheduleWeather(retry);
        this._buildWeather();
    }

    _openWeather() {
        if (this._weatherData && Shell.AppSystem.get_default().lookup_app('org.gnome.Weather.desktop'))
            openDesktopApp('org.gnome.Weather.desktop');
        else
            openWidgetSettings();
    }

    destroy() {
        if (this._destroyed)
            return;
        this._destroyed = true;
        this._unwatchTimer();
        this._timer.setCardRect(null);
        global.disconnectObject(this);
        this._cancelInteraction();
        this._stopWeather();
        this._weatherClient.destroy();
        Gio.NetworkMonitor.get_default().disconnectObject(this);
        if (this._hoverCursorSet) {
            global.display.set_cursor(Meta.Cursor.DEFAULT);
            this._hoverCursorSet = false;
        }
        if (this._clockTimer) {
            GLib.source_remove(this._clockTimer);
            this._clockTimer = 0;
        }
        if (this._midnightTimer) {
            GLib.source_remove(this._midnightTimer);
            this._midnightTimer = 0;
        }
        if (this._repositionId) {
            GLib.source_remove(this._repositionId);
            this._repositionId = 0;
        }
        Main.layoutManager.disconnectObject(this);
        global.display.disconnectObject(this);
        Main.sessionMode.disconnectObject(this);
        Main.overview.disconnectObject(this);
        this._settings.disconnectObject(this);
        this._calendar.destroy();
        this._clock.destroy();
        this._photo.destroy();
        this._weather.destroy();
        this._radioCard.destroy();
        this._radio.destroy();
        this._timerActor.destroy();
    }
}
