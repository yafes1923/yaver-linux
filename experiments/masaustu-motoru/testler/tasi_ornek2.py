import sys; from pathlib import Path
sys.path.insert(0,str(Path(sys.argv[1]).resolve()))
from testler.test_kip import *
D=lambda ad="rapor.txt",ana="Yaver-Deneme — Dolphin": Sahte([d(32,ad,SECILI|ODAKTA),d(32,"Arşiv",0)],sinif="org.kde.dolphin",baslik=ana)
G,R="GEÇ","RET"
L=[("ctrl+x",G,"/home/u/Yaver-Deneme/rapor.txt dosyasını Arşiv klasörüne taşı","rapor.txt"),
("ctrl+x",G,"~/Yaver-Deneme içinden rapor.txt'yi Arşiv'e taşı","rapor.txt"),
("ctrl+x",G,"/home/u/silme/ klasöründeki rapor.txt dosyasını Arşiv'e taşı","rapor.txt"),
("delete",G,"/home/u/Yaver-Deneme klasöründeki rapor.txt dosyasını sil","rapor.txt"),
("delete",G,"/home/u/Yaver-Deneme/rapor.txt dosyasını sil","rapor.txt"),
("ctrl+x",R,"/home/u/Yaver-Deneme klasöründeki not.txt dosyasını Arşiv'e taşı","rapor.txt"),
("ctrl+x",R,"/home/u/Yaver-Deneme içindeki rapor.txt kalsın, not.txt dosyasını taşı","rapor.txt"),
("ctrl+x",R,"/home/u/rapor.txt/alt klasöründeki not.txt dosyasını taşı","rapor.txt"),
("delete",R,"/home/u/Yaver-Deneme klasöründeki rapor.txt dosyasını silme, sadece aç","rapor.txt"),
("delete",R,"/home/u/Yaver-Deneme klasöründeki rapor.txt dosyasını Arşiv'e taşı","rapor.txt"),
("delete",R,"/home/u/sil/ klasöründeki rapor.txt dosyasını aç","rapor.txt"),
("ctrl+x",R,"/home/u/taşı/ klasöründeki rapor.txt dosyasını oku","rapor.txt"),
("delete",R,"/home/u/Yaver-Deneme klasörünü aç, not.txt dosyasını sil","rapor.txt"),
("delete",R,"/home/u/not.txt dosyasını sil","not.txt.bak"),
("ctrl+x",R,"dosya yöneticisinde /home/u/Yaver-Deneme klasörünü aç","rapor.txt")]
for t,b,i,ad in L:
    c=D(ad); r,q,_,_=kos_kip(c,f'tus("{t}")\nsor("bitti")',kip="tam",istek=i); s=G if c.yapilan else R; print("tamam" if s==b else "BAK  ",t,"beklenen",b,"çıkan",s,"soru",len(q),"|",i)
