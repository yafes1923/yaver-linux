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
| **Bing News RSS** | `network/public_search.py` | Anahtarsız | `public_search` öncelik 1 (paralel) | 6 sn | Yok | Kalabilir (anahtarsız, doğrudan yayıncı URL'si veriyor). |
| **Google News RSS** | `network/public_search.py` | Anahtarsız | `public_search` öncelik 2 (paralel) | 6 sn | Yok | Kalabilir (Bing RSS yetersizse yedek; 3+ doğrudan sonuç varsa zaten eleniyor). |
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
| **WebResearchToolService RAM önbelleği** | `agent/web_research.py` | Genel: **120 sn** | 32 kayıt | Güncel bilgi isteyen sorgularda (`hava`, `fiyat`, `haber`, `bugün`, `son`, `recent=True`, `kind='news'`) önbellek **kullanılmaz ve yazılmaz**. |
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
