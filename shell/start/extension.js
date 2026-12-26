// SPDX-License-Identifier: GPL-3.0-or-later
// Atölye Panel'in uygulama düğmesine Windows tarzı bir başlat menüsü bağlar.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Graphene from 'gi://Graphene';
import Meta from 'gi://Meta';
import Pango from 'gi://Pango';
import Shell from 'gi://Shell';
import St from 'gi://St';

import * as AppFavorites from 'resource:///org/gnome/shell/ui/appFavorites.js';
import * as BoxPointer from 'resource:///org/gnome/shell/ui/boxpointer.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import * as SystemActions from 'resource:///org/gnome/shell/misc/systemActions.js';
import {ensureActorVisibleInScrollView} from 'resource:///org/gnome/shell/misc/animationUtils.js';

import {GuardedExtension} from './guard.js';

const COLUMNS = 4;
const MAX_RESULTS = 12;
const MAX_ROWS = 3;
const MAX_DOCUMENTS = 4;
// stylesheet.css'teki yükseklikler; sayfa değişince menünün boyu oynamasın diye burada da gerekir.
const ROW_HEIGHT = 104;
const DOCUMENT_HEIGHT = 38;
const DOCUMENTS_TITLE_HEIGHT = 44;
// Menünün listeler dışında kalan bölümü: başlık ve boşluklar; alt satır varsa o da
const CHROME_HEIGHT = 104;
const BOTTOM_HEIGHT = 58;
// Alt satır; Mac düzeni açıkken içeriğini ve sırasını o belirler.
const BOTTOM_ROW = ['search', 'settings', 'lock', 'shutdown'];
// Panelin kendi tutma bayrakları 1, 2 ve 4; bizimki onlarla çakışmasın.
const HOLD_START_MENU = 8;
// Atölye Mac Stili açıksa menü dock yerine üst çubuktaki bu düğmeden açılır.
const TOP_BAR_ROLE = 'atolye-mac-logo';
// Mac düzeninin paneldeki arama kutusu; searchEntry özelliği St.Entry'dir.
const SEARCH_ROLE = 'atolye-mac-search';
// Menünün oku arama kutusunun ortasını değil, başını gösterir (piksel).
const SEARCH_ARROW = 24;
const DRAG_SCROLL_EDGE = 28;
const DRAG_SCROLL_STEP = 10;
const DRAG_SCROLL_INTERVAL = 20;
const DRAG_ANIM_MS = 160;
const POINTER_EVENTS = [
    'BUTTON_PRESS', 'BUTTON_RELEASE', 'MOTION', 'ENTER', 'SCROLL',
    'TOUCH_BEGIN', 'TOUCH_UPDATE', 'TOUCH_END',
].map(name => Clutter.EventType[name]);

const vertical = params =>
    new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL, x_expand: true, ...params});

// Kurulu olmayan uygulamaların sırasını bozmadan, görünen listedeki taşınmayı kaydeder.
function reorderIds(ids, visibleIds, from, to) {
    if (from === to || from < 0 || to < 0 || from >= visibleIds.length || to >= visibleIds.length)
        return ids;
    const moved = visibleIds[from];
    const nextVisible = [...visibleIds];
    nextVisible.splice(from, 1);
    nextVisible.splice(to, 0, moved);
    const rest = ids.filter(id => id !== moved);
    let at;
    if (to < nextVisible.length - 1) {
        at = rest.indexOf(nextVisible[to + 1]);
    } else {
        const prev = rest.indexOf(nextVisible[to - 1]);
        at = prev < 0 ? rest.length : prev + 1;
    }
    rest.splice(at < 0 ? rest.length : at, 0, moved);
    return rest;
}

// Uygulamaların ortak "son kullanılanlar" dosyasındaki belgeler, en yenisi başta.
class RecentDocuments {
    constructor() {
        this.items = [];
        this._cancellable = new Gio.Cancellable();
        this._privacy = new Gio.Settings({schema_id: 'org.gnome.desktop.privacy'});
        this._file = Gio.File.new_for_path(
            GLib.build_filenamev([GLib.get_user_data_dir(), 'recently-used.xbel']));
    }

    async load() {
        try {
            this.items = this._privacy.get_boolean('remember-recent-files')
                ? await this._existing(this._parse(await this._read())) : [];
        } catch (e) {
            this.items = [];
            if (!e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND) &&
                !e.matches?.(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                console.warn(`Atölye Başlat: son belgeler okunamadı: ${e.message}`);
        }
    }

    _read() {
        return new Promise((resolve, reject) => {
            this._file.load_contents_async(this._cancellable, (file, result) => {
                try {
                    resolve(file.load_contents_finish(result)[1]);
                } catch (e) {
                    reject(e);
                }
            });
        });
    }

    _parse(data) {
        const bookmarks = new GLib.BookmarkFile();
        bookmarks.load_from_data(data);
        const used = uri => Math.max(bookmarks.get_visited_date_time(uri).to_unix(),
            bookmarks.get_modified_date_time(uri).to_unix());
        return bookmarks.get_uris()
            .filter(uri => uri.startsWith('file://') && !bookmarks.get_is_private(uri))
            .map(uri => ({uri, type: bookmarks.get_mime_type(uri), time: used(uri)}))
            .filter(({type}) => type !== 'inode/directory')
            .sort((a, b) => b.time - a.time)
            .slice(0, 5 * MAX_DOCUMENTS);
    }

    // Silinmiş ya da taşınmış belgeler atlanır.
    async _existing(items) {
        const checked = await Promise.all(items.map(item => new Promise(resolve => {
            Gio.File.new_for_uri(item.uri).query_info_async(
                'standard::display-name,standard::icon,standard::type', Gio.FileQueryInfoFlags.NONE,
                GLib.PRIORITY_DEFAULT, this._cancellable, (file, result) => {
                    try {
                        const info = file.query_info_finish(result);
                        resolve(info.get_file_type() === Gio.FileType.REGULAR
                            ? {...item, name: info.get_display_name(), icon: info.get_icon()} : null);
                    } catch {
                        resolve(null);
                    }
                });
        })));
        return checked.filter(Boolean);
    }

    destroy() {
        this._cancellable.cancel();
    }
}

class StartMenu {
    constructor(panel, settings, recent) {
        this._panel = panel;
        this._settings = settings;
        this._recent = recent;
        this._appSystem = Shell.AppSystem.get_default();
        this._results = [];
        this._shownDocuments = [];
        this._pinnedTiles = [];
        this._pinnedRowsActors = [];
        this._drag = null;
        this._settling = null;
        this._page = 'pinned';

        const wrapper = panel.showAppsIconWrapper;
        this.button = wrapper.actor;

        this.menu = new PopupMenu.PopupMenu(this.button, 0, panel.geom.position);
        this.menu.setSourceAlignment(0);
        this.menu.box.add_style_class_name('baslat-content');
        this.menu.actor.add_style_class_name('baslat-menu');
        this.menu.actor.hide();
        Main.uiGroup.add_child(this.menu.actor);
        this._subManager = new PopupMenu.PopupMenuManager(this.button);

        this._build();

        // Düğme artık aç/kapa durumunu kendisi değiştirmez; yoksa uygulama ızgarası açılır.
        this.button.toggle_mode = false;
        this.button.connectObject(
            'clicked', () => this.toggle(),
            'destroy', () => this.destroy(true), this);
        this.menu.connectObject('open-state-changed',
            (_menu, open) => this._onOpenChanged(open), this);
        Main.overview.connectObject('showing', () => this.menu.close(), this);
    }

    get destroyed() {
        return !!this._destroyed;
    }

    get monitorIndex() {
        return this._panel.monitor.index;
    }

    toggle(fromSearch = false) {
        if (this.menu.isOpen) {
            this.menu.close(BoxPointer.PopupAnimation.FULL);
            return;
        }
        if (Main.overview.visible)
            Main.overview.hide();
        const area = Main.layoutManager.getWorkAreaForMonitor(this._panel.monitor.index);
        const scale = St.ThemeContext.get_for_stage(global.stage).scale_factor;
        const search = this._panelSearch();
        this._field = search?.searchEntry ?? this._entry;
        this._arrangeBottom(!search);
        this._room = Math.floor(area.height / scale) - CHROME_HEIGHT -
            (this._bottom.visible ? BOTTOM_HEIGHT : 0);
        this._field.set_text('');
        this._field.clutter_text.connectObject('text-changed', () => this._onSearchChanged(),
            'activate', () => this._results[0]?.(), this);
        this._showPage('pinned');
        this._reloadDocuments();
        const anchor = this._topBarButton(fromSearch);
        this._anchor = anchor;
        // Dock gizliyse menü konumunu hesaplamadan önce yerine gelmeli.
        if (!anchor || this._panel.isMerged)
            this._panel.intellihide?.revealAndHold(HOLD_START_MENU, true);
        this.menu._boxPointer.updateArrowSide(anchor && !this._panel.isMerged
            ? St.Side.TOP : this._panel.geom.position);
        this.menu.open(BoxPointer.PopupAnimation.FULL);
        // Yatay dock içeriği kadar uzunsa menü düğmeye değil, dock'un ortasına hizalanır.
        if (anchor) {
            this.menu.setSourceAlignment(anchor === search ? 0.5 : 0.5);
            this.menu._boxPointer.setPosition(anchor, anchor === search ? 0.5 : 0);
            anchor.add_style_pseudo_class('active');
        } else if (this._panel.geom.dynamic && !this._panel.geom.vertical) {
            this.menu.setSourceAlignment(0.5);
            this.menu._boxPointer.setPosition(this._panel, 0.5);
        } else {
            // Düğme gizliyse menü panelin başından açılır.
            this.menu.setSourceAlignment(this.button.mapped ? 0.5 : 0);
            this.menu._boxPointer.setPosition(this.button.mapped ? this.button : this._panel, 0);
        }
        (this._field.mapped ? this._field : this.menu.actor).grab_key_focus();
    }

    // Aramaya basılınca; menü zaten açıksa yazmaya devam edilir.
    openSearch() {
        if (!this.menu.isOpen)
            this.toggle(true);
    }

    _panelButton(role) {
        const button = Main.panel.statusArea[role];
        return button?.mapped && this.monitorIndex === Main.layoutManager.primaryIndex
            ? button : null;
    }

    _panelSearch() {
        const button = this._panelButton(SEARCH_ROLE);
        return button?.searchEntry ? button : null;
    }

    // Sağ üst Spotlight simgesine basılınca onun altından açılır; diğer durumlarda Dock'un üstünden.
    _topBarButton(fromSearch) {
        return fromSearch ? this._panelButton(SEARCH_ROLE) : null;
    }

    // Arama paneldeyken menüyle birlikte o da olay almalı; bu yüzden bütün sahne tutulur ve
    // dışarıya giden fare olayları burada kesilir.
    _grabInput() {
        this._grabbed = this._field === this._entry ? this.menu.actor : global.stage;
        this._grabbed.connectObject('captured-event', (_actor, event) => this._onCaptured(event), this);
        this._grab = Main.pushModal(this._grabbed, {actionMode: Shell.ActionMode.POPUP});
    }

    _releaseInput() {
        if (!this._grab)
            return;
        this._grabbed.disconnectObject(this);
        this._field.clutter_text.disconnectObject(this);
        Main.popModal(this._grab);
        this._grab = null;
        this._field.set_text('');
        // Aramaya basılarak açıldıysa odak kutuya geri döner; menü kapalıyken orada kalmasın.
        const focus = global.stage.get_key_focus();
        if (focus && this._field.contains(focus))
            global.stage.set_key_focus(null);
    }

    _onCaptured(event) {
        const type = event.type();
        if (type === Clutter.EventType.KEY_PRESS) {
            const symbol = event.get_key_symbol();
            const focus = global.stage.get_key_focus();
            if (symbol === Clutter.KEY_Escape) {
                if (this._drag?.active) {
                    this._cancelDrag();
                    return Clutter.EVENT_STOP;
                }
                this.menu.close(BoxPointer.PopupAnimation.FULL);
                return Clutter.EVENT_STOP;
            }
            if (this._drag?.active)
                return Clutter.EVENT_STOP;
            // Listeye geçiş. Kutu menünün içindeyse Tab yanındaki düğmelere gider.
            const enter = [Clutter.KEY_Down, Clutter.KEY_Up];
            if (this._field !== this._entry)
                enter.push(Clutter.KEY_Tab);
            if (enter.includes(symbol) &&
                ((focus && this._field.contains(focus)) || focus === this.menu.actor)) {
                this._content.navigate_focus(null, St.DirectionType.TAB_FORWARD, false);
                return Clutter.EVENT_STOP;
            }
            return Clutter.EVENT_PROPAGATE;
        }
        if (this._drag) {
            if (type === Clutter.EventType.MOTION)
                return this._onDragMotion(event);
            if (type === Clutter.EventType.BUTTON_RELEASE) {
                if (this._drag.active) {
                    this._finishDrag();
                    return Clutter.EVENT_STOP;
                }
                this._drag = null;
                return Clutter.EVENT_PROPAGATE;
            }
            if (this._drag.active && type !== Clutter.EventType.SCROLL)
                return Clutter.EVENT_STOP;
        }
        const target = global.stage.get_event_actor(event);
        if (!POINTER_EVENTS.includes(type) ||
            (target && (this.menu.actor.contains(target) || this._field.contains(target))))
            return Clutter.EVENT_PROPAGATE;
        if (type === Clutter.EventType.BUTTON_PRESS || type === Clutter.EventType.TOUCH_BEGIN)
            this.menu.close(BoxPointer.PopupAnimation.FULL);
        return Clutter.EVENT_STOP;
    }

    _onOpenChanged(open) {
        if (open) {
            this._grabInput();
            if (this._anchor && !this._panel.isMerged)
                return;
            this._panel.intellihide?.revealAndHold(HOLD_START_MENU);
            this._panel.showAppsIconWrapper.realShowAppsIcon.hideLabel?.();
        } else {
            this._abortDrag();
            this._releaseInput();
            this._anchor?.remove_style_pseudo_class('active');
            this._anchor = null;
            this._subMenu?.close();
            this._panel.intellihide?.release(HOLD_START_MENU);
        }
    }

    _build() {
        const root = vertical({style_class: 'baslat-root'});
        this.menu.box.add_child(root);

        this._entry = new St.Entry({
            style_class: 'search-entry baslat-search',
            hint_text: 'Uygulama, dosya ve ayarlarda ara…',
            can_focus: true,
            x_expand: true,
            primary_icon: new St.Icon({icon_name: 'edit-find-symbolic', icon_size: 16}),
        });
        this._field = this._entry;

        const header = new St.BoxLayout({style_class: 'baslat-header'});
        this._title = new St.Label({
            style_class: 'baslat-title', x_expand: true, y_align: Clutter.ActorAlign.CENTER,
        });
        this._switch = new St.Button({style_class: 'baslat-link', can_focus: true});
        this._switch.connect('clicked', () => {
            this._showPage(this._page === 'pinned' ? 'all' : 'pinned');
            this._switch.grab_key_focus();
        });
        header.add_child(this._title);
        header.add_child(this._switch);
        root.add_child(header);

        this._content = vertical({style_class: 'baslat-page'});
        this._scroll = new St.ScrollView({
            hscrollbar_policy: St.PolicyType.NEVER,
            vscrollbar_policy: St.PolicyType.AUTOMATIC,
            overlay_scrollbars: true,
            x_expand: true,
            child: this._content,
        });
        root.add_child(this._scroll);
        this._documents = vertical({style_class: 'baslat-documents'});
        root.add_child(this._documents);
        root.add_child(this._buildBottom());

        // Bir kutucuk odaktayken yazmaya başlanırsa harf aramaya gider. Arama kapatılmış
        // olsa da o an görünür.
        this.menu.actor.connect('key-press-event', (_actor, event) => {
            const char = event.get_key_unicode();
            const modifiers = event.get_state() &
                (Clutter.ModifierType.CONTROL_MASK | Clutter.ModifierType.MOD1_MASK);
            const focus = global.stage.get_key_focus();
            if (modifiers || !char || !/[\p{L}\p{N}]/u.test(char) ||
                (focus && this._field.contains(focus)))
                return Clutter.EVENT_PROPAGATE;
            if (this._field === this._entry) {
                this._entry.show();
                this._space.hide();
                this._bottom.show();
            }
            this._field.grab_key_focus();
            this._field.clutter_text.set_text(this._field.get_text() + char);
            this._field.clutter_text.set_cursor_position(-1);
            return Clutter.EVENT_STOP;
        });
    }

    // Arama, ayarlar, kilit ve kapatma; menünün en altında, panele en yakın yerde.
    _buildBottom() {
        const button = (icon, label, callback) => {
            const actor = new St.Button({
                style_class: 'baslat-icon-button',
                can_focus: true,
                accessible_name: label,
                y_align: Clutter.ActorAlign.CENTER,
                child: new St.Icon({icon_name: icon}),
            });
            actor.connect('clicked', () => callback(actor));
            return actor;
        };
        this._bottomItems = {
            search: this._entry,
            settings: button('emblem-system-symbolic', 'Ayarlar',
                () => this._launchId('org.gnome.Settings.desktop')),
            lock: button('system-lock-screen-symbolic', 'Kilitle', () => {
                this.menu.close(BoxPointer.PopupAnimation.NONE);
                SystemActions.getDefault().activateLockScreen();
            }),
            shutdown: button('system-shutdown-symbolic', 'Kapat ya da yeniden başlat',
                actor => this._openPowerMenu(actor)),
        };
        this._bottom = new St.BoxLayout({style_class: 'baslat-bottom'});
        Object.values(this._bottomItems).forEach(actor => this._bottom.add_child(actor));
        // Arama kapalıyken düğmeler sağda durur.
        this._space = new St.Widget({x_expand: true});
        this._bottom.add_child(this._space);
        return this._bottom;
    }

    // Satır panele alındıysa ama bu ekranın panelinde arama yoksa yalnızca arama kalır.
    _arrangeBottom(needsSearch) {
        let names = Main.panel.statusArea[TOP_BAR_ROLE]?.menuRow?.() ?? BOTTOM_ROW;
        if (!names.length && needsSearch)
            names = ['search'];
        SystemActions.getDefault().forceUpdate();
        this._bottom.set_child_at_index(this._space, 0);
        for (const [name, actor] of Object.entries(this._bottomItems)) {
            actor.visible = names.includes(name) &&
                (name !== 'lock' || SystemActions.getDefault().can_lock_screen);
        }
        names.forEach(name => this._bottom.set_child_above_sibling(this._bottomItems[name], null));
        this._space.visible = !this._entry.visible;
        this._bottom.visible = names.length > 0;
    }

    _clear() {
        this._abortDrag();
        this._subMenu?.close();
        this._content.destroy_all_children();
        this._results = [];
        this._pinnedTiles = [];
        this._pinnedRowsActors = [];
        this._scroll.vadjustment.value = 0;
    }

    // Gizlenince yeri korunur; yoksa arama sırasında menünün boyu oynar.
    _setSwitchShown(shown) {
        this._switch.opacity = shown ? 255 : 0;
        this._switch.reactive = shown;
        this._switch.can_focus = shown;
    }

    _showPage(page) {
        this._page = page;
        this._searching = false;
        this._clear();
        this._setSwitchShown(true);
        if (page === 'pinned') {
            this._title.text = 'Sabitlenmiş Uygulamalar';
            this._switch.label = 'Tümü ›';
            this._fillPinned();
            this._fillDocuments();
        } else {
            this._title.text = 'Tüm Uygulamalar';
            this._switch.label = '‹ Geri';
            this._fillAll();
        }
        this._resize();
    }

    // Uygulama listesi ve arama, sabitlenenlerle son belgelerin toplam yerini kaplar.
    _resize() {
        const documents = this._shownDocuments.length
            ? DOCUMENTS_TITLE_HEIGHT + DOCUMENT_HEIGHT * this._shownDocuments.length : 0;
        const fitting = Math.floor((this._room - documents) / ROW_HEIGHT);
        const rows = Math.max(1, Math.min(this._pinnedRows, MAX_ROWS, fitting));
        const pinned = this._page === 'pinned' && !this._searching;
        this._documents.visible = pinned && documents > 0;
        const height = pinned ? rows * ROW_HEIGHT
            : Math.max(rows * ROW_HEIGHT + documents, Math.min(2 * ROW_HEIGHT, this._room));
        this._scroll.set_style(`height: ${height}px;`);
    }

    _fillDocuments() {
        this._documents.destroy_all_children();
        this._shownDocuments = this._settings.get_boolean('show-recent')
            ? this._recent.items.slice(0, MAX_DOCUMENTS) : [];
        if (!this._shownDocuments.length)
            return;
        this._documents.add_child(new St.Label({
            text: 'Son Belgeler', style_class: 'baslat-documents-title',
        }));
        for (const item of this._shownDocuments)
            this._documents.add_child(this._documentButton(item));
    }

    _documentButton(item) {
        const icon = new St.Icon({gicon: item.icon, icon_size: 24});
        const button = this._button('baslat-item baslat-document', this._itemBox(icon, item.name));
        button.accessible_name = item.name;
        button.connect('clicked', () => this._openDocument(item));
        return button;
    }

    _openDocument({uri, name}) {
        this.menu.close(BoxPointer.PopupAnimation.FADE);
        Gio.AppInfo.launch_default_for_uri_async(uri, global.create_app_launch_context(0, -1), null,
            (_source, result) => {
                try {
                    Gio.AppInfo.launch_default_for_uri_finish(result);
                } catch (e) {
                    Main.notifyError(`${name} açılamadı`, e.message);
                }
            });
    }

    async _reloadDocuments() {
        const shown = this._shownDocuments.map(({uri}) => uri).join();
        await this._recent.load();
        if (this._destroyed || this._page !== 'pinned' || this._searching ||
            shown === this._recent.items.slice(0, MAX_DOCUMENTS).map(({uri}) => uri).join())
            return;
        this._fillDocuments();
        this._resize();
    }

    _fillPinned() {
        const ids = this._settings.get_strv('pinned-apps');
        const pinned = ids.map(id => this._appSystem.lookup_app(id)).filter(app => app);
        if (pinned.length)
            this._addGrid(pinned);
        else
            this._addEmpty('Bir uygulamaya sağ tıklayıp Başlat’a sabitleyebilirsin.');
        this._pinnedRows = Math.ceil(pinned.length / COLUMNS);
    }

    _fillAll() {
        const apps = this._appSystem.get_installed()
            .filter(info => info.should_show())
            .map(info => this._appSystem.lookup_app(info.get_id()))
            .filter(app => app)
            .sort((a, b) => a.get_name().localeCompare(b.get_name(), 'tr'));
        let last = null;
        for (const app of apps) {
            const first = app.get_name().charAt(0).toLocaleUpperCase('tr');
            const letter = /\p{L}/u.test(first) ? first : '#';
            if (letter !== last) {
                this._content.add_child(new St.Label({text: letter, style_class: 'baslat-letter'}));
                last = letter;
            }
            this._addAppItem(app);
        }
    }

    _onSearchChanged() {
        const query = this._field.get_text().trim();
        if (!query) {
            this._showPage('pinned');
            return;
        }
        this._searching = true;
        this._clear();
        this._title.text = 'Sonuçlar';
        this._setSwitchShown(false);

        const apps = Shell.AppSystem.search(query).flat()
            .map(id => this._appSystem.lookup_app(id))
            .filter(app => app?.get_app_info()?.should_show())
            .slice(0, MAX_RESULTS);
        for (const app of apps)
            this._addAppItem(app);
        const wanted = query.toLocaleLowerCase('tr');
        const documents = this._settings.get_boolean('show-recent') ? this._recent.items : [];
        for (const item of documents
            .filter(({name}) => name.toLocaleLowerCase('tr').includes(wanted)).slice(0, MAX_DOCUMENTS)) {
            this._addItem(new St.Icon({gicon: item.icon, icon_size: 24}), item.name,
                () => this._openDocument(item));
        }
        this._addItem(new St.Icon({icon_name: 'edit-find-symbolic', icon_size: 24}),
            `“${query}” için dosya ve ayarlarda ara`, () => this._searchInOverview(query));
        this._content.get_first_child().add_style_class_name('baslat-first');
        this._resize();
    }

    _searchInOverview(query) {
        this.menu.close(BoxPointer.PopupAnimation.NONE);
        Main.overview.show();
        Main.overview.searchEntry.grab_key_focus();
        Main.overview.searchEntry.set_text(query);
    }

    _addEmpty(text) {
        this._content.add_child(new St.Label({text, style_class: 'baslat-empty', x_expand: true}));
    }

    _tileBox(app) {
        const box = vertical({style_class: 'baslat-tile-box'});
        const icon = app.create_icon_texture(52);
        icon.x_align = Clutter.ActorAlign.CENTER;
        box.add_child(icon);
        const label = new St.Label({
            text: app.get_name(),
            style_class: 'baslat-tile-label',
            x_align: Clutter.ActorAlign.CENTER,
        });
        label.clutter_text.ellipsize = Pango.EllipsizeMode.END;
        box.add_child(label);
        return box;
    }

    _addGrid(apps) {
        this._pinnedTiles = [];
        this._pinnedRowsActors = [];
        for (let i = 0; i < apps.length; i += COLUMNS) {
            const row = new St.BoxLayout({style_class: 'baslat-row'});
            for (const app of apps.slice(i, i + COLUMNS)) {
                const button = this._appButton(app, 'baslat-tile', this._tileBox(app));
                button.connect('button-press-event', (_actor, event) => {
                    if (event.get_button() === 1)
                        this._prepareDrag(button, app, event);
                    return Clutter.EVENT_PROPAGATE;
                });
                row.add_child(button);
                this._pinnedTiles.push({app, button});
            }
            this._pinnedRowsActors.push(row);
            this._content.add_child(row);
        }
    }

    _prepareDrag(tile, app, event) {
        if (this._drag || this._page !== 'pinned' || this._searching ||
            this._subMenu?.isOpen || this._pinnedTiles.length < 2 ||
            !this._settings.is_writable('pinned-apps'))
            return;
        this._finishSettling();
        const index = this._pinnedTiles.findIndex(item => item.button === tile);
        if (index < 0)
            return;
        const [startX, startY] = event.get_coords();
        this._drag = {
            tile,
            app,
            startX,
            startY,
            lastX: startX,
            lastY: startY,
            originalIndex: index,
            currentIndex: index,
            active: false,
            ghost: null,
            scrollId: 0,
            scrollDelta: 0,
        };
    }

    _beginDrag(event) {
        const drag = this._drag;
        const {tile, app} = drag;
        const [tileX, tileY] = tile.get_transformed_position();
        const [tileW, tileH] = tile.get_transformed_size();
        const firstBox = this._pinnedTiles[0].button.get_allocation_box();
        const secondBox = this._pinnedTiles[1].button.get_allocation_box();
        const rows = this._pinnedRowsActors;
        const firstRowBox = rows[0].get_allocation_box();

        drag.active = true;
        drag.originalOrder = [...this._pinnedTiles];
        drag.offsetX = tileX - drag.startX;
        drag.offsetY = tileY - drag.startY;
        drag.stepX = secondBox.x1 - firstBox.x1;
        drag.firstCenterX = (firstBox.x1 + firstBox.x2) / 2;
        drag.stepY = rows.length > 1 ? rows[1].get_allocation_box().y1 - firstRowBox.y1 : 0;
        drag.firstCenterY = (firstRowBox.y1 + firstRowBox.y2) / 2;
        drag.originX = tileX - (drag.originalIndex % COLUMNS) * drag.stepX;
        drag.originY = tileY - Math.floor(drag.originalIndex / COLUMNS) * drag.stepY +
            this._scroll.vadjustment.value;

        tile.fake_release();
        tile.hover = false;
        tile.add_style_class_name('baslat-tile-placeholder');
        tile.child.opacity = 0;

        const ghost = new St.Bin({
            style_class: 'baslat-tile baslat-drag-ghost',
            child: this._tileBox(app),
            reactive: false,
            width: tileW,
            height: tileH,
            pivot_point: new Graphene.Point({x: 0.5, y: 0.5}),
        });
        ghost.set_position(tileX, tileY);
        Main.uiGroup.add_child(ghost);
        Main.uiGroup.set_child_above_sibling(ghost, null);
        ghost.ease({
            scale_x: 1.06,
            scale_y: 1.06,
            duration: 120,
            mode: Clutter.AnimationMode.EASE_OUT_QUAD,
        });
        drag.ghost = ghost;
        global.display.set_cursor(Meta.Cursor.MOVE);
        this._onDragMotion(event);
    }

    _onDragMotion(event) {
        const drag = this._drag;
        const [stageX, stageY] = event.get_coords();
        drag.lastX = stageX;
        drag.lastY = stageY;
        if (!drag.active) {
            const scale = St.ThemeContext.get_for_stage(global.stage).scale_factor;
            const threshold = St.Settings.get().drag_threshold * scale;
            if (Math.hypot(stageX - drag.startX, stageY - drag.startY) < threshold)
                return Clutter.EVENT_PROPAGATE;
            this._beginDrag(event);
            return Clutter.EVENT_STOP;
        }
        drag.ghost.set_position(stageX + drag.offsetX, stageY + drag.offsetY);
        this._updateDragScroll(stageY);
        this._updateDragTarget(stageX, stageY);
        return Clutter.EVENT_STOP;
    }

    _updateDragScroll(stageY) {
        const drag = this._drag;
        const adj = this._scroll.vadjustment;
        const max = Math.max(0, adj.upper - adj.page_size);
        if (max <= 0) {
            this._stopDragScroll();
            return;
        }
        const [, sy] = this._scroll.get_transformed_position();
        const [, sh] = this._scroll.get_transformed_size();
        const edge = DRAG_SCROLL_EDGE * St.ThemeContext.get_for_stage(global.stage).scale_factor;
        let delta = 0;
        if (stageY < sy + edge && adj.value > 0)
            delta = -DRAG_SCROLL_STEP;
        else if (stageY > sy + sh - edge && adj.value < max)
            delta = DRAG_SCROLL_STEP;
        drag.scrollDelta = delta;
        if (!delta) {
            this._stopDragScroll();
            return;
        }
        drag.scrollId ||= GLib.timeout_add(GLib.PRIORITY_DEFAULT, DRAG_SCROLL_INTERVAL, () => {
            if (!this._drag?.active || !this._drag.scrollDelta) {
                if (this._drag)
                    this._drag.scrollId = 0;
                return GLib.SOURCE_REMOVE;
            }
            const next = Math.max(0, Math.min(adj.upper - adj.page_size,
                adj.value + this._drag.scrollDelta));
            if (next === adj.value) {
                this._drag.scrollId = 0;
                return GLib.SOURCE_REMOVE;
            }
            adj.value = next;
            this._updateDragTarget(this._drag.lastX, this._drag.lastY);
            return GLib.SOURCE_CONTINUE;
        });
    }

    _stopDragScroll() {
        if (this._drag?.scrollId) {
            GLib.source_remove(this._drag.scrollId);
            this._drag.scrollId = 0;
        }
    }

    _updateDragTarget(stageX, stageY) {
        const drag = this._drag;
        if (!drag?.active || !drag.stepX)
            return;
        const [sx, sy] = this._scroll.get_transformed_position();
        const [sw, sh] = this._scroll.get_transformed_size();
        const pad = 32 * St.ThemeContext.get_for_stage(global.stage).scale_factor;
        if (stageX < sx - pad || stageX > sx + sw + pad ||
            stageY < sy - pad || stageY > sy + sh + pad)
            return;
        const [ok, rx, ry] = this._scroll.transform_stage_point(stageX, stageY);
        if (!ok)
            return;
        const ly = ry + this._scroll.vadjustment.value;
        const rows = this._pinnedRowsActors;
        const row = drag.stepY > 0
            ? Math.max(0, Math.min(rows.length - 1, Math.round((ly - drag.firstCenterY) / drag.stepY)))
            : 0;
        const col = Math.max(0, Math.min(COLUMNS - 1,
            Math.round((rx - drag.firstCenterX) / drag.stepX)));
        const target = Math.min(row * COLUMNS + col, this._pinnedTiles.length - 1);
        if (target === drag.currentIndex)
            return;
        const [moved] = this._pinnedTiles.splice(drag.currentIndex, 1);
        this._pinnedTiles.splice(target, 0, moved);
        drag.currentIndex = target;
        this._reflowGrid(true);
    }

    _reflowGrid(animate = false) {
        const oldIndex = new Map();
        if (animate && this._drag) {
            for (let i = 0; i < this._pinnedRowsActors.length; i++) {
                const children = this._pinnedRowsActors[i].get_children();
                for (let j = 0; j < children.length; j++)
                    oldIndex.set(children[j], i * COLUMNS + j);
            }
        }
        this._pinnedTiles.forEach(({button}, index) => {
            const targetRow = this._pinnedRowsActors[Math.floor(index / COLUMNS)];
            const col = index % COLUMNS;
            if (button.get_parent() !== targetRow) {
                button.get_parent()?.remove_child(button);
                targetRow.insert_child_at_index(button, col);
            } else {
                targetRow.set_child_at_index(button, col);
            }
            if (!animate || !this._drag || button === this._drag.tile)
                return;
            const prev = oldIndex.get(button);
            if (prev === undefined || prev === index)
                return;
            const dx = ((prev % COLUMNS) - (index % COLUMNS)) * this._drag.stepX;
            const dy = (Math.floor(prev / COLUMNS) - Math.floor(index / COLUMNS)) * this._drag.stepY;
            button.remove_transition('translation-x');
            button.remove_transition('translation-y');
            button.translation_x += dx;
            button.translation_y += dy;
            button.ease({
                translation_x: 0,
                translation_y: 0,
                duration: DRAG_ANIM_MS,
                mode: Clutter.AnimationMode.EASE_OUT_QUAD,
            });
        });
    }

    _finishDrag() {
        const drag = this._drag;
        this._stopDragScroll();
        this._drag = null;
        global.display.set_cursor(Meta.Cursor.DEFAULT);

        if (drag.currentIndex !== drag.originalIndex) {
            const ids = this._settings.get_strv('pinned-apps');
            const visibleIds = drag.originalOrder.map(({app}) => app.id);
            this._settings.set_strv('pinned-apps',
                reorderIds(ids, visibleIds, drag.originalIndex, drag.currentIndex));
        }

        const {ghost, tile} = drag;
        const destX = drag.originX + (drag.currentIndex % COLUMNS) * drag.stepX;
        const destY = drag.originY + Math.floor(drag.currentIndex / COLUMNS) * drag.stepY -
            this._scroll.vadjustment.value;
        this._settling = {ghost, tile};
        ghost.ease({
            x: destX,
            y: destY,
            scale_x: 1,
            scale_y: 1,
            duration: 120,
            mode: Clutter.AnimationMode.EASE_OUT_QUAD,
            onComplete: () => this._finishSettling(),
        });
    }

    _cancelDrag() {
        const drag = this._drag;
        if (!drag?.active)
            return;
        this._stopDragScroll();
        this._drag = null;
        global.display.set_cursor(Meta.Cursor.DEFAULT);
        this._pinnedTiles = [...drag.originalOrder];
        this._reflowGrid(false);
        for (const {button} of this._pinnedTiles) {
            button.remove_transition('translation-x');
            button.remove_transition('translation-y');
            button.set_translation(0, 0, 0);
        }
        drag.ghost?.destroy();
        drag.tile.remove_style_class_name('baslat-tile-placeholder');
        drag.tile.child.opacity = 255;
    }

    _finishSettling() {
        if (!this._settling)
            return;
        const {ghost, tile} = this._settling;
        this._settling = null;
        ghost.destroy();
        if (tile.get_parent()) {
            tile.remove_style_class_name('baslat-tile-placeholder');
            if (tile.child)
                tile.child.opacity = 255;
        }
    }

    _abortDrag() {
        this._finishSettling();
        if (!this._drag)
            return;
        const drag = this._drag;
        this._stopDragScroll();
        this._drag = null;
        if (!drag.active)
            return;
        global.display.set_cursor(Meta.Cursor.DEFAULT);
        drag.ghost?.destroy();
        if (drag.tile.get_parent()) {
            drag.tile.remove_style_class_name('baslat-tile-placeholder');
            if (drag.tile.child)
                drag.tile.child.opacity = 255;
        }
    }

    _addAppItem(app) {
        const box = this._itemBox(app.create_icon_texture(24), app.get_name());
        this._content.add_child(this._appButton(app, 'baslat-item', box));
        this._results.push(() => this._launch(app));
    }

    _addItem(icon, text, callback) {
        const button = this._button('baslat-item', this._itemBox(icon, text));
        button.connect('clicked', callback);
        this._content.add_child(button);
        this._results.push(callback);
    }

    _itemBox(icon, text) {
        const box = new St.BoxLayout({style_class: 'baslat-item-box', x_expand: true});
        box.add_child(icon);
        const label = new St.Label({text, x_expand: true, y_align: Clutter.ActorAlign.CENTER});
        label.clutter_text.ellipsize = Pango.EllipsizeMode.END;
        box.add_child(label);
        return box;
    }

    _button(styleClass, child) {
        const button = new St.Button({
            style_class: styleClass,
            can_focus: true,
            button_mask: St.ButtonMask.ONE | St.ButtonMask.THREE,
            child,
        });
        button.connect('key-focus-in', () => {
            if (this._scroll.contains(button))
                ensureActorVisibleInScrollView(this._scroll, button);
        });
        return button;
    }

    _appButton(app, styleClass, child) {
        const button = this._button(styleClass, child);
        button.accessible_name = app.get_name();
        button.connect('clicked', (_button, mouseButton) => {
            if (mouseButton === 3)
                this._openAppMenu(button, app);
            else
                this._launch(app);
        });
        button.connect('popup-menu', () => this._openAppMenu(button, app));
        return button;
    }

    _launch(app) {
        this.menu.close(BoxPointer.PopupAnimation.FADE);
        app.activate();
    }

    _launchId(id) {
        const app = this._appSystem.lookup_app(id);
        if (app)
            this._launch(app);
    }

    _openSubMenu(source, side, fill) {
        this._subMenu?.destroy();
        const menu = new PopupMenu.PopupMenu(source, 0.5, side);
        this._subMenu = menu;
        menu.actor.hide();
        Main.uiGroup.add_child(menu.actor);
        this._subManager.addMenu(menu);
        source.connectObject('destroy', () => menu.destroy(), menu.actor);
        menu.connect('destroy', () => {
            if (this._subMenu === menu)
                this._subMenu = null;
        });
        fill(menu);
        menu.open(BoxPointer.PopupAnimation.FULL);
    }

    _openAppMenu(source, app) {
        this._openSubMenu(source, St.Side.TOP, menu => {
            menu.addAction('Aç', () => this._launch(app));
            if (app.can_open_new_window()) {
                menu.addAction('Yeni pencere', () => {
                    this.menu.close(BoxPointer.PopupAnimation.FADE);
                    app.open_new_window(-1);
                });
            }
            menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

            const pinned = this._settings.get_strv('pinned-apps');
            const isPinned = pinned.includes(app.id);
            menu.addAction(isPinned ? 'Başlat’tan kaldır' : 'Başlat’a sabitle', () => {
                this._settings.set_strv('pinned-apps', isPinned
                    ? pinned.filter(id => id !== app.id) : [...pinned, app.id]);
                if (this._page === 'pinned' && !this._field.get_text())
                    this._refreshSoon();
            });

            const favorites = AppFavorites.getAppFavorites();
            const isFavorite = favorites.isFavorite(app.id);
            menu.addAction(isFavorite ? 'Dock’tan kaldır' : 'Dock’a sabitle', () => {
                if (isFavorite)
                    favorites.removeFavorite(app.id);
                else
                    favorites.addFavorite(app.id);
            });
        });
    }

    // Alt menü kapanmadan kaynağı olan kutucuk yok edilmesin diye bir sonraki tura bırakılır.
    _refreshSoon() {
        this._refreshId ||= GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
            this._refreshId = 0;
            this._showPage('pinned');
            (this._field.mapped ? this._field : this.menu.actor).grab_key_focus();
            return GLib.SOURCE_REMOVE;
        });
    }

    _openPowerMenu(source) {
        const actions = SystemActions.getDefault();
        actions.forceUpdate();
        this._openSubMenu(source, St.Side.BOTTOM, menu => {
            const add = (label, allowed, activate) => {
                if (!allowed)
                    return;
                menu.addAction(label, () => {
                    this.menu.close(BoxPointer.PopupAnimation.NONE);
                    activate();
                });
            };
            add('Uyku', actions.can_suspend, () => actions.activateSuspend());
            add('Oturumu kapat', actions.can_logout, () => actions.activateLogout());
            add('Yeniden başlat', actions.can_restart, () => actions.activateRestart());
            add('Kapat', actions.can_power_off, () => actions.activatePowerOff());
        });
    }

    destroy(buttonGone = false) {
        if (this._destroyed)
            return;
        this._destroyed = true;
        this._abortDrag();
        if (this._refreshId)
            GLib.source_remove(this._refreshId);
        Main.overview.disconnectObject(this);
        this.button.disconnectObject(this);
        if (!buttonGone) {
            this.menu.close();
            this.button.toggle_mode = true;
        }
        this.menu.disconnectObject(this);
        this._subMenu?.destroy();
        this.menu.destroy();
    }
}

export default class AtolyeBaslatExtension extends GuardedExtension {
    _startComponent() {
        this._settings = this.getSettings();
        this._a11ySettings = new Gio.Settings({schema_id: 'org.gnome.desktop.a11y.keyboard'});
        this._menus = [];
        this._recent = new RecentDocuments();
        this._recent.load();
        this._panelWatchId = Main.extensionManager.connect('extension-state-changed',
            () => this._syncSoon());
        this._syncPanels();
        this._takeSuperKey();
    }

    _stopComponent() {
        this._releaseSuperKey();
        Main.extensionManager.disconnect(this._panelWatchId);
        if (this._syncId)
            GLib.source_remove(this._syncId);
        this._syncId = 0;
        this._detach();
        this._recent.destroy();
        this._recent = null;
        this._settings = null;
        this._a11ySettings = null;
    }

    // GNOME'un kendi Super dinleyicisi durdurulur, eklenti kapanınca geri açılır.
    _takeSuperKey() {
        this._shellSuperId = GObject.signal_handler_find(global.display, {signalId: 'overlay-key'});
        if (this._shellSuperId)
            GObject.signal_handler_block(global.display, this._shellSuperId);
        this._superId = global.display.connect('overlay-key', () => this._onSuperKey());
        // Menü açıkken de çalışsın ki ikinci basış kapatabilsin.
        this._superModes = Main.wm._allowedKeybindings['overlay-key'];
        Main.wm.allowKeybinding('overlay-key', this._superModes | Shell.ActionMode.POPUP);
    }

    _releaseSuperKey() {
        global.display.disconnect(this._superId);
        if (this._shellSuperId)
            GObject.signal_handler_unblock(global.display, this._shellSuperId);
        Main.wm.allowKeybinding('overlay-key', this._superModes);
    }

    // Üst çubuktaki düğme de bunu çağırır. Açılacak menü yoksa false döner.
    toggleStartMenu(index = Main.layoutManager.primaryIndex) {
        if (!this._running)
            return false;
        this._menus = this._menus.filter(menu => !menu.destroyed);
        const menu = this._menus.find(m => m.menu.isOpen) ??
            this._menus.find(m => m.monitorIndex === index) ?? this._menus[0];
        menu?.toggle();
        return !!menu;
    }

    // Paneldeki arama kutusuna basılınca.
    openSearch() {
        const menu = this._running && this._menus.find(m =>
            !m.destroyed && m.monitorIndex === Main.layoutManager.primaryIndex);
        if (menu)
            menu.openSearch();
        return !!menu;
    }

    _onSuperKey() {
        const open = this._menus.some(menu => !menu.destroyed && menu.menu.isOpen);
        // Başka bir açılır menü açıksa GNOME'un varsayılanı gibi tuş yok sayılır.
        if (!open && (Main.actionMode === Shell.ActionMode.POPUP ||
            this._a11ySettings.get_boolean('stickykeys-enable')))
            return;
        if (!this.toggleStartMenu(Main.layoutManager.currentMonitor?.index))
            Main.overview.toggle();
    }

    // GNOME bir eklentiyi kapatırken sonrakileri haber vermeden yeniden başlatır; panel de
    // eşzamansız açılır. Bu yüzden her değişiklikten sonra birkaç saniye yeniden bakılır.
    // _sync ve _watchId adları guard.js'de kullanılır.
    _syncSoon() {
        this._syncPanels();
        this._syncsLeft = 10;
        this._syncId ||= GLib.timeout_add(GLib.PRIORITY_DEFAULT, 500, () => {
            this._syncPanels();
            if (--this._syncsLeft > 0)
                return GLib.SOURCE_CONTINUE;
            this._syncId = 0;
            return GLib.SOURCE_REMOVE;
        });
    }

    // Panel eklentisi kapanıp açılınca global.dashToPanel yenisiyle değişir.
    _syncPanels() {
        const source = global.dashToPanel ?? null;
        if (source === this._source)
            return;
        this._detach();
        this._source = source;
        if (!source)
            return;
        this._panelsId = source.connect('panels-created', () => this._attach());
        this._attach();
    }

    _attach() {
        this._destroyMenus();
        this._menus = (this._source.panels ?? [])
            .filter(panel => panel.showAppsIconWrapper)
            .map(panel => new StartMenu(panel, this._settings, this._recent));
    }

    _detach() {
        this._destroyMenus();
        this._source?.disconnect(this._panelsId);
        this._source = null;
    }

    _destroyMenus() {
        this._menus.forEach(menu => menu.destroy());
        this._menus = [];
    }
}
