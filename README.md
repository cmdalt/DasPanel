# Atölye

Debian için GNOME özelleştirme ve geliştirme yardımcısı. Hedef sürüm Debian 13
(GNOME 48). GTK 4 ve libadwaita 1.5 ya da üstü gerekir, bu yüzden Debian 12'de çalışmaz.

## Bölümler

- Görünüm, yazı tipleri, üst çubuk ve masaüstü
- Input: klavye, Mac klavyesinde Cmd, Option ve Ctrl tuşlarının yerini değiştirme, dokunmatik yüzey ve fare
- İmleç: fare imlecinin şeklini, rengini ve boyutunu seçme (`atolye/cursor.py`); taş görünümlü
  hazır set (`atolye/gemset.py`)
- Windows: pencere davranışı; kapatma, küçültme, büyütme düğmelerinin tasarımı (`atolye/winbuttons.py`)
  Kendi düğmesini çizen Electron uygulamaları için `atolye/electron.py`
- Açılış: Plymouth animasyonu oluşturma, GRUB menüsünü gizleme
- Panel: Dash to Panel'in Atölye'ye gömülü sürümü
- Üst çubuktaki durum simgelerinin eşit ve ayarlanabilir aralığı (`shell/topbar`)
- Üst çubuk ve dock için, tek panelde birleşebilen Mac düzeni (`shell/mac`), Super tuşuyla açılan başlat menüsü (`shell/start`)
- Masaüstü widget'ları (`shell/mac/widgets.js`); internet radyosu ayrı süreçte çalar (`shell/mac/radio-player.js`)
- Dokunmatik yüzey: üç parmakla sürükleme, basılı sol tuş gibi (`shell/gestures`)
- Pencere belleği: uygulamalar son bırakıldıkları yerde ve boyutta açılır (`shell/windows`)
- Eklentiler: açma, kapatma, ayarlar, kaldırma
- Bakım: güncelleme, gereksiz paketler, önbellek, günlükler, önerilen paketler
- Profiller: ayarları dosyaya kaydetme, geri yükleme, sıfırlama
- Geliştirici: yeni eklenti iskeleti, deneme oturumu, günlükler

## Kurulum

Hazır paketler `paketler/` klasöründedir (git'e eklenmez):

    sudo apt install ./paketler/atolye_*_all.deb

Sonra oturumu kapatıp yeniden aç. Kurulu program `/usr/share/atolye`, GNOME bileşenleri
`/usr/share/gnome-shell/extensions/atolye-*@atolye.org` altındadır.

## Geliştirme

    python3 tools/build_shell.py build/shell               # kabuk bileşenlerini derle
    python3 -m atolye                                      # kaynaktan çalıştır
    GSETTINGS_BACKEND=memory python3 -m atolye             # kendi ayarlarına dokunmadan dene
    python3 -m unittest                                    # testler
    sudo apt build-dep ./                                  # derleme araçlarını kur (bir kez)
    tools/build_deb.sh                                     # .deb üret, paketler/ klasörüne koy
    tools/build_deb.sh -v 0.16.15 -m "Değişiklik" -i       # sürümü yükselt, derle ve kur

Yeni bir ayar eklemek için `atolye/catalog.py` dosyasına bir satır yazmak yeterlidir.
Arayüz, profiller ve sıfırlama bu listeyi kullanır.

## Varsayılan ayarlar

Atölye bileşenlerinin varsayılanları `shell/*/schemas` ve `tools/build_shell.py` içindedir.
Paket, GNOME'un kendi ayarlarının varsayılanlarını değiştirmez.

## Panel

`third_party/panel` içinde Dash to Panel (GPL-2.0-or-later) değiştirilmeden durur.
`tools/build_shell.py` bundan `atolye-panel@atolye.org` bileşenini üretir. Ayar şeması özgün
eklentiyle aynıdır, bu yüzden önceki ayarlar geçerli kalır. `shell/guard.js`, özgün eklenti
açıkken bileşeni bekletir; ikisi birlikte çalışmaz. Oturum açıkken kurulan bileşen, oturum kapatılıp
yeniden açılınca görünür.
