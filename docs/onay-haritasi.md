# Onay Haritası

Bu tablo **doğrudan** `engine_for(agent).authorize(AuthorizationRequest(...))` gerçek giriş noktasının
tüm kayıtlı `CATALOG` yeteneklerini (`src/yaver_linux/actions/catalog.py`) taramasıyla üretilmiştir
(`tests/test_full_access_real_flow_dec30.py`).

Tüm Tam Yetki onay kararları `AuthorizationEngine.authorize()` → `find_boundary()` + `evaluate_approval_policy()`
tek politika hattından geçer. Kaynağı bilinmeyen (`source=""`) veya dış içerikle kirlenmiş (`tainted=True`)
çağrılar asla `"user"` sayılmaz.

> **Öneri modu (`Mode.ADVICE`)**, Muhafız yasakları, anayasa (`safety_constitution`), korunan paketler,
> özet/süre denetimleri ve Tam Yetki süre sınırı değişmemiştir.

## Özet (71 kayıtlı `CATALOG` yeteneği)

- **Tam Yetki (`Mode.ROOT`)**: 37 salt okunur (`allow`), 13 onaysız (`allow_direct_root`), 21 tek onay (`require_approval`), 0 ret (`deny`).
- **Öneri modu (`Mode.ADVICE`)**: 37 salt okunur (`allow`), 0 onaysız, 34 engelli (`deny`).

## Kapalı Onay Listesi (Tam Yetki modunda soru sorulan tek durumlar)

- Sistem dosyası (`/etc`, `/usr`, `/boot`, `/var`, başka kullanıcı ev dizini) / yetki yükseltme
- Kalıcı silme / çöpü boşaltma
- Söylenmeyen var olan dosyanın üzerine yazma veya geri alma kaydı olmaması
- Parola, anahtar, token, kimlik ya da kişisel verinin istenmediği hâlde dışarı gitmesi
- Ödeme / satın alma
- Güvenlik / Muhafız ayarı
- Kritik ya da çok paket kaldıran plan
- Adı okunamayan düğme
- 20'den çok dosya (toplu özet onayı)
- Kullanıcının mesajı dışından gelen dosya, alıcı, site, paket veya işlem (veya dış içerikle kirlenmiş tur)

## Gerçek Tarama Sonucu

| Yetenek | Risk | Tam Yetki | Öneri modu | Kural |
|---|---|---|---|---|
| `aur.check` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `aur.install` | R2 | Tek onay | Engelli | `boundary:irreversible` |
| `boot.logs` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `browser.open` | R1 | Onaysız (bilgi kartı) | Engelli | `owner_instruction` |
| `browser.youtube` | R1 | Onaysız (bilgi kartı) | Engelli | `owner_instruction` |
| `btrfs.list` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `desktop.close` | R1 | Onaysız (bilgi kartı) | Engelli | `owner_instruction` |
| `desktop.focus` | R1 | Onaysız (bilgi kartı) | Engelli | `owner_instruction` |
| `desktop.list` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `desktop.open` | R1 | Onaysız (bilgi kartı) | Engelli | `owner_instruction` |
| `desktop.resolve` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `desktop.windows` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `disk.format` | R3 | Tek onay | Engelli | `boundary:irreversible` |
| `disk.health` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `disk.mount` | R3 | Tek onay | Engelli | `boundary:irreversible` |
| `disk.partition` | R3 | Tek onay | Engelli | `boundary:irreversible` |
| `disk.unmount` | R3 | Tek onay | Engelli | `boundary:irreversible` |
| `disk.usage` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `disks.list` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `downloads.analyze` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `files.large` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `files.search` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `flatpak.install` | R2 | Tek onay | Engelli | `boundary:irreversible` |
| `flatpak.list` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `flatpak.remove` | R2 | Tek onay | Engelli | `boundary:irreversible` |
| `flatpak.update` | R2 | Tek onay | Engelli | `boundary:irreversible` |
| `flatpak.upgrade` | R2 | Tek onay | Engelli | `boundary:irreversible` |
| `folder.create` | R1 | Onaysız (bilgi kartı) | Engelli | `owner_instruction` |
| `hardware.metrics` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `kernel.errors` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `network.check` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `package.install` | R2 | Tek onay | Engelli | `boundary:irreversible` |
| `package.query` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `package.remove` | R3 | Tek onay | Engelli | `boundary:irreversible` |
| `packages.check` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `pacman.log` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `path.open` | R1 | Onaysız (bilgi kartı) | Engelli | `owner_instruction` |
| `power.cancel` | R2 | Tek onay | Engelli | `boundary:irreversible` |
| `power.schedule` | R2 | Tek onay | Engelli | `boundary:irreversible` |
| `process.list` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `reminder.cancel` | R1 | Onaysız (bilgi kartı) | Engelli | `owner_instruction` |
| `reminder.list` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `reminder.schedule` | R1 | Onaysız (bilgi kartı) | Engelli | `owner_instruction` |
| `service.restart` | R2 | Tek onay | Engelli | `boundary:irreversible` |
| `service.start` | R2 | Tek onay | Engelli | `boundary:irreversible` |
| `service.state` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `service.stop` | R2 | Tek onay | Engelli | `boundary:irreversible` |
| `services.failed` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `services.list` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `snapper.status` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `snapshot.advice` | R2 | Tek onay | Engelli | `boundary:irreversible` |
| `snapshot.create` | R2 | Tek onay | Engelli | `boundary:irreversible` |
| `snapshot.diff` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `snapshot.restore` | R3 | Tek onay | Engelli | `boundary:irreversible` |
| `snapshots.list` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `steam.close` | R1 | Onaysız (bilgi kartı) | Engelli | `owner_instruction` |
| `steam.games` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `steam.installed` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `steam.library` | R1 | Onaysız (bilgi kartı) | Engelli | `owner_instruction` |
| `steam.play` | R1 | Onaysız (bilgi kartı) | Engelli | `owner_instruction` |
| `steam.resolve` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `steam.start` | R1 | Onaysız (bilgi kartı) | Engelli | `owner_instruction` |
| `steam.status` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `system.info` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `system.local` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `system.metrics` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `system.slowness` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `system.slowness.compare` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `system.slowness.details` | R0 | Onaysız (R0) | Onaysız (R0) | `readonly_r0` |
| `system.update` | R3 | Tek onay | Engelli | `boundary:irreversible` |
| `watch.notify` | R2 | Tek onay | Engelli | `boundary:irreversible` |
