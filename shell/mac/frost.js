// SPDX-License-Identifier: GPL-3.0-or-later
// Buzlu cam: üst çubuğun ve takvim menüsünün arkasını bulanıklaştırır.
//
// Shell.BlurMode.BACKGROUND kullanılmaz: köşeleri yuvarlatılamaz ve yalnızca bir parça
// yeniden çizildiğinde komşu yazılar bulanıklığa karışır. Onun yerine arkadaki katmanın
// kopyası bulanıklaştırılır.

import Clutter from 'gi://Clutter';
import Cogl from 'gi://Cogl';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Shell from 'gi://Shell';
import St from 'gi://St';

import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const BAR = {radius: 60, brightness: 0.9};
const MENU = {radius: 90, brightness: 0.7};

const CORNER_DECLARATIONS = `
uniform vec2 frost_size;
uniform float frost_radius;
`;
// Clutter, efektin dokusunu soldan ve üstten 2, sağdan ve alttan 1 piksel büyük tutar.
// Renkler alfayla çarpılmış gelir; bu yüzden dört kanal birlikte ölçeklenir.
const CORNER_CODE = `
vec2 point = cogl_tex_coord_in[0].xy * (frost_size + 3.0) - 2.0;
vec2 corner = abs(point - frost_size * 0.5) - frost_size * 0.5 + frost_radius;
float edge = length(max(corner, 0.0)) - frost_radius;
cogl_color_out *= 1.0 - smoothstep(-0.5, 0.5, edge);
`;

const RoundedCorners = GObject.registerClass(
class AtolyeRoundedCorners extends Shell.GLSLEffect {
    vfunc_build_pipeline() {
        this.add_glsl_snippet(Cogl.SnippetHook.FRAGMENT,
            CORNER_DECLARATIONS, CORNER_CODE, false);
    }

    update(width, height, radius) {
        this.set_uniform_float(this.get_uniform_location('frost_size'), 2, [width, height]);
        this.set_uniform_float(this.get_uniform_location('frost_radius'), 1, [radius]);
        this.queue_repaint();
    }
});

// Duvar kâğıdının ve istenirse pencerelerin, ekranın bir dikdörtgenine düşen parçasını
// bulanık gösterir.
class Frost {
    constructor({radius, brightness}, rounded = false) {
        const scale = St.ThemeContext.get_for_stage(global.stage).scale_factor;
        // Boyutu belli olana kadar gizli kalır.
        // Kırpma içteki katmandadır: köşe efektiyle aynı katmanda olunca hiçbir şey çizilmez.
        this.actor = new Clutter.Actor({visible: false});
        this._scene = new Clutter.Actor();
        this._scene.add_child(new Clutter.Clone({source: Main.layoutManager._backgroundGroup}));
        this._windows = new Clutter.Actor();
        this._scene.add_child(this._windows);
        this._blurred = new Clutter.Actor({clip_to_allocation: true});
        this._blurred.add_child(this._scene);
        this._blurred.add_effect(new Shell.BlurEffect({
            mode: Shell.BlurMode.ACTOR, radius: radius * scale, brightness,
        }));
        this.actor.add_child(this._blurred);
        if (rounded) {
            this._corners = new RoundedCorners();
            this.actor.add_effect(this._corners);
        }
    }

    // x, y: ekrandaki yer
    place(x, y, width, height, radius = 0) {
        this.actor.set_size(width, height);
        this._blurred.set_size(width, height);
        this._scene.set_position(-x, -y);
        this._corners?.update(width, height, radius);
        this.actor.show();
    }

    // global.window_group sıfır boyutlu olduğu için kopyalanamaz; pencereler tek tek kopyalanır.
    copyWindows() {
        this.dropWindows();
        for (const source of global.get_window_actors().filter(window => window.visible)) {
            const clone = new Clutter.Clone({source});
            for (const property of ['x', 'y'])
                source.bind_property(property, clone, property, GObject.BindingFlags.SYNC_CREATE);
            this._windows.add_child(clone);
        }
    }

    dropWindows() {
        this._windows.destroy_all_children();
    }
}

// Yerleşim sürerken boyut değiştirilemez; iş bir sonraki çizimin öncesine bırakılır.
class Later {
    constructor(run) {
        this._run = run;
        this._id = 0;
        this._retryId = 0;
    }

    queue() {
        this._id ||= global.compositor.get_laters().add('before-redraw', () => {
            this._id = 0;
            this._run();
            return false;
        });
    }

    // Yerleşim daha bitmediyse; aynı karede yeniden denemek onu bekletirdi.
    retry() {
        this._retryId ||= GLib.timeout_add(GLib.PRIORITY_DEFAULT, 16, () => {
            this._retryId = 0;
            this._run();
            return GLib.SOURCE_REMOVE;
        });
    }

    cancel() {
        if (this._retryId)
            GLib.source_remove(this._retryId);
        this._retryId = 0;
        if (this._id)
            global.compositor.get_laters().remove(this._id);
        this._id = 0;
    }
}

// Katman, üstündekinin açılıp kapanma animasyonuna uyar.
function placeBelow(actor, sibling) {
    Main.layoutManager.uiGroup.insert_child_below(actor, sibling);
    for (const property of ['opacity', 'translation-x', 'translation-y'])
        sibling.bind_property(property, actor, property, GObject.BindingFlags.SYNC_CREATE);
}

/** Üst çubuğun arkası. Pencereler çubuğun altına girmediği için duvar kâğıdı yeter. */
export class FrostedBar {
    constructor() {
        this._box = Main.layoutManager.panelBox;
        this._frost = new Frost(BAR);
        this._shown = false;
        placeBelow(this._frost.actor, this._box);
        this._later = new Later(() => this._sync());
        this._box.connectObject(
            'notify::allocation', () => this._later.queue(),
            'notify::visible', () => this._sync(),
            'destroy', () => this._later.cancel(), this);
        this._sync();
    }

    set shown(shown) {
        this._shown = shown;
        this._sync();
    }

    _sync() {
        const {x, y, width, height} = this._box;
        const {actor} = this._frost;
        if (!this._shown || !this._box.visible || !width || !height) {
            actor.hide();
            return;
        }
        actor.set_position(x, y);
        this._frost.place(x, y, width, height);
    }

    destroy() {
        this._later.cancel();
        this._box.disconnectObject(this);
        this._frost.actor.destroy();
    }
}

/** Takvim menüsünün arkası; açık pencereler de camın ardında görünür. */
export class FrostedCalendar {
    constructor() {
        const {menu} = Main.panel.statusArea.dateMenu;
        this._pointer = menu.actor;
        this._box = menu.box;
        this._frost = new Frost(MENU, true);
        placeBelow(this._frost.actor, this._pointer);
        this._box.add_style_class_name('atolye-mac-calendar');
        this._later = new Later(() => this._sync());
        this._pointer.connectObject(
            'notify::allocation', () => this._later.queue(),
            'notify::mapped', () => this._onMapped(), this);
        global.display.connectObject('restacked', () => {
            if (this._box.mapped)
                this._frost.copyWindows();
        }, this);
        this._box.connectObject(
            'notify::allocation', () => this._later.queue(),
            'style-changed', () => this._later.queue(),
            'destroy', () => this._later.cancel(), this);
        this._onMapped();
    }

    // Pencerelerin kopyası yalnızca menü açıkken tutulur.
    _onMapped() {
        if (this._pointer.mapped) {
            // GNOME menüyü her açılışta en üste taşır.
            this._pointer.get_parent().set_child_below_sibling(this._frost.actor, this._pointer);
            this._frost.copyWindows();
            this._later.queue();
        } else {
            this._frost.actor.hide();
            this._frost.dropWindows();
        }
    }

    _sync() {
        if (!this._box.mapped)
            return;
        const {width, height} = this._box;
        if (!width || !height)
            return;
        const [left, top] = this._box.get_transformed_position();
        if (!Number.isFinite(left) || !Number.isFinite(top)) {
            this._later.retry();
            return;
        }
        const x = left - this._pointer.translation_x;
        const y = top - this._pointer.translation_y;
        this._frost.actor.set_position(x, y);
        this._frost.place(x, y, width, height,
            this._box.get_theme_node().get_border_radius(St.Corner.TOPLEFT));
    }

    destroy() {
        this._later.cancel();
        this._pointer.disconnectObject(this);
        global.display.disconnectObject(this);
        this._box.disconnectObject(this);
        this._box.remove_style_class_name('atolye-mac-calendar');
        this._frost.actor.destroy();
    }
}
