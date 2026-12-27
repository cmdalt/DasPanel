// SPDX-License-Identifier: GPL-3.0-or-later
// GitHub depolarının listesi. Kullanıcı adıyla yalnızca herkese açık depolar, erişim anahtarıyla
// (token) özel olanlar da gelir. Anahtar ayarlarda değil, GNOME anahtarlığında saklanır.
// GNOME Shell modüllerine bağlı değildir; gjs ile tek başına denenebilir.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Soup from 'gi://Soup?version=3.0';

const API = 'https://api.github.com';
const PAGE = 100;
const MAX_PAGES = 5;
const FRESH_MS = 5 * 60 * 1000;
const SECRET_NAME = 'org.atolye.Atolye.GitHub';

export function isToken(text) {
    return /^(gh[a-z]_|github_pat_)/.test(text);
}

export function parseRepos(data) {
    return data.filter(repo => repo.html_url?.startsWith('https://github.com/')).map(repo => ({
        name: repo.name,
        url: repo.html_url,
        private: Boolean(repo.private),
        archived: Boolean(repo.archived),
        language: repo.language ?? '',
        stars: repo.stargazers_count ?? 0,
        pushed: Date.parse(repo.pushed_at ?? '') || 0,
    })).sort((a, b) => b.pushed - a.pushed);
}

export function timeAgo(time, now) {
    const minutes = Math.floor((now - time) / 60000);
    if (minutes < 1)
        return 'az önce';
    for (const [size, unit] of [[525600, 'yıl'], [43200, 'ay'], [1440, 'gün'], [60, 'saat'], [1, 'dakika']]) {
        if (minutes >= size)
            return `${Math.floor(minutes / size)} ${unit} önce`;
    }
    return '';
}

export function describeRepo(repo, now) {
    return [
        repo.archived && 'Arşiv',
        repo.language,
        repo.stars > 0 && `★ ${repo.stars}`,
        repo.pushed > 0 && timeAgo(repo.pushed, now),
    ].filter(Boolean).join(' · ');
}

// Anahtarlık işlevleri; kitaplık yoksa yalnızca anahtar kullanılamaz, eklenti çalışır.
async function secret(name, ...args) {
    const {default: Secret} = await import('gi://Secret?version=1');
    const schema = new Secret.Schema(SECRET_NAME, Secret.SchemaFlags.NONE,
        {service: Secret.SchemaAttributeType.STRING});
    const before = name === 'store' ? [Secret.COLLECTION_DEFAULT, 'Atölye: GitHub'] : [];
    return new Promise((resolve, reject) => {
        Secret[`password_${name}`](schema, {service: 'github'}, ...before, ...args, null,
            (_source, result) => {
                try {
                    resolve(Secret[`password_${name}_finish`](result));
                } catch (e) {
                    reject(e);
                }
            });
    });
}

export class GitHub {
    constructor(settings) {
        this._settings = settings;
        this._session = new Soup.Session({timeout: 20, user_agent: 'Atolye'});
        this._cancellable = new Gio.Cancellable();
        this._loadedAt = 0;
        this._loading = null;
        this._account = 0;   // hesap değişince artar; eski hesabın geciken yanıtı atılır
        this.repos = null;   // henüz alınmadıysa null
    }

    get user() {
        return this._settings.get_string('github-user');
    }

    get isFresh() {
        return this.repos !== null && Date.now() - this._loadedAt < FRESH_MS;
    }

    // Listeyi yeniler; süren bir istek varsa onu bekler.
    load() {
        this._loading ??= this._load().finally(() => (this._loading = null));
        return this._loading;
    }

    async _load() {
        const account = this._account;
        const {user} = this;
        if (!user)
            return;
        let token = null;
        try {
            token = await secret('lookup');
        } catch (e) {
            // Anahtarlık yoksa herkese açık depolar yine gösterilir
            console.warn(`Atölye: GitHub anahtarı okunamadı: ${e.message}`);
        }
        const repos = await this._fetch(user, token);
        if (account === this._account)
            this._keep(repos);
    }

    _keep(repos) {
        this.repos = repos;
        this._loadedAt = Date.now();
    }

    // text: kullanıcı adı ya da erişim anahtarı. Önce denenir, çalışırsa saklanır.
    async connect(text) {
        const token = isToken(text) ? text : null;
        const {login} = await this._json(
            token ? '/user' : `/users/${encodeURIComponent(text)}`, token);
        const repos = await this._fetch(login, token);
        try {
            if (token)
                await secret('store', token);
            else
                await secret('clear');
        } catch (e) {
            if (token)
                throw new Error(`Anahtar saklanamadı: ${e.message}`);
        }
        if (this._cancellable.is_cancelled())
            return;
        this._account++;
        this._settings.set_string('github-user', login);
        this._keep(repos);
    }

    async signOut() {
        this._account++;
        this._settings.set_string('github-user', '');
        this.repos = null;
        await secret('clear');
    }

    async _fetch(user, token) {
        const path = token
            ? '/user/repos?affiliation=owner&'
            : `/users/${encodeURIComponent(user)}/repos?`;
        const data = [];
        for (let page = 1; page <= MAX_PAGES; page++) {
            const part = await this._json(`${path}sort=pushed&per_page=${PAGE}&page=${page}`, token);
            data.push(...part);
            if (part.length < PAGE)
                break;
        }
        return parseRepos(data);
    }

    async _json(path, token) {
        const message = Soup.Message.new('GET', `${API}${path}`);
        // Anahtar başka bir adrese taşınmasın
        message.add_flags(Soup.MessageFlags.NO_REDIRECT);
        const headers = message.get_request_headers();
        headers.append('Accept', 'application/vnd.github+json');
        if (token)
            headers.append('Authorization', `Bearer ${token}`);
        let bytes;
        try {
            bytes = await new Promise((resolve, reject) => {
                this._session.send_and_read_async(message, GLib.PRIORITY_DEFAULT, this._cancellable,
                    (session, result) => {
                        try {
                            resolve(session.send_and_read_finish(result));
                        } catch (e) {
                            reject(e);
                        }
                    });
            });
        } catch {
            throw new Error('GitHub’a ulaşılamadı; internet bağlantısını denetleyin.');
        }
        const status = message.get_status();
        if (status === Soup.Status.UNAUTHORIZED)
            throw new Error('Erişim anahtarı geçersiz ya da süresi dolmuş.');
        if (status === Soup.Status.NOT_FOUND)
            throw new Error('Bu adla bir GitHub hesabı yok.');
        if (status === Soup.Status.FORBIDDEN || status === Soup.Status.TOO_MANY_REQUESTS)
            throw new Error('GitHub isteği geri çevirdi; biraz sonra yeniden deneyin.');
        if (status !== Soup.Status.OK)
            throw new Error(`GitHub yanıt vermedi (HTTP ${status}).`);
        return JSON.parse(new TextDecoder().decode(bytes.get_data()));
    }

    destroy() {
        this._cancellable.cancel();
    }
}
