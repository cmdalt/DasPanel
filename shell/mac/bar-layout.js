// SPDX-License-Identifier: GPL-3.0-or-later
// Üst çubuktaki öğelerin yeri ve sırası. bar-items ayarı 'bölüm:ad' öğelerinden oluşur;
// atolye/components.py içindeki bar_layout() aynı kuralı kullanır.

export const DEFAULT_LAYOUT = {
    left: ['files', 'devices', 'timer', 'github'],
    center: ['terminal'],
    right: ['battery', 'wifi', 'search', 'clock', 'control-center', 'shutdown'],
};

// Bilinmeyen ve yinelenen öğeler atılır; eksikler kendi varsayılan bölümünün sonuna girer.
// apps: eklenen programların masaüstü dosyası adları; yeri seçilmemişse solun sonuna girerler.
export function readLayout(saved, apps = []) {
    const names = [...Object.values(DEFAULT_LAYOUT).flat(), ...apps];
    const layout = {left: [], center: [], right: []};
    const seen = new Set();
    const add = (area, name) => {
        if (!Object.hasOwn(layout, area) || !names.includes(name) || seen.has(name))
            return;
        seen.add(name);
        layout[area].push(name);
    };
    for (const entry of saved) {
        const colon = entry.indexOf(':');
        add(entry.slice(0, colon), entry.slice(colon + 1));
    }
    for (const [area, defaults] of Object.entries(DEFAULT_LAYOUT))
        defaults.forEach(name => add(area, name));
    apps.forEach(name => add('left', name));
    return layout;
}

// 20.01.12 ve öncesinin ayarları: yalnızca sağdakilerin sırası ve saatin ortada olup olmadığı.
export function fromOldSettings(statusOrder, clockInStatus) {
    const saved = statusOrder.map(name =>
        name === 'clock' && !clockInStatus ? 'center:clock' : `right:${name}`);
    if (!clockInStatus)
        saved.unshift('center:terminal', 'center:clock');
    const layout = readLayout(saved);
    return Object.entries(layout).flatMap(([area, names]) => names.map(name => `${area}:${name}`));
}
