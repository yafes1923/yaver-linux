#!/usr/bin/env bash
# elle.sh AD GÖREV 'satırlar' : modelsiz deneme
B=~/yaver-lab/laboratuvar-v4; c=$B/kosular/$1; shift; mkdir -p $c/yuva; cd $B
LAB_EKRAN=1366x768 LAB_CIKTI=$c LAB_YUVA=$c/yuva timeout ${SN:-100} ./oturum.sh yk-v2 ~/.cache/yaver-lab-ocr/venv/bin/python -B $B/elle.py "$@" 2>&1 | grep -av "^kf\.\|^qt\.\|^QSocket\|dconf"
