# Atölye

Debian için GNOME özelleştirme ve geliştirme yardımcısı. Hedef sürüm Debian 13
(GNOME 48). GTK 4 ve libadwaita 1.5 ya da üstü gerekir, bu yüzden Debian 12'de çalışmaz.

## Bölümler

- Görünüm, yazı tipleri, üst çubuk ve masaüstü, pencereler, klavye ve fare
- Mac klavyesi: Cmd, Option ve Ctrl tuşlarının yerini değiştirme
- Açılış: Plymouth animasyonu oluşturma, GRUB menüsünü gizleme
- Eklentiler: açma, kapatma, ayarlar, kaldırma
- Bakım: güncelleme, gereksiz paketler, önbellek, günlükler, önerilen paketler
- Profiller: ayarları dosyaya kaydetme, geri yükleme, sıfırlama
- Geliştirici: yeni eklenti iskeleti, deneme oturumu, günlükler

## Geliştirme

    python3 -m atolye                                      # kaynaktan çalıştır
    GSETTINGS_BACKEND=memory python3 -m atolye             # kendi ayarlarına dokunmadan dene
    python3 -m unittest                                    # testler
    dpkg-buildpackage -us -uc -b                           # .deb üret

Yeni bir ayar eklemek için `atolye/catalog.py` dosyasına bir satır yazmak yeterlidir.
Arayüz, profiller ve sıfırlama bu listeyi kullanır.
