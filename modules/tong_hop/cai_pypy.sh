#!/bin/bash
# Cài PyPy (Python có JIT) vào thư mục người dùng trong WSL để File 29 (run-tong_hop.sh fast) chạy nhanh hơn.
#   bash cai_pypy.sh            tải PyPy, kiểm tra SHA256 với trang checksum chính thức, giải nén vào ~/pypy, cài openpyxl
# Không cần sudo, không thay đổi python3 của hệ thống. Gỡ: rm -rf ~/pypy ~/pypy3.11-v*-linux64
set -euo pipefail
VER="${PYPY_VERSION:-pypy3.11-v7.3.23}"
FILE="$VER-linux64.tar.bz2"
URL="https://downloads.python.org/pypy/$FILE"
cd "$HOME"
if [[ ! -x "$HOME/$VER-linux64/bin/pypy3" ]]; then
    if [[ ! -s "$FILE" ]]; then
        echo "Tải $URL ..."
        curl -sSL --max-time 600 -o "$FILE" "$URL"
    fi
    # the checksum page redirects (301): -L
    want="$(curl -sSL --compressed --max-time 60 https://www.pypy.org/checksums.html | grep -o "[0-9a-f]\{64\}  *$FILE" | head -1 | cut -d' ' -f1 || true)"
    have="$(sha256sum "$FILE" | cut -d' ' -f1)"
    if [[ -z "$want" || "$want" != "$have" ]]; then
        echo "SHA256 không khớp (trang checksum: '${want:-không tìm thấy}', tệp tải về: $have). Dừng cài đặt." >&2
        rm -f "$FILE"
        exit 1
    fi
    echo "SHA256 khớp: $have"
    if command -v bzip2 > /dev/null; then
        tar xjf "$FILE"
    else   # no bzip2 in the distro: Python's tarfile/bz2 (tarball checked above)
        python3 -c "import sys, tarfile; tarfile.open(sys.argv[1], 'r:bz2').extractall('.', filter='tar')" "$FILE"
    fi
    rm -f "$FILE"
fi
ln -sfn "$HOME/$VER-linux64" "$HOME/pypy"
"$HOME/pypy/bin/pypy3" --version
"$HOME/pypy/bin/pypy3" -m ensurepip --default-pip > /dev/null
"$HOME/pypy/bin/pypy3" -m pip install --disable-pip-version-check -q "openpyxl==3.1.2"
"$HOME/pypy/bin/pypy3" -c "import openpyxl, asyncio; print('PyPy sẵn sàng, openpyxl', openpyxl.__version__)"
