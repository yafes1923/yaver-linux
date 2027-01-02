#!/usr/bin/env bash
# Yaver Linux — eksiksiz tek komutla güvenli kurulum, güncelleme ve geri alma (root olarak çalışmaz).
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Kullanım:
#   ./kur.sh --normal            # önerilen: çekirdek + ses ve ses modelleri + web + OCR + belgeler + masaüstü kontrolü + Muhafız + Zamanlayıcı + KDE menü
#   ./kur.sh --no-services       # arka plan systemd servislerini etkinleştirmeden kur
#   ./kur.sh --minimal           # düşük donanım: yalnız zorunlu çekirdek ve arayüz (model indirme ve arka plan servisi yok)
#   ./kur.sh                     # ilk kurulumda --normal ile aynıdır
#   ./kur.sh --bilesen tarayici  # mevcut kuruluma tek bileşen ekle (ses|tarayici|ocr|web|muhafiz|belgeler; virgülle çoklu)
#   ./kur.sh --guncelle          # sürüm yedeği alarak güvenli güncelleme (seçili ekstralar ve kişisel veriler korunur)
#   ./kur.sh --geri-al           # son güncelleme öncesindeki paket ve başlatıcı durumuna geri dön
#   ./kur.sh --check             # hiçbir şey kurmadan Zorunlu / Önerilen / İsteğe Bağlı bileşenleri denetle
#
# Seçenekler:
#   --venv DIR              Sanal ortam yeri (varsayılan: <proje>/.venv). Var olan sağlam ortam korunur.
#   --extras LİSTE          voice,web,ocr,documents,browser,guardian (virgülle) veya "all"; önceki seçimlere eklenir
#   --bilesen LİSTE         Yalnız bileşen ekle: ses, tarayici, ocr, web, muhafiz, belgeler (menü/servis ayarı değişmez)
#   --normal                Tüm standart özellikler, ses modelleri, masaüstü kontrol motoru ve servisler (önerilen)
#   --minimal               Yalnız zorunlu çekirdek (ek özellik, model ve arka plan servisi kurma)
#   --with-pocket           İsteğe bağlı Pocket TTS'yi (pocket-tts-turkish) ~/.local/share/yaver-linux/pocket-tts altına kur (~1 GB, Python 3.12)
#   --servisler             Muhafız ve Zamanlayıcı servislerini etkinleştir (varsayılan olarak açıktır)
#   --no-services           Muhafız ve Zamanlayıcı arka plan servislerini kurulumda etkinleştirme
#   --muhafiz-servisi       Yalnız Muhafız kullanıcı servisini etkinleştir
#   --guncelle | --update   Önce geri alma yedeği al, ardından paketleri, modelleri ve menü kaydını güncelle
#   --geri-al | --rollback  Son güncelleme yedeğine geri dön (kullanıcı verilerine dokunmaz)
#   --no-desktop            KDE menü ve simge kaydını oluşturma
#   --no-models             Ses modellerini, masaüstü kontrol motorunu ve Playwright Chromium'u indirme
#   --no-system-packages    Eksik sistem paketlerini kurmayı önerme; yalnız yaz
#   --check                 Yalnız sistem ve bileşen denetimi
#
# Varsayılan özellikler: voice, web, ocr, documents (PDF metni, saf Python), guardian. Chromium (browser) isteğe bağlıdır.
# Kurulum kesilirse aynı komutu yeniden çalıştırın: adımlar idempotenttir, durum $XDG_STATE_HOME/yaver-linux/install-progress
# dosyasında tutulur, kurulu bağımlılıklar ve modeller yeniden indirilmez, yarım kalan sanal ortam onarılır.
# Ücretli API zorunlu değildir; mevcut kullanıcı verisi (hafıza, konuşmalar, ayarlar) hiçbir koşulda silinmez.
# Sistem geneli ayrıcalıklı Polkit yardımcıları (/usr/lib/yaver-linux) isteğe bağlıdır. Eksik sistem paketleri listelenir, onayınla kurulur; parolayı yalnız sistem ister.
# Eski Jarvis Linux kurulumuna ve verilerine dokunulmaz.
set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib_yaver_paths.sh
source "$ROOT/lib_yaver_paths.sh"

VENV="$ROOT/.venv"
DEFAULT_EXTRAS="voice,web,ocr,documents,guardian"
ALL_EXTRAS="voice,web,ocr,documents,browser,guardian"
EXTRAS="$DEFAULT_EXTRAS"
EXTRAS_EXPLICIT=0
COMPONENT_MODE=0
WITH_POCKET=0; MUHAFIZ_SERVICE=1; SCHEDULER_SERVICE=1; DESKTOP=1; MODELS=1; CHECK_ONLY=0
UPDATE_MODE=0; ROLLBACK_MODE=0
PROFILE=""; SERVICES_EXPLICIT=0; SYSTEM_PACKAGES=1  # normal | minimal; güncellemede kurulumdaki seçim korunur

component_to_extra() {
  case "$1" in
    ses|voice) echo voice ;;
    tarayici|tarayıcı|browser|chromium) echo browser ;;
    ocr) echo ocr ;;
    web) echo web ;;
    muhafiz|muhafız|guardian) echo guardian ;;
    belgeler|belge|documents|pdf) echo documents ;;
    *) echo "Bilinmeyen bileşen: $1 (ses|tarayici|ocr|web|muhafiz|belgeler)" >&2; return 2 ;;
  esac
}

ADD_EXTRAS=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --venv) VENV="$(realpath -m -- "$2")"; shift 2 ;;
    --extras) EXTRAS="$2"; EXTRAS_EXPLICIT=1; shift 2 ;;
    --bilesen|--bileşen|--component)
      COMPONENT_MODE=1; EXTRAS_EXPLICIT=1
      IFS=',' read -r -a _parts <<< "$2"
      for _p in "${_parts[@]}"; do
        [[ -n "$_p" ]] || continue
        _e="$(component_to_extra "$_p")" || exit 2
        ADD_EXTRAS="${ADD_EXTRAS:+$ADD_EXTRAS,}$_e"
      done
      shift 2 ;;
    --normal) PROFILE=normal; EXTRAS="$DEFAULT_EXTRAS"; EXTRAS_EXPLICIT=1; shift ;;
    --minimal) PROFILE=minimal; EXTRAS=""; EXTRAS_EXPLICIT=1; shift ;;
    --with-pocket) WITH_POCKET=1; shift ;;
    --muhafiz-servisi|--guardian-service) MUHAFIZ_SERVICE=1; SERVICES_EXPLICIT=2; shift ;;
    --servisler|--all-services) MUHAFIZ_SERVICE=1; SCHEDULER_SERVICE=1; SERVICES_EXPLICIT=1; shift ;;
    --no-services|--servis-yok) MUHAFIZ_SERVICE=0; SCHEDULER_SERVICE=0; SERVICES_EXPLICIT=1; shift ;;
    --guncelle|--update) UPDATE_MODE=1; shift ;;
    --geri-al|--rollback) ROLLBACK_MODE=1; shift ;;
    --no-desktop) DESKTOP=0; shift ;;
    --no-models) MODELS=0; shift ;;
    --no-system-packages|--sistem-paketi-yok) SYSTEM_PACKAGES=0; shift ;;
    --check) CHECK_ONLY=1; shift ;;
    -h|--help) sed -n '2,37p' "$0"; exit 0 ;;
    *) echo "Bilinmeyen seçenek: $1 (--help)" >&2; exit 2 ;;
  esac
done
[[ "$EXTRAS" == "all" ]] && EXTRAS="$ALL_EXTRAS"

# Virgüllü listeleri birleştirir, tekrarları atar, sırayı korur.
merge_extras() {
  local out="" item
  IFS=',' read -r -a _items <<< "$(printf '%s,' "$@")"
  for item in "${_items[@]}"; do
    item="${item// /}"
    [[ -n "$item" ]] || continue
    [[ ",$out," == *",$item,"* ]] || out="${out:+$out,}$item"
  done
  printf '%s' "$out"
}

# Ekstra seçimleri birikimlidir: pip daha önce kurulan paketi kaldırmaz, kayıt da gerçeği yansıtır.
EXTRAS_FILE="$YAVER_STATE_DIR/installed-extras"
PREV_EXTRAS=""
[[ -f "$EXTRAS_FILE" ]] && PREV_EXTRAS="$(cat "$EXTRAS_FILE")"
if [[ $COMPONENT_MODE -eq 1 ]]; then
  EXTRAS="$(merge_extras "$PREV_EXTRAS" "$ADD_EXTRAS")"
  DESKTOP=0
elif [[ -f "$EXTRAS_FILE" ]]; then
  if [[ $EXTRAS_EXPLICIT -eq 0 && $UPDATE_MODE -eq 1 ]]; then
    # Güncelleme modunda kullanıcının ilk kurulumdaki ekstra seçimini koru (--minimal dahil)
    EXTRAS="$PREV_EXTRAS"
  elif [[ $EXTRAS_EXPLICIT -eq 1 ]]; then
    EXTRAS="$(merge_extras "$PREV_EXTRAS" "$EXTRAS")"
  fi
fi

# Kurulum türü: açık seçim > güncellemede kayıtlı tür > (eski kayıt) hiç ekstrası olmayan kurulum minimaldir > normal
PROFILE_FILE="$YAVER_STATE_DIR/install-profile"
if [[ -z "$PROFILE" && $UPDATE_MODE -eq 1 ]]; then
  if [[ -f "$PROFILE_FILE" ]]; then PROFILE="$(cat "$PROFILE_FILE")"
  elif [[ -f "$EXTRAS_FILE" && -z "$PREV_EXTRAS" ]]; then PROFILE=minimal; fi
fi
[[ "$PROFILE" == "minimal" ]] || PROFILE=normal
if [[ "$PROFILE" == "minimal" && $COMPONENT_MODE -eq 0 ]]; then
  case $SERVICES_EXPLICIT in
    0) MUHAFIZ_SERVICE=0; SCHEDULER_SERVICE=0 ;;
    2) SCHEDULER_SERVICE=0 ;;  # yalnız Muhafız istendi
  esac
fi

SUGGEST_REC=()
SUGGEST_OPT=()
EKSIK=""  # son söz buna bakar
ekle() { [[ -z "$1" ]] || EKSIK="${EKSIK:+$EKSIK, }$1"; }

# --- Hata yakalama: hangi adımda düştüğünü ve çözüm önerisini göster ---
CURRENT_STEP="0"
CURRENT_STEP_NAME="Başlangıç"
step_hint() {
  case "$1" in
    1) echo "Eksik sistem bileşenini yukarıdaki öneriyle kurun ve yeniden deneyin." ;;
    2) echo "Diskte yer olduğunu ve Python venv modülünün kurulu olduğunu doğrulayın ($(yaver_pkg_hint python)); sonra yeniden çalıştırın — yarım kalan ortam otomatik onarılır." ;;
    3) echo "İnternet bağlantısını ve PyPI erişimini denetleyin; ardından './kur.sh' komutunu yeniden çalıştırın (kurulu paketler yeniden indirilmez)." ;;
    4) echo "Model/Chromium indirmesi başarısız; bağlantıyı denetleyip yeniden deneyin ya da '--no-models' ile atlayın." ;;
    5) echo "Masaüstü kaydı yazılamadı; ~/.local/share/applications yazılabilir mi denetleyin veya '--no-desktop' kullanın." ;;
    6) echo "Servis kurulamadı; 'systemctl --user status yaver-muhafiz.service' çıktısını inceleyin veya '--no-services' ile kurun." ;;
    7) echo "Doğrulama başarısız; './kur.sh --guncelle' ile paketleri onarın." ;;
    *) echo "Komut çıktısını inceleyin ve yeniden çalıştırın." ;;
  esac
}
on_error() {
  local code=$? line="$1"
  trap - ERR
  printf '\n\e[31m✗ Kurulum "%s" adımında durdu (adım %s, satır %s, çıkış kodu %s).\e[0m\n' \
    "$CURRENT_STEP_NAME" "$CURRENT_STEP" "$line" "$code" >&2
  echo "  Çözüm önerisi: $(step_hint "$CURRENT_STEP")" >&2
  echo "  Düzelttikten sonra aynı komutu yeniden çalıştırın; tamamlanan adımlar korunur, kurulum kaldığı yerden devam eder." >&2
  yaver_progress_set durum "hata:$CURRENT_STEP" 2>/dev/null || true
  exit "$code"
}
fail() {  # fail "neden" "çözüm"
  trap - ERR
  printf '\n\e[31m✗ %s\e[0m\n' "$1" >&2
  [[ -n "${2:-}" ]] && echo "  Çözüm önerisi: $2" >&2
  if [[ $CHECK_ONLY -eq 0 ]]; then yaver_progress_set durum "hata:$CURRENT_STEP" 2>/dev/null || true; fi
  exit 1
}
begin_step() {  # begin_step N "ad"
  CURRENT_STEP="$1"; CURRENT_STEP_NAME="$2"
  step "$1/7 $2"
  yaver_progress_set "adim$1" basladi
  # Yalnız yalıtılmış testte: kesinti senaryosu için adımı kasıtlı başarısız kıl.
  if [[ "${YAVER_ISOLATED_TEST:-0}" == "1" && "${YAVER_TEST_FAIL_STEP:-}" == "$1" ]]; then
    echo "  (test) $1. adım kasıtlı olarak başarısız kılındı" >&2
    false
  fi
}
end_step() { yaver_progress_set "adim$CURRENT_STEP" tamam; }
trap 'on_error $LINENO' ERR

# --- Geri Alma (Rollback) ---
if [[ $ROLLBACK_MODE -eq 1 ]]; then
  step "Yaver Linux — Kurulum Geri Alma"
  LATEST_LINK="$YAVER_SNAP_DIR/latest"
  if [[ ! -d "$LATEST_LINK" ]]; then
    echo "Geri alınacak kurulum yedeği bulunamadı ($YAVER_SNAP_DIR)." >&2
    exit 1
  fi
  SNAP_TARGET="$(realpath "$LATEST_LINK")"
  info "Yedek: $SNAP_TARGET"
  rm -f "$YAVER_STATE_DIR/install-fingerprint"  # önce: yarıda kesilirse sonraki kurulum paketleri güncel sanmasın
  if [[ -f "$SNAP_TARGET/requirements.txt" && -x "$VENV/bin/python" ]]; then
    if [[ "${YAVER_OFFLINE_ROLLBACK:-0}" == "1" ]]; then
      ok "Sanal ortam yedek listesi doğrulandı (çevrimdışı mod; kullanıcı verileri korundu)"
    else
      # Kurulumla aynı kural: yalnız SHA-256 özeti kayıtlı arşiv kurulur. Özeti bilinmeyen eski sürüm için paket olduğu gibi kalır.
      LOCKED="$(mktemp "${TMPDIR:-/tmp}/yaver-geri-XXXXXX.txt")"
      read -r LOCKED_COUNT UNKNOWN < <("$VENV/bin/python" "$ROOT/tools/locked_requirements.py" --rollback "$SNAP_TARGET/requirements.txt" \
        --locks "$SNAP_TARGET/kilit" --output "$LOCKED") || { rm -f "$LOCKED"; fail "Yedekteki paket listesi okunamadı; hiçbir paket değiştirilmedi."; }
      if command -v uv >/dev/null 2>&1; then PIP=(uv pip install --quiet --python "$VENV/bin/python")
      else PIP=("$VENV/bin/python" -m pip install --quiet); fi
      if [[ "$LOCKED_COUNT" != "0" ]] && ! "${PIP[@]}" --require-hashes --no-deps --only-binary :all: -r "$LOCKED"; then
        rm -f "$LOCKED"; fail "Paketler doğrulanarak geri alınamadı."
      fi
      rm -f "$LOCKED"
      ok "Özeti doğrulanan $LOCKED_COUNT Python paketi yedek sürüme döndürüldü"
      [[ -z "$UNKNOWN" ]] || warn "Özeti kayıtlı olmadığı için şimdiki sürümünde bırakılanlar: $UNKNOWN"
    fi
  fi
  if [[ -f "$SNAP_TARGET/yaver-linux.desktop" ]]; then
    mkdir -p "$YAVER_DATA_HOME/applications"
    cp -f "$SNAP_TARGET/yaver-linux.desktop" "$YAVER_DATA_HOME/applications/yaver-linux.desktop"
    ok "KDE menü başlatıcısı geri yüklendi"
  fi
  if [[ -f "$SNAP_TARGET/installed-extras" ]]; then
    mkdir -p "$YAVER_STATE_DIR"
    cp -f "$SNAP_TARGET/installed-extras" "$EXTRAS_FILE"
  fi
  ok "Kişisel veriler (hafıza, konuşmalar, ayarlar) hiç değiştirilmeden korundu."
  exit 0
fi

# --- Önceki yarım kurulumu algıla ---
FORCE_PIP=0
if [[ $CHECK_ONLY -eq 0 ]]; then
  PREV_STATE="$(yaver_progress_get durum)"
  if [[ -n "$PREV_STATE" && "$PREV_STATE" != "tamamlandi" ]]; then
    PREV_STEP=""
    for n in 1 2 3 4 5 6 7; do
      [[ "$(yaver_progress_get "adim$n")" == "basladi" ]] && { PREV_STEP="$n"; break; }
    done
    warn "Önceki kurulum yarıda kalmış (durum: $PREV_STATE${PREV_STEP:+, adım $PREV_STEP}); tamamlanan adımlar doğrulanarak kaldığı yerden devam ediliyor."
    [[ "$(yaver_progress_get adim3)" != "tamam" ]] && FORCE_PIP=1
  fi
  yaver_progress_set durum suruyor
fi

CURRENT_STEP=1; CURRENT_STEP_NAME="Sistem ve bileşen denetimi"
step "1/7 Sistem ve bileşen denetimi (Zorunlu / Önerilen / İsteğe Bağlı)"
[[ $CHECK_ONLY -eq 0 ]] && yaver_progress_set adim1 basladi
if [[ $EUID -eq 0 ]]; then fail "Kurulumu root olarak çalıştırma; kullanıcı hesabınla çalıştır." "sudo olmadan './kur.sh' çalıştırın."; fi
if [[ "${YAVER_ISOLATED_TEST:-0}" == "1" && "${YAVER_TEST_FAIL_STEP:-}" == "1" ]]; then
  echo "  (test) 1. adım kasıtlı olarak başarısız kılındı" >&2
  false
fi
yaver_detect_platform
info "Dağıtım: $YAVER_OS_NAME · Masaüstü: $YAVER_DESKTOP${YAVER_PLASMA_MAJOR:+ (Plasma $YAVER_PLASMA_MAJOR)} · Oturum: $YAVER_SESSION"
if [[ $YAVER_PLATFORM_VERIFIED -eq 1 ]]; then
  ok "Doğrulanmış platform: CachyOS/Arch + KDE Plasma 6 Wayland"
else
  warn "Doğrulanmamış platform: yalnız CachyOS/Arch + KDE Plasma 6 Wayland doğrulanmıştır; bu ortamda kurulum sürer ancak bazı özellikler (Portal, KWallet, KDE menüsü, Computer Use) beklendiği gibi çalışmayabilir."
fi

PY="${YAVER_PYTHON:-$(command -v python3 || true)}"
if [[ -z "$PY" ]] || ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
  fail "Python 3.12 veya üstü bulunamadı${PY:+ ($PY uygun değil)}." "$(yaver_pkg_hint python) — ardından './kur.sh' komutunu yeniden çalıştırın."
fi
if ! command -v uv >/dev/null 2>&1 && ! "$PY" -c 'import venv, ensurepip' >/dev/null 2>&1; then
  fail "Python venv/ensurepip modülü eksik; sanal ortam oluşturulamaz." "$(yaver_pkg_hint python3-venv) (Arch/CachyOS'ta 'python' paketine dahildir)."
fi
have_pkg() { command -v pacman >/dev/null 2>&1 && pacman -Qq "$1" >/dev/null 2>&1; }

info "[Zorunlu] Çekirdek ve doğrulama temeli"
ok "Python $("$PY" -c 'import platform; print(platform.python_version())') (venv modülü hazır)"
[[ "${XDG_SESSION_TYPE:-}" == "wayland" ]] && ok "Wayland oturumu" || warn "Wayland oturumu algılanmadı (KDE Plasma Wayland önerilir)"
[[ "${XDG_CURRENT_DESKTOP:-}" == *KDE* ]] && ok "KDE Plasma masaüstü" || warn "KDE Plasma algılanmadı (diğer masaüstü ortamları henüz doğrulanmadı)"
yaver_path_has_local_bin && ok "$YAVER_LOCAL_BIN PATH içinde" || warn "$YAVER_LOCAL_BIN PATH içinde değil — uçbirimde 'yaver' için: export PATH=\"\$HOME/.local/bin:\$PATH\""

info "[Zorunlu] Sistem parçaları (normal kurulumun bütün özellikleri için)"
# Adlar ve denetimler tek yerde: src/yaver_linux/system_packages.py. Sihirbaz da aynı tabloyu kullanır.
sistem() { PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$ROOT/src" "$PY" -m yaver_linux.system_packages "$@"; }
sistem_denetle() {
  local durum paketler ad
  SUGGEST_REC=()
  while IFS=$'\t' read -r durum paketler ad; do
    if [[ "$durum" == var ]]; then ok "$ad"; else warn "Eksik: $ad ($paketler)"; SUGGEST_REC+=($paketler); fi
  done < <(sistem durum)
}
sistem_denetle
[[ -x "$ROOT/tools/yaver-bilgisayar-denetimi" ]] && ok "Computer Use köprüsü (tools/yaver-bilgisayar-denetimi)" || warn "Computer Use sarmalayıcısı eksik"
[[ -f "$ROOT/.tools/computer-use/current" ]] && ok "Computer Use ikilisi ($(cat "$ROOT/.tools/computer-use/current"))" || info "Computer Use ikilisi yok: normal kurulum kurar; minimalde sihirbazdan eklenir"
ok "Yerleşik MCP çekirdek sunucusu (YaverCoreMcpServer) dahil"

info "[İsteğe Bağlı] Sağlayıcı CLI'ları, ClamAV, Polkit yardımcıları ve ek motorlar (ücretli API zorunlu değildir)"
info "Python özellikleri: varsayılan $DEFAULT_EXTRAS; isteğe bağlı browser (Playwright Chromium, ~300 MB). Sonradan ekleme: './kur.sh --bilesen ses|tarayici|ocr|web|muhafiz|belgeler'"
command -v clamscan >/dev/null 2>&1 && ok "clamav (Muhafız ek imza motoru)" || { info "clamav kurulu değil (isteğe bağlı; YARA-Forge yerleşiktir)"; SUGGEST_OPT+=(clamav); }
command -v codex >/dev/null 2>&1 && ok "Codex CLI algılandı (ChatGPT aboneliği ile)" || info "Codex CLI yok (isteğe bağlı)"
command -v agy >/dev/null 2>&1 && ok "Antigravity ACP (agy) algılandı (Google AI Pro ile)" || info "Antigravity ACP yok (isteğe bağlı; yerel/ücretsiz kullanım da mümkündür)"
[[ -d "/usr/lib/yaver-linux" ]] && ok "Ayrıcalıklı Polkit yardımcıları kurulu (/usr/lib/yaver-linux)" || info "Ayrıcalıklı Polkit yardımcıları yok (isteğe bağlı; yalnız sistem güncelleme/yönetim görevleri için packaging/ üzerinden kurulur)"

if [[ ${#SUGGEST_REC[@]} -gt 0 ]]; then
  echo; echo "  Eksik sistem paketleri:"
  echo "    $(yaver_pkg_hint "${SUGGEST_REC[*]}")"
  # Yalnız uçbirim başındaki kullanıcıya sorulur; parola sistemin kendi penceresinde istenir. Uygulama içi güncelleme sormaz.
  if [[ $CHECK_ONLY -eq 0 && $SYSTEM_PACKAGES -eq 1 && "$PROFILE" != minimal && $UPDATE_MODE -eq 0 && $COMPONENT_MODE -eq 0 \
        && "${YAVER_ISOLATED_TEST:-0}" != "1" && -t 0 ]]; then
    read -r -p "  Bu paketler şimdi kurulsun mu? [E/h] " YANIT || YANIT=h
    case "${YANIT,,}" in
      ""|e|evet|y|yes) sistem kur || warn "Sistem paketleri kurulamadı; kurulum sürüyor, eksikler sonda yeniden yazılır." ;;
      *) info "Sistem paketleri atlandı; eksikler sonda yeniden yazılır." ;;
    esac
  fi
fi
if [[ ${#SUGGEST_OPT[@]} -gt 0 ]]; then
  echo "  İsteğe bağlı sistem paketleri:"
  echo "    $(yaver_pkg_hint "${SUGGEST_OPT[*]}")"
fi
if [[ $CHECK_ONLY -eq 1 ]]; then
  [[ -x "$VENV/bin/python" ]] && ok "Sanal ortam hazır: $VENV" || warn "Sanal ortam henüz kurulmadı: $VENV"
  [[ -n "$PREV_EXTRAS" ]] && info "Kurulu Python özellikleri: $PREV_EXTRAS"
  exit 0
fi
end_step

# Güncelleme modunda geri alma yedeği al
if [[ $UPDATE_MODE -eq 1 && -x "$VENV/bin/python" ]]; then
  step "Güncelleme öncesi geri alma yedeği alınıyor"
  STAMP="$(date +%Y%m%d-%H%M%S)"
  CUR_SNAP="$YAVER_SNAP_DIR/$STAMP"
  mkdir -p "$CUR_SNAP"
  if command -v uv >/dev/null 2>&1; then
    uv pip freeze --python "$VENV/bin/python" > "$CUR_SNAP/requirements.txt" 2>/dev/null || true
  else
    "$VENV/bin/python" -m pip freeze > "$CUR_SNAP/requirements.txt" 2>/dev/null || true
  fi
  # Kurulu sürümlerin özetleri: geri alma yalnız bunlarla kurar.
  [[ -d "$YAVER_STATE_DIR/kilit" ]] && cp -r "$YAVER_STATE_DIR/kilit" "$CUR_SNAP/kilit"
  git -C "$ROOT" rev-parse HEAD > "$CUR_SNAP/git_head.txt" 2>/dev/null || true
  [[ -f "$YAVER_DATA_HOME/applications/yaver-linux.desktop" ]] && cp -f "$YAVER_DATA_HOME/applications/yaver-linux.desktop" "$CUR_SNAP/yaver-linux.desktop"
  [[ -f "$EXTRAS_FILE" ]] && cp -f "$EXTRAS_FILE" "$CUR_SNAP/installed-extras"
  ln -sfn "$CUR_SNAP" "$YAVER_SNAP_DIR/latest"
  ok "Geri alma yedeği kaydedildi: $CUR_SNAP"
fi

begin_step 2 "Python sanal ortamı"
# Sistemin Python'u yükselince (Arch'ta sık) ortam açılır ama paket klasörü eski sürümün adıyla kalır: o da bozuk sayılır.
venv_python_ok() { [[ -x "$VENV/bin/python" ]] && "$VENV/bin/python" -c 'import os, sys, sysconfig, encodings, venv; sys.exit(not os.path.isdir(sysconfig.get_path("purelib")))' >/dev/null 2>&1; }
if [[ -e "$VENV" ]] && ! venv_python_ok; then
  BROKEN="$VENV.bozuk-$(date +%Y%m%d-%H%M%S)"
  mv -- "$VENV" "$BROKEN"
  warn "Yarım kalmış veya bozuk sanal ortam algılandı; silinmeden kenara alındı: $BROKEN"
  FORCE_PIP=1
fi
if venv_python_ok; then
  ok "Var olan ortam korunarak kullanılıyor: $VENV"
elif command -v uv >/dev/null 2>&1; then
  uv venv --quiet --python "$PY" --system-site-packages "$VENV" >/dev/null
  ok "uv ile oluşturuldu: $VENV"
  FORCE_PIP=1
else
  "$PY" -m venv --system-site-packages "$VENV"
  ok "Oluşturuldu: $VENV"
  FORCE_PIP=1
fi
end_step

begin_step 3 "Yaver Linux çekirdeği ve seçili özellikler"
echo "  Özellikler: ${EXTRAS:-yalnız zorunlu çekirdek}"
FP_FILE="$YAVER_STATE_DIR/install-fingerprint"
FINGERPRINT="$( { cat "$ROOT/pyproject.toml" "$ROOT"/packaging/kilit/*.txt; printf '%s\n%s\n' "$EXTRAS" "$VENV"; "$VENV/bin/python" -c 'import sys; print(sys.version)'; } | sha256sum | cut -d' ' -f1)"
yaver_importable() { (cd / && "$VENV/bin/python" -c 'import yaver_linux' >/dev/null 2>&1); }
if [[ "${YAVER_SKIP_PIP:-0}" == "1" ]]; then
  info "Paket kurulumu (YAVER_SKIP_PIP=1) test modu nedeniyle atlandı"
elif [[ $UPDATE_MODE -eq 0 && $FORCE_PIP -eq 0 && -f "$FP_FILE" && "$(cat "$FP_FILE")" == "$FINGERPRINT" ]] && yaver_importable; then
  ok "Bağımlılıklar zaten kurulu ve güncel; yeniden indirilmedi"
else
  if [[ -x "$VENV/bin/python" ]] && ! yaver_importable; then
    info "yaver_linux sanal ortamdan içe aktarılamıyor; paketler kurulup onarılıyor"
  fi
  # Yalnız packaging/kilit içindeki sürüm ve SHA-256 özetleri kurulur; özet tutmazsa kurulum durur.
  LOCKED="$(mktemp "${TMPDIR:-/tmp}/yaver-kilit-XXXXXX.txt")"
  LOCKED_COUNT="$("$VENV/bin/python" "$ROOT/tools/locked_requirements.py" --extras "$EXTRAS" --output "$LOCKED")"
  if command -v uv >/dev/null 2>&1; then PIP=(uv pip install --quiet --python "$VENV/bin/python")
  else PIP=("$VENV/bin/python" -m pip install --quiet); fi
  if [[ "$LOCKED_COUNT" != "0" ]]; then
    "${PIP[@]}" --require-hashes --no-deps --only-binary :all: -r "$LOCKED"
  fi
  rm -f "$LOCKED"
  "${PIP[@]}" --no-deps --no-build-isolation -e "$ROOT"
  ok "Paketler SHA-256 özetleri doğrulanarak kuruldu"
  yaver_importable || fail "Paketler kuruldu ancak yaver_linux içe aktarılamadı." "'./kur.sh --guncelle' ile yeniden deneyin."
  mkdir -p "$YAVER_STATE_DIR/kilit" && cp -f "$ROOT"/packaging/kilit/*.txt "$YAVER_STATE_DIR/kilit/"
  printf '%s\n' "$FINGERPRINT" > "$FP_FILE"
fi
mkdir -p "$YAVER_STATE_DIR"
printf '%s\n' "$EXTRAS" > "$EXTRAS_FILE"
[[ $COMPONENT_MODE -eq 1 ]] || printf '%s\n' "$PROFILE" > "$PROFILE_FILE"
end_step

begin_step 4 "Ses modelleri ve masaüstü kontrol motoru"
if [[ $MODELS -eq 1 && ",$EXTRAS," == *",voice,"* && "${YAVER_SKIP_PIP:-0}" != "1" ]]; then
  info "Ses modelleri hazırlanıyor (ilk kurulumda ~210 MB indirilir)"
  # fetch_voice_model.py SHA-256 eşleşen modeli yeniden indirmez.
  if "$VENV/bin/python" "$ROOT/tools/fetch_voice_model.py"; then
    ok "Konuşma tanıma (Whisper), Türkçe ses (Piper) ve 'Yaver uyan' hazır"
  else
    warn "Ses modellerinden biri indirilemedi; './kur.sh --bilesen ses' ile veya kurulum sihirbazından yeniden deneyin"
  fi
else
  info "Ses modeli adımı atlandı"
fi
if [[ "$PROFILE" == "normal" && $COMPONENT_MODE -eq 0 && $MODELS -eq 1 && "${YAVER_SKIP_PIP:-0}" != "1" ]]; then
  "$VENV/bin/python" "$ROOT/tools/install_computer_use.py" || warn "Masaüstü kontrol motoru sonra kurulum sihirbazından veya Ayarlar → Bileşen Güncellemeleri'nden eklenebilir"
else
  info "Masaüstü kontrol motoru adımı atlandı"
fi
if [[ $MODELS -eq 1 && ",$EXTRAS," == *",browser,"* && "${YAVER_SKIP_PIP:-0}" != "1" ]]; then
  PW_DIR="${PLAYWRIGHT_BROWSERS_PATH:-$ROOT/.playwright-browsers}"
  # Sanal ortamdaki Playwright sürücüsünün browsers.json revizyonuna göre (playwright_updates.py ile aynı düzen) denetle.
  if "$VENV/bin/python" - "$PW_DIR" <<'PY'
import importlib.metadata as m, json, sys
from pathlib import Path
p = Path(m.distribution("playwright").locate_file("playwright")) / "driver/package/browsers.json"
revs = {b.get("name"): str(b.get("revision")) for b in json.loads(p.read_text())["browsers"]}
d = Path(sys.argv[1])
ok = (d / f"chromium-{revs['chromium']}" / "chrome-linux64" / "chrome").is_file()
if "chromium-headless-shell" in revs:
    ok = ok and (d / f"chromium_headless_shell-{revs['chromium-headless-shell']}").is_dir()
sys.exit(0 if ok else 1)
PY
  then
    ok "Playwright Chromium zaten kurulu ($PW_DIR); yeniden indirilmedi"
  else
    # Playwright indirdiğinin özetini denetlemez: boş klasöre indirilir, yalnız packaging/kilit/chromium.json ile eşleşen yerine taşınır.
    mkdir -p "$PW_DIR"; PW_NEW="$(mktemp -d "$PW_DIR/.indirilen-XXXXXX")"; PW_RC=1
    if PLAYWRIGHT_BROWSERS_PATH="$PW_NEW" "$VENV/bin/python" -m playwright install chromium chromium-headless-shell ffmpeg; then
      PW_RC=0; "$VENV/bin/python" "$ROOT/tools/locked_browsers.py" --place "$PW_NEW" "$PW_DIR" || PW_RC=$?
    fi
    rm -rf "$PW_NEW"
    case $PW_RC in
      0) ok "Playwright Chromium SHA-256 özeti doğrulanarak kuruldu ($PW_DIR)" ;;
      3) warn "Playwright Chromium kuruldu ($PW_DIR); bu sürümün özeti kayıtlı olmadığı için karşılaştırılamadı" ;;
      *) warn "Chromium indirilemedi veya doğrulanamadı; './kur.sh --bilesen tarayici' ile yeniden deneyin" ;;
    esac
  fi
elif [[ ",$EXTRAS," == *",browser,"* ]]; then
  info "Chromium indirme adımı atlandı"
fi
if [[ $WITH_POCKET -eq 1 ]]; then
  POCKET_DIR="$YAVER_DATA_HOME/yaver-linux/pocket-tts"
  PY312="$(command -v python3.12 || true)"
  if [[ -z "$PY312" ]]; then
    warn "Pocket TTS için python3.12 gerekli; Piper kullanılacak"; ekle "Pocket TTS"
  else
    [[ -x "$POCKET_DIR/.venv/bin/python" ]] || "$PY312" -m venv "$POCKET_DIR/.venv"
    if [[ "${YAVER_SKIP_PIP:-0}" == "1" ]]; then
      info "Pocket TTS paket kurulumu (YAVER_SKIP_PIP=1) test modu nedeniyle atlandı"
    elif "$POCKET_DIR/.venv/bin/python" -c "import pocket_tts, pocket_tts_turkish" >/dev/null 2>&1; then
      ok "Pocket TTS zaten kurulu; yeniden indirilmedi: $POCKET_DIR"
    elif "$POCKET_DIR/.venv/bin/python" -m pip install --quiet --require-hashes --no-deps --only-binary :all: -r "$ROOT/packaging/kilit/pocket.txt" \
      && "$POCKET_DIR/.venv/bin/python" -c "import pocket_tts, pocket_tts_turkish" >/dev/null 2>&1; then
      ok "Pocket TTS (pocket-tts-turkish + pocket-tts) kuruldu ve doğrulandı: $POCKET_DIR"
    else
      warn "Pocket TTS (pocket-tts-turkish) kurulamadı veya doğrulanamadı; Piper kullanılacak"; ekle "Pocket TTS"
    fi
  fi
fi
end_step

begin_step 5 "KDE uygulama simgeleri, menü kaydı ve komut satırı kısayolu"
if [[ $DESKTOP -eq 1 ]]; then
  EXEC_ARGS=(); [[ "$VENV" != "$ROOT/.venv" ]] && EXEC_ARGS=(--exec-path "$VENV/bin/python")
  if [[ "${YAVER_ISOLATED_TEST:-0}" == "1" ]]; then
    "$VENV/bin/python" "$ROOT/tools/install_desktop_entry.py" --data-home "$YAVER_DATA_HOME" "${EXEC_ARGS[@]}" >/dev/null && ok "İzole masaüstü kaydı oluşturuldu ($YAVER_DATA_HOME)"
  else
    "$VENV/bin/python" "$ROOT/tools/install_desktop_entry.py" "${EXEC_ARGS[@]}" >/dev/null && ok "KDE menüsü, çok boyutlu simgeler (16–512px + SVG) ve $YAVER_LOCAL_BIN/yaver kuruldu" || { warn "Menü kaydı yazılamadı"; ekle "Menü kaydı"; }
  fi
elif [[ $COMPONENT_MODE -eq 1 ]]; then
  info "Bileşen ekleme kipi: masaüstü kaydı değiştirilmedi"
else
  info "Masaüstü kaydı atlandı (--no-desktop)"
fi
end_step

begin_step 6 "Muhafız güvenlik ve Zamanlayıcı arka plan servisleri"
if [[ $COMPONENT_MODE -eq 1 ]]; then
  info "Bileşen ekleme kipi: servis yapılandırması değiştirilmedi"
elif [[ "${YAVER_ISOLATED_TEST:-0}" == "1" ]]; then
  mkdir -p "$YAVER_SYSTEMD_USER_DIR"
  [[ $MUHAFIZ_SERVICE -eq 1 ]] && printf '[Unit]\nDescription=Yaver Muhafiz (izole test)\n' > "$YAVER_SYSTEMD_USER_DIR/yaver-muhafiz.service"
  [[ $SCHEDULER_SERVICE -eq 1 ]] && printf '[Unit]\nDescription=Yaver Zamanlayici (izole test)\n' > "$YAVER_SYSTEMD_USER_DIR/yaver-zamanlayici.timer"
  ok "İzole test ortamı: servis birimleri yalıtılmış dizine yazıldı ($YAVER_SYSTEMD_USER_DIR); ana sistem systemd servislerine dokunulmadı"
else
  mkdir -p -m 700 "$ROOT/.runtime/actions"
  if [[ $MUHAFIZ_SERVICE -eq 1 ]]; then
    if systemctl --user is-active --quiet jarvis-guardian.service 2>/dev/null; then
      systemctl --user disable --now jarvis-guardian.service 2>/dev/null || true
      warn "Eski jarvis-guardian.service çakışmayı önlemek için durduruldu (dosyaları geri dönüş için korundu)."
    fi
    PYTHONPATH="$ROOT/src" "$VENV/bin/python" -c "from pathlib import Path; from yaver_linux.agent.guardian_daemon import install_daemon_service as i; print('  ✓ Muhafız:', i(Path('$ROOT/.runtime'))['status']['label_tr'])"
    if [[ $UPDATE_MODE -eq 1 ]]; then
      info "Muhafız çalışıyorsa yeni koda geçmesi için: systemctl --user restart yaver-muhafiz.service"
    fi
  else
    info "Muhafız arka plan servisi atlandı (--no-services); ilk açılış sihirbazından veya './kur.sh --servisler' ile açılabilir"
  fi
  if [[ $SCHEDULER_SERVICE -eq 1 ]]; then
    PYTHONPATH="$ROOT/src" "$VENV/bin/python" -c "import sys; from pathlib import Path; from yaver_linux.agent.automation import AutomationService; r=AutomationService(Path(sys.argv[1]), agent_service=None).set_systemd_timer_enabled(True); print('  ✓ Zamanlayıcı:', r.get('note_tr') or r.get('message_tr') or 'etkin')" "$ROOT/.runtime/actions" || { warn "Zamanlayıcı servisi etkinleştirilemedi"; ekle "Zamanlayıcı servisi"; }
  else
    info "Zamanlayıcı arka plan servisi atlandı (--no-services)"
  fi
  if [[ -d "$ROOT/.runtime/actions" ]]; then
    PYTHONPATH="$ROOT/src" "$VENV/bin/python" -c "from pathlib import Path; from yaver_linux.agent.automation import adopt_legacy_scheduler as a; r=a(Path('$ROOT/.runtime/actions')); print('  · Zamanlayıcı devri:', 'yapıldı (' + str(r['active_tasks']) + ' etkin görev)' if r['adopted'] else r['reason'])" || warn "Zamanlayıcı devri yapılamadı"
  fi
fi
end_step

begin_step 7 "Kurulum doğrulaması"
if [[ "${YAVER_SKIP_PIP:-0}" == "1" ]]; then
  PYTHONPATH="$ROOT/src" "$VENV/bin/python" -c "import yaver_linux; print('  ✓ yaver_linux çekirdeği doğrulandı (test modu)')"
else
  PYTHONPATH="$ROOT/src" "$VENV/bin/python" -c "import yaver_linux, yaver_linux.agent.guardian, yaver_linux.agent.automation, yaver_linux.agent.yaver_core_mcp, yaver_linux.agent.desktop_backend, yaver_linux.agent.desktop_control, yaver_linux.video_player_host, yaver_linux.video_player_worker; print('  ✓ Yaver çekirdeği, Muhafız, Zamanlayıcı, MCP, Video Oynatıcı ve Computer Use modülleri doğrulandı')"
  mkdir -p -m 700 "$ROOT/.runtime"  # sayfalar ilk açılışta değil şimdi derlensin; olmazsa Qt ilk açılışta kendisi derler
  PYTHONPATH="$ROOT/src" timeout 180 "$VENV/bin/python" -m yaver_linux.qml_ready "$ROOT/.runtime/qml-cache" || warn "Arayüz önceden hazırlanamadı; sayfaların ilk açılışı biraz daha uzun sürer"
fi
[[ -x "$ROOT/tools/yaver-bilgisayar-denetimi" ]] && ok "Computer Use başlatıcısı hazır (tools/yaver-bilgisayar-denetimi)"
[[ -f "$YAVER_DATA_HOME/applications/yaver-linux.desktop" || $DESKTOP -eq 0 ]] && ok "Başlatıcı hazır"
end_step
yaver_progress_set durum tamamlandi

# Son söz denetimden gelir: eksik varken "tamamlandı" denmez. Minimal kurulumun zorunlu parçaları ve tek bileşen de denetlenir.
if [[ "${YAVER_ISOLATED_TEST:-0}" == "1" ]]; then ekle "${YAVER_TEST_MISSING:-}"
else
  DENETLE="$EXTRAS"; TUR="$PROFILE"
  if [[ $COMPONENT_MODE -eq 1 ]]; then DENETLE="$ADD_EXTRAS"; TUR=""
  else ekle "$(sistem eksik "$PROFILE" || echo "sistem parçaları denetlenemedi")"; fi
  ekle "$(PYTHONPATH="$ROOT/src" QT_QPA_PLATFORM=offscreen "$VENV/bin/python" -m yaver_linux.install_check "$DENETLE" "$ROOT" $TUR || echo "Python özellikleri denetlenemedi")"
fi
echo
if [[ -n "$EKSIK" ]]; then
  echo "Kurulum bitti, ama şunlar eksik: $EKSIK"
  if [[ $COMPONENT_MODE -eq 1 ]]; then TAMAMLA="\"$ROOT/kur.sh\" --bilesen $ADD_EXTRAS"
  elif [[ "$PROFILE" == minimal ]]; then TAMAMLA="$(sistem komut minimal || true)"
  else TAMAMLA="\"$ROOT/kur.sh\" --normal"; fi
  echo "  Bu parçaların kullandığı özellikler çalışmaz.${TAMAMLA:+ Tamamlamak için: $TAMAMLA}"
else
  echo "Kurulum tamamlandı!"
fi
[[ $COMPONENT_MODE -eq 1 ]] || echo "  Tür:       $([[ "$PROFILE" == minimal ]] && echo "Minimal — ses, web ve belge okuma, görüntüden yazı okuma, Muhafız ve masaüstü kontrolü yok; './kur.sh --normal' ile eklenir" || echo "Normal")"
echo "  Başlat:    YAVER_VENV=\"$VENV\" \"$ROOT/yaver\"   (veya KDE menüsünden 'Yaver Linux')"
echo "  Bileşen:   \"$ROOT/kur.sh\" --bilesen ses|tarayici|ocr|web|muhafiz|belgeler"
echo "  Güncelle:  \"$ROOT/kur.sh\" --guncelle"
echo "  Geri al:   \"$ROOT/kur.sh\" --geri-al"
echo "  Kaldır:    \"$ROOT/kaldir.sh\"   (kişisel veriler varsayılan olarak korunur)"
echo "İlk açılışta Türkçe karşılama sihirbazı sağlayıcıları (ücretli API zorunlu değil), sesi ('Yaver uyan'), Muhafız'ı ve izinleri adım adım sunar."
