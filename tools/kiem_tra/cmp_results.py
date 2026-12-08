"""Compare two ket_qua_tong_hop.json trees (ignores wall-clock fields). args: A.json B.json"""
import json, sys
SKIP = {'thoi_diem_xuat', 'wall_s'}
a = json.load(open(sys.argv[1], encoding='utf-8')); b = json.load(open(sys.argv[2], encoding='utf-8'))
diffs = []; n = [0]
def walk(x, y, path):
    if isinstance(x, dict) and isinstance(y, dict):
        for k in sorted(set(x) | set(y), key=str):
            if k in SKIP: continue
            if k not in x or k not in y: diffs.append((path + '.' + str(k), 'missing')); continue
            walk(x[k], y[k], path + '.' + str(k))
    elif isinstance(x, list) and isinstance(y, list):
        if len(x) != len(y): diffs.append((path, f'len {len(x)} != {len(y)}'))
        for i, (p, q) in enumerate(zip(x, y)): walk(p, q, f'{path}[{i}]')
    else:
        n[0] += 1
        if x != y: diffs.append((path, f'{x!r} != {y!r}'))
walk(a, b, '')
print('leaves', n[0], 'differences', len(diffs))
for d in diffs[:40]: print(' ', d[0][:150], '|', str(d[1])[:150])
