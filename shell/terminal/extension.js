// SPDX-License-Identifier: GPL-3.0-or-later
// Terminal pencerelerine harici eklenti gerektirmeden şeffaflık ve arka plan
// bulanıklığı (blur) uygular. Opaklık doğrudan yüzey çocuklarına verilir;
// böylece GNOME Shell pencere animasyonları ve arka plan bulanıklığı bozulmaz.

import Clutter from 'gi://Clutter';
import Meta from 'gi://Meta';
import Shell from 'gi://Shell';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const BLUR_ACTOR_NAME = 'atolye-terminal-blur';
const BLUR_EFFECT_NAME = 'atolye-blur';

const TERMINAL_IDS = new Set([
    'gnome-terminal',
    'gnome-terminal-server',
    'org.gnome.terminal',
    'kgx',
    'org.gnome.console',
    'ptyxis',
    'org.gnome.ptyxis',
    'app.devsuite.ptyxis',
    'tilix',
    'com.gexperts.tilix',
    'alacritty',
    'kitty',
    'wezterm',
    'org.wezfurlong.wezterm',
    'konsole',
    'org.kde.konsole',
    'foot',
    'footclient',
    'terminator',
    'xfce4-terminal',
    'blackbox',
    'com.raggesilver.blackbox',
    'ghostty',
    'com.mitchellh.ghostty',
    'mate-terminal',
    'lxterminal',
    'qterminal',
    'sakura',
    'terminology',
    'guake',
    'tilda',
    'rio',
    'warp',
    'dev.warp.warp',
    'xterm',
    'uxterm',
    'urxvt',
    'st',
    'st-256color',
]);

function isTerminalWindow(metaWindow) {
    if (!metaWindow || metaWindow.window_type !== Meta.WindowType.NORMAL)
        return false;

    const candidates = [
        metaWindow.get_wm_class?.(),
        metaWindow.get_wm_class_instance?.(),
        metaWindow.get_gtk_application_id?.(),
    ];

    for (const raw of candidates) {
        if (!raw)
            continue;
        const id = raw.toLowerCase();
        if (TERMINAL_IDS.has(id) || id.endsWith('.terminal') || id.includes('gnome-terminal'))
            return true;
    }
    return false;
}

export default class AtolyeTerminal extends Extension {
    enable() {
        this._settings = this.getSettings();
        this._tracked = new Map();
        this._watchedWindows = new Set();

        this._settings.connectObject('changed', () => this._updateAll(), this);

        global.display.connectObject(
            'window-created', (_display, metaWindow) => this._watchWindow(metaWindow),
            'notify::focus-window', () => this._updateAll(),
            this);
        global.window_manager.connectObject(
            'map', (_wm, windowActor) => {
                const metaWindow = windowActor?.get_meta_window?.();
                if (metaWindow)
                    this._watchWindow(metaWindow);
                this._maybeTrack(windowActor);
            },
            this);
        Main.overview.connectObject(
            'showing', () => this._updateAll(),
            'hidden', () => this._updateAll(),
            this);

        for (const actor of global.get_window_actors()) {
            const metaWindow = actor.get_meta_window?.();
            if (metaWindow)
                this._watchWindow(metaWindow);
            this._maybeTrack(actor);
        }
    }

    disable() {
        this._settings?.disconnectObject(this);
        global.display.disconnectObject(this);
        global.window_manager.disconnectObject(this);
        Main.overview.disconnectObject(this);

        for (const metaWindow of [...this._watchedWindows]) {
            metaWindow.disconnectObject(this);
            this._watchedWindows.delete(metaWindow);
        }

        for (const windowActor of [...this._tracked.keys()])
            this._untrack(windowActor, true);

        this._watchedWindows = null;
        this._tracked = null;
        this._settings = null;
    }

    _watchWindow(metaWindow) {
        if (!metaWindow || this._watchedWindows.has(metaWindow))
            return;
        this._watchedWindows.add(metaWindow);

        const recheck = () => {
            const actor = metaWindow.get_compositor_private?.();
            if (actor)
                this._maybeTrack(actor);
        };

        metaWindow.connectObject(
            'notify::wm-class', recheck,
            'notify::gtk-application-id', recheck,
            'unmanaged', () => {
                this._watchedWindows?.delete(metaWindow);
                metaWindow.disconnectObject(this);
            },
            this);
    }

    _maybeTrack(windowActor) {
        if (!windowActor || !this._tracked)
            return;
        const metaWindow = windowActor.get_meta_window?.();
        if (!metaWindow)
            return;

        if (!isTerminalWindow(metaWindow)) {
            if (this._tracked.has(windowActor))
                this._untrack(windowActor, true);
            return;
        }

        if (this._tracked.has(windowActor)) {
            this._applyTo(windowActor);
            return;
        }

        const entry = {
            metaWindow,
            blurActor: null,
            effect: null,
        };
        this._tracked.set(windowActor, entry);

        metaWindow.connectObject(
            'size-changed', () => this._applyTo(windowActor),
            'position-changed', () => this._applyTo(windowActor),
            'notify::fullscreen', () => this._applyTo(windowActor),
            'unmanaged', () => this._untrack(windowActor, true),
            this);

        windowActor.connectObject(
            'child-added', (_actor, child) => {
                if (child !== entry.blurActor)
                    this._applyTo(windowActor);
            },
            'notify::allocation', () => this._applyTo(windowActor),
            'destroy', () => this._untrack(windowActor, false),
            this);

        this._applyTo(windowActor);
    }

    _untrack(windowActor, restore = true) {
        const entry = this._tracked?.get(windowActor);
        if (!entry)
            return;

        entry.metaWindow.disconnectObject(this);
        this._tracked.delete(windowActor);

        if (!restore)
            return;

        windowActor.disconnectObject(this);
        for (const child of windowActor.get_children()) {
            if (child !== entry.blurActor)
                child.set_opacity(255);
        }
        if (entry.blurActor) {
            entry.blurActor.remove_effect_by_name(BLUR_EFFECT_NAME);
            entry.blurActor.destroy();
            entry.blurActor = null;
            entry.effect = null;
        }
    }

    _updateAll() {
        if (!this._tracked)
            return;
        for (const windowActor of [...this._tracked.keys()])
            this._applyTo(windowActor);
    }

    _applyTo(windowActor) {
        const entry = this._tracked?.get(windowActor);
        if (!entry || !this._settings)
            return;

        const {metaWindow} = entry;
        const opacity = this._settings.get_int('opacity');
        const unfocusedOpacity = this._settings.get_int('unfocused-opacity');
        const blurEnabled = this._settings.get_boolean('blur');
        const blurRadius = this._settings.get_int('blur-radius');
        const blurBrightness = this._settings.get_double('blur-brightness');
        const blurOnlyFocused = this._settings.get_boolean('blur-only-focused');
        const disableFullscreen = this._settings.get_boolean('disable-in-fullscreen');

        const isFullscreen = metaWindow.is_fullscreen();
        const isFocused = metaWindow.has_focus();

        let pct;
        let wantBlur;
        if (disableFullscreen && isFullscreen) {
            pct = 100;
            wantBlur = false;
        } else {
            pct = isFocused ? opacity : unfocusedOpacity;
            wantBlur = blurEnabled &&
                blurRadius > 0 &&
                pct < 100 &&
                (!blurOnlyFocused || isFocused) &&
                !Main.overview.visible;
        }

        const opacityByte = Math.round(Math.max(30, Math.min(100, pct)) * 2.55);
        for (const child of windowActor.get_children()) {
            if (child !== entry.blurActor && child.get_opacity() !== opacityByte)
                child.set_opacity(opacityByte);
        }

        if (wantBlur) {
            if (!entry.blurActor) {
                const effect = new Shell.BlurEffect({
                    mode: Shell.BlurMode.BACKGROUND,
                    brightness: blurBrightness,
                });
                if ('radius' in effect)
                    effect.radius = blurRadius;
                else if ('sigma' in effect)
                    effect.sigma = blurRadius;

                const blurActor = new Clutter.Actor({
                    name: BLUR_ACTOR_NAME,
                    reactive: false,
                });
                blurActor.add_effect_with_name(BLUR_EFFECT_NAME, effect);
                entry.blurActor = blurActor;
                entry.effect = effect;
                windowActor.insert_child_at_index(blurActor, 0);
            } else {
                entry.effect.brightness = blurBrightness;
                if ('radius' in entry.effect)
                    entry.effect.radius = blurRadius;
                else if ('sigma' in entry.effect)
                    entry.effect.sigma = blurRadius;
                if (windowActor.get_first_child() !== entry.blurActor)
                    windowActor.set_child_at_index(entry.blurActor, 0);
            }

            const frame = metaWindow.get_frame_rect();
            const buffer = metaWindow.get_buffer_rect();
            const x = frame.x - buffer.x;
            const y = frame.y - buffer.y;
            const [cx, cy] = entry.blurActor.get_position();
            const [cw, ch] = entry.blurActor.get_size();
            if (cx !== x || cy !== y)
                entry.blurActor.set_position(x, y);
            if (cw !== frame.width || ch !== frame.height)
                entry.blurActor.set_size(frame.width, frame.height);
            entry.blurActor.visible = frame.width > 0 && frame.height > 0;
        } else if (entry.blurActor) {
            if (!blurEnabled || blurRadius <= 0) {
                entry.blurActor.remove_effect_by_name(BLUR_EFFECT_NAME);
                entry.blurActor.destroy();
                entry.blurActor = null;
                entry.effect = null;
            } else {
                entry.blurActor.visible = false;
            }
        }
    }
}
