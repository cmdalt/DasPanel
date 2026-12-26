"""İnternet radyosu istasyonları: (ad, yayın adresi) listesinin denetimi."""

from urllib.parse import urlsplit

MAX_STATIONS = 5


def clean_station(name, url):
    """Boşlukları temizler; ad boşsa sunucu adını kullanır. Adres geçersizse ValueError."""
    name, url = " ".join(name.split()), url.strip()
    if url and "://" not in url:
        url = "http://" + url
    try:
        parts = urlsplit(url)
        host = parts.hostname
        parts.port  # geçersiz kapı numarasında ValueError
    except ValueError:
        host = None
    if not host or parts.scheme.lower() not in ("http", "https") or any(c.isspace() for c in url):
        raise ValueError("Adres http:// ya da https:// ile başlayan bir yayın adresi olmalı.")
    return name or host.removeprefix("www."), url


def with_station(stations, index, station):
    """index yerine yazar; index None ise sona ekler. Aynı adres ikinci kez eklenmez."""
    others = [url for i, (_name, url) in enumerate(stations) if i != index]
    if station[1] in others:
        raise ValueError("Bu adres zaten listede.")
    if index is None:
        if len(stations) >= MAX_STATIONS:
            raise ValueError(f"En çok {MAX_STATIONS} istasyon eklenebilir.")
        return [*stations, station]
    return [station if i == index else old for i, old in enumerate(stations)]
