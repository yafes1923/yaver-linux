#!/usr/bin/env bash
# kutu.sh AD DOSYA ARGÜMAN… : cekirdek/testler/DOSYA'yı yalıtılmış KDE oturumunda çalıştırır
B=~/yaver-lab/laboratuvar-v4; c=$B/kosular/$1; f=$2; shift 2; mkdir -p $c/yuva; cd $B
LAB_EKRAN=1366x768 LAB_CIKTI=$c LAB_YUVA=$c/yuva timeout ${SN:-120} ./oturum.sh yk-v2 /usr/bin/python3 -B ~/yaver-lab/cekirdek/testler/$f "$@" 2>&1 | grep -av "^kf\.\|^qt\.\|^QSocket\|dconf"
