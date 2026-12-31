#!/usr/bin/env bash
# Tam regresyon: her test modülü ayrı süreçte, ekransız. Ayrıntı: docs/REGRESYON.md
#   tools/tam_regresyon.sh [çıktı_dizini]     (varsayılan: .dev/regresyon/<tarih-saat>)
#   YAVER_TEST_KOL=4 tools/tam_regresyon.sh   (paralel kol sayısı; varsayılan çekirdek/2, en çok 8)
set -u
cd "$(dirname "$(readlink -f "$0")")/.." || exit 2
PY=${YAVER_PYTHON:-.venv/bin/python}
[ -x "$PY" ] || { echo "Hata: .venv bulunamadı; önce ./kur.sh çalıştır." >&2; exit 2; }
O=${1:-.dev/regresyon/$(date +%Y%m%d-%H%M%S)}
mkdir -p "$O" || exit 2
if [ -n "$(ls -A "$O")" ]; then echo "Hata: $O boş değil; eski sonuçların üzerine yazılmaz." >&2; exit 2; fi
KOL=${YAVER_TEST_KOL:-$(( $(nproc) / 2 ))}
[ "$KOL" -gt 8 ] && KOL=8
[ "$KOL" -lt 1 ] && KOL=1
unset DISPLAY WAYLAND_DISPLAY
export O PY PYTHONPATH=src:tests QT_QPA_PLATFORM=offscreen YAVER_NO_DESKTOP_SIDE_EFFECTS=1 YAVER_DESKTOP_SIDE_EFFECTS=0

# Masaüstü girdi kilidi makine çapındadır ($XDG_RUNTIME_DIR altında): aynı anda koşan iki test, hatta açık olan Yaver, birbirini
# reddettirirdi. Her modül, gerçek soketlere bağ veren kendi çalışma dizinini ve böylece kendi kilidini alır.
GERCEK=${XDG_RUNTIME_DIR:-/run/user/$(id -u)}
kos() {
  local d; d=$(mktemp -d "${TMPDIR:-/tmp}/yaver-test-run.XXXXXX") || { echo "CIKIS 99" >> "$2"; return 1; }
  find "$GERCEK" -mindepth 1 -maxdepth 1 ! -name jarvis-desktop-input.lock -exec ln -s -t "$d" {} + 2>/dev/null
  XDG_RUNTIME_DIR=$d timeout 400 "$PY" -m unittest "$1" > "$2" 2>&1; echo "CIKIS $?" >> "$2"
  rm -rf -- "$d"  # yalnız bağlar ve kilit; bağların gösterdikleri silinmez
}
export GERCEK
export -f kos

# Tüm işlemciyi isteyenler: ötekiler bittikten sonra tek tek.
TEK='^(test_input_focus_guard_dec6|test_computer_use_audit_dec5|test_recoverable_research_autonomy|test_phase6_autonomy_media_discovery_dec14)$'

basla=$(date +%s)
find tests -maxdepth 1 -name 'test_*.py' -printf '%f\n' | sed 's/\.py$//' | sort > "$O/hepsi.txt"
# Uzun süren modüller önce başlar: sonda tek kolun beklenmesi azalır. Süreler önceki koşudan; yoksa ad sırası kalır.
ONCEKI=$(ls -td .dev/regresyon/*/OZET.txt 2>/dev/null | head -1 | xargs -r dirname)
grep -vE "$TEK" "$O/hepsi.txt" | while read -r m; do
  s=$(sed -nE 's/^Ran .* in ([0-9]+).*/\1/p' "${ONCEKI:-/yok}/$m.log" 2>/dev/null | head -1); echo "${s:-0} $m"
done | sort -s -k1,1nr | cut -d' ' -f2 | xargs -P "$KOL" -I{} bash -c 'kos "$1" "$O/$1.log"' _ {}
grep -E "$TEK" "$O/hepsi.txt" | while read -r m; do kos "$m" "$O/$m.log"; done
# Düşen modül tek başına bir kez daha koşar; iki sonuç da raporlanır, ilk düşüş gizlenmez.
grep -LE '^CIKIS 0$' "$O"/*.log | while read -r f; do m=$(basename "$f" .log); kos "$m" "$O/$m.tekrar"; done

SURE=$(( $(date +%s) - basla )) "$PY" - <<'P' | tee "$O/OZET.txt"
import os, pathlib, re, sys
o = pathlib.Path(os.environ["O"])
logs = sorted(o.glob("*.log"))
ran = skipped = failed = 0
bad = []
for p in logs:
    t = p.read_text(errors="replace")
    ran += sum(int(n) for n in re.findall(r"^Ran (\d+) test", t, re.M)[-1:])
    skipped += sum(int(n) for n in re.findall(r"skipped=(\d+)", t)[-1:])
    if re.search(r"^CIKIS 0$", t, re.M):
        continue
    names = sorted(set(re.findall(r"^(?:FAIL|ERROR): (\S+)", t, re.M)))
    failed += max(1, len(names))
    again = o / (p.stem + ".tekrar")
    ok = again.exists() and re.search(r"^CIKIS 0$", again.read_text(errors="replace"), re.M)
    bad.append((p.stem, "tek başına GEÇTİ" if ok else "KALDI", names[:4] or ["test adı yok (çökme veya zaman aşımı)"]))
print(f"modül {len(logs)} · test {ran} · başarılı {ran - failed - skipped} · başarısız {failed} · atlanan {skipped} · {os.environ['SURE']} sn")
for name, state, names in bad:
    print(f"  {name}: {state} · {', '.join(names)}")
P
! grep -q ': KALDI' "$O/OZET.txt"
