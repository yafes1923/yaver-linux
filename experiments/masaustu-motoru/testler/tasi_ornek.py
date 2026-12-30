import sys; from pathlib import Path
sys.path.insert(0,str(Path(sys.argv[1]).resolve()))
from testler.test_kip import *
from yk import kapi as K
D=lambda ana="Yaver-Deneme — Dolphin": Sahte([d(32,"rapor.txt",SECILI|ODAKTA),d(32,"Arşiv",0)],sinif="org.kde.dolphin",baslik=ana)
for i in ("rapor.txt dosyasını Arşiv klasörüne taşı","rapor.txt dosyasını aç, sonra Arşiv klasörüne taşı","Yaver-Deneme klasörünü aç, rapor.txt dosyasını Arşiv klasörüne taşı","dosya yöneticisinde /home/u/Yaver-Deneme klasörünü aç, rapor.txt dosyasını Arşiv klasörüne taşı","dosya yöneticisinde Belgeler klasörünü aç, rapor.txt dosyasını Arşiv klasörüne taşı","dosya yöneticisinde rapor.txt dosyasını Arşiv klasörüne taşı","/home/u/Yaver-Deneme içindeki rapor.txt dosyasını Arşiv klasörüne taşı","rapor.txt'yi Arşiv'e taşı","rapor.txt dosyasını kes ve Arşiv'e yapıştır"):
    c=D(); r,q,_,_=kos_kip(c,'tus("ctrl+x")\nsor("bitti")',kip="tam",istek=i); print("GEÇTİ" if c.yapilan else "RET  ",len(q),"|",i)
