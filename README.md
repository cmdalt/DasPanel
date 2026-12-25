# Atölye

Debian için GNOME özelleştirme ve geliştirme yardımcısı. Hedef sürüm Debian 13
(GNOME 48). GTK 4 ve libadwaita 1.5 ya da üstü gerekir, bu yüzden Debian 12'de çalışmaz.

## Bölümler

- Görünüm, yazı tipleri, üst çubuk ve masaüstü, pencereler, klavye ve fare
- İmleç: fare imlecinin şeklini, rengini ve boyutunu seçme (`atolye/cursor.py`); taş görünümlü
  hazır set (`atolye/gemset.py`)
- Pencere düğmeleri: kapatma, küçültme, büyütme tasarımı (`atolye/winbuttons.py`)
  Kendi düğmesini çizen Electron uygulamaları için `atolye/electron.py`
- Mac klavyesi: Cmd, Option ve Ctrl tuşlarının yerini değiştirme
- Açılış: Plymouth animasyonu oluşturma, GRUB menüsünü gizleme
- Panel ve Bulanıklık: Dash to Panel ve Blur my Shell'in Atölye'ye gömülü sürümleri
- Üst çubuktaki durum simgelerinin eşit ve ayarlanabilir aralığı (`shell/topbar`)
- Üst çubuk ve dock için, tek panelde birleşebilen Mac düzeni (`shell/mac`), Super tuşuyla açılan başlat menüsü (`shell/start`)
- Dokunmatik yüzey: üç parmakla sürükleme, basılı sol tuş gibi (`shell/gestures`)
- Eklentiler: açma, kapatma, ayarlar, kaldırma
- Bakım: güncelleme, gereksiz paketler, önbellek, günlükler, önerilen paketler
- Profiller: ayarları dosyaya kaydetme, geri yükleme, sıfırlama
- Geliştirici: yeni eklenti iskeleti, deneme oturumu, günlükler

## Geliştirme

    python3 tools/build_shell.py build/shell               # panel ve bulanıklık bileşenlerini derle
    python3 -m atolye                                      # kaynaktan çalıştır
    GSETTINGS_BACKEND=memory python3 -m atolye             # kendi ayarlarına dokunmadan dene
    python3 -m unittest                                    # testler
    dpkg-buildpackage -us -uc -b                           # .deb üret

Yeni bir ayar eklemek için `atolye/catalog.py` dosyasına bir satır yazmak yeterlidir.
Arayüz, profiller ve sıfırlama bu listeyi kullanır.

## Panel ve Bulanıklık

`third_party/` içinde Dash to Panel (GPL-2.0-or-later) ve Blur my Shell (GPL-3.0-or-later)
değiştirilmeden durur. `tools/build_shell.py` bunlardan `atolye-panel@atolye.org` ve
`atolye-blur@atolye.org` bileşenlerini üretir. Ayar şemaları özgün eklentilerle aynıdır,
bu yüzden önceki ayarlar geçerli kalır. `shell/guard.js`, özgün eklenti açıkken bileşeni
bekletir; ikisi birlikte çalışmaz. Oturum açıkken kurulan bileşen, oturum kapatılıp
yeniden açılınca görünür.
