"""Ghép tiêu đề, chú thích, số liệu trực tiếp, logo ETEK vào khung hình đã quay và xuất mp4 (chạy trên Windows, cần ffmpeg).

    python quay_ghep.py <doan> <thu_muc_quay> <file.mp4>
"""
import json
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import quay_kich_ban as KB

HERE = Path(__file__).resolve().parent
BLUE = (12, 77, 162)


def font(size, bold=True):
    return ImageFont.truetype('C:/Windows/Fonts/' + ('arialbd.ttf' if bold else 'arial.ttf'), size)


def vn(n):
    return f'{n:,}'.replace(',', '.')


def title_card(doan, logo, w, h):
    im = Image.new('RGB', (w, h), BLUE)
    d = ImageDraw.Draw(im)
    big = logo.resize((520, round(520 * logo.height / logo.width)))
    im.paste(big, ((w - big.width) // 2, 90), big)
    title, sub = KB.TIEU_DE[doan]
    d.text((w / 2, 440), title, font=font(52), fill='white', anchor='mm')
    d.text((w / 2, 505), sub, font=font(26, False), fill=(220, 232, 250), anchor='mm')
    d.text((w / 2, 620), 'Mô phỏng 3D kho Dược Long Châu', font=font(22, False), fill=(190, 210, 240), anchor='mm')
    return im


def decorate(im, doan, rec, logo):
    im = im.convert('RGBA')
    over = Image.new('RGBA', im.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    w, h = im.size
    title = KB.TIEU_DE[doan][0]
    d.rectangle((0, h - 74, w, h), fill=(8, 30, 62, 215))
    d.rectangle((0, h - 74, 10, h), fill=(245, 178, 35, 255))
    d.text((30, h - 62), title, font=font(19), fill=(245, 190, 60))
    d.text((30, h - 36), KB.CANH[doan][rec['canh']][1], font=font(24), fill='white')
    rows = KB.SO_LIEU[doan]
    so = rec['so']
    t = int(so.get('t', 0))
    ph = 62 + 30 * len(rows)
    pw = 470
    d.rounded_rectangle((16, 16, 16 + pw, 16 + ph), 10, fill=(8, 30, 62, 205))
    d.text((30, 26), f'LŨY KẾ TỪ ĐẦU CA · sau {t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}', font=font(17), fill=(245, 190, 60))
    d.text((30, 49), 'thực hiện / kế hoạch cả ca 8 giờ', font=font(13, False), fill=(190, 210, 240))
    for i, (label, key, plan) in enumerate(rows):
        y = 74 + 30 * i
        d.text((30, y), label, font=font(17, False), fill='white')
        d.text((16 + pw - 14, y), f'{vn(int(so.get(key, 0)))}' + (f' / {vn(plan)}' if plan else ''), font=font(18), fill=(120, 255, 150), anchor='ra')
    small = logo.resize((170, round(170 * logo.height / logo.width)))
    over.alpha_composite(small, (w - small.width - 16, 16))
    return Image.alpha_composite(im, over).convert('RGB')


def main():
    doan, src, target = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    info = json.loads((src / 'khung.json').read_text(encoding='utf-8'))
    fps, frames = info['fps'], info['khung']
    logo = Image.open(HERE / 'logo_etek.png').convert('RGBA')
    w, h = Image.open(src / 'khung' / frames[0]['file']).size
    target.parent.mkdir(parents=True, exist_ok=True)
    enc = subprocess.Popen(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{w}x{h}', '-r', str(fps),
                            '-i', '-', '-c:v', 'libx264', '-preset', 'medium', '-crf', '20', '-pix_fmt', 'yuv420p',
                            '-movflags', '+faststart', str(target)], stdin=subprocess.PIPE)
    card = title_card(doan, logo, w, h).tobytes()
    for _ in range(3 * fps):
        enc.stdin.write(card)
    for rec in frames:
        enc.stdin.write(decorate(Image.open(src / 'khung' / rec['file']), doan, rec, logo).tobytes())
    enc.stdin.close()
    if enc.wait():
        raise SystemExit('ffmpeg lỗi')
    print(f'{target.name}: {(len(frames) + 3 * fps) / fps:.0f} giây')


if __name__ == '__main__':
    main()
