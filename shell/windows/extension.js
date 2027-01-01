// SPDX-License-Identifier: GPL-3.0-or-later
// Her uygulamanın penceresini son bırakıldığı yerde ve boyutta açar. Wayland'da
// uygulamalar kendi yerlerini bilemez, bu yüzden kaydı GNOME Shell tutar.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

import {cascade, fitRect, readPlaces, sameRect} from './geometry.js';

const SAVE_DELAY = 1000; // ms; sürükleme boyunca her adımda diske yazılmasın
// Yeni pencere yerine oturana kadar (ms) geçici yer ve boyutlar kaydedilmez.
const SETTLE_TIME = 1000;

function toRect({x, y, width, height}) {
    return {x, y, width, height};
}

function isMaximized(window) {
    return window.get_maximized() === Meta.MaximizeFlags.BOTH;
}

// Boyutu sabit pencereler (açılış ve giriş ekranları) ana pencerenin kaydını bozmasın.
function placeKey(window) {
    const name = window.get_wm_class();
    if (!name || window.window_type !== Meta.WindowType.NORMAL || window.get_transient_for())
        return null;
    return window.resizeable ? name : `${name}|sabit`;
}

function workAreas() {
    const primary = Main.layoutManager.primaryIndex;
    return Main.layoutManager.monitors
        .map(monitor => monitor.index)
        .sort((a, b) => (b === primary) - (a === primary))
        .map(index => toRect(Main.layoutManager.getWorkAreaForMonitor(index)));
}

export default class AtolyeWindows extends Extension {
    enable() {
        this._file = Gio.File.new_for_path(
            GLib.build_filenamev([GLib.get_user_state_dir(), 'atolye', 'windows.json']));
        this._places = this._load();
        this._windows = new Map();

        // Pencerenin boyutu ve kimliği ancak ilk kez gösterilirken bellidir.
        global.window_manager.connectObject('map', (_wm, actor) => {
            const window = actor.meta_window;
            if (this._windows.has(window))
                return;
            const entry = this._track(window);
            if (entry)
                this._restore(window, entry);
        }, this);
        for (const actor of global.get_window_actors())
            this._track(actor.meta_window);
    }

    disable() {
        global.window_manager.disconnectObject(this);
        for (const [window, entry] of this._windows) {
            window.disconnectObject(this);
            this._stopSettling(entry);
        }
        this._windows = null;
        if (this._saveId) {
            GLib.source_remove(this._saveId);
            this._saveId = 0;
            this._save();
        }
        this._places = null;
        this._file = null;
    }

    _track(window) {
        const key = placeKey(window);
        if (!key)
            return null;
        // skip: kaydırılarak açılan pencerenin yeri; kullanıcı değiştirmedikçe kaydedilmez
        // normal: ekranı kaplayan pencerenin küçültülünce alacağı yer
        const entry = {key, skip: null, normal: null, settleId: 0};
        this._windows.set(window, entry);
        const changed = () => this._changed(window, entry);
        window.connectObject(
            'position-changed', changed,
            'size-changed', changed,
            'notify::maximized-horizontally', changed,
            'notify::maximized-vertically', changed,
            'unmanaging', () => {
                window.disconnectObject(this);
                this._remember(window, entry);
                this._stopSettling(entry);
                this._windows.delete(window);
            }, this);
        return entry;
    }

    _restore(window, entry) {
        const place = this._places.get(entry.key);
        if (!place || window.is_fullscreen())
            return;

        const others = [...this._windows.keys()].filter(other =>
            other !== window && this._windows.get(other).key === entry.key);
        const saved = fitRect(toRect(place), workAreas());
        const rect = cascade(saved, others.map(other => other.get_frame_rect()));
        const shifted = !sameRect(rect, toRect(place));
        entry.settleId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, SETTLE_TIME, () => {
            entry.settleId = 0;
            if (shifted)
                entry.skip = toRect(window.get_frame_rect());
            this._remember(window, entry);
            return GLib.SOURCE_REMOVE;
        });

        if (place.maximized) {
            // Kendiliğinden kaplamış açılan pencere taşınırsa ekranı doldurmaz.
            if (isMaximized(window)) {
                entry.normal = rect;
                return;
            }
            window.move_frame(true, rect.x, rect.y);
            // Bazı GTK uygulamaları ilk kareden önce gelen kaplama isteğini uygulamaz.
            window.get_compositor_private().connectObject('first-frame', () => {
                if (this._windows?.get(window) !== entry)
                    return;
                entry.normal = rect;
                window.maximize(Meta.MaximizeFlags.BOTH);
            }, this);
            return;
        }
        if (window.get_maximized())
            window.unmaximize(Meta.MaximizeFlags.BOTH);
        this._place(window, rect);
    }

    _stopSettling(entry) {
        if (entry.settleId)
            GLib.source_remove(entry.settleId);
        entry.settleId = 0;
    }

    // Boyut uygulamanın yanıtını bekler, yer beklemez. Pencere önce taşınır ki
    // başka yerde görünüp sıçramasın.
    _place(window, rect) {
        window.move_frame(true, rect.x, rect.y);
        if (window.resizeable)
            window.move_resize_frame(true, rect.x, rect.y, rect.width, rect.height);
    }

    _changed(window, entry) {
        if (entry.normal && !window.get_maximized() && !window.is_fullscreen()) {
            const rect = entry.normal;
            entry.normal = null;
            // Başlıktan sürüklenerek küçültülen pencere imlecin altında kalır.
            // Küçültme sürerken verilen boyutu GNOME ezer; bitmesi beklenir.
            if (!global.display.is_grabbed()) {
                global.compositor.get_laters().add(Meta.LaterType.BEFORE_REDRAW, () => {
                    if (this._windows?.get(window) === entry && !window.get_maximized())
                        this._place(window, rect);
                    return GLib.SOURCE_REMOVE;
                });
            }
        }
        this._remember(window, entry);
    }

    _remember(window, entry) {
        // Simge durumundaki pencerenin yeri değişmez; tam ekran geçici sayılır.
        if (entry.settleId || window.is_fullscreen())
            return;
        const old = this._places.get(entry.key);
        const maximized = isMaximized(window);
        const rect = toRect(window.get_frame_rect());
        if (!rect.width || !rect.height)
            return;
        if (entry.skip && sameRect(entry.skip, rect))
            return;
        // Ekranı kaplayan pencerenin asıl boyutu korunur.
        const place = {...maximized && old ? toRect(old) : rect, maximized};
        if (old && sameRect(old, place) && !!old.maximized === maximized)
            return;
        this._places.set(entry.key, place);
        this._saveId ||= GLib.timeout_add(GLib.PRIORITY_DEFAULT, SAVE_DELAY, () => {
            this._saveId = 0;
            this._save();
            return GLib.SOURCE_REMOVE;
        });
    }

    _load() {
        try {
            const [, bytes] = this._file.load_contents(null);
            return readPlaces(new TextDecoder().decode(bytes));
        } catch (e) {
            if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
                logError(e, this.uuid);
            return new Map();
        }
    }

    _save() {
        try {
            GLib.mkdir_with_parents(this._file.get_parent().get_path(), 0o700);
            const text = JSON.stringify(Object.fromEntries(this._places), null, 1);
            this._file.replace_contents(new TextEncoder().encode(text), null, false,
                Gio.FileCreateFlags.PRIVATE, null);
        } catch (e) {
            logError(e, this.uuid);
        }
    }
}
