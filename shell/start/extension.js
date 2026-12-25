// SPDX-License-Identifier: GPL-3.0-or-later
// Atölye Panel'in uygulama düğmesine Windows tarzı bir başlat menüsü bağlar.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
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
import {USER_SCHEMA, UserPhoto} from './user.js';

const COLUMNS = 4;
const MAX_RESULTS = 12;
const MAX_ROWS = 3;
const MAX_DOCUMENTS = 4;
// stylesheet.css'teki yükseklikler; sayfa değişince menünün boyu oynamasın diye burada da gerekir.
const ROW_HEIGHT = 104;
const DOCUMENT_HEIGHT = 38;
const DOCUMENTS_TITLE_HEIGHT = 44;
// Menünün listeler dışında kalan bölümü: üst satır, başlık ve boşluklar
const CHROME_HEIGHT = 160;
// Panelin kendi tutma bayrakları 1, 2 ve 4; bizimki onlarla çakışmasın.
const HOLD_START_MENU = 8;
// Atölye Mac Stili açıksa menü dock yerine üst çubuktaki bu düğmeden açılır.
const TOP_BAR_ROLE = 'atolye-mac-logo';

const vertical = params =>
    new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL, x_expand: true, ...params});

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
    constructor(panel, settings, user, recent) {
        this._panel = panel;
        this._settings = settings;
        this._user = user;
        this._recent = recent;
        this._appSystem = Shell.AppSystem.get_default();
        this._results = [];
        this._shownDocuments = [];
        this._page = 'pinned';

        const wrapper = panel.showAppsIconWrapper;
        this.button = wrapper.actor;

        this.menu = new PopupMenu.PopupMenu(this.button, 0, panel.geom.position);
        this.menu.setSourceAlignment(0);
        this.menu.box.add_style_class_name('baslat-content');
        this.menu.actor.add_style_class_name('baslat-menu');
        this.menu.actor.hide();
        Main.uiGroup.add_child(this.menu.actor);
        this._manager = new PopupMenu.PopupMenuManager(this.button);
        this._manager.addMenu(this.menu);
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

    toggle() {
        if (this.menu.isOpen) {
            this.menu.close(BoxPointer.PopupAnimation.FULL);
            return;
        }
        if (Main.overview.visible)
            Main.overview.hide();
        const area = Main.layoutManager.getWorkAreaForMonitor(this._panel.monitor.index);
        const scale = St.ThemeContext.get_for_stage(global.stage).scale_factor;
        this._room = Math.floor(area.height / scale) - CHROME_HEIGHT;
        SystemActions.getDefault().forceUpdate();
        this._arrangeTopRow();
        this._entry.set_text('');
        this._showPage('pinned');
        this._reloadDocuments();
        const anchor = this._topBarButton();
        this._anchor = anchor;
        // Dock gizliyse menü konumunu hesaplamadan önce yerine gelmeli.
        if (!anchor || this._panel.isMerged)
            this._panel.intellihide?.revealAndHold(HOLD_START_MENU, true);
        this.menu._boxPointer.updateArrowSide(anchor && !this._panel.isMerged
            ? St.Side.TOP : this._panel.geom.position);
        this.menu.open(BoxPointer.PopupAnimation.FULL);
        // Yatay dock içeriği kadar uzunsa menü düğmeye değil, dock'un ortasına hizalanır.
        if (anchor) {
            this.menu.setSourceAlignment(0.5);
            this.menu._boxPointer.setPosition(anchor, 0);
            anchor.add_style_pseudo_class('active');
        } else if (this._panel.geom.dynamic && !this._panel.geom.vertical) {
            this.menu.setSourceAlignment(0.5);
            this.menu._boxPointer.setPosition(this._panel, 0.5);
        } else {
            // Düğme gizliyse menü panelin başından açılır.
            this.menu.setSourceAlignment(this.button.mapped ? 0.5 : 0);
            this.menu._boxPointer.setPosition(this.button.mapped ? this.button : this._panel, 0);
        }
        (this._entry.visible ? this._entry : this.menu.actor).grab_key_focus();
    }

    _topBarButton() {
        const button = Main.panel.statusArea[TOP_BAR_ROLE];
        return button?.mapped && this.monitorIndex === Main.layoutManager.primaryIndex
            ? button : null;
    }

    _onOpenChanged(open) {
        if (open) {
            if (this._anchor && !this._panel.isMerged)
                return;
            this._panel.intellihide?.revealAndHold(HOLD_START_MENU);
            this._panel.showAppsIconWrapper.realShowAppsIcon.hideLabel?.();
        } else {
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
        this._entry.clutter_text.connect('text-changed', () => this._onSearchChanged());
        this._entry.clutter_text.connect('activate', () => this._results[0]?.());
        root.add_child(this._buildTopRow());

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

        // Bir kutucuk odaktayken yazmaya başlanırsa harf aramaya gider. Arama kapatılmış
        // olsa da o an görünür.
        this.menu.actor.connect('key-press-event', (_actor, event) => {
            const char = event.get_key_unicode();
            const modifiers = event.get_state() &
                (Clutter.ModifierType.CONTROL_MASK | Clutter.ModifierType.MOD1_MASK);
            if (modifiers || !char || !/[\p{L}\p{N}]/u.test(char) ||
                this._entry.contains(global.stage.get_key_focus()))
                return Clutter.EVENT_PROPAGATE;
            this._entry.show();
            this._space.hide();
            this._entry.grab_key_focus();
            this._entry.clutter_text.set_text(this._entry.get_text() + char);
            this._entry.clutter_text.set_cursor_position(-1);
            return Clutter.EVENT_STOP;
        });
    }

    // Kullanıcı, arama, ayarlar, kilit ve kapatma. Sırası ve hangilerinin duracağı ayarlanır.
    _buildTopRow() {
        this._top = new St.BoxLayout({style_class: 'baslat-top'});

        const photo = new UserPhoto(this._user, 'baslat-avatar', 36);
        const name = new St.Label({y_align: Clutter.ActorAlign.CENTER, style_class: 'baslat-user-name'});
        name.clutter_text.ellipsize = Pango.EllipsizeMode.END;
        this._user.bind('show-name', name, 'visible', Gio.SettingsBindFlags.GET);
        const userBox = new St.BoxLayout({style_class: 'baslat-user-box'});
        userBox.add_child(photo.actor);
        userBox.add_child(name);
        const user = new St.Button({
            style_class: 'baslat-user', can_focus: true, child: userBox,
            y_align: Clutter.ActorAlign.CENTER,
        });
        photo.connectName(name, () => {
            name.text = photo.name;
            user.accessible_name = photo.name;
        });
        user.connect('clicked', () => this._launchId('gnome-users-panel.desktop'));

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
        this._topItems = {
            user,
            search: this._entry,
            settings: button('emblem-system-symbolic', 'Ayarlar',
                () => this._launchId('org.gnome.Settings.desktop')),
            lock: button('system-lock-screen-symbolic', 'Kilitle', () => this._lockScreen()),
            power: button('system-shutdown-symbolic', 'Kapat ya da yeniden başlat',
                actor => this._openPowerMenu(actor)),
        };
        Object.values(this._topItems).forEach(actor => this._top.add_child(actor));
        // Arama kapalıyken diğerleri onun iki yanında durmaya devam eder.
        this._space = new St.Widget({x_expand: true});
        this._top.add_child(this._space);
        this._user.connectObject('changed', () => this._arrangeTopRow(), this._top);
        this._arrangeTopRow();
        return this._top;
    }

    _arrangeTopRow() {
        const names = Object.keys(this._topItems);
        const saved = this._user.get_strv('menu-order').filter(name => names.includes(name));
        for (const name of new Set([...saved, ...names])) {
            const actor = this._topItems[name];
            actor.visible = this._user.get_boolean(`show-${name}`) &&
                (name !== 'lock' || SystemActions.getDefault().can_lock_screen);
            this._top.set_child_above_sibling(actor, null);
            if (actor === this._entry)
                this._top.set_child_above_sibling(this._space, null);
        }
        this._space.visible = !this._entry.visible;
    }

    _lockScreen() {
        this.menu.close(BoxPointer.PopupAnimation.NONE);
        SystemActions.getDefault().activateLockScreen();
    }

    _clear() {
        this._subMenu?.close();
        this._content.destroy_all_children();
        this._results = [];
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
        const query = this._entry.get_text().trim();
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

    _addGrid(apps) {
        for (let i = 0; i < apps.length; i += COLUMNS) {
            const row = new St.BoxLayout({style_class: 'baslat-row'});
            for (const app of apps.slice(i, i + COLUMNS)) {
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
                row.add_child(this._appButton(app, 'baslat-tile', box));
            }
            this._content.add_child(row);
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
                if (this._page === 'pinned' && !this._entry.get_text())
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
            this._entry.grab_key_focus();
            return GLib.SOURCE_REMOVE;
        });
    }

    _openPowerMenu(source) {
        const actions = SystemActions.getDefault();
        actions.forceUpdate();
        this._openSubMenu(source, St.Side.TOP, menu => {
            const add = (label, allowed, activate) => {
                if (!allowed)
                    return;
                menu.addAction(label, () => {
                    this.menu.close(BoxPointer.PopupAnimation.NONE);
                    activate();
                });
            };
            add('Kilitle', actions.can_lock_screen, () => actions.activateLockScreen());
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
        this._user = this.getSettings(USER_SCHEMA);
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
        this._user = null;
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
            .map(panel => new StartMenu(panel, this._settings, this._user, this._recent));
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
