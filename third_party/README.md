# Gömülü eklentiler

Buradaki dosyalar yayın etiketlerinden değiştirilmeden alındı. Atölye'ye özgü
değişiklikler `tools/build_shell.py` içindedir ve derleme sırasında uygulanır.

| Dizin | Proje | Sürüm | Commit | Lisans |
|---|---|---|---|---|
| `panel` | [Dash to Panel](https://github.com/home-sweet-gnome/dash-to-panel), Jason DeRose, Charles Gagnon ve katkıcılar | 74 | db578c4 | GPL-2.0-or-later |
| `blur` | [Blur my Shell](https://github.com/aunetx/blur-my-shell), aunetx ve katkıcılar | 80 | e4ab0c0 | GPL-3.0-or-later |

Yeni sürüme geçmek için dosyaları değiştir, `tools/build_shell.py` içindeki sürüm
numarasını güncelle ve testleri çalıştır. Beklenen satır bulunamazsa derleme durur.
