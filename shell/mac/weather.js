// SPDX-License-Identifier: GPL-3.0-or-later
// Hava durumu verisi: posta kodunu konuma çevirir ve Open-Meteo'dan tahmin alır.
// GNOME Shell modüllerine bağlı değildir; gjs ile tek başına denenebilir.

import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Soup from 'gi://Soup?version=3.0';

export const MAX_DAYS = 7;

const GEOCODING = 'https://geocoding-api.open-meteo.com/v1/search';
const FORECAST = 'https://api.open-meteo.com/v1/forecast';
const POSTAL = 'https://api.zippopotam.us';

// Türkiye'de posta kodunun ilk iki hanesi ilin plaka kodudur.
const TR_PROVINCES = [
    'Adana', 'Adıyaman', 'Afyonkarahisar', 'Ağrı', 'Amasya', 'Ankara', 'Antalya', 'Artvin',
    'Aydın', 'Balıkesir', 'Bilecik', 'Bingöl', 'Bitlis', 'Bolu', 'Burdur', 'Bursa', 'Çanakkale',
    'Çankırı', 'Çorum', 'Denizli', 'Diyarbakır', 'Edirne', 'Elazığ', 'Erzincan', 'Erzurum',
    'Eskişehir', 'Gaziantep', 'Giresun', 'Gümüşhane', 'Hakkari', 'Hatay', 'Isparta', 'Mersin',
    'İstanbul', 'İzmir', 'Kars', 'Kastamonu', 'Kayseri', 'Kırklareli', 'Kırşehir', 'Kocaeli',
    'Konya', 'Kütahya', 'Malatya', 'Manisa', 'Kahramanmaraş', 'Mardin', 'Muğla', 'Muş',
    'Nevşehir', 'Niğde', 'Ordu', 'Rize', 'Sakarya', 'Samsun', 'Siirt', 'Sinop', 'Sivas',
    'Tekirdağ', 'Tokat', 'Trabzon', 'Tunceli', 'Şanlıurfa', 'Uşak', 'Van', 'Yozgat', 'Zonguldak',
    'Aksaray', 'Bayburt', 'Karaman', 'Kırıkkale', 'Batman', 'Şırnak', 'Bartın', 'Ardahan',
    'Iğdır', 'Yalova', 'Karabük', 'Kilis', 'Osmaniye', 'Düzce',
];
// Merkezi il adından farklı olan iller
const TR_CENTERS = {Hatay: 'Antakya', Kocaeli: 'İzmit', Sakarya: 'Adapazarı'};

export class WeatherError extends Error {}

export function normalizePostalCode(country, text) {
    const code = text.trim().toUpperCase();
    // Bu ülkelerde servis yalnızca kodun ilk bölümünü tanır: "1012 AB", "SW1A 1AA"
    if (country === 'NL')
        return code.replace(/\s/g, '').slice(0, 4);
    if (country === 'GB') {
        const compact = code.replace(/\s/g, '');
        return compact.length > 4 ? compact.slice(0, -3) : compact;
    }
    return code.replace(/\s/g, '');
}

export function turkishProvince(code) {
    return /^\d{5}$/.test(code) ? TR_PROVINCES[Number(code.slice(0, 2)) - 1] ?? null : null;
}

/** WMO hava kodunu simge adına (icons/atolye-weather-*.svg) ve Türkçe açıklamaya çevirir. */
export function describe(code, isDay = true) {
    const clear = isDay ? 'sun' : 'moon';
    if (code === 0)
        return {icon: clear, text: 'Açık'};
    if (code === 1)
        return {icon: `${clear}-cloud`, text: 'Az bulutlu'};
    if (code === 2)
        return {icon: `${clear}-cloud`, text: 'Parçalı bulutlu'};
    if (code === 3)
        return {icon: 'cloud', text: 'Kapalı'};
    if (code === 45 || code === 48)
        return {icon: 'fog', text: 'Sisli'};
    if (code >= 51 && code <= 57)
        return {icon: 'drizzle', text: 'Çisenti'};
    if (code >= 61 && code <= 67)
        return {icon: 'rain', text: 'Yağmurlu'};
    if (code >= 71 && code <= 77)
        return {icon: 'snow', text: 'Karlı'};
    if (code >= 80 && code <= 82)
        return {icon: 'rain', text: 'Sağanak'};
    if (code === 85 || code === 86)
        return {icon: 'snow', text: 'Kar sağanağı'};
    if (code >= 95)
        return {icon: 'storm', text: 'Fırtına'};
    return {icon: 'cloud', text: ''};
}

const isWet = code => code >= 51;

/** Saatlik kodların özeti: en az üç saat yağış varsa yağış, yoksa en sık görülen hava. */
function dominant(codes) {
    const wet = codes.filter(isWet);
    const counts = new Map();
    for (const code of wet.length >= 3 ? wet : codes)
        counts.set(code, (counts.get(code) ?? 0) + 1);
    return [...counts].sort((a, b) => b[1] - a[1] || b[0] - a[0])[0]?.[0];
}

function wetName(code) {
    if (code >= 95)
        return 'fırtına';
    if ((code >= 71 && code <= 77) || code === 85 || code === 86)
        return 'kar';
    return code <= 57 ? 'çisenti' : code >= 80 ? 'sağanak' : 'yağmur';
}

/** Şu an kuruysa önümüzdeki 18 saatte başlayacak ilk yağışı anlatır; yoksa null. */
function outlook(now, code, hours) {
    if (!now || isWet(code))
        return null;
    const next = hours.filter(h => h.time > now).slice(0, 18).find(h => isWet(h.code));
    if (!next)
        return null;
    const hour = Number(next.time.slice(11, 13));
    const tomorrow = next.time.slice(0, 10) !== now.slice(0, 10);
    let when = 'Akşam';
    if (hour < 6 || hour >= 22)
        when = 'Gece';
    else if (hour < 12)
        when = tomorrow ? 'Yarın sabah' : 'Sabah';
    else if (hour < 18)
        when = tomorrow ? 'Yarın öğleden sonra' : 'Öğleden sonra';
    else if (tomorrow)
        when = 'Yarın akşam';
    return `${when} ${wetName(next.code)} bekleniyor`;
}

function nextDate(date) {
    const next = new Date(`${date}T00:00:00Z`);
    next.setUTCDate(next.getUTCDate() + 1);
    return next.toISOString().slice(0, 10);
}

/** Open-Meteo yanıtını widget'ın kullandığı biçime çevirir. */
export function parseForecast(data) {
    const {current, daily, hourly} = data ?? {};
    if (!Number.isFinite(current?.temperature_2m) || !Array.isArray(daily?.time))
        throw new WeatherError('Hava durumu yanıtı okunamadı');
    const hours = (hourly?.time ?? [])
        .map((time, i) => ({time, code: hourly.weather_code?.[i]}))
        .filter(hour => Number.isFinite(hour.code));
    const between = (from, to) => dominant(
        hours.filter(h => h.time >= from && h.time < to).map(h => h.code));
    const days = daily.time.map((date, i) => ({
        date,
        // Gündüz 07-19, gece 19-07 (yerel saat); saatlik veri yoksa günün kodu
        code: between(`${date}T07`, `${date}T19`) ?? daily.weather_code?.[i],
        nightCode: between(`${date}T19`, `${nextDate(date)}T07`) ?? daily.weather_code?.[i],
        max: daily.temperature_2m_max?.[i],
        min: daily.temperature_2m_min?.[i],
    })).filter(day => Number.isFinite(day.max) && Number.isFinite(day.min));
    if (!days.length)
        throw new WeatherError('Hava durumu yanıtı okunamadı');
    return {
        temperature: current.temperature_2m,
        code: current.weather_code,
        isDay: current.is_day !== 0,
        outlook: outlook(current.time, current.weather_code, hours),
        days,
    };
}

function query(params) {
    return Object.entries(params)
        .map(([key, value]) => `${key}=${encodeURIComponent(value)}`).join('&');
}

export class WeatherClient {
    constructor() {
        this._session = new Soup.Session({timeout: 20, user_agent: 'atolye-weather'});
    }

    /** Bulunamayan adreste null döner; ağ ve sunucu hatalarında hata verir. */
    async _json(url, cancellable) {
        const message = Soup.Message.new('GET', url);
        const bytes = await new Promise((resolve, reject) => {
            this._session.send_and_read_async(
                message, GLib.PRIORITY_DEFAULT, cancellable, (session, result) => {
                    try {
                        resolve(session.send_and_read_finish(result));
                    } catch (e) {
                        reject(e);
                    }
                });
        });
        const status = message.get_status();
        if (status === Soup.Status.NOT_FOUND)
            return null;
        if (status !== Soup.Status.OK)
            throw new Error(`HTTP ${status}`);
        return JSON.parse(new TextDecoder().decode(bytes.get_data()));
    }

    async locate(country, postalCode, cancellable) {
        const code = normalizePostalCode(country, postalCode);
        const missing = () => new WeatherError('Posta kodu bulunamadı');
        if (!code)
            throw missing();

        if (country === 'TR') {
            const province = turkishProvince(code);
            if (!province)
                throw missing();
            const data = await this._json(`${GEOCODING}?${query({
                name: TR_CENTERS[province] ?? province,
                countryCode: 'TR', language: 'tr', count: 10, format: 'json',
            })}`, cancellable);
            const place = data?.results?.find(r => ['PPLA', 'PPLC'].includes(r.feature_code)) ??
                data?.results?.[0];
            if (!place)
                throw missing();
            return {name: province, latitude: place.latitude, longitude: place.longitude};
        }

        const data = await this._json(
            `${POSTAL}/${country}/${encodeURIComponent(code)}`, cancellable);
        const place = data?.places?.[0];
        const latitude = parseFloat(place?.latitude);
        const longitude = parseFloat(place?.longitude);
        if (!Number.isFinite(latitude) || !Number.isFinite(longitude))
            throw missing();
        return {name: place['place name'], latitude, longitude};
    }

    async forecast(place, cancellable) {
        const data = await this._json(`${FORECAST}?${query({
            latitude: place.latitude,
            longitude: place.longitude,
            current: 'temperature_2m,weather_code,is_day',
            hourly: 'weather_code',
            daily: 'weather_code,temperature_2m_max,temperature_2m_min',
            timezone: 'auto',
            forecast_days: MAX_DAYS,
        })}`, cancellable);
        return parseForecast(data);
    }

    destroy() {
        this._session.abort();
        this._session = null;
    }
}

export function isCancelled(error) {
    return error instanceof GLib.Error &&
        error.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED);
}
