"""CAD 5.2 floor-1 references, in millimetres in Model Space unless noted."""

import json
from pathlib import Path

ORIGIN = (351421.53136, 239481.11687)
INBOUND_LIFTS = ((373222.11, 245575.14), (397222.11, 245565.14))
UNPACK_SORTING = tuple((x, 250816.38) for x in
                       (323350.86, 327630.86, 331760.86, 335940.86, 340070.86, 344250.86))
UNPACK_OUTBOUND = tuple((342664.55, y) for y in
                        (281536.17, 276657.58, 271857.59, 266656.17, 262756.17, 258495.08))
PICK_DESKS = (
    (2, 311322.57, 285171.63), (1, 316838.38, 285171.63),
    (0, 323338.38, 285171.63), (4, 330798.38, 285171.63),
    (6, 337298.38, 285171.63), (9, 304997.80, 281686.08),
    (8, 304997.80, 276307.48), (7, 304997.80, 270928.89),
    (10, 304997.80, 265550.29), (11, 304997.80, 260171.69),
)


def local_xy(x, y):
    return (x - ORIGIN[0]) / 1000, (y - ORIGIN[1]) / 1000


def outbound_plan():
    """CAD 5.2 1 floor-1 outbound rectangles and trolley centres in scene metres."""
    return json.loads(Path(__file__).with_name('cad521_outbound.json').read_text(encoding='utf-8'))


# ---------------------------------------------------------------- CAD 5.2 1 floor 1 (4-floor model, tong_hop)
# One coordinate source (cad521_outbound.json 'floor1') for the scene, the inbound forklifts, the dock crew and the
# finished-trolley AGVs. Used when the CAD 5.2 warehouse is active (MO_PHONG_CAD52_WAREHOUSE=1, run / build of tong_hop).
def cad521_floor1_active():
    import os
    return os.environ.get('MO_PHONG_CAD52_WAREHOUSE') == '1'


def floor1_plan():
    return outbound_plan()['floor1']


def _centre(r):
    return (r[0] + r[2]) / 2, (r[1] + r[3]) / 2


def floor1_pickup_slots(config_slots):
    """Even-pallet buffer bays of the inbound forklifts. CAD 5.2 1: the 2 x 4 cells of "Khu vực xếp hàng chẵn lên
    pallet", front (south) row first (bays 0-3), then the back row (bays 4-7, bay 4 + c behind bay c). Otherwise
    config.json (one row). See floor1_front_of for how the back row is used."""
    if not cad521_floor1_active():
        return [tuple(s) for s in config_slots]
    f = floor1_plan()
    return [(*_centre(r), 0, 1.5707963268) for r in f['palletising_front'] + f['palletising_back']]


def floor1_front_of(n_slots):
    """{back bay: front bay} of the 2-deep palletising cells (CAD 5.2 1), {} for a single row. The cells are 1.05 m
    apart: the dock crew and the inbound forklift reach a back cell only while the front cell of its column holds
    no pallet (controller.SlotCoordinator._free_bay, controller._reachable_bay)."""
    if not cad521_floor1_active():
        return {}
    k = len(floor1_plan()['palletising_front'])
    return {k + c: c for c in range(k)} if n_slots == 2 * k else {}


def floor1_loose_spots(config_spots):
    """Loose-pallet unpack spots. CAD 5.2 1 moved them west to make room for the palletising area: the agreed spots
    (config.json, CAD v4 belt) are shifted by loose_shift_x so the easternmost one clears the first palletising column."""
    if not cad521_floor1_active():
        return [tuple(s) for s in config_spots]
    dx = floor1_plan()['loose_shift_x']
    return [(s[0] + dx, *s[1:]) for s in config_spots]


