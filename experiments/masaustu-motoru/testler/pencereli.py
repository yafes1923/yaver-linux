"""YALNIZ SINAMA: Muhafız'ı onay penceresi yerine sahte_pencere.py ile başlatır. Ürün kodunda bunu yapan ayar yoktur; sınıfın değeri ancak böyle ayrı bir programdan değiştirilebilir."""
import os, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from yk import cekirdek, surec
def kur(): cekirdek.IKILI = Path(os.environ["YK_IKILI"]); surec.Surec.PENCERE = [sys.executable, "-B", str(Path(__file__).with_name("sahte_pencere.py")), os.environ["SAHTE_KAYIT"]]
if __name__ == "__main__": kur(); sys.exit(surec.muhafiz_ana(sys.argv[1:]))
