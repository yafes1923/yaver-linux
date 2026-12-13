# Yaver Linux — Claude Code

Bağlayıcı kurallar `AGENTS.md` içindedir (gerçek KDE Wayland GUI kabulü, veri
koruma, güvenlik sınırları, Türkçe sonuç raporu). Burada tekrarlanmaz.

@AGENTS.md

## Kaynaklar (yalnız gerektiğinde, ilgili bölümü okuyarak)

- Kapsam ve sıra: `REQUIREMENTS.md`, `ROADMAP.md` (Yaver öncesi geçiş sırası).
- Mimari/güvenlik: `ARCHITECTURE.md`, `SECURITY.md`, `IMPLEMENTATION_PLAN.md`.
- Durum: `PROGRESS.md` çok uzun; yalnız son girdileri (`grep -n '^## '`) oku.

## Claude Code'a özgü notlar

- Testler: `.venv/bin/python -m unittest discover -s tests` (odaklı: modül adı
  ver). Tam paketi yalnız GUI kabulünden sonra bir kez koş (AGENTS.md §9).
- Computer Use MCP: `jarvis-computer-use` (yerel kapsam, `~/.claude.json`),
  `tools/yaver-bilgisayar-denetimi` → `.tools/computer-use/current` (v0.7.67), ayrı
  stdio süreci, SHA-256 denetimi, bwrap, yalnız Portal girdisi.
  Kalıcı RemoteDesktop izni yalnız sahibin KDE penceresinde kendisinin verdiği
  onayla (“bir daha sorma”) ve istemci başına ayrı geri yükleme anahtarıyla
  tutulur (Yaver, Claude, Codex, AGY); anahtarlar istemciler arasında
  aktarılmaz, kayıtlarda yalnız kapsam ve sonuç yazılır. Rutin gözlem ve girdi araçları izinli;
  deny kuralları korunur (`.claude/settings.local.json`).
- KDE Portal/Polkit onaylarını sahibin kendisi verir; ajan atlatmaz.

## Eklenti ve araç kullanımı (her istemde ayrıca söylenmesi gerekmez)

Araç ve becerileri göreve göre kendiliğinden seç; yararsızsa kullanma.

- **RTK:** Kabuk çıktısı RTK ile kısaltılır; sonucu tam say. Yalnız boş,
  bozuk veya çıkış koduyla çelişen çıktıda `rtk bypass <komut>` kullan.
- **Context Mode:** ~20 satırdan uzun log/test/JSON özetini `ctx_execute` ile
  yalnız cevabı yazdırarak al; uzun dosyayı `offset/limit` ile oku; ara
  sonuçları scratchpad dosyasına yaz. Kesilmiş çıktıyı `ctx_search` ile bul.
- **Superpowers:** Hata/başarısız test → `systematic-debugging`; özellik veya
  düzeltme → `test-driven-development`; "tamam/geçti" demeden önce
  `verification-before-completion`. Küçük, mekanik işte ağır süreç açma.
- **Computer Use:** Gerçek masaüstü kabulü yalnız `jarvis-computer-use` ile,
  görünür Yaver arayüzünden (AGENTS.md). Önce `list_windows`/`get_app_state`;
  pencereye göre tıklamada `window_id` + `relative=true`; ekran görüntüsü
  `max_width≤1280`, `jpeg`, `quality≈65`, yalnız durum değişince.
  - Test Yaver'iyle aynı profilde ikinci bir Controller/Portal oturumu açma:
    KDE geri yükleme anahtarı tek kullanımlıktır ve tükenir (2026-12-05).
  - Süreç durdurmada `pgrep -f "[j]arvis_linux --profile" | xargs -r kill`
    kullan; düz `pkill -f` kendi kabuğunu öldürür.
- **Verimlilik:** Alt ajanı yalnız kullanıcı isterse aç; uzun plan yazma;
  bağımsız çağrıları tek seferde gönder; okunmuş dosyayı yeniden okuma.
- **Kanıtı koru:** Bağlam kısaltılırken kritik ekran görüntülerini `.dev/`
  altına kaydet; hata mesajı, test adı, iz satırı ve sayıları özetten düşürme.
- Commit/push, sudo, ücretli API ve izin atlatma modu kullanılmaz.
