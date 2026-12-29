// SPDX-License-Identifier: GPL-3.0-or-later
// Süre dolunca Timer kartı bulunduğu yerden büyüyüp ekranı kaplar; kapatılınca yerine döner.

import Clutter from 'gi://Clutter';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';

import {TimerCard} from './timer-card.js';

const OPEN_MS = 650;
const CLOSE_MS = 380;
const BUTTONS_MS = 250;
const DIAL_SHARE = 0.62;    // kadranın ekranın kısa kenarına oranı
const SHADE_OPACITY = 200;  // diğer ekranların karartması

export class TimerAlarm {
    constructor({snoozeMinutes, snooze, stop, opacity = () => 1}) {
        this._snoozeMinutes = snoozeMinutes;
        this._snooze = snooze;
        this._stop = stop;
        this._opacity = opacity;
        this._root = null;
        this._grab = null;
        this._open = false;
    }

    sync() {
        this._card?.sync();
    }

    // origin: büyümenin başladığı dikdörtgen {x, y, width, height}; snapshot: gösterilecek süre.
    show(snapshot, origin) {
        if (this._open || !Main.layoutManager.primaryMonitor)
            return;
        this.destroy();
        this._open = true;
        this._origin = origin;
        this._build(snapshot);
        this._place();
        Main.layoutManager.connectObject('monitors-changed', () => {
            if (Main.layoutManager.primaryMonitor)
                this._place();
        }, this);
        this._grab = Main.pushModal(this._root);

        const mode = Clutter.AnimationMode.EASE_OUT_CUBIC;
        const still = {scale_x: 1, scale_y: 1, translation_x: 0, translation_y: 0};
        this._collapse((actor, target) => actor.set(target));
        this._back.ease({...still, opacity: 255, duration: OPEN_MS, mode});
        this._dial.ease({...still, duration: OPEN_MS, mode});
        this._shade.ease({opacity: SHADE_OPACITY, duration: OPEN_MS, mode});
        this._buttons.ease({opacity: 255, delay: OPEN_MS - 150, duration: BUTTONS_MS, mode});
    }

    hide() {
        if (!this._open)
            return;
        this._open = false;
        this._release();
        const root = this._root;
        root.reactive = false;
        this._buttons.hide();
        const options = {duration: CLOSE_MS, mode: Clutter.AnimationMode.EASE_IN_OUT_CUBIC};
        this._collapse((actor, target) => actor.ease({...target, ...options}));
        root.ease({
            opacity: 0,
            delay: CLOSE_MS - 120,
            duration: 120,
            onComplete: () => {
                if (this._root === root)
                    this.destroy();
            },
        });
    }

    destroy() {
        this._open = false;
        this._release();
        this._root?.destroy();
        this._root = null;
    }

    _release() {
        Main.layoutManager.disconnectObject(this);
        if (this._grab)
            Main.popModal(this._grab);
        this._grab = null;
    }

    _build(snapshot) {
        this._root = new St.Widget({
            reactive: true,
            accessible_name: 'Timer: Mola zamanı!',
        });
        // Yazarken süre dolarsa basılan tuş alarmı kapatmasın: odak düğmelerde başlamaz.
        this._root.connect('key-press-event', (_actor, event) => {
            if (event.get_key_symbol() !== Clutter.KEY_Escape) {
                return global.focus_manager.navigate_from_event(event)
                    ? Clutter.EVENT_STOP : Clutter.EVENT_PROPAGATE;
            }
            this._stop();
            return Clutter.EVENT_STOP;
        });
        this._shade = new St.Widget({style: 'background-color: #000000;', opacity: 0});
        this._back = new St.Widget({style_class: 'atolye-timer-alarm-back'});
        this._card = new TimerCard(() => snapshot, this._opacity);
        this._dial = new St.Widget({layout_manager: new Clutter.BinLayout()});
        this._dial.set_pivot_point(0.5, 0.5);
        this._dial.add_child(this._card.actor);

        this._buttons = new St.BoxLayout({style_class: 'atolye-timer-alarm-buttons', opacity: 0});
        const button = (label, styleClass, activate) => {
            const actor = new St.Button({
                label,
                style_class: `atolye-timer-button ${styleClass}`,
                can_focus: true,
            });
            actor.connect('clicked', activate);
            this._buttons.add_child(actor);
        };
        button(`+${this._snoozeMinutes()} dk Ertele`, '', () => this._snooze());
        button('Alarmı Kapat', 'atolye-timer-primary', () => this._stop());

        for (const child of [this._shade, this._back, this._dial, this._buttons])
            this._root.add_child(child);
        // Panellerin üstünde, oturum kapatma gibi iletişim kutularının altında durur.
        const {uiGroup, modalDialogGroup} = Main.layoutManager;
        uiGroup.insert_child_below(this._root, modalDialogGroup);
        global.focus_manager.add_group(this._root);
    }

    // Açık hâlin yerleşimi
    _place() {
        const {x, y, width, height} = this._origin;
        const cx = x + width / 2, cy = y + height / 2;
        const {monitors, primaryMonitor} = Main.layoutManager;
        const monitor = monitors.find(m => cx >= m.x && cx < m.x + m.width &&
            cy >= m.y && cy < m.y + m.height) ?? primaryMonitor;

        for (const actor of [this._root, this._shade]) {
            actor.set_position(0, 0);
            actor.set_size(global.stage.width, global.stage.height);
        }
        this._back.set_position(monitor.x, monitor.y);
        this._back.set_size(monitor.width, monitor.height);

        const size = Math.round(Math.min(monitor.width, monitor.height) * DIAL_SHARE);
        const [, , buttonsW, buttonsH] = this._buttons.get_preferred_size();
        const gap = Math.round(size * 0.05);
        const top = Math.round(monitor.y + (monitor.height - size - gap - buttonsH) / 2);
        this._dial.set_position(Math.round(monitor.x + (monitor.width - size) / 2), top);
        this._dial.set_size(size, size);
        this._card.setSize(size / St.ThemeContext.get_for_stage(global.stage).scale_factor);
        this._buttons.set_position(
            Math.round(monitor.x + (monitor.width - buttonsW) / 2), top + size + gap);
    }

    // Zemini ve kadranı kartın yerine küçültür. Yalnızca ölçek değişir; içerik her karede çizilmez.
    _collapse(apply) {
        const {x, y, width, height} = this._origin;
        apply(this._back, {
            scale_x: width / this._back.width,
            scale_y: height / this._back.height,
            translation_x: x - this._back.x,
            translation_y: y - this._back.y,
            opacity: 0,
        });
        const size = this._dial.width;
        const scale = Math.min(width, height) / size;
        apply(this._dial, {
            scale_x: scale,
            scale_y: scale,
            translation_x: x + width / 2 - (this._dial.x + size / 2),
            translation_y: y + height / 2 - (this._dial.y + size / 2),
        });
        apply(this._shade, {opacity: 0});
    }
}
