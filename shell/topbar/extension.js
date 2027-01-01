// SPDX-License-Identifier: GPL-3.0-or-later
// Üst çubuktaki durum simgelerinin arasını eşitler. Sistem menüsündeki simgeler tek
// düğmenin içinde, diğer eklentilerin simgeleri ayrı düğmelerdedir; GNOME ikisine farklı
// boşluk verir. Burada boşluğun tamamı simgelerin iki yanına yarım yarım konur.

import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const STATUS_CLASS = 'atolye-status';
const CLOCK_CLASS = 'atolye-status-clock'; // sağdaki simgelerin arasına alınmış saat
const EDGE_CLASS = 'atolye-status-edge'; // son simge ekranın kenarına yapışmasın
// Durum simgesi olmayan düğmeler: saat, Etkinlikler, eski uygulama menüsü ve Mac
// düzeninin menüleri ile Terminal düğmesi.
const SKIPPED = ['dateMenu', 'activities', 'appMenu',
    ...['logo', 'app', 'file', 'view', 'go', 'window', 'phone', 'timex', 'github', 'terminal', 'files', 'settings'].map(name => `atolye-mac-${name}`)];

// Panel ayarları ve diğer eklentiler boşluğu öğenin kendi stiline yazabilir; o stil bütün stil
// dosyalarını geçer. Aralık bizdeyken bu kurallar çıkarılır, renk ve yazı boyutu gibi
// diğerleri kalır.
const SPACING = /^(-natural-hpadding|-minimum-hpadding|(padding|margin)(?!-top|-bottom)|spacing|min-width|width|border(-left|-right)?-width)\b/;
const MOST_FIXES = 50; // stili durmadan geri yazan bir eklentiyle yarışılmaz

export default class AtolyeTopBar extends Extension {
    enable() {
        this._settings = this.getSettings();
        this._settings.connectObject('changed::icon-spacing', () => this._apply(), this);
        this._marked = new Set();
        this._boxes = new Set();
        this._gone = new WeakSet(); // panel yeniden kurulurken listede kalan eski kutular
        this._watched = new Map(); // öğe: {original, cleaned, fixes}
        // Alttaki panel sonradan açılabilir ya da ekran değişince yeniden kurulabilir.
        Main.extensionManager.connectObject(
            'extension-state-changed', () => this._followPanels(),
            'atolye-component-changed', () => this._followPanels(), this);
        this._apply();
        this._edge = Main.panel._rightBox;
        this._edge.add_style_class_name(EDGE_CLASS);
        this._edge.add_style_class_name(this._gapClass);
        this._watch(this._edge, false);
        this._followPanels();
    }

    disable() {
        this._settings.disconnectObject(this);
        this._settings = null;
        Main.extensionManager.disconnectObject(this);
        this._dtp?.disconnect(this._createdId);
        this._dtp = null;
        for (const box of this._boxes)
            box.disconnectObject(this);
        this._boxes = null;
        for (const button of [...this._marked])
            this._unmark(button);
        for (const actor of [...this._watched.keys()])
            this._release(actor);
        this._watched = null;
        this._marked = null;
        this._edge.remove_style_class_name(EDGE_CLASS);
        this._edge.remove_style_class_name(this._gapClass);
        this._edge = null;
        this._gapClass = null;
    }

    // Atölye Panel (ya da Dash to Panel) panellerini kurunca haber verir.
    _followPanels() {
        const dtp = global.dashToPanel ?? null;
        if (dtp !== this._dtp) {
            this._dtp = dtp;
            this._createdId = dtp?.connect('panels-created', () => this._mark());
        }
        this._mark();
    }

    // GNOME'un üst çubuğu ve varsa ekranlardaki diğer paneller.
    _panels() {
        const others = (global.dashToPanel?.panels ?? []).map(({panel}) => panel);
        return new Set([Main.panel, ...others].filter(panel => panel?.statusArea));
    }

    _add(actor, styleClass) {
        actor.add_style_class_name(styleClass);
        actor.add_style_class_name(this._gapClass);
        actor.connectObject('destroy', () => this._marked.delete(actor), this);
        this._marked.add(actor);
        this._watch(actor.container, false);
        this._watch(actor);
    }

    _watch(actor, deep = true) {
        if (!(actor instanceof St.Widget) || this._watched.has(actor))
            return;
        this._watched.set(actor, {fixes: 0});
        actor.connectObject('notify::style', () => this._clean(actor),
            'destroy', () => this._watched?.delete(actor), this);
        if (deep) {
            actor.connectObject('child-added', (_actor, child) => this._watch(child), this);
            actor.get_children().forEach(child => this._watch(child));
        }
        this._clean(actor);
    }

    _clean(actor) {
        const state = this._watched.get(actor);
        const style = actor.get_style();
        if (!state || !style || state.fixes >= MOST_FIXES)
            return;
        const rules = style.split(';').map(rule => rule.trim()).filter(Boolean);
        const kept = rules.filter(rule => !SPACING.test(rule));
        if (kept.length === rules.length)
            return;
        state.fixes++;
        state.original = style;
        state.cleaned = kept.join('; ') || null;
        actor.set_style(state.cleaned);
    }

    // Boşluğu yazan, bu arada stili değiştirmediyse eski hali geri konur.
    _release(actor) {
        const {original, cleaned} = this._watched.get(actor);
        this._watched.delete(actor);
        actor.disconnectObject(this);
        if (original !== undefined && actor.get_style() === cleaned)
            actor.set_style(original);
    }

    _releaseAll(actor) {
        if (this._watched.has(actor))
            this._release(actor);
        actor.get_children().forEach(child => this._releaseAll(child));
    }

    _unmark(actor) {
        this._releaseAll(actor);
        if (this._watched.has(actor.container))
            this._release(actor.container);
        actor.disconnectObject(this);
        for (const name of [STATUS_CLASS, CLOCK_CLASS, this._gapClass])
            actor.remove_style_class_name(name);
        this._marked.delete(actor);
    }

    _mark() {
        const clock = Main.panel.statusArea.dateMenu;
        const beside = clock?.container.get_parent() === Main.panel._rightBox;
        if (beside && !this._marked.has(clock))
            this._add(clock, CLOCK_CLASS);
        else if (!beside && this._marked.has(clock))
            this._unmark(clock);
        for (const panel of this._panels()) {
            for (const box of [panel._leftBox, panel._centerBox, panel._rightBox]) {
                if (!box || this._boxes.has(box) || this._gone.has(box))
                    continue;
                box.connectObject('child-added', () => this._mark(),
                    'destroy', () => {
                        this._boxes.delete(box);
                        this._gone.add(box);
                    }, this);
                this._boxes.add(box);
            }
            for (const [name, button] of Object.entries(panel.statusArea)) {
                if (!button || SKIPPED.includes(name) || this._marked.has(button))
                    continue;
                this._add(button, STATUS_CLASS);
            }
        }
    }

    // Stil dosyasını her değerde yeniden yüklemek bütün masaüstünü yeniden biçimlendirir ve
    // ekranı kilitler. Bütün değerler stylesheet.css içinde hazırdır; yalnızca sınıf değişir.
    _apply() {
        const old = this._gapClass;
        this._gapClass = `atolye-gap-${this._settings.get_int('icon-spacing')}`;
        if (this._gapClass === old)
            return;
        for (const button of [...this._marked, this._edge].filter(Boolean)) {
            button.remove_style_class_name(old);
            button.add_style_class_name(this._gapClass);
        }
    }
}
