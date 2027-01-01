// SPDX-License-Identifier: GPL-3.0-or-later
// Kayıtlı pencere yerinin ekrana uydurulması. GNOME'a bağlı değildir, ayrı denenebilir.

const VISIBLE_WIDTH = 100;
const VISIBLE_HEIGHT = 40;
const CASCADE = 32;

const clamp = (value, low, high) => Math.max(low, Math.min(value, high));

const overlap = (start, size, otherStart, otherSize) =>
    Math.min(start + size, otherStart + otherSize) - Math.max(start, otherStart);

// Başlık çubuğu bir ekranda tutulabilecek kadar görünüyorsa yer aynen kalır. Ekran
// çıkarılmış ya da küçülmüşse pencere en yakın çalışma alanının içine alınır.
// areas: ekranların çalışma alanları, birincil ekran başta.
export function fitRect(rect, areas) {
    const reachable = areas.some(area =>
        overlap(rect.x, rect.width, area.x, area.width) >= Math.min(VISIBLE_WIDTH, rect.width) &&
        rect.y >= area.y && rect.y + VISIBLE_HEIGHT <= area.y + area.height);
    if (reachable || !areas.length)
        return {...rect};

    const shared = area =>
        Math.max(0, overlap(rect.x, rect.width, area.x, area.width)) *
        Math.max(0, overlap(rect.y, rect.height, area.y, area.height));
    const area = areas.reduce((best, next) => shared(next) > shared(best) ? next : best);
    const width = Math.min(rect.width, area.width);
    const height = Math.min(rect.height, area.height);
    return {
        x: clamp(rect.x, area.x, area.x + area.width - width),
        y: clamp(rect.y, area.y, area.y + area.height - height),
        width, height,
    };
}

// Aynı uygulamanın açık penceresi tam o yerdeyse yenisi biraz kaydırılır.
export function cascade(rect, others) {
    const moved = {...rect};
    while (others.some(other => other.x === moved.x && other.y === moved.y)) {
        moved.x += CASCADE;
        moved.y += CASCADE;
    }
    return moved;
}

export function sameRect(a, b) {
    return a.x === b.x && a.y === b.y && a.width === b.width && a.height === b.height;
}

// Dosya elle bozulmuş olabilir; geçersiz kayıtlar atılır.
export function readPlaces(text) {
    let saved;
    try {
        saved = JSON.parse(text);
    } catch {
        return new Map();
    }
    if (!saved || typeof saved !== 'object' || Array.isArray(saved))
        return new Map();
    return new Map(Object.entries(saved).filter(([, place]) =>
        place && ['x', 'y', 'width', 'height'].every(key => Number.isInteger(place[key])) &&
        place.width > 0 && place.height > 0));
}
