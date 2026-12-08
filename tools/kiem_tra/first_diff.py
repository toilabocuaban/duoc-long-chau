"""First differing event between two events_dump.jsonl files. args: A B"""
import sys
a = open(sys.argv[1], encoding='utf-8').read().splitlines(); b = open(sys.argv[2], encoding='utf-8').read().splitlines()
print('events', len(a), len(b))
for i, (x, y) in enumerate(zip(a, b)):
    if x != y:
        print('first difference at event', i)
        for k in range(max(0, i - 6), i): print('  same', a[k][:300])
        print('  A   ', x[:400]); print('  B   ', y[:400])
        for k in range(i + 1, min(i + 6, len(a), len(b))): print('  A+', a[k][:200]); print('  B+', b[k][:200])
        break
else:
    print('identical prefix', min(len(a), len(b)))
