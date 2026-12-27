// SPDX-License-Identifier: GPL-3.0-or-later
// Üst çubuktaki GitHub simgesinin menüsü: depolar ve hesap alanı.

import Clutter from 'gi://Clutter';
import St from 'gi://St';

import {ensureActorVisibleInScrollView} from 'resource:///org/gnome/shell/misc/animationUtils.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

import {describeRepo, isToken} from './github.js';
import {actionItem, entryItem, messageItem, toggleItem} from './menu-items.js';

const TOKEN_PAGE = 'https://github.com/settings/tokens';

export function fillGithubMenu(menu, github, openUrl) {
    menu.box.add_style_class_name('atolye-mac-places');
    menu.box.add_style_class_name('atolye-mac-form');

    const holder = new PopupMenu.PopupMenuSection();
    const list = new PopupMenu.PopupMenuSection();
    const scroll = new St.ScrollView({
        style_class: 'atolye-github-list',
        hscrollbar_policy: St.PolicyType.NEVER,
        child: list.actor,
    });
    holder.actor.add_child(scroll);
    menu.addMenuItem(holder);
    menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

    let destroyed = false;
    scroll.connect('destroy', () => (destroyed = true));

    const open = url => {
        menu.close();
        openUrl(url);
    };
    const render = (error = null) => {
        list.removeAll();
        if (!github.user)
            list.addMenuItem(messageItem('GitHub hesabı eklenmedi', 'Aşağıdan hesabınızı bağlayın.'));
        else if (error)
            list.addMenuItem(messageItem('Depolar alınamadı', error.message));
        else if (!github.repos)
            list.addMenuItem(messageItem('Depolar alınıyor…'));
        else if (!github.repos.length)
            list.addMenuItem(messageItem('Depo bulunamadı'));
        for (const repo of github.user && github.repos || [])
            list.addMenuItem(repoItem(repo, scroll, () => open(repo.url)));
        profile.visible = Boolean(github.user);
        signOut.visible = Boolean(github.user) && account.visible;
    };
    const load = async () => {
        let error = null;
        try {
            await github.load();
        } catch (e) {
            error = e;
        }
        if (!destroyed)
            render(error);
    };

    const profile = actionItem('GitHub’da Aç', 'web-browser-symbolic',
        () => open(`https://github.com/${github.user}?tab=repositories`));
    const account = entryItem({
        text: github.user,
        hint: 'Kullanıcı adı ya da token',
        name: 'GitHub kullanıcı adı ya da erişim anahtarı',
        note: 'Kullanıcı adı herkese açık depoları gösterir. Özel depolar için token girin.',
        isSecret: isToken,
        submit: text => github.connect(text),
        done: () => {
            showAccount(false);
            render();
        },
    });
    const tokens = actionItem('Token Oluştur…', 'dialog-password-symbolic', () => open(TOKEN_PAGE));
    const signOut = actionItem('Hesabı Kaldır', 'user-trash-symbolic', () => {});
    signOut.activate = () => {   // menü açık kalır
        github.signOut().then(() => {
            if (destroyed)
                return;
            account.entry.text = '';
            render();
        }, e => !destroyed && render(e));
    };

    const [toggle, showAccount] = toggleItem('Hesap', 'avatar-default-symbolic', visible => {
        account.visible = visible;
        tokens.visible = visible;
        signOut.visible = visible && Boolean(github.user);
        if (account.mapped)
            account.entry.grab_key_focus();
    }, false);
    for (const item of [profile, toggle, account, tokens, signOut])
        menu.addMenuItem(item);
    render();

    // Menü oturum açılırken de doldurulur; ağa ve anahtarlığa ancak kullanıcı açınca gidilir.
    menu.connectObject('open-state-changed', (_menu, isOpen) => {
        if (!isOpen)
            return;
        if (!github.user)
            showAccount(true);
        else if (!github.isFresh)
            load();
    }, scroll);
}

function repoItem(repo, scroll, activate) {
    const item = new PopupMenu.PopupBaseMenuItem();
    item.setOrnament(PopupMenu.Ornament.HIDDEN);
    item.add_child(new St.Icon({
        icon_name: repo.private ? 'changes-prevent-symbolic' : 'folder-symbolic',
        style_class: 'popup-menu-icon',
        y_align: Clutter.ActorAlign.CENTER,
    }));
    const box = new St.BoxLayout({orientation: Clutter.Orientation.VERTICAL, x_expand: true});
    box.add_child(new St.Label({text: repo.name, style_class: 'atolye-github-name'}));
    const details = describeRepo(repo, Date.now());
    if (details)
        box.add_child(new St.Label({text: details, style_class: 'atolye-form-text'}));
    item.add_child(box);
    item.accessible_name = [repo.name, repo.private && 'özel', details].filter(Boolean).join(', ');
    item.connect('key-focus-in', () => ensureActorVisibleInScrollView(scroll, item));
    item.connect('activate', activate);
    return item;
}
