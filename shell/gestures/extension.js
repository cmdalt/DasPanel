// SPDX-License-Identifier: GPL-3.0-or-later
// Üç parmakla kaydırma, sol tuşu basılı tutup sürüklemek gibi çalışır: başlık çubuğunda
// pencereyi taşır, metnin üstünde metni seçer. GNOME'un kendi hareketleri üç ve daha çok
// parmağı kabul eder; üç parmak burada tutulduğu için dört parmakla sürer.

import Clutter from 'gi://Clutter';
import Shell from 'gi://Shell';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const FINGERS = 3;
// Dört parmak yüzeye aynı anda değmeyince kısa süre üç parmak görünür. Tuşa boşuna
// basılmasın diye bu uzaklık ya da süre (ms) dolana kadar beklenir. Yalnızca uzaklığa
// bakmak yavaş başlayan harekette göze batan bir duraklama yapar.
const THRESHOLD = 16;
const MAX_WAIT = 40;
// Beklerken biriken yolun her adımda eklenen payı. Hepsi birden eklenirse imleç sıçrar.
const CATCH_UP = 0.3;

class DragSwipe {
    constructor() {
        this._pressed = false;
        this._reset();
        this._pointer = Clutter.get_default_backend().get_default_seat()
            .create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
    }

    destroy() {
        this._release();
        this._pointer = null;
    }

    _reset() {
        this._tracking = false;
        this._distance = [0, 0];
        this._pending = [0, 0];
    }

    handleEvent(event) {
        if (event.type() !== Clutter.EventType.TOUCHPAD_SWIPE ||
            event.get_touchpad_gesture_finger_count() !== FINGERS)
            return Clutter.EVENT_PROPAGATE;

        const phase = event.get_gesture_phase();
        if (phase === Clutter.TouchpadGesturePhase.BEGIN) {
            this._release();
            this._reset();
            this._startTime = event.get_time();
            // Etkinlikler görünümünde ve kilit ekranında GNOME'un hareketleri
            // üç parmakla da çalışmaya devam eder.
            this._tracking = Main.actionMode === Shell.ActionMode.NORMAL;
        }
        if (!this._tracking)
            return Clutter.EVENT_PROPAGATE;

        if (phase === Clutter.TouchpadGesturePhase.UPDATE) {
            this._update(event);
        } else if (phase !== Clutter.TouchpadGesturePhase.BEGIN) {
            this._release();
            this._reset();
        }
        return Clutter.EVENT_STOP;
    }

    _update(event) {
        const time = event.get_time() * 1000;
        const [dx, dy] = event.get_gesture_motion_delta();
        if (!this._pressed) {
            const [rawX, rawY] = event.get_gesture_motion_delta_unaccelerated();
            this._distance[0] += rawX;
            this._distance[1] += rawY;
            if (Math.hypot(...this._distance) < THRESHOLD &&
                event.get_time() - this._startTime < MAX_WAIT) {
                this._pending[0] += dx;
                this._pending[1] += dy;
                return;
            }
            // Tuşa hareketin başladığı yerde basılır, beklerken biriken yol sonra eklenir.
            this._pressed = true;
            this._pointer.notify_button(time, Clutter.BUTTON_PRIMARY, Clutter.ButtonState.PRESSED);
        }
        const [x, y] = this._pending.map(value => value * CATCH_UP);
        this._pending[0] -= x;
        this._pending[1] -= y;
        this._pointer.notify_relative_motion(time, dx + x, dy + y);
    }

    _release() {
        if (!this._pressed)
            return;
        this._pressed = false;
        // Çok kısa harekette biriken yolun kalanı burada tamamlanır.
        this._pointer.notify_relative_motion(Clutter.CURRENT_TIME, ...this._pending);
        this._pointer.notify_button(Clutter.CURRENT_TIME,
            Clutter.BUTTON_PRIMARY, Clutter.ButtonState.RELEASED);
    }
}

export default class AtolyeGestures extends Extension {
    enable() {
        this._swipe = new DragSwipe();
        // Süzgeç, pencere taşınırken de ve GNOME'un hareketlerinden önce çağrılır.
        this._filterId = Clutter.Event.add_filter(null,
            event => this._swipe.handleEvent(event));
    }

    disable() {
        Clutter.Event.remove_filter(this._filterId);
        this._filterId = 0;
        this._swipe.destroy();
        this._swipe = null;
    }
}
