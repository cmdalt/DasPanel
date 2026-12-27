// SPDX-License-Identifier: GPL-3.0-or-later
// Timer'ın ayarlarda saklanan hâli: [durum, değer, toplam saniye]. Oturum kapanınca da süre işler;
// bu yüzden çalışan sayacın değeri bitiş anıdır (Unix, ms), duraklatılanınki kalan saniyedir.

export const EMPTY = ['idle', 0, 0];

export function packTimer(state, remainingMs, total, nowMs) {
    if (state === 'running')
        return [state, Math.round(nowMs + remainingMs), total];
    if (state === 'paused')
        return [state, Math.ceil(remainingMs / 1000), total];
    return EMPTY;
}

// {state, remainingMs, total} ya da saklanan sayaç yoksa null; süre bu arada dolduysa state 'expired' olur.
export function unpackTimer([state, value, total], nowMs) {
    if (!(total > 0) || !(value > 0))
        return null;
    if (state === 'paused')
        return {state, remainingMs: Math.min(value, total) * 1000, total};
    if (state !== 'running')
        return null;
    // Saat geri alınmışsa kalan süre toplamı aşmaz.
    const remainingMs = Math.min(value - nowMs, total * 1000);
    return remainingMs > 0 ? {state, remainingMs, total} : {state: 'expired', remainingMs: 0, total};
}
