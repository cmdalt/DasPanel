// SPDX-License-Identifier: GPL-3.0-or-later
// Üç parmakla kaydırma, imlecin altındaki pencereyi taşır. GNOME'un kendi hareketleri
// üç ve daha çok parmağı kabul eder; üç parmak burada tutulduğu için dört parmakla sürer.
//
// Taşımayı mutter'ın kendi sürükleme işlemi yapar. Böylece kenara döşeme, büyütülmüş
// pencereyi koparma ve Esc ile vazgeçme başlık çubuğundan sürüklemedeki gibi çalışır.

import Clutter from 'gi://Clutter';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const FINGERS = 3;
// Dört parmak yüzeye aynı anda değmeyince kısa süre üç parmak görünür. GNOME'un kendi eşiği.
const THRESHOLD = 16;
// Sürüklemeyi bitiren tuş. Bırakma olayı uygulamaya ulaşabilir, bu yüzden kullanılmayan bir tuş.
const END_BUTTON = 12;  // BTN_TASK

export class WindowSwipe {
    constructor() {
        this._reset();
        this._drag = null;
        this._pointer = Clutter.get_default_backend().get_default_seat()
            .create_virtual_device(Clutter.InputDeviceType.POINTER_DEVICE);
        global.display.connectObject('grab-op-end', () => {
            this._drag = null;
        }, this);
    }

    destroy() {
        this._finish();
        global.display.disconnectObject(this);
        this._pointer = null;
    }

    _reset() {
        this._tracking = false;
        this._started = false;
        this._x = 0;
        this._y = 0;
    }

    handleEvent(event) {
        if (event.type() !== Clutter.EventType.TOUCHPAD_SWIPE ||
            event.get_touchpad_gesture_finger_count() !== FINGERS)
            return Clutter.EVENT_PROPAGATE;

        switch (event.get_gesture_phase()) {
        case Clutter.TouchpadGesturePhase.BEGIN:
            this._finish();
            this._reset();
            // Etkinlikler görünümünde ve kilit ekranında taşınacak pencere yoktur;
            // GNOME'un hareketleri orada üç parmakla da çalışmaya devam eder.
            this._tracking = Main.actionMode === Shell.ActionMode.NORMAL;
            break;
        case Clutter.TouchpadGesturePhase.UPDATE:
            if (this._tracking)
                this._update(event);
            break;
        default:
            if (!this._tracking)
                return Clutter.EVENT_PROPAGATE;
            this._finish();
            this._reset();
            return Clutter.EVENT_STOP;
        }
        return this._tracking ? Clutter.EVENT_STOP : Clutter.EVENT_PROPAGATE;
    }

    _update(event) {
        if (!this._started) {
            const [rawX, rawY] = event.get_gesture_motion_delta_unaccelerated();
            this._x += rawX;
            this._y += rawY;
            if (Math.hypot(this._x, this._y) < THRESHOLD)
                return;
            // Taşınabilir pencere yoksa ya da Esc'ye basıldıysa hareketin kalanı yok sayılır.
            this._started = true;
            this._begin(event);
        }
        if (this._drag) {
            const [dx, dy] = event.get_gesture_motion_delta();
            this._pointer.notify_relative_motion(event.get_time() * 1000, dx, dy);
        }
    }

    _begin(event) {
        const window = this._windowAtPointer();
        if (!window?.allows_move() || global.display.is_grabbed())
            return;
        const pointer = Clutter.get_default_backend().get_default_seat().get_pointer();
        if (window.begin_grab_op(Meta.GrabOp.MOVING, pointer, null, event.get_time(), null))
            this._drag = window;
    }

    _windowAtPointer() {
        const [x, y] = global.get_pointer();
        let actor = global.stage.get_actor_at_pos(Clutter.PickMode.REACTIVE, x, y);
        while (actor && !(actor instanceof Meta.WindowActor))
            actor = actor.get_parent();
        return actor?.meta_window ?? null;
    }

    _finish() {
        if (!this._drag)
            return;
        // Sürüklemenin dışarıdan bitirilmesi için bir yöntem yok; mutter onu tuşa basılınca bırakır.
        const now = Clutter.CURRENT_TIME;
        this._pointer.notify_button(now, END_BUTTON, Clutter.ButtonState.PRESSED);
        this._pointer.notify_button(now, END_BUTTON, Clutter.ButtonState.RELEASED);
        this._drag = null;
    }
}

export default class AtolyeGestures extends Extension {
    enable() {
        this._swipe = new WindowSwipe();
        // Süzgeç, sürükleme sırasında da ve GNOME'un hareketlerinden önce çağrılır.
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
