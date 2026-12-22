# 50 gün boyunca uzaktan devam

Ana bilgisayara 50 gün erişilemeyecek (22 Aralık 2026 – yaklaşık 10 Şubat 2027). Geliştirme bu sürede hafif bir dizüstünden (Intel Celeron N3350, 3 GB RAM, KDE Plasma) ve bulut ajanlarıyla sürer. Bu sayfa tek başına yeterlidir.

> Bu adımlar o dizüstünde denenmedi. Temiz klondan kurulum, güncelleme ve kaldırma ana bilgisayarda yalıtılmış ev dizininde denendi. "Denenmedi" yazan satırları sonuç alınca güncelle.

## 1. Yola çıkmadan önce (ana bilgisayarda, 5 dakika)

- [ ] `yaver-tasima-20261222.tar.gz` dosyasını USB belleğe kopyala (içeriği: 3. bölüm). GitHub'a yükleme; depo herkese açık.
- [ ] Dizüstünden GitHub'a, ChatGPT/Codex'e ve Claude'a giriş yapabildiğini dene. İki adımlı doğrulama aygıtın yanında olsun.
- [ ] Ana bilgisayar kapalı kalacaksa Yaver'i kapat. Açık kalacaksa Muhafız ve gece denetimleri kendiliğinden sürer.

## 2. Dallar

| Dal | Ne için |
|---|---|
| `main` | Doğrulanmış son sürüm. Buradan başla. |
| `gece/bilgisayar-kontrolu-20261222` | 22 Aralık gece çalışması. `main`'e alınmamış bir şey kaldıysa buradadır. |
| `referans/bilgisayar-kontrolu-20261220` | En iyi eski masaüstü denetimi sürümü (`9e780d0`, 20 Aralık). Yalnız karşılaştırma için; üzerine yazma. |

Bir şey yavaşladı ya da bozulduysa referansla karşılaştır:

```bash
git fetch origin
git diff origin/referans/bilgisayar-kontrolu-20261220..main -- src/yaver_linux/agent
```

## 3. Taşıma paketi

Bu dosyalar bilerek git dışındadır. Paket yalnız bunları içerir; hafıza, sohbet, ayar, hesap ve anahtar içermez.

`AGENTS.md`, `CLAUDE.md`, `.claude/`, `.agents/`, `.codex/`, `HANDOVER.md`, `PROGRESS.md`, `SON_RAPOR.md`, `DEVIR_DURUMU.md`, `IMPLEMENTATION_PLAN.md`

```bash
cd yaver-linux
tar xzf /yol/yaver-tasima-20261222.tar.gz
git status        # hiçbir şey görünmemeli; görünürse commit etme
```

Paket yanında değilse de çalışabilirsin. En önemli kurallar:

1. Her rapor Türkçe yazılır.
2. Testlerin geçmesi yetmez; değişiklik gerçek KDE Wayland penceresinde de denenir.
3. Denenmemiş iş "tamamlandı" yazılmaz.
4. Güvenlik onayları, izinler ve harcama sınırları gevşetilmez.
5. Kişisel veri, anahtar ve ev dizini yolu commit edilmez.
6. Zorla gönderme, geçmiş silme, etiket ve sürüm yayınlama yapılmaz.

## 4. Dizüstünde hafif kurulum

```bash
git clone https://github.com/yafes1923/yaver-linux.git
cd yaver-linux
./kur.sh --check
./kur.sh --minimal          # ses, OCR, web ve arka plan servisleri kurulmaz
./yaver
```

Gerekirse tek tek ekle: `./kur.sh --bilesen web`, sonra `belgeler`. `ses` ve `ocr` bu işlemcide ağır kalır.

Ana bilgisayarda ölçülen bellek (PSS, 22 Aralık):

| Parça | Bellek |
|---|---|
| Yaver penceresi | 363 MB |
| Codex oturumu | 230 MB |
| OCR işçisi (yalnız ilk ekran okumasından sonra) | 195 MB |
| Ekran paylaşımı | 101 MB |

Hepsi birlikte yaklaşık 0,9 GB eder. 3 GB'lık makinede tarayıcıyı az sekmeyle kullan ve zram ya da takas alanı aç.

## 5. Çalışma düzeni

Ağır işi buluta, gözle bakılacak işi dizüstüne ver.

**Codex Cloud veya Claude Code (web):** GitHub deposunu bağla. Kod, birim testi ve belge işleri burada yapılır. İlk ileti:

```text
docs/50_GUN_DEVAM.md ve docs/REGRESYON.md dosyalarını oku. main'den yeni bir dal aç.
<yapılacak iş>
İlgili testleri çalıştır. Gerçek masaüstünde denenmesi gerekenleri "denenmedi" diye yaz.
main'e doğrudan gönderme; dalı gönder ve pull request aç. Raporu Türkçe yaz.
```

**Her iş için sıra:**

```bash
git switch main && git pull --ff-only
git switch -c is/kisa-ad
# değişiklik + ilgili test
PYTHONPATH=src:tests QT_QPA_PLATFORM=offscreen .venv/bin/python -m unittest test_modul_adi
git push -u origin is/kisa-ad
gh pr create --fill && gh pr checks --watch
```

Tam test paketini dizüstünde koşma; pull request açınca GitHub koşar. Denetimler yeşil olmadan `main`'e alma.

## 6. Nerede ne denenir

| İş | Dizüstü | Bulut | Ana bilgisayar |
|---|---|---|---|
| Metin, belge, kural, düzenli ifade değişikliği | evet | evet | |
| Birim testleri | tek modül | tamamı | |
| Arayüz görünümü, küçük ekran, %125–150 ölçek, pil | evet | hayır | |
| Sohbet, araya girme, durum sorusu | evet | hayır | |
| Pencere, sekme, medya, hesap makinesi kısa yolları | evet | hayır | |
| Ekran okuma (OCR) ve uzun masaüstü görevleri | yavaş | hayır | evet |
| Türkçe ses, uyandırma, konuşurken araya girme | yavaş | hayır | evet |
| Hız ölçümü ve eski sürümle karşılaştırma | hayır | hayır | evet |
| Oyun modu, ekran kartı, FPS | hayır | hayır | evet |

Dizüstündeki süreleri ana bilgisayarın ölçümleriyle karşılaştırma. Yalnız aynı makinede önce/sonra ölç.

## 7. Bilinen sorunlar ve sıradaki işler

### Bilinen sorunlar

| Sorun | Durum | Nerede bakılır |
|---|---|---|
| Uzun taslakta tek paragraf silmek ya da eklemek 30–90 sn sürüyor; model çok sayıda küçük ekran okuması yapıyor | açık | `desktop.inspect_region`, `agent/domain_guides.py` |
| Fiziksel ses, konuşurken sözünü kesme ve hoparlör yankısı denenmedi | sahibin denemesi gerekiyor | `src/yaver_linux/audio` |
| Öğrenmenin işi hızlandırdığı kanıtlanamadı. Eski "%132,9 daha yavaş" değeri farklı büyüklükteki işlerin karşılaştırılmasından geliyordu; artık gösterilmiyor | ölçüm bekliyor | `learning/store.py::compute_measurable_impact` |
| Uyandırma sözü testi ara sıra düşüyor (9 koşuda 1); üretilen ses her koşuda biraz farklı | açık, test değiştirilmedi | `tests/test_strategic_improvements.py` |
| `test_chat_repair` yük altında ara sıra düşüyor (22 Aralık öncesi kodda da 40 koşuda 11); Qt'nin kapanış uyarısı | açık, sohbeti etkilemiyor | `tests/test_chat_repair.py` |
| `desktop.run_batch` 6'dan fazla ardışık tuşta kesilebiliyor | açık | `agent/desktop_backend.py` |
| Ekran paylaşımı başlarken KDE portalı çökerse izin yeniden sorulabilir; gerçek çökme denenmedi | açık | `actions/screen_restore.py` |
| ChatGPT isteği kabul edip hiç yanıt vermezse 25 sn sonra bir kez yeniden gönderilir; gerçek bir sessizlikte yeniden görülmedi | birim testli | `providers/codex.py::_retry_silent_turn` |
| Pano sahipliği kurulamayan masaüstlerinde (yedek `wl-copy` yolu) geç okuyan bir pencere, yapıştırma yerine eski pano içeriğini alabilir | açık; KDE Plasma'daki asıl yol etkilenmiyor | `agent/portal_input.py` |
| Araç sayısını yarıya indiren gerçek bir öğrenme kazanımı da "farklı büyüklükte iş" sayılıp istatistiğe girmeyebilir | bilinçli olarak temkinli | `learning/store.py` |
| Muhafız, gece 00:00'daki sistem denetimini (`shadow.service`) uyarı olarak gösteriyor; Yaver artık olası kaynağı açıklıyor, uyarı kapanmıyor | sahibin kararı | `app_context.py`, `agent/guardian.py` |

### Sıra önerisi

1. **1. hafta:** Dizüstünde kurulum, sohbet, araya girme ve küçük ekran denemesi. Çıkan sorunları issue olarak yaz.
2. **2–3. hafta:** Taslak düzenlemeyi hızlandır: metni bir kez oku, değişikliği tek adımda uygula, sonucu bir kez denetle. Bulutta birim testleriyle geliştir.
3. **4–5. hafta:** Öğrenme ölçümünü "aynı iş, ilk ve ikinci deneme" düzenine çevir.
4. **6–7. hafta:** Belge, çeviri ve arayüz düzeltmeleri. Büyük masaüstü değişikliği yapma; ana bilgisayar olmadan doğrulanamaz.
5. Ana bilgisayar gerektiren her değişikliği ayrı dalda tut ve adına `bekleyen/` öneki ver.

## 8. Döndüğünde

1. Ana bilgisayarda `git status` ve `git stash list` ile yerelde iş kalıp kalmadığına bak.
2. `git switch main && git pull --ff-only && ./kur.sh --guncelle`
3. [REGRESYON.md](REGRESYON.md) sırasını izle; 6. bölümde ana bilgisayara bırakılan denemeleri yap.

Ayrıntılı taşıma bilgisi: [BASKA_BILGISAYARDA_DEVAM.md](BASKA_BILGISAYARDA_DEVAM.md).
