"""Capacity sweep of Module 3 - Sorting: re-run the module with a rising number of loose pallets per shift (same people,
same spots) and record which loads still pass the criteria of report_sorting.evaluate.

controller.py can be imported only once per process, so every load runs in its own process.

  python3 capacity_sorting.py [--days 3] [--factors 1,1.5,2,...] [--set key=value ...]
Writes reports/sorting/nang_luc_sorting.json, which the next Excel report shows (sheet Nang_Luc_Toi_Da).
"""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
from report_sorting import SWEEP_FILE, evaluate  # noqa: E402
from report_common import BAD  # noqa: E402
from run_sorting import load_config  # noqa: E402


def run_level(pallets, days, extra, tmp):
    out = Path(tmp) / f'p{pallets}'
    cmd = [sys.executable, str(HERE / 'run_sorting.py'), '--days', str(days), '--no-report', '--out', str(out),
           '--set', f'odd_pallets_per_shift={pallets}', *sum((['--set', s] for s in extra), [])]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
    return json.loads((out / 'ket_qua_sorting_day_du.json').read_text(encoding='utf-8'))


def main():
    ap = argparse.ArgumentParser(description='Module 3 - Sorting: quét năng lực tối đa')
    ap.add_argument('--days', type=int, default=3)
    ap.add_argument('--factors', default='1,1.5,2,2.5,3,3.5,4,4.5,5,6')
    ap.add_argument('--out', default=str(ROOT / 'reports' / 'sorting'))
    ap.add_argument('--set', action='append', default=[], metavar='KHOA=GIA_TRI')
    args = ap.parse_args()
    base = int(load_config()['odd_pallets_per_shift'])
    results, fails = [], 0
    with tempfile.TemporaryDirectory() as tmp:
        for f in (float(x) for x in args.factors.split(',')):
            pallets = int(round(base * f))
            r = run_level(pallets, args.days, args.set, tmp)
            rows = evaluate(r)
            bad = [e['chi_tieu'] for e in rows if e['ket_qua'] == BAD]
            plan_p = r['ke_hoach_ca']['pallet'] * r['so_ngay']
            res = {'pallet_ca': pallets, 'he_so': f, 'thung_ca': r['ke_hoach_ca']['thung_tb'],
                   'dap_ung_pallet': r['tong']['pallet_het'] / plan_p, 'cong_nhan_pct': r['tb_cong_nhan'],
                   'cho_vi_tri_max_phut': r['chu_ky_phut']['pallet_cho_vi_tri']['max'],
                   'ton_cuoi_ca_max': max(d['pallet_ton_cuoi_ca'] for d in r['ngay']),
                   'dat': not bad, 'ly_do': '; '.join(bad) if bad else ''}
            results.append(res)
            print(f"  {pallets:4d} pallet/ca (x{f:g}): {'ĐẠT' if res['dat'] else 'KHÔNG ĐẠT'} - công nhân {res['cong_nhan_pct']:.0f}%, "
                  f"bốc hết {res['dap_ung_pallet']:.1%}", flush=True)
            fails = 0 if res['dat'] else fails + 1
            if fails >= 2:
                break
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / SWEEP_FILE).write_text(json.dumps({'so_ngay': args.days, 'ke_hoach_pallet_ca': base, 'ket_qua': results},
                                             ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'Đã ghi {out / SWEEP_FILE}', flush=True)


if __name__ == '__main__':
    main()
