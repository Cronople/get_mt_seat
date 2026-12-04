#!/bin/sh
# macOS: Finder에서 더블클릭 (처음 한 번은 우클릭 → 열기). 내용은 install.sh 와 같다.
cd "$(dirname "$0")" && exec sh ./install.sh
