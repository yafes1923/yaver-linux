# Arama Haritası

Bu belge, Yaver'in web arama akışındaki sağlayıcıları, öncelik sırasını, zaman aşımlarını,
önbellek davranışını ve koddan kanıtlanan israfları özetler. **Hiçbir sağlayıcı silinmemiş ve
varsayılan sağlayıcı değiştirilmemiştir.** "Çıkarılabilir" sütunu yalnızca kullanıcı kararı için
öneri içerir.

## 1. Sağlayıcı Tablosu

| Sağlayıcı | Dosya | Anahtar | Sıra (Otomatik / Kod) | Zaman Aşımı | Hata Bekleme (Cooldown) | Durum / Öneri |
|---|---|---|---|---|---|---|
| **Exa** | `network/exa.py` | Gerekli (`exa-search`) | `search_order.RECOMMENDED`: 1. sıra (`available_order`); `SearchBroker.choose_auto_order`: Brave/Serper sonrası yedek | 8 sn | Önceden yalnız `429` (`rate_limit`); düzeltme ile ağ/zaman aşımı/sunucu/kota/yetki dahil 60–300 sn | **Çıkarılabilir (isteğe bağlı ücretli)** — İndeksli arama için 4 ücretli API tutmak karmaşıklık ve bakım yükü yaratıyor; Serper/Brave ile örtüşüyor. |
| **Google (Serper)** | `network/serper.py` | Gerekli (`serper-search`) | `search_order.RECOMMENDED`: 2. sıra; `SearchBroker.choose_auto_order`: genel/teknik sorgularda 1. sıra | 10 sn | 60–300 sn (kota, hız, yetki, sunucu, zaman aşımı, ağ) | Kalabilir (anahtar varsa yüksek kaliteli genel arama). |
| **Tavily** | `network/tavily.py` | Gerekli (`tavily-search`) | `search_order.RECOMMENDED`: 3. sıra; `SearchBroker.choose_auto_order`: Exa sonrası yedek | 8 sn | Önceden yalnız `429` (`rate_limit`); düzeltme ile ağ/zaman aşımı/sunucu/kota/yetki dahil 60–300 sn | **Çıkarılabilir (isteğe bağlı ücretli)** — Exa, Brave ve Serper ile görev örtüşmesi yüksek; varsayılan akışta gerekmiyor. |
| **Brave Search** | `network/brave.py` | Gerekli (`brave-search`) | `search_order.RECOMMENDED`: 4. sıra; `SearchBroker.choose_auto_order`: haber/güncel/karşılaştırma ve görsel/video için 1. sıra | 8 sn (web/news), 12 sn (`llm_context`) | 60–300 sn | Kalabilir (görsel/video ve `llm_context` yeteneği tek burada). |
| **SearXNG (JSON API)** | `network/search.py`, `network/web.py` | Anahtarsız (`VERIFIED_PUBLIC_PROVIDERS`: `search.lumy.live`) | Ücretli anahtar yoksa veya tümü başarısız olursa yedek | 20 sn (`api_results`), `web_research.py` çağıran sınırı 9 sn | **Önceden yoktu**; düzeltme ile uç nokta bazlı 60 sn (`searx_retry_after`) | **Çıkarılabilir (genel örnek: `search.lumy.live`)** — Halka açık örnekler sık sık yavaşlıyor/engelliyor (20 sn zaman aşımı); kullanıcının kendi yerel/izinli SearXNG adresi varsa korunmalı. |
| **Bing News RSS** | `network/public_search.py` | Anahtarsız | Yalnız haber ve "yeni ne var" soruları; resmî kaynağı olan soruda ancak o kaynak boş dönerse | 6 sn | Yok | **Karar gerekli** — akışın kendi notu yalnız RSS okuyucuda kişisel, ticari olmayan kullanıma izin veriyor (5. bölüm). |
| **Google News RSS** | `network/public_search.py` | Anahtarsız | Bing News RSS ile aynı koşulda | 6 sn | Yok | **Karar gerekli** — aynı kısıt; ayrıca `news.google.com/robots.txt` `/rss/` yolunu kapatıyor (5. bölüm). |
| **Steam Resmî API** | `network/public_search.py` | Anahtarsız | `public_search` öncelik 0 (yalnız Steam ücretsiz/indirim sorguları) | 6 sn (`appdetails` alt çağrıları paralel, en çok 5) | Yok | Kalabilir (sadece ilgili sorguda çalışıyor). |
| **GitHub Resmî API** | `network/public_search.py` | Anahtarsız | `public_search` öncelik 0 (yalnız repo/open-source sorguları) | 6 sn | Yok | Kalabilir (sadece ilgili sorguda çalışıyor). |
| **Arch Linux Paket API** | `network/public_search.py` | Anahtarsız | `public_search` öncelik 0 (yalnız Arch/CachyOS/pacman sorguları) | 6 sn | Yok | Kalabilir (sadece ilgili sorguda çalışıyor). |
| **Wikipedia Resmî API** | `network/public_search.py` (`web_research.py` içinde ayrıca `_wikipedia_public_search` vardı) | Anahtarsız | `public_search` öncelik 3 (haber ve güncel olmayan sorgularda) | 6 sn (eski yedek: 2 dil × 6 sn = 12 sn) | Yok | **Çıkarılabilir (çift kopya)**: `web_research.py` içindeki `_wikipedia_public_search` yedeği `public_search.search_public_web` ile aynı işi ikinci kez yapıyordu. |

> **Sıra sözleşmesi notu (`web_research.py` vs `SearchBroker.choose_auto_order`):**
> - `agent/web_research.py` (`WebResearchToolService._manual_search_order`), kullanıcı tercihlerinde
>   `search_order.available_order()` sözleşmesini izler: otomatik kipte `RECOMMENDED = ('exa', 'serper', 'tavily', 'brave')`
>   sırasından yalnızca etkin ve anahtarı kayıtlı sağlayıcıları dener; elle kayıtlı `searchProviderOrder` varsa o sırayı
>   kullanır; tek sağlayıcı seçilip sıra kaydedilmemişse seçilmeyen diğer ücretli sağlayıcılara geçmez.
> - Doğrudan `SearchBroker.search(..., provider='auto')` çağrıldığında ise `SearchBroker.choose_auto_order()`
>   haber/karşılaştırma/medya için Brave'i, genel/teknik sorgular için Serper'i birincil seçer; her ikisi de
>   başarısız olursa yapılandırılmış Exa → Tavily → SearXNG sırasını izler.
> - Her iki sözleşme de geriye dönük uyumluluk ve mevcut testler (`test_medium_bug_fixes_dec29.py`,
>   `test_brave.py`, `test_search_speed_dec30.py`) için aynen korunmuştur.

## 2. Önbellek Davranışı

| Katman | Yer | Süre (TTL) | Boyut Sınırı | Güncel Sorgu Davranışı |
|---|---|---|---|---|
| **SearchBroker RAM önbelleği** | `network/search.py` | Genel: **300 sn**; `recent`/`news`/`images` ve güncel niyetli sorgular (`hava`, `fiyat`, `haber`, `bugün`, `son`, vb.): **60 sn** | 64 kayıt | `force=True` veya `max_age=0` ile atlanır; güncel niyetli sorgularda 300 sn yerine 60 sn (mevcut 60 sn beklentisi korundu). Eşzamanlı aynı istekler singleflight ile tek ağ çağrısında birleştirilir. |
| **WebResearchToolService RAM önbelleği** | `agent/web_research.py` | Değişmeyen bilgi: **600 sn** | 32 kayıt | Güncel bilgi isteyen sorgularda (`hava`, `fiyat`, `haber`, `bugün`, `son`, `recent=True`, `kind='news'`) önbellek **kullanılmaz ve yazılmaz**. |
| **Kalıcı SQLite hava durumu önbelleği** | `network/research_cache.py` | Güncel hava: **15 dk**, günlük: **60 dk** | 8 kayıt | Mevcut politika korundu. |

## 3. Koddan Kanıtlanan İsraflar ve Yapılan Düzeltmeler

| # | Kanıtlanan İsraf | Nerede | Yapılan Düzeltme |
|---|---|---|---|
| 1 | `searxng` yanıt vermediğinde/zaman aşımına uğradığında her sonraki aramada yeniden 20 sn bekleniyordu. | `network/search.py` | Uç nokta bazlı 60 sn cooldown (`searx_retry_after`) eklendi. |
| 2 | `exa` ve `tavily` yalnız `rate_limit` (429) için cooldown tutuyordu; zaman aşımı, ağ, sunucu, yetki ve kota hatalarında her aramada tekrar 8 sn bekleniyordu. | `network/search.py` (`_call_index`) | Zaman aşımı/ağ/sunucu/DNS/TLS/yetki için 60 sn, kota için 300 sn cooldown eklendi; başarılı yanıtta temizleniyor. |
| 3 | Eşzamanlı aynı sorgu `SearchBroker.search()` çağrılarında iki kez ağa çıkabiliyordu. | `network/search.py` | Aynı önbellek anahtarı için uçuş hâlindeki isteği bekleyen (singleflight) birleştirme eklendi (`force=True` hariç). |
| 4 | `web_research.py` içinde `ThreadPoolExecutor` bloğundan `timeout` sonrası çıkarken `shutdown(wait=True)` asılı kalan (ör. 20 sn SearXNG) iş parçacığını bekliyordu. | `agent/web_research.py` (`web_search`) | Zaman aşımında bloklamayan `shutdown(wait=False, cancel_futures=True)` kullanıldı. |
| 5 | `Steam` ücretsiz oyun sorgularında hızlı yol `search_public_web` çağırıp sonuç alamayınca, aynı turda yedek katmanı `search_public_web`'i **ikinci kez** çağırıyordu. | `agent/web_research.py` (`web_search`) | `public_search_attempted` bayrağıyla aynı turda ikinci çağrı engellendi. |
| 6 | `search_public_web` haber dışı sorgularda Wikipedia'yı zaten sorgulamasına rağmen, sonuç boşsa `web_research.py` ardından `_wikipedia_public_search`'ü çağırıp Wikipedia'yı 2 dilde (en çok 12 sn) **ikinci kez** deniyordu. | `agent/web_research.py` (`web_search`) | `search_public_web` zaten çalıştıysa ikinci Wikipedia çağrısı atlandı. |
| 7 | `web_research.py` `_search_cache` sorgunun güncel olup olmadığına bakmadan 120 sn eski sonucu döndürüyordu; `SearchBroker` ise `recent=False` geçen `"hava"`, `"fiyat"`, `"haber"`, `"bugün"`, `"son"` sorgularını 300 sn önbelleğe alıyordu. | `network/search.py`, `agent/web_research.py` | Ortak `is_fresh_query()` eklendi; `web_research.py` güncel sorgularda eski önbelleği kullanmıyor/yazmıyor, `SearchBroker` 300 sn yerine 60 sn uyguluyor. |

## 4. Canlı Anahtarsız Ölçüm Sonucu

Ölçüm betiği [tools/arama_olc.py](../tools/arama_olc.py) ile anahtarsız kamusal kaynaklar
(`network.public_search`: Bing News RSS, Google News RSS, Steam, GitHub, Arch, Wikipedia) üzerinde
10 Türkçe sorguyla canlı çalıştırıldı (ücretli anahtar kullanılmadı):

- **Başarılı sorgu:** 8 / 10 (`%80`)
- **Toplam HTTP isteği:** 35
- **Ortalama ilk sonuç süresi:** `788.1 ms`
- **Toplam çalışma süresi:** `7285.7 ms` (~7.3 sn)
- Not: Sonuçsuz kalan 2 niş Türkçe teknik sorgu (`Arch Linux pacman kilit sorunu`, `Btrfs nedir snapshot kullanımı`)
  sırasıyla `510.5 ms` ve `470.1 ms` içinde hızlıca döndü; zaman aşımına takılmadı.

## 5. Anahtarsız arama (2 Ocak 2027)

Anahtar ve kişisel SearXNG adresi yoksa önce açık resmî kaynaklar sorulur; paylaşılan `search.lumy.live` sunucusuna ancak
onlar boş dönerse gidilir. 429 veren SearXNG sunucusu 15 dakika, öteki kaynaklar istedikleri süre kadar rahat bırakılır.

| Soru türü | Kaynak (`network/keyless_sources.py`) | Yedek |
|---|---|---|
| Genel bilgi | Vikipedi API (giriş metniyle) | Bütün sözcükler bir maddede yoksa konuya göre ikinci sorgu |
| Hata, "nasıl yapılır" (yazılım) | Stack Exchange API (yanıt metniyle), Linux ise ArchWiki API | Birbirinin yedeği |
| Son depremler | AFAD deprem API'si | USGS |
| Debian paket sürümü | sources.debian.org API | Vikipedi |
| Arch paketi, GitHub deposu, Steam kampanyası | Resmî API'ler (önceden vardı) | Haber akışı (yalnız güncel soruda) |
| Akademik makale | OpenAlex | Crossref |
| Haber | Yaver'in yayıncı RSS akışları; konu dışı haber kaynak sayılmaz | Bing/Google haber akışı |

- Kaynaklar paralel sorulur. İlk sonuçtan sonra ötekiler en çok 1,5 saniye, yanıtın kendisini taşıyan kaynak süresi dolana dek beklenir.
- Modelin arama aracı da, doğrudan `/ara` yolu (`network/worker.py`) da bu sırayı kullanır. Seçili sağlayıcı, kişisel sunucu, e-posta ya da dosya yolu içeren sorgu `/ara` yolunda açık kaynaklara gönderilmez.
- Aynı sayfa (izleme eki, `www.`, sondaki `/`) tek kaynaktır; `?id=1` ile `?id=2` ayrı kalır.
- Vikipedi'nin son düzenleme tarihi yayın tarihi olarak gösterilmez.
- **Yapamadığı:** bütün web'i taramak. Mağaza, yer, yorum ve öneri sorularında sonuç dönmez ve bunu açıkça söyler; fiyat sorusunda en çok haber bulur.
- **Denenip alınmayanlar:** EMSC ve Debian madison (6–8 sn), Wikidata (Vikipedi girişi yetti), Hacker News (Türkçe sorulara katkısı yok).

### Haber akışlarının koşulu (karar gerekli)
Bing News RSS ve Google News RSS yanıtlarının telif notu, akışın yalnız RSS okuyucuda kişisel ve ticari olmayan kullanımına izin
veriyor, başka kullanımı yasaklıyor. Yaver bunları önceden her soruda çağırıyordu; artık yalnız haber ve "yeni ne var" sorularında,
başka resmî kaynak yoksa çağırıyor. Tam uyum için bu iki akış çıkarılmalı; o zaman anahtarsız güncel konu araması (ör. "GTA 6 çıktı mı")
yalnız Yaver'in yayıncı akışlarında geçen konularla sınırlı kalır.

### Brave özetleri neden boştu
`from_llm_context` sonuçlarının özetini `web_research.py` ilk sürümden beri boşaltıyordu. Nedeni kodda yazılı değil; SECURITY.md yalnız
ham metnin sohbet gövdesine konmadığını söyler. Boş kalması gereken yer vardır: `snippet` sohbetin kaynaklarıyla diske kaydedilir,
Brave koşulları ise sonuçların yalnız geçici tutulmasına izin verir (§3(b)(i)). Ama model de metni görmüyordu. Artık metin
yalnız modele giden `text_snippet` alanındadır; `snippet` boş kalır, kaydedilmez. Düz Brave Web sonuçlarının özeti hâlâ
`snippet` içinde kaydedilir; bu eski davranış ayrıca karar ister.

### Ölçüm (2 Ocak 2027)
Aynı bilgisayar, anahtar yok; önce 1, sonra 2 deneme. "Sayfalarla": ayrıca ilk 2 sonucun okunması. Modelin yanıt yazma süresi dahil değil.

| Soru | Önce: ilk sonuç / arama / sayfalarla | Sonra (2 deneme): ilk sonuç / arama / sayfalarla |
|---|---|---|
| Btrfs anlık görüntü nedir | sonuç yok / 6,7 / – | 1,7–1,8 / 1,7–1,8 / 3,7–6,0 sn |
| İstanbul nüfusu kaç | 0,4 / 1,0 / 4,9 (haber sayfaları) | 0,7 / 0,7–0,8 / 3,8–4,7 (Vikipedi) |
| Arch Linux pacman kilit hatası nasıl çözülür | sonuç yok / 3,9 / – | 0,6–5,9 / 1,4–6,0 / 1,8–6,3 |
| Debian firefox-esr paketi hangi sürümde | 0,5 / 0,6 / 4,3 (sürüm yoktu) | 0,6 / 1,1–1,4 / 2,8–3,7 (sürümler var) |
| son depremler | 2,2 / 2,9 / 6,0 (haber) | 0,2–0,3 / 0,2–0,3 / 1,7 (AFAD) |
| bugünkü ekonomi haberleri | 7,5 / 7,6 / 9,6 | 1,3–6,5 / 1,4–6,6 / 2,5–8,5 |
| python asyncio timeout hatası nasıl yakalanır | sonuç yok / 0,6 / – | 0,5–0,9 / 0,5–1,0 / 0,8–1,2 |
| transformer dikkat mekanizması akademik makale | 0,5 / 1,2 / 2,0 (ilgisiz haber) | 0,7 / 1,3–1,4 / 5,2–9,3 |

Sonuç dönen soru: önce 5/8, sonra 8/8. İki deneme ağ koşullarına göre çok oynar; sayılar kesin hız iddiası değildir.
Stack Exchange, sources.debian.org ve AFAD ayrıntı sayfaları otomatik okunamıyor; bilgi doğrudan API yanıtından gelir.
