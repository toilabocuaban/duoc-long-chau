"""Run File 29 (1 day) and dump every controller event (K.events) as JSON lines. args: ROOT OUT"""
import json, os, sys
from pathlib import Path
ROOT = Path(sys.argv[1]).resolve(); OUT = Path(sys.argv[2]).resolve(); OUT.mkdir(parents=True, exist_ok=True)
sys.path[:0] = [str(ROOT / 'modules' / 'tong_hop'), str(ROOT / 'modules'), str(ROOT)]
os.chdir(ROOT)
import run_tong_hop as R
HOLD = {}
orig = R.load_controller
def load_controller(*a, **k):
    K = orig(*a, **k); HOLD['K'] = K; return K
R.load_controller = load_controller
sys.argv = ['run_tong_hop.py', '--days', '1', '--out', str(OUT)]
try:
    R.main()
finally:
    K = HOLD.get('K')
    if K is not None:
        with open(OUT / 'events_dump.jsonl', 'w', encoding='utf-8') as f:
            for e in K.events:
                f.write(json.dumps(e, ensure_ascii=False, default=str, sort_keys=True) + '\n')
        print('DUMPED', len(K.events))
