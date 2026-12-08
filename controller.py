"""Deterministic kinematic process demonstrator. No collision/dynamics claims."""
import argparse
import asyncio
from collections import ChainMap, deque
from contextlib import asynccontextmanager, nullcontext
import heapq
import json
import math
import random
import signal
import sys
import time
from pathlib import Path
try:
    from gz.transport13 import Node
    from gz.msgs10.pose_v_pb2 import Pose_V
    from gz.msgs10.boolean_pb2 import Boolean
    from gz.msgs10.scene_pb2 import Scene
    from gz.msgs10.empty_pb2 import Empty
except ImportError:
    Node = Pose_V = Boolean = Scene = Empty = None
from agv_motion import PARKS, OFFSET, LOAD_Y, pickup_position, assembly, samples, check_pose, route_to_pickup, route_to_gate, route_home, PICKUP_LEGS_FROM_LANE
from rail_geometry import deck_name, wheel_name, supported
from cad_navigation import INITIAL_STOCK_SLOTS, LAYOUT, initial_stock_cell
from motion_scheduler import Scheduler
from motion_profile import SCurve, bounds, intersects, blend
from agv_motion import wrap
from agv_traffic import Plan,compatible
import loose_goods as LG
import truck_scene
from sdf_parts import HIDDEN_Z, HIDDEN_BELOW
import agv_network as AN
from dock_flow import DockFlow
import truck_plan as TP
from report_exporter import SimulationTracker, export_excel

ROOT=Path(__file__).resolve().parent
C=json.loads((ROOT/'config.json').read_text())
# Layout counts set by a module runner before import (modules/bo_tri.py): AGVs, Zone 05 workers / spots, sorting spots.
C.update(json.loads(__import__('os').environ.get('MO_PHONG_BO_TRI') or '{}'))
_WORKER_RNG=random.Random(20261128)
def sample_worker_walk_speed(default_key='dock_worker_speed',fallback=0.7):
    rng=C.get('worker_walk_speed_range_mps')
    if isinstance(rng,(list,tuple)) and len(rng)>=2:
        lo,hi=float(rng[0]),float(rng[1])
        if 0.05<lo<=hi:
            return _WORKER_RNG.uniform(lo,hi)
    return max(0.1,float(C.get(default_key,fallback)))

def sample_loose_unpack_s():
    rng=C.get('loose_unpack_s_range')
    if isinstance(rng,(list,tuple)) and len(rng)>=2:
        lo,hi=float(rng[0]),float(rng[1])
        if 0.1<lo<=hi:
            return _WORKER_RNG.uniform(lo,hi)
    return max(0.5,float(C.get('loose_unpack_s',4.0)))
import cad52_station_points as CAD52P
# CAD 5.2 1 (tong_hop): the front row of the floor-1 palletising area; otherwise config.json (cad52_station_points)
INBOUND_PICKUP_SLOTS=CAD52P.floor1_pickup_slots(C.get('inbound_pickup_slots', []))
# truck_mode: inbound comes from the daily truck plan (truck_plan.py, Excel 'Zone 03 Inbound Docking').
TRUCK_MODE=bool(C.get('truck_mode',False))
TURNTABLE_S=4.0   # ASSUMPTION: 90-degree infeed turntable cycle (s); not specified in the CAD
def _unpack_spots():
    """Unpack stations of the 4-floor building (one buffer column of LG.FF.UNPACK_POSITIONS pallet places beside every
    U2 station, four_floor_scene.unpack_station_spots), grouped per 4-way output port: northern half of the U2 row ->
    the port with the northern gate."""
    out=LAYOUT.data['ports']['out']
    halves=LG.FF.unpack_groups(len(out))
    by_gate=sorted(range(len(out)),key=lambda k:-out[k]['gate'][1])
    groups=[[] for _ in out]
    for k,h in zip(by_gate,halves):groups[k]=list(h)
    if not all(groups):raise ValueError(f'Each output port needs unpack stations: {groups}')
    groups=[sorted(g,key=lambda sp:-sp[1]) for g in groups]
    # z05_spots_per_floor: use fewer of the CAD spots, shared out over the zones (at least 1 per zone).
    n=C.get('z05_spots_per_floor')
    if n:
        n=max(len(groups),min(int(n),sum(map(len,groups))))
        keep=[1]*len(groups)
        while sum(keep)<n:
            k=max((k for k in range(len(groups)) if keep[k]<len(groups[k])),key=lambda k:len(groups[k])-keep[k])
            keep[k]+=1
        groups=[g[:m] for g,m in zip(groups,keep)]
    return groups
UNPACK_SPOTS=_unpack_spots();unpack_count={};unpack_occupant={}
U1_PER_RACK=max(1,int(C.get('u1_cartons_per_rack',8)))
TROLLEY_CAP=max(1,int(C.get('trolley_capacity',LG.TROLLEY_CAPACITY)))
P1_CARTON_MODELS=max(1,min(TROLLEY_CAP,LG.TROLLEY_VISIBLE_SLOTS))   # carton models drawn per P1 station (display only)

def _p1_trolley_carton_queue(floor,st_idx):
    """The TROLLEY_CAP empty cartons of one P1 trolley, top display slot first. Only P1_CARTON_MODELS carton models
    exist per station, so a model is reused by every P1_CARTON_MODELS-th carton."""
    V=P1_CARTON_MODELS
    return [f'p1_carton_{floor}_{st_idx}_{V-1-(k%V)}' for k in range(TROLLEY_CAP)]

def _p1_carton_models(floor,st_idx):
    return [f'p1_carton_{floor}_{st_idx}_{c}' for c in range(P1_CARTON_MODELS)]
U1_LOCKS={(f,b):asyncio.Lock() for f in LG.floors() for b in range(len(LG.BRANCHES))}
U2_STAGING_CAP=max(1,int(C.get('u2_staging_capacity',3)))
Z05_SPOT_LOCKS={(f,z_idx,s_idx):asyncio.Lock() for f in LG.floors() for z_idx in range(len(UNPACK_SPOTS)) for s_idx in range(len(UNPACK_SPOTS[z_idx]))}
Z05_WORKER_LOCKS={(f,w_idx):asyncio.Lock() for f in LG.floors() for w_idx in range(len(LG.Z05_WORKERS))}
OUT_MAIN_INFLIGHT={0:0,1:0}
Z05_COMPLETE_TASKS=[]
Z05_PARTIAL_EVERY=max(0,int(C.get('z05_partial_return_every',3)))
Z05_PARTIAL_CARTONS=max(1,int(C.get('z05_partial_unpack_cartons',12)))
U2_PER_RACK=max(1,int(C.get('u2_cartons_per_rack',8)))
U2_LOCKS={(f,u2_idx):asyncio.Lock() for f in LG.floors() for u2_idx in range(len(LG.U2_WORKERS))}
U2_DELIVERY_LOCKS={(f,u2_idx):asyncio.Lock() for f in LG.floors() for u2_idx in range(len(LG.U2_WORKERS))}
P1_PER_RACK=max(1,int(C.get('p1_cartons_per_rack',8)))
P1_LOCKS={(f,st_idx):asyncio.Lock() for f in LG.floors() for st_idx in range(len(LG.P1_STATIONS))}
P1_ROW_SEMAPHORES={(f,row):asyncio.Semaphore(4) for f in LG.floors() for row in (0,1)}
LOOSE_CARTON_POOL=max(180,int(C.get('loose_carton_pool',0)),int(C.get('loose_pallets',0))*int(C.get('loose_cartons_per_pallet',0)))
Z05_CARTON_POOL=max(80,int(C.get('z05_carton_pool',0)),len(LG.Z05_WORKERS)*int(C.get('z05_cartons_per_pallet',LG.Z05_CARTONS_PER_PALLET))*2)
FREE_RET_DECKS=asyncio.Queue()
FREE_CARTONS=asyncio.Queue()
FREE_Z05_CARTONS={f:asyncio.Queue() for f in LG.floors()}
_EXTRA_CARTON_SEQS={}
def _alloc_pool_cartons(q,prefix,start_idx,pos0,n):
    out=[]
    for _ in range(n):
        if not q.empty():
            out.append(q.get_nowait())
        else:
            seq=_EXTRA_CARTON_SEQS.get(prefix,0)
            _EXTRA_CARTON_SEQS[prefix]=seq+1
            name=f'{prefix}{start_idx+seq}'
            poses.setdefault(name,pos0)
            last_tx_poses.setdefault(name,pos0)
            out.append(name)
    return out
def _alloc_loose_cartons(n):
    pos0=(LOOSE_SPOTS[0][0],LOOSE_SPOTS[0][1],-5,0) if LOOSE_SPOTS else (0.0,0.0,-5,0)
    return _alloc_pool_cartons(FREE_CARTONS,'carton_',LOOSE_CARTON_POOL,pos0,n)
def _alloc_z05_cartons(floor,n):
    w0x,w0y,_,_=LG.z05_station(floor,0)
    return _alloc_pool_cartons(FREE_Z05_CARTONS[floor],f'z05_carton_{floor}_',Z05_CARTON_POOL,(w0x,w0y,-5,0),n)
p1_running=False
_EVENTS_FP=None

def _init_u1_state():
    state={}
    for f in LG.floors():
        for b in range(len(LG.BRANCHES)):
            cells=[dict(c) for c in LG.U1_BRANCH_CELLS[b]]
            state[(f,b)]={
                'active_rack':f'u1_rack_{f}_{b}_0',
                'active_rack_idx':0,
                'empty_cell':cells[0],
                'spares':[(f'u1_rack_{f}_{b}_{r}',r,cells[r],[]) for r in range(1,LG.U1_RACKS_PER_BRANCH)],
                'cartons':[],
                'swaps':0,
                'active_trolley':f'u1_trolley_{f}_{b}',
                'spare_trolley':f'k06_trolley_{f}_{b%4}',
                'k06_slot':b%4,
                'trolley_cartons':[],
                'trolley_swaps':0,
            }
    return state

def _init_u2_state():
    state={}
    for f in LG.floors():
        for u2_idx in range(len(LG.U2_WORKERS)):
            cells=[dict(c) for c in LG.U2_STATION_CELLS[u2_idx]]
            state[(f,u2_idx)]={
                'active_rack':f'u2_rack_{f}_{u2_idx}_0',
                'active_rack_idx':0,
                'empty_cell':cells[0],
                'spares':[(f'u2_rack_{f}_{u2_idx}_{r}',r,cells[r],[]) for r in range(1,LG.U2_RACKS_PER_STATION)],
                'cartons':[],
                'swaps':0,
                'active_trolley':f'u2_trolley_{f}_{u2_idx}',
                'spare_trolley':f'k06_trolley_{f}_{u2_idx%4}',
                'k06_slot':u2_idx%4,
                'trolley_cartons':[],
                'trolley_swaps':0,
                'swap_lock':asyncio.Lock(),   # one AGV exchange (rack or trolley) at a time per station
            }
    return state

def _init_p1_state():
    state={}
    for f in LG.floors():
        for st_idx in range(len(LG.P1_STATIONS)):
            cells=[dict(c) for c in LG.P1_STATION_CELLS[st_idx]]
            state[(f,st_idx)]={
                'active_rack':f'p1_rack_{f}_{st_idx}_0',
                'active_rack_idx':0,
                'empty_cell':cells[0],
                'spares':[(f'p1_rack_{f}_{st_idx}_1',1,cells[1])],
                'reserve_shells':[(f'p1_rack_{f}_{st_idx}_{r}',r) for r in range(LG.P1_RACKS_PER_STATION,3)],
                'active_trolley':f'p1_trolley_{f}_{st_idx}',
                'spare_trolley':f'k06_trolley_{f}_{4+(st_idx%4)}',
                'k06_slot':4+(st_idx%4),
                'trolley_remaining':_p1_trolley_carton_queue(f,st_idx),
                'rack_remaining':list(range(P1_PER_RACK)),
                'cartons_packed':0,
                'rack_swaps':0,
                'trolley_swaps':0,
            }
    return state

K04_STOCK_POOL={f:[(f'k04_stock_{f}_{i}',dict(c)) for i,c in enumerate(LG.FF.K04_MOVABLE_STOCK_CELLS)] for f in LG.floors()}

def _init_z05_floor_state():
    state={}
    for f in LG.floors():
        w_poses={}
        for w_idx in range(len(LG.Z05_WORKERS)):
            sx,sy,syaw,_=LG.z05_station(f,w_idx)
            w_poses[w_idx]={'x':sx,'y':sy,'yaw':syaw,'bend':0.,'arm':0.}
        state[f]={
            'spots':{(z,s):None for z in range(len(UNPACK_SPOTS)) for s in range(len(UNPACK_SPOTS[z]))},
            'deck_in_use':{z:False for z in range(len(UNPACK_SPOTS))},
            'next_u2':0,
            'u2_queued':{u2_idx:0 for u2_idx in range(len(LG.U2_WORKERS))},
            'u2_active_task':{u2_idx:None for u2_idx in range(len(LG.U2_WORKERS))},
            'u2_reserved':{u2_idx:False for u2_idx in range(len(LG.U2_WORKERS))},
            'u2_cond':None,
            'worker_tasks':{w_idx:None for w_idx in range(len(LG.Z05_WORKERS))},
            'worker_poses':w_poses,
        }
    return state

U1_STATE=_init_u1_state()
U2_STATE=_init_u2_state()
P1_STATE=_init_p1_state()
Z05_FLOOR_STATE=_init_z05_floor_state()
# Number of outbound pallets holding each unpack spot (the one being unpacked + those waiting beside it).
Z05_SPOT_BUSY={(f,z,s):0 for f in LG.floors() for z in range(len(UNPACK_SPOTS)) for s in range(len(UNPACK_SPOTS[z]))}
# z05_waiting_per_spot: buffer pallet places of each unpack station (user 08/12/2026: 3 per station, beside the
# "UNPACK BOX SAU XUẤT KHO" station). The pallet AGV sets a pallet on any free place and the worker unpacks it there;
# one pallet per station is unpacked at a time, the others wait on their place. 0 = a single place.
Z05_WAITING_PER_SPOT=max(0,min(LG.FF.UNPACK_POSITIONS,int(C.get('z05_waiting_per_spot',0) or 0)))
Z05_BUFFER_MAX={}   # floor -> most pallets waiting in the outbound buffer at once
def z05_spot_cap(waiting):
    return max(1,min(LG.FF.UNPACK_POSITIONS,int(waiting or 0)))
Z05_SPOT_CAP=z05_spot_cap(Z05_WAITING_PER_SPOT)
Z05_WAITING_SLOTS={key:set() for key in Z05_SPOT_BUSY}   # occupied buffer places (slot numbers) of each station
Z05_SPOT_HEADING={k:0 for k in Z05_SPOT_BUSY}   # pallets being pulled onto the spot itself, not yet unpacking
Z05_SPOT_COND=None
Z05_NEXT_FLOOR={z:(2*z)%max(1,len(LG.floors())) for z in range(len(UNPACK_SPOTS))}
Z05_JACK_PENDING={(f,w):0 for f in LG.floors() for w in range(len(LG.Z05_WORKERS))}
Z05_JACK_COND=None

def _z05_jack_cond():
    global Z05_JACK_COND
    if Z05_JACK_COND is None:
        Z05_JACK_COND=asyncio.Condition()
    return Z05_JACK_COND

def _wake_z05_jack():
    if Z05_JACK_COND is None:return
    async def _wakeup():
        async with Z05_JACK_COND:
            Z05_JACK_COND.notify_all()
    try:asyncio.get_running_loop().create_task(_wakeup())
    except RuntimeError:pass

def _z05_cond():
    global Z05_SPOT_COND
    if Z05_SPOT_COND is None:
        Z05_SPOT_COND=asyncio.Condition()
    return Z05_SPOT_COND

async def _claim_z05_spot(worker):
    floors=LG.floors();n_f=len(floors);n_s=len(UNPACK_SPOTS[worker])
    async with _z05_cond():
        while not STOP_REQUESTED:
            start_f=Z05_NEXT_FLOOR[worker]
            chosen=None
            # Prefer a floor whose zone is idle AND outfeed roller slots are free before falling back.
            for pass_mode in (0,1,2):
                for df in range(n_f):
                    f=floors[(start_f+df)%n_f]
                    fl0=f-1
                    gate_busy=out_corner_locks[(worker,fl0)].locked() or out_gate_locks[(worker,fl0)].locked()
                    if pass_mode==0 and (gate_busy or any(Z05_SPOT_BUSY[(f,worker,sx)] for sx in range(n_s))):
                        continue
                    if pass_mode==1 and gate_busy:
                        continue
                    for sx in range(n_s):
                        if not Z05_SPOT_BUSY[(f,worker,sx)]:
                            chosen=(f,sx);break
                    if chosen is not None:break
                if chosen is not None:break
            if chosen is None and Z05_SPOT_CAP>1:
                # every spot is busy: reserve a waiting place beside the spot with the fewest pallets
                cands=[(Z05_SPOT_BUSY[(f,worker,sx)],(floors.index(f)-start_f)%n_f,f,sx)
                       for f in floors for sx in range(n_s) if Z05_SPOT_BUSY[(f,worker,sx)]<Z05_SPOT_CAP]
                if cands:
                    _,_,f,sx=min(cands);chosen=(f,sx)
            if chosen is not None:
                f,sx=chosen
                Z05_SPOT_BUSY[(f,worker,sx)]+=1
                waiting=sum(max(0,v-1) for (ff,_,_),v in Z05_SPOT_BUSY.items() if ff==f)
                Z05_BUFFER_MAX[f]=max(Z05_BUFFER_MAX.get(f,0),waiting)
                Z05_NEXT_FLOOR[worker]=(floors.index(f)+1)%n_f
                return f,sx
            await _z05_cond().wait()
        return None

async def _release_z05_spot(floor,zone,spot_idx):
    async with _z05_cond():
        key=(floor,zone,spot_idx)
        if key in Z05_SPOT_BUSY:Z05_SPOT_BUSY[key]=max(0,Z05_SPOT_BUSY[key]-1)
        _z05_cond().notify_all()

def _wake_z05_spots():
    if Z05_SPOT_COND is None:return
    async def _wakeup():
        async with Z05_SPOT_COND:
            Z05_SPOT_COND.notify_all()
    try:asyncio.get_running_loop().create_task(_wakeup())
    except RuntimeError:pass

def _u2_floor_cond(floor):
    fst=Z05_FLOOR_STATE[floor]
    if fst['u2_cond'] is None:
        fst['u2_cond']=asyncio.Condition()
    return fst['u2_cond']

def _wake_z05_u2():
    for fst in Z05_FLOOR_STATE.values():
        cond=fst.get('u2_cond')
        if cond is None:continue
        async def _wakeup(c=cond):
            async with c:
                c.notify_all()
        try:asyncio.get_running_loop().create_task(_wakeup())
        except RuntimeError:pass

SHUTTLE_CONT_S=float(C.get('shuttle_continuous_hours',7.0) or 7.0)*3600.0
SHUTTLE_CHARGE_S=float(C.get('shuttle_charge_hours',2.0) or 2.0)*3600.0
CHARGE_THRESHOLD_PCT=float(C.get('charge_threshold_pct',20.0) or 20.0)
SHUTTLE_LIFT_XY=LAYOUT.shuttle_lift
SHUTTLE_CHARGE_BAYS=LAYOUT.shuttle_charge_bays
SHUTTLE_LIFT_LOCK=asyncio.Lock()
SHUTTLE_LOCKS={f'shuttle_{i}':asyncio.Lock() for i in range(10)}
_SHUTTLE_BUSY_OWNERS={}
_SHUTTLE_LEVEL_ACTIVE={lvl:f'shuttle_{lvl}' for lvl in range(9)}
_SHUTTLE_STANDBY='shuttle_9'
_SHUTTLE_LEVEL_OF={**{f'shuttle_{i}':i for i in range(9)},'shuttle_9':0}
_SHUTTLE_DUTY_START={f'shuttle_{i}':0.0 for i in range(9)}
_SHUTTLE_DUTY_START['shuttle_9']=None
_SHUTTLE_CHARGE_UNTIL={}

async def _move_shuttle_via_lift(s,from_lvl,to_lvl):
    """Drive shuttle s into the rail-locked shuttle transfer lift cabin, carry it vertically, and exit at to_lvl."""
    z_from=C['storage_levels'][from_lvl]
    z_to=C['storage_levels'][to_lvl]
    async with SHUTTLE_LIFT_LOCK:
        cur_cab_z=(poses.get('shuttle_lift_cabin') or (SHUTTLE_LIFT_XY[0],SHUTTLE_LIFT_XY[1],z_from))[2]
        if abs(cur_cab_z-z_from)>0.05:
            await engine.move({'shuttle_lift_cabin':(SHUTTLE_LIFT_XY[0],SHUTTLE_LIFT_XY[1],z_from)},max(C['lift_speed'],1.2))
        await shuttle_async(s,SHUTTLE_LIFT_XY,z_from,speed=max(C['shuttle_speed'],2.5))
        if abs(z_to-z_from)>0.05:
            targets={
                'shuttle_lift_cabin':(SHUTTLE_LIFT_XY[0],SHUTTLE_LIFT_XY[1],z_to),
                s:(SHUTTLE_LIFT_XY[0],SHUTTLE_LIFT_XY[1],z_to),
                deck_name(s):(SHUTTLE_LIFT_XY[0],SHUTTLE_LIFT_XY[1],z_to+deck_offsets.get(s,-0.06)),
                f'shuttle_wheels_x_{s.split("_")[1]}':(SHUTTLE_LIFT_XY[0],SHUTTLE_LIFT_XY[1],z_to+(.04 if wheel_modes[s]=='y' else 0.)),
                f'shuttle_wheels_y_{s.split("_")[1]}':(SHUTTLE_LIFT_XY[0],SHUTTLE_LIFT_XY[1],z_to+(0. if wheel_modes[s]=='y' else .04)),
            }
            await engine.move(targets,C['lift_speed'])
        _SHUTTLE_LEVEL_OF[s]=to_lvl

async def _ensure_level_shuttle(level):
    """Return active shuttle ID for level (0..8). When battery <= 20% or continuous duty reached, send to outer
    technical-aisle charger and bring standby/charged shuttle via the rail-locked shuttle transfer lift."""
    global _SHUTTLE_STANDBY
    t_now=scheduler.time
    # Complete any finished shuttle charges
    for sid in list(_SHUTTLE_CHARGE_UNTIL.keys()):
        if t_now>=_SHUTTLE_CHARGE_UNTIL[sid]:
            _SHUTTLE_CHARGE_UNTIL.pop(sid,None)
            _SHUTTLE_DUTY_START[sid]=t_now
            if tracker is not None:
                tracker.finish_shuttle_charge(sid,t_now)
            event(-1,'SHUTTLE_CHARGING_COMPLETE',shuttle=sid)
    s_cur=_SHUTTLE_LEVEL_ACTIVE[level]
    z=C['storage_levels'][level]
    t_duty=_SHUTTLE_DUTY_START.get(s_cur)
    bat_pct=tracker.get_shuttle_battery_pct(s_cur,t_now) if tracker is not None else 100.0
    needs_chg=(bat_pct<=CHARGE_THRESHOLD_PCT) or (SHUTTLE_CONT_S>0 and t_duty is not None and (t_now-t_duty)>=SHUTTLE_CONT_S)
    if needs_chg and _SHUTTLE_STANDBY and _SHUTTLE_STANDBY not in _SHUTTLE_CHARGE_UNTIL and not SHUTTLE_LOCKS[_SHUTTLE_STANDBY].locked() and _SHUTTLE_STANDBY not in _SHUTTLE_BUSY_OWNERS:
        rep=_SHUTTLE_STANDBY
        await SHUTTLE_LOCKS[rep].acquire()
        _SHUTTLE_BUSY_OWNERS[rep]='swap'
        try:
            bay_idx=0 if level%2==0 else 1
            charge_pt=SHUTTLE_CHARGE_BAYS[bay_idx]
            await shuttle_async(s_cur,charge_pt,z)
            _SHUTTLE_CHARGE_UNTIL[s_cur]=t_now+SHUTTLE_CHARGE_S
            _SHUTTLE_DUTY_START[s_cur]=None
            if tracker is not None:
                tracker.start_shuttle_charge(s_cur,t_now,t_now+SHUTTLE_CHARGE_S)
            rep_lvl=_SHUTTLE_LEVEL_OF.get(rep,0)
            if rep_lvl!=level:
                await _move_shuttle_via_lift(rep,rep_lvl,level)
            _SHUTTLE_LEVEL_ACTIVE[level]=rep
            _SHUTTLE_DUTY_START[rep]=t_now
            _SHUTTLE_STANDBY=s_cur
            if tracker is not None and rep in tracker.shuttles:
                tracker.shuttles[rep]['status']='Hoạt động bình thường'
            event(-1,'SHUTTLE_CHARGING_SWAP',charging=s_cur,replacement=rep,level=level+1,battery_pct=bat_pct,charge_until_s=round(t_now+SHUTTLE_CHARGE_S,1))
            return rep,True
        except BaseException:
            if _SHUTTLE_BUSY_OWNERS.get(rep)=='swap':
                _SHUTTLE_BUSY_OWNERS.pop(rep,None)
            SHUTTLE_LOCKS[rep].release()
            raise
    return s_cur,False

_LEVEL_COND=None
_INBOUND_SH_WAITERS=0
_LEVEL_INBOUND_WAITERS={lvl:0 for lvl in range(9)}
_LEVEL_WAITERS={lvl:0 for lvl in range(9)}   # all tasks waiting for a shuttle on each level

def _level_cond():
    global _LEVEL_COND
    if _LEVEL_COND is None:_LEVEL_COND=asyncio.Condition()
    return _LEVEL_COND

class ShuttleLease:
    """Explicit single-owner shuttle lease safe to hand off between tasks (e.g. prepare -> downstream)."""
    def __init__(self,level,sid,held_level_lock,acq_info='',release_token=None):
        self.level=level
        self.sid=sid
        self.held_level_lock=held_level_lock
        self.acq_info=acq_info
        self._token=release_token
        self.released=False
    async def release(self,token=None):
        if self.released:
            return
        if self._token is not None and token is not self._token:
            return
        self.released=True
        cond=_level_cond()
        if self.sid and _SHUTTLE_BUSY_OWNERS.get(self.sid) is self:
            _SHUTTLE_BUSY_OWNERS.pop(self.sid,None)
            if SHUTTLE_LOCKS[self.sid].locked():
                SHUTTLE_LOCKS[self.sid].release()
            if self.held_level_lock and shuttles[self.level].locked():
                shuttles[self.level].release()
        async with cond:
            cond.notify_all()

async def _cond_wait_sim(cond,seconds):
    """cond.wait() for at most `seconds` of SIMULATED time (the caller holds cond). True: notified, False: timed out.
    asyncio.wait_for counts wall-clock seconds: in a fast run 3 s of the computer are hundreds of simulated seconds
    and vary with its load, so results changed from run to run and with any change of the run speed."""
    waiter=asyncio.ensure_future(cond.wait())
    timer=asyncio.ensure_future(engine.until(scheduler.time+seconds))
    try:
        await asyncio.wait((waiter,timer),return_when=asyncio.FIRST_COMPLETED)
    except asyncio.CancelledError:
        timer.cancel();waiter.cancel()
        try:await waiter   # cond.wait() re-acquires the lock before it ends: the caller's `async with` releases it
        except asyncio.CancelledError:pass
        raise
    timer.cancel()
    if waiter.done():
        waiter.result()
        return True
    waiter.cancel()
    try:await waiter
    except asyncio.CancelledError:pass
    return False

async def acquire_shuttle_lease(level,priority='normal',release_token=None):
    """Acquire an exclusive ShuttleLease for `level` (inbound-first priority per floor) or roving standby."""
    global _INBOUND_SH_WAITERS
    cond=_level_cond()
    is_high=(priority=='high')
    acquired_sid=None
    held_level_lock=False
    async with cond:
        _LEVEL_WAITERS[level]=_LEVEL_WAITERS.get(level,0)+1
        if is_high:
            _INBOUND_SH_WAITERS+=1
            _LEVEL_INBOUND_WAITERS[level]=_LEVEL_INBOUND_WAITERS.get(level,0)+1
        try:
            waited_for_primary=False
            while True:
                pri_sid=_SHUTTLE_LEVEL_ACTIVE[level]
                # Outbound yields whenever this floor has an inbound pallet waiting at the lift/buffer.
                if not shuttles[level].locked() and not SHUTTLE_LOCKS[pri_sid].locked() and pri_sid not in _SHUTTLE_BUSY_OWNERS and (is_high or _LEVEL_INBOUND_WAITERS.get(level,0)==0):
                    await shuttles[level].acquire()
                    await SHUTTLE_LOCKS[pri_sid].acquire()
                    held_level_lock=True
                    acquired_sid=pri_sid
                    _SHUTTLE_BUSY_OWNERS[pri_sid]=asyncio.current_task().get_name() if asyncio.current_task() else 'main'
                    break
                # The level's own shuttle is busy (or away): call the NEAREST idle shuttle of any level via the shuttle
                # transfer lift (standby first on ties). A shuttle is lent only when its home level has nobody waiting;
                # outbound does not take a lent shuttle from a level whose inbound pallets are waiting.
                sb=_SHUTTLE_STANDBY
                cands=[]
                for sid in SHUTTLE_LOCKS:
                    if sid==pri_sid or sid in _SHUTTLE_CHARGE_UNTIL or SHUTTLE_LOCKS[sid].locked() or sid in _SHUTTLE_BUSY_OWNERS:
                        continue
                    home=next((lv for lv,a in _SHUTTLE_LEVEL_ACTIVE.items() if a==sid),None)
                    if home is not None and home!=level and (_LEVEL_WAITERS.get(home,0)>0 or shuttles[home].locked()
                                                             or _LEVEL_INBOUND_WAITERS.get(home,0)>0):
                        continue
                    if (tracker.get_shuttle_battery_pct(sid,scheduler.time) if tracker is not None else 100.0)<=CHARGE_THRESHOLD_PCT:
                        continue
                    cands.append((abs(_SHUTTLE_LEVEL_OF.get(sid,0)-level),0 if sid==sb else 1,sid))
                if cands:
                    dist,_,pick=min(cands)
                    # Give the level's own shuttle 3 s to finish before sending one up / down the lift.
                    if dist==0 or waited_for_primary:
                        await SHUTTLE_LOCKS[pick].acquire()
                        held_level_lock=False
                        acquired_sid=pick
                        _SHUTTLE_BUSY_OWNERS[pick]=asyncio.current_task().get_name() if asyncio.current_task() else 'main'
                        break
                sb_on_same_lvl=bool(cands) and min(cands)[0]==0
                if not waited_for_primary and cands and not sb_on_same_lvl:
                    if not await _cond_wait_sim(cond,3.0):
                        waited_for_primary=True
                else:
                    await cond.wait()
        finally:
            _LEVEL_WAITERS[level]=max(0,_LEVEL_WAITERS.get(level,0)-1)
            if is_high:
                _INBOUND_SH_WAITERS-=1
                _LEVEL_INBOUND_WAITERS[level]=max(0,_LEVEL_INBOUND_WAITERS.get(level,0)-1)
    acq_task_name=asyncio.current_task().get_name() if asyncio.current_task() else 'main'
    lease=ShuttleLease(level,acquired_sid,held_level_lock,acq_info=f'{scheduler.time:.2f}:{acq_task_name}',release_token=release_token)
    _SHUTTLE_BUSY_OWNERS[acquired_sid]=lease
    try:
        if not held_level_lock:
            sb_lvl=_SHUTTLE_LEVEL_OF.get(lease.sid,0)
            if sb_lvl!=level:
                await _move_shuttle_via_lift(lease.sid,sb_lvl,level)
            if tracker is not None and lease.sid in tracker.shuttles:
                tracker.shuttles[lease.sid]['status']=f'Hỗ trợ Tầng {level+1} (Active Standby)'
        else:
            own_lvl=_SHUTTLE_LEVEL_OF.get(lease.sid,level)
            if own_lvl!=level:       # the level's own shuttle was lent to another level: bring it back by the lift
                await _move_shuttle_via_lift(lease.sid,own_lvl,level)
            s_out,swapped=await _ensure_level_shuttle(level)
            if swapped:
                if _SHUTTLE_BUSY_OWNERS.get(lease.sid) is lease:
                    _SHUTTLE_BUSY_OWNERS.pop(lease.sid,None)
                SHUTTLE_LOCKS[lease.sid].release()
                lease.sid=s_out
                _SHUTTLE_BUSY_OWNERS[s_out]=lease
        return lease
    except BaseException:
        await lease.release(release_token)
        raise

@asynccontextmanager
async def acquire_level_shuttle(level,priority='normal'):
    """Async context manager wrapper around ShuttleLease for single-task outbound/return callers."""
    tok=object()
    lease=await acquire_shuttle_lease(level,priority=priority,release_token=tok)
    try:
        yield lease.sid
    finally:
        await lease.release(tok)

AGV_CONT_H_MIN=float(C.get('agv_continuous_hours_min',6.0) or 6.0)
AGV_CONT_H_MAX=float(C.get('agv_continuous_hours_max',8.0) or 8.0)
AGV_CHARGE_H_MIN=float(C.get('agv_charge_hours_min',1.5) or 1.5)
AGV_CHARGE_H_MAX=float(C.get('agv_charge_hours_max',2.0) or 2.0)
FORKLIFT_CONT_H_MIN=float(C.get('agv_forklift_continuous_hours_min',6.0) or 6.0)
FORKLIFT_CONT_H_MAX=float(C.get('agv_forklift_continuous_hours_max',8.0) or 8.0)
FORKLIFT_CHARGE_H_MIN=float(C.get('agv_forklift_charge_hours_min',2.0) or 2.0)
FORKLIFT_CHARGE_H_MAX=float(C.get('agv_forklift_charge_hours_max',3.0) or 3.0)

_AGV_DUTY_START={}
_SHIFT_START=[0.0]   # start of the current shift: duty origin of an AGV not used before
_AGV_CHARGE_UNTIL={}
_AGV_CHARGE_HOURS={}
_ACTIVE_FORKLIFT_JOBS=set()

def _should_yield_to_peer_forklift(lane):
    """Yield only for autonomous AGVs on battery balancing; human-driven forklifts run continuously."""
    if C.get('forklift_type','human_driven')=='human_driven':
        return False
    """Build a natural battery stagger while queue < 2 by letting the lower-battery Forklift take solo work
    until a ~35% reserve margin exists, while immediately launching both Forklifts on queue bursts (>=2)
    or whenever the peer is charging."""
    if len(PARKS)<=1 or in_queue.qsize()>=2:
        return False
    my_id=f'agv_{lane}'
    my_bat=tracker.get_agv_battery_pct(my_id,scheduler.time) if tracker is not None else 100.0
    for k in range(len(PARKS)):
        if k==lane:
            continue
        pid=f'agv_{k}'
        if _is_agv_charging(pid):
            continue
        p_bat=tracker.get_agv_battery_pct(pid,scheduler.time) if tracker is not None else 100.0
        if p_bat<CHARGE_THRESHOLD_PCT:
            continue
        gap=my_bat-p_bat
        if (gap>0.1 and gap<35.0) or (abs(gap)<=0.1 and k<lane):
            return True
    return False

def _agv_battery_profile(agv_id):
    """Return (is_forklift, duty_s, charge_s) staggered cleanly inside configured operating & charging ranges."""
    is_forklift=agv_id.startswith('agv_')
    parts=[int(tok) for tok in agv_id.split('_') if tok.isdigit()]
    seed=sum((idx+1)*val for idx,val in enumerate(parts))
    if is_forklift:
        n_fk=max(1,len(PARKS))
        frac=(0.15+0.70*((seed%n_fk)/max(1,n_fk-1))) if n_fk>1 else 0.5
        duty_h=FORKLIFT_CONT_H_MIN+frac*max(0.0,FORKLIFT_CONT_H_MAX-FORKLIFT_CONT_H_MIN)
        charge_h=FORKLIFT_CHARGE_H_MIN+frac*max(0.0,FORKLIFT_CHARGE_H_MAX-FORKLIFT_CHARGE_H_MIN)
    else:
        frac_d=(seed%5)/4.0
        frac_c=(seed%3)/2.0
        duty_h=AGV_CONT_H_MIN+frac_d*max(0.0,AGV_CONT_H_MAX-AGV_CONT_H_MIN)
        charge_h=AGV_CHARGE_H_MIN+frac_c*max(0.0,AGV_CHARGE_H_MAX-AGV_CHARGE_H_MIN)
    return is_forklift,duty_h*3600.0,charge_h*3600.0

def _is_agv_charging(agv_id):
    until=_AGV_CHARGE_UNTIL.get(agv_id)
    return until is not None and scheduler.time<until

def _check_agv_needs_charge(agv_id,dry_run=False):
    """Trigger AGV charging cycle:
    - AGV Forklifts (agv_0..1): charge ONLY when battery drops strictly below CHARGE_THRESHOLD_PCT (<20%),
      never purely on a shift timer, and stagger mutually so at least 1 Forklift stays active unless <=5% emergency.
    - Standard AGVs (U1/U2/P1): charge when <=CHARGE_THRESHOLD_PCT or continuous duty limit (6-8h) reached."""
    if agv_id in _AGV_CHARGE_UNTIL:
        if scheduler.time+1e-6<_AGV_CHARGE_UNTIL[agv_id]:
            return _AGV_CHARGE_UNTIL[agv_id],_AGV_CHARGE_HOURS.get(agv_id,0.0)*3600.0
        if not dry_run:
            _complete_agv_charge(agv_id)
    t_start=_AGV_DUTY_START.setdefault(agv_id,_SHIFT_START[0])
    is_forklift,duty_s,charge_s=_agv_battery_profile(agv_id)
    if is_forklift and C.get('forklift_type','human_driven')=='human_driven':
        return None,0.0
    bat_pct=tracker.get_agv_battery_pct(agv_id,scheduler.time) if tracker is not None else 100.0
    if is_forklift and bat_pct>5.0:
        other_chg=sum(1 for k in range(len(PARKS)) if f'agv_{k}'!=agv_id and _is_agv_charging(f'agv_{k}'))
        if other_chg>=max(1,len(PARKS)-1):
            return None,0.0
    elif agv_id.startswith(('u2_agv_','u1_agv_')) and bat_pct>5.0:
        parts=agv_id.split('_')
        if len(parts)==4:
            peer_pfx=f"{parts[0]}_{parts[1]}_{parts[2]}_"
            other_chg=sum(1 for k in range(2) if f"{peer_pfx}{k}"!=agv_id and _is_agv_charging(f"{peer_pfx}{k}"))
            if other_chg>=1:
                return None,0.0
    needs=(bat_pct<CHARGE_THRESHOLD_PCT) if is_forklift else ((bat_pct<=CHARGE_THRESHOLD_PCT) or (duty_s>0 and (scheduler.time-t_start)>=duty_s))
    if needs:
        t_now=scheduler.time
        t_until=t_now+charge_s
        if dry_run:
            return t_until,charge_s
        charge_h=charge_s/3600.0
        _AGV_CHARGE_UNTIL[agv_id]=t_until
        _AGV_CHARGE_HOURS[agv_id]=charge_h
        if tracker is not None:
            tracker.start_agv_charge(agv_id,t_now,t_until,is_forklift=is_forklift)
        event(
            -1,'AGV_CHARGING_START',
            agv=agv_id,
            agv_type='forklift' if is_forklift else 'standard',
            battery_pct=round(bat_pct,2),
            duty_h=round(duty_s/3600.0,2),
            charge_h=round(charge_h,2),
            charge_until_s=round(t_until,1),
        )
        return t_until,charge_s
    return None,0.0

def _complete_agv_charge(agv_id):
    t_until=_AGV_CHARGE_UNTIL.pop(agv_id,None)
    charge_h=_AGV_CHARGE_HOURS.pop(agv_id,0.0)
    if t_until is not None:
        _AGV_DUTY_START[agv_id]=scheduler.time
        if tracker is not None:
            tracker.finish_agv_charge(agv_id,scheduler.time)
        event(-1,'AGV_CHARGING_COMPLETE',agv=agv_id,charge_h=round(charge_h,2))

odd_pallet_seq=0

def inbound_pickup_position(job):
    if not INBOUND_PICKUP_SLOTS:
        return pickup_position(job)
    return INBOUND_PICKUP_SLOTS[job % len(INBOUND_PICKUP_SLOTS)]

def inbound_classification(job):
    """Return the simulated barcode result for an inbound load."""
    seq=C.get('inbound_type_sequence',['even','odd']) or ['even']
    return str(seq[job % len(seq)]).lower()
poses={}
last_tx_poses={}
pending_tx={}
in_engine_loop=False
deck_offsets={f'shuttle_{i}':-.06 for i in range(10)}
wheel_modes={f'shuttle_{i}':'y' for i in range(10)}
rail_checks=0
events=deque(maxlen=2000)
event_count=0
scheduler=Scheduler()
parser=argparse.ArgumentParser()
parser.add_argument('--fast',action='store_true',help='Accelerated integration verification')
parser.add_argument('--no-gz',action='store_true',help='Skip Gazebo RPC transport (pure kinematics verification when used with --fast)')
parser.add_argument('--continuous',action='store_true',help='Keep continuous_mode active when running with --fast')
parser.add_argument('--step-dt',type=float,default=None,help='Override physics timestep in --fast mode (e.g. 0.1)')
parser.add_argument('--jobs',type=int,default=None)
parser.add_argument('--duration',type=float,default=None,help='Simulated cycle duration limit in seconds (0 = finish all jobs or run continuously)')
args=parser.parse_args()
node=None if (args.no_gz or Node is None) else Node()
CYCLE_DURATION_S=(0.0 if ((args.fast and not args.continuous) or args.jobs is not None) else float(C.get('cycle_duration_s',0))) if args.duration is None else float(args.duration)
CONTINUOUS_MODE=bool(C.get('continuous_mode',False)) and (args.jobs is None) and (args.continuous or not args.fast)
STOP_REQUESTED=False
WALL_START=time.monotonic()
FREE_EVEN_PALLETS=asyncio.Queue()
# The pallet models of the scene are a finite pool: a stored pallet keeps its model until it is unpacked. When the
# stock grows (inbound > outbound) the pool runs dry and used to stop the docks building warehouse pallets. Without
# Gazebo (or when only the poses of scene models are sent, run_tong_hop --view) the pool grows with unseen names.
EXTEND_PALLET_POOL=bool(args.no_gz)
_EXTRA_PALLET_SEQ=[0]
def _take_even_pallet_model():
    if not FREE_EVEN_PALLETS.empty() or not EXTEND_PALLET_POOL:return FREE_EVEN_PALLETS.get_nowait()
    _EXTRA_PALLET_SEQ[0]+=1
    name=f'pallet_x_{_EXTRA_PALLET_SEQ[0]}'
    poses[name]=(0.,-17.,-5.,0.);last_tx_poses[name]=poses[name]
    return name
JOB_PALLET_MODEL={}
JOB_BAY_IDX={}
JOB_EVEN_SEQ={}
JOB_IN_QUEUE_T={}
REQ_QUEUE_T={}
MAX_STORED_INFLIGHT=int(C.get('max_stored_inflight',65))
INBOUND_TARGET=max(0,int(C.get('warehouse_inbound_target',0)))
INBOUND_ODD_TARGET=max(0,int(C.get('warehouse_inbound_odd_target',0)))
def apply_gt10_destination():
    """Daily pallet limits per flow: odd > 10 cartons/SKU pallets count as warehouse (even-flow) pallets when they go
    to the automated-warehouse buffer (odd_gt10_destination = "kho")."""
    global INBOUND_TARGET,INBOUND_ODD_TARGET
    INBOUND_TARGET=max(0,int(C.get('warehouse_inbound_target',0)))
    INBOUND_ODD_TARGET=max(0,int(C.get('warehouse_inbound_odd_target',0)))
    if str(C.get('odd_gt10_destination','sorting')).lower()=='kho':
        gt10=max(0,int(C.get('warehouse_inbound_odd_gt10_target',0)))
        if INBOUND_TARGET>0:INBOUND_TARGET+=gt10
        if INBOUND_ODD_TARGET>0:INBOUND_ODD_TARGET=max(0,INBOUND_ODD_TARGET-gt10)
apply_gt10_destination()
OUTBOUND_TARGET=max(0,int(C.get('warehouse_outbound_target',0)))
DAY_DURATION_S=max(1.0,float(C.get('cycle_duration_s',28800.0) or 28800.0))
INBOUND_EVEN_INTERVAL_S=max(0.0,float(C.get('inbound_even_interval_s',0.0)))
HOURLY_INBOUND_SCHEDULE=[max(0,int(x)) for x in (C.get('hourly_inbound_schedule') or ())]
HOURLY_OUTBOUND_SCHEDULE=[max(0,int(x)) for x in (C.get('hourly_outbound_schedule') or ())]

def build_hourly_release_times(schedule,window_s=3600.0):
    """Return sorted release timestamps (s) spreading each hour's count evenly across its window."""
    times=[]
    w=max(1e-6,float(window_s))
    for h_idx,raw_cnt in enumerate(schedule or ()):
        cnt=max(0,int(raw_cnt))
        if cnt<=0:continue
        t0=h_idx*w
        step=w/cnt
        for j in range(cnt):
            times.append(t0+j*step)
    return times
tracker=SimulationTracker(C,total_jobs=(0 if CONTINUOUS_MODE else (args.jobs if args.jobs is not None else C['jobs'])),cycle_duration_s=CYCLE_DURATION_S,continuous_mode=CONTINUOUS_MODE)

def _pose_changed(old,new):
    if old is None or len(old)!=len(new):return True
    for k in range(min(3,len(old))):
        if abs(old[k]-new[k])>1e-3:return True
    for k in range(3,len(old)):
        if abs(old[k]-new[k])>2e-3:return True
    return False

# Gazebo's set_pose_vector resolves a pose given by *name* with a scan over every model; with ~2,300 models and
# thousands of poses per second that scan saturates the server loop and the scene freezes. Poses are therefore
# addressed by entity id (looked up once from scene/info); names remain the fallback.
ENTITY_IDS={}
def _load_entity_ids():
    ok,scene=node.request('/world/warehouse/scene/info',Empty(),Empty,Scene,30000)
    if ok:ENTITY_IDS.update({m.name:m.id for m in scene.model})

# A busy Gazebo (6,000+ models) can miss a 1.2 s reply now and then. That used to end the run as "Gazebo window
# closed" although the window was open. Now a missed frame is re-queued and only a sustained outage counts as a
# disconnect (run.sh separately stops the controller when the Gazebo process really exits).
POSE_REPLY_TIMEOUT_MS=3000
GAZEBO_OUTAGE_GRACE_S=30.0
_tx_fail_since=[None]

def _flush_tx(batch):
    if STOP_REQUESTED or not batch or node is None:return
    if not ENTITY_IDS:_load_entity_ids()
    req=Pose_V();sent={}
    for name,xyz in batch.items():
        if not _pose_changed(last_tx_poses.get(name),xyz):continue
        p=req.pose.add();eid=ENTITY_IDS.get(name)
        if eid:p.id=eid
        else:p.name=name
        p.position.x,p.position.y,p.position.z=xyz[:3]
        if xyz[2]<HIDDEN_BELOW:p.position.z=HIDDEN_Z   # hidden pool object: park beyond the camera far clip
        if len(xyz)>=6:   # (x, y, z, roll, pitch, yaw): animated operator parts
            r,pi_,yw=xyz[3],xyz[4],xyz[5];cr,sr,cp,sp,cy_,sy_=math.cos(r/2),math.sin(r/2),math.cos(pi_/2),math.sin(pi_/2),math.cos(yw/2),math.sin(yw/2)
            p.orientation.w=cr*cp*cy_+sr*sp*sy_;p.orientation.x=sr*cp*cy_-cr*sp*sy_
            p.orientation.y=cr*sp*cy_+sr*cp*sy_;p.orientation.z=cr*cp*sy_-sr*sp*cy_
        else:
            yaw=xyz[3] if len(xyz)>3 else 0
            p.orientation.z=math.sin(yaw/2);p.orientation.w=math.cos(yaw/2)
        sent[name]=tuple(xyz)
    if not req.pose:return
    ok,reply=node.request('/world/warehouse/set_pose_vector',req,Pose_V,Boolean,POSE_REPLY_TIMEOUT_MS)
    if ok and reply.data:
        last_tx_poses.update(sent)   # only poses Gazebo accepted count as transmitted
        _tx_fail_since[0]=None
        return
    if ok: raise RuntimeError('Gazebo rejected pose update')
    if STOP_REQUESTED:return
    if not in_engine_loop:   # start-up probing: the caller retries while Gazebo is still loading
        raise RuntimeError('Gazebo pose service unavailable after bounded retries')
    now=time.monotonic()
    if _tx_fail_since[0] is None:_tx_fail_since[0]=now
    if now-_tx_fail_since[0]>GAZEBO_OUTAGE_GRACE_S:
        raise RuntimeError('Gazebo pose service unavailable after bounded retries')
    for name,xyz in sent.items():pending_tx.setdefault(name,xyz)   # resend next frame unless superseded

# Lifts a shuttle may ride on. Listed once: scanning every pose (~6,000 models) per shuttle per tick took ~45% of CPU.
RIDE_LIFTS=tuple(f'in_lift_{k}' for k in range(len(LAYOUT.data['ports']['in'])))+('shuttle_lift_cabin',)

# Pallet names for AGV obstacle checks. `poses` only ever gains keys, so its length identifies its key set.
_PALLET_NAMES=[-1,()]
def floor_pallet_names(changes):
    if _PALLET_NAMES[0]!=len(poses):
        # Initial stock (pallet_out_*) sits in the rack and leaves through the output lifts, never on the forklift
        # floor; with thousands of them the per-step scan dominated the run time.
        _PALLET_NAMES[0]=len(poses);_PALLET_NAMES[1]=tuple(n for n in poses if n.startswith('pallet_') and not n.startswith('pallet_out_'))
    extra=tuple(n for n in changes if n.startswith('pallet_') and n not in poses)
    return _PALLET_NAMES[1]+extra if extra else _PALLET_NAMES[1]

def send(changes,transmit=True,immediate=False):
    global rail_checks
    changes=dict(changes)
    for name,xyz in list(changes.items()):
        if name=='shuttle_lift_cabin':
            changes['shuttle_lift_cw']=(xyz[0]+1.45,xyz[1]+.75,min(17.3,max(.7,17.6-xyz[2])))
        elif name.startswith(('in_lift_','out_lift_')):
            changes[name.replace('_lift_','_counterweight_')]=(xyz[0]+1.45,xyz[1]+.75,min(17.3,max(.7,17.6-xyz[2])))
    for name,xyz in list(changes.items()):
        if not (name.startswith('shuttle_') and name[8:].isdigit()): continue
        old=poses.get(name,xyz)
        dx,dy=xyz[0]-old[0],xyz[1]-old[1]
        if abs(dx)>1e-7 and abs(dy)>1e-7: raise RuntimeError('Shuttle cannot move diagonally across rail grid')
        if abs(dx)>1e-7: wheel_modes[name]='x'
        if abs(dy)>1e-7: wheel_modes[name]='y'
        riding=any(math.dist(xyz[:3],changes.get(lift,poses[lift])[:3])<1e-5 for lift in RIDE_LIFTS if lift in poses)
        if not riding:
            if not LAYOUT.clear(old[:2],xyz[:2]): raise RuntimeError(f'{name} attempted to cross a CAD frame or factory column')
            if min(abs(xyz[2]-level) for level in C['storage_levels'])>1e-5 or not supported(xyz[0],xyz[1],wheel_modes[name]):
                raise RuntimeError(f'{name} left its rail datum/centreline: {xyz}')
        rail_checks+=1
        changes.setdefault(deck_name(name),tuple(xyz[:2])+(xyz[2]+deck_offsets[name],))
        for axis in ['x','y']:
            changes[wheel_name(name,axis)]=tuple(xyz[:2])+(xyz[2]+(0 if axis==wheel_modes[name] else .04),)
    poses.update({n:tuple(v) for n,v in changes.items()})
    if transmit:
        if in_engine_loop and not immediate:
            pending_tx.update({n:tuple(v) for n,v in changes.items()})
        else:
            _flush_tx(changes)
    else:
        last_tx_poses.update({n:tuple(v) for n,v in changes.items()})

def _write_event(record):
    global _EVENTS_FP
    if _EVENTS_FP is None or _EVENTS_FP.closed:
        _EVENTS_FP=(ROOT/'events.jsonl').open('a',buffering=65536)
    _EVENTS_FP.write(json.dumps(record)+'\n')

# status.json is a "latest event" snapshot. Rewriting it on /mnt/d (WSL -> Windows drive, ~1.2 ms/write) on
# every one of ~200 events/s cost ~24% of wall time, so it is refreshed at most once per wall second.
STATUS_INTERVAL_WALL_S=1.0
_last_status_wall=[-1e9]

def _maybe_write_status(record,force=False):
    now=time.monotonic()
    if not force and now-_last_status_wall[0]<STATUS_INTERVAL_WALL_S:return
    _last_status_wall[0]=now
    (ROOT/'status.json').write_text(json.dumps(record,indent=2))
    sys.stdout.flush()   # event lines are buffered; push them to the terminal/controller.log once per second

def event(job,state,**extra):
    global event_count
    record={'job':job,'state':state,'demo_time_s':round(scheduler.time,5),**extra}
    events.append(record);event_count+=1
    tracker.record_event(record)
    if not (args.fast and getattr(args,'step_dt',None)):
        _maybe_write_status(record,force=(state=='ERROR'))
    _write_event(record)
    print(f'Pallet {job+1:02d}: {state}')

route_checks=0

# Concurrent inbound/outbound process dispatcher.
import asyncio

def _sim_step_params():
    """Return (physics_dt, sub_steps_per_frame, render_frame_s) so 40x playback keeps small physics steps."""
    if args.fast:
        dt = float(args.step_dt) if (getattr(args, 'step_dt', None) and args.step_dt > 0) else (1.0 / 30.0)
        return dt, 1, 0.0
    frame = 1.0 / 20.0
    frame_sim = frame * float(C['speed_multiplier'])
    max_sub = max(0.02, float(C.get('sim_substep_s', 0.1)))
    sub_steps = max(1, math.ceil((frame_sim - 1e-9) / max_sub))
    return frame_sim / sub_steps, sub_steps, frame

class Engine:
    def __init__(self):
        self.motions={};self.motion_owners={};self.running=True;self.max_active=0;self.overlap_ticks=0;self.dual_agv_ticks=0;self.multi_shuttle_ticks=0;self.following_ticks=0;self.total_ticks=0
        self._waiters=[];self._waiter_seq=0
        # Active motions in creation order (= the order of their first target in self.motions, which the tick loop
        # used to rebuild every tick).
        self._items={}
    def wake_waiters(self):
        while self._waiters:
            _,_,w_fut=heapq.heappop(self._waiters)
            if not w_fut.done():w_fut.set_result(None)
    async def move(self,targets,speed=2,duration=None,kind=None,transform=None,shape=None,exact=False):
        targets={n:tuple(v) for n,v in targets.items()}
        t_cur=asyncio.current_task()
        req_tag=t_cur.get_name() if t_cur else 'no-task'
        overlap=set(targets)&set(self.motions)
        if overlap:
            owners={n:self.motion_owners.get(n) for n in sorted(overlap)}
            raise RuntimeError(f'Equipment has two owners: {sorted(overlap)} owners={owners} req={req_tag}')
        starts={n:poses[n]+(0,)*(len(v)-len(poses[n])) for n,v in targets.items()}
        kind=kind or ('lift' if any('_lift_' in n for n in targets) else 'shuttle' if any(n.startswith('shuttle_') for n in targets) else 'conveyor')
        speed=min(speed,C['conveyor_speed']) if kind=='conveyor' else speed
        # kind 'carton' (follow_path): the carton belts / spirals run at their own speed, not capped by the pallet conveyor.
        kind='conveyor' if kind=='carton' else kind
        distance=max(math.dist(starts[n][:3],v[:3]) for n,v in targets.items())
        # 7-segment S-curve; a longer imposed duration stretches it in time, which only lowers v/a/jerk.
        profile=None if exact else SCurve(distance,speed,C[kind+'_acceleration'],C[kind+'_jerk'])
        duration=duration if exact else max(duration or 0,profile.duration)   # exact: scripted animation timing
        future=asyncio.get_running_loop().create_future()
        item={'targets':targets,'starts':starts,'elapsed':0.,'duration':duration,'future':future,'transform':transform,'shape':shape or (profile.shape if profile else blend),
              # fast runs interpolate only AGVs, shuttles and lifts (collision / rail checks); fixed per motion
              'interp':any(n.startswith(('agv_','shuttle_','in_lift_','out_lift_','shuttle_lift')) for n in targets)}
        for n in targets:
            self.motions[n]=item
            self.motion_owners[n]=req_tag
        self._items[id(item)]=item
        await future
    async def run(self):
        # speed_multiplier k is a global time scale: sub-stepping keeps physics/collision dt <= sim_substep_s
        # while flushing poses to Gazebo at 20 FPS so 40x stays accurate without leaping past collisions.
        global in_engine_loop
        in_engine_loop=True
        base_dt,sub_steps,frame=_sim_step_params()
        exact_fast=bool(args.fast and getattr(args,'step_dt',None) and args.step_dt>0)
        next_frame_wall=time.perf_counter()+frame
        try:
            while self.running and not STOP_REQUESTED:
                self.total_ticks+=1
                for task in background_tasks:
                    if task.done() and not task.cancelled() and task.exception() is not None:raise task.exception()
                if self.total_ticks%200==0 and background_tasks:
                    background_tasks[:]=[t for t in background_tasks if not t.done()]
                items=list(self._items.values()) if self._items else []
                dt=base_dt
                if exact_fast and not items and self._waiters:
                    dt=max(base_dt,self._waiters[0][0]-scheduler.time)
                scheduler.time+=dt
                while self._waiters and self._waiters[0][0]<=scheduler.time+1e-6:
                    _,_,w_fut=heapq.heappop(self._waiters)
                    if not w_fut.done():w_fut.set_result(None)
                changes={};finished=[]
                for m in items:
                    m['elapsed']+=dt;t=min(1,m['elapsed']/m['duration'])
                    if t>=1:
                        finished.append(m)
                    elif args.fast and not m['interp']:
                        continue
                    q=m['shape'](t)
                    changes.update(m['transform'](q) if m['transform'] else {n:tuple(a+(b-a)*q for a,b in zip(m['starts'][n],v)) for n,v in m['targets'].items()})
                active_agvs=[i for i in range(len(PARKS)) if f'agv_{i}' in changes]
                if len(active_agvs)>=2:
                    for idx_a in range(len(active_agvs)):
                        ia=active_agvs[idx_a]
                        for idx_b in range(idx_a+1,len(active_agvs)):
                            ib=active_agvs[idx_b]
                            a,b=changes[f'agv_{ia}'],changes[f'agv_{ib}']
                            da=a[0]-poses[f'agv_{ia}'][0];db=b[0]-poses[f'agv_{ib}'][0]
                            if abs(a[1]-b[1])<.1 and da*db>1e-10:
                                self.following_ticks+=1
                                break
                    self.dual_agv_ticks+=1
                if active_agvs:
                    prospective=ChainMap(changes,poses)   # overlay instead of copying ~6,000 poses every tick
                    pallet_names=floor_pallet_names(changes)
                    for i in active_agvs:
                        global route_checks
                        payload=agv_load[i];check_pose(i,changes[f'agv_{i}'],prospective,payload,pickups[i],pallet_names=pallet_names);route_checks+=1
                if sum(n.startswith('shuttle_') and n[8:].isdigit() for n in changes)>1:self.multi_shuttle_ticks+=1
                if changes:send(changes,transmit=not args.fast)
                self.max_active=max(self.max_active,len(self._items))   # distinct active motions (finished ones leave below)
                if inbound_active and outbound_active and changes:self.overlap_ticks+=1
                for m in finished:
                    self._items.pop(id(m),None)
                    for n in m['targets']:
                        del self.motions[n]
                        self.motion_owners.pop(n,None)
                    if not m['future'].done():m['future'].set_result(None)
                stall_limit=max(20000.0,CYCLE_DURATION_S+1000.0) if CYCLE_DURATION_S>0 else 20000.0
                if not CONTINUOUS_MODE and scheduler.time>stall_limit:raise RuntimeError('Dispatch stalled')
                if args.fast:
                    await asyncio.sleep(0)
                elif self.total_ticks%sub_steps==0:
                    if pending_tx and not STOP_REQUESTED:
                        tx_batch=dict(pending_tx);pending_tx.clear()
                        try:
                            _flush_tx(tx_batch)
                        except RuntimeError as exc:
                            if 'Gazebo pose service unavailable' in str(exc) or STOP_REQUESTED:
                                self.disconnect_reason='Cửa sổ Gazebo đã đóng (ngắt kết nối Gazebo)'
                                self.running=False
                                break
                            raise
                    now_wall=time.perf_counter()
                    sleep_dur=next_frame_wall-now_wall
                    if sleep_dur>0.001:
                        await asyncio.sleep(sleep_dur)
                        next_frame_wall+=frame
                    else:
                        next_frame_wall=max(next_frame_wall+frame,now_wall-frame)
                        await asyncio.sleep(0)
                else:
                    await asyncio.sleep(0)
        finally:
            in_engine_loop=False
            self.wake_waiters()
    def release_waiters_at(self,whens):
        """Wake now every task waiting on engine.until(w) for w in whens (used to end daytime charges at shift end)."""
        keep=[]
        for item in self._waiters:
            if any(abs(item[0]-w)<1e-6 for w in whens):
                if not item[2].done():item[2].set_result(None)
            else:keep.append(item)
        if len(keep)!=len(self._waiters):
            heapq.heapify(keep);self._waiters[:]=keep
    async def until(self,when):
        if not self.running or STOP_REQUESTED or scheduler.time+1e-6>=when:return
        fut=asyncio.get_running_loop().create_future()
        self._waiter_seq+=1
        heapq.heappush(self._waiters,(when,self._waiter_seq,fut))
        await fut

N_FORKLIFTS=len(PARKS)
background_tasks=[]
engine=Engine();agv_load=[None]*N_FORKLIFTS;pickups=[None]*N_FORKLIFTS
dock_flow=DockFlow(C,engine,send,poses,args.fast,lambda state,**kw:loose_event(state,**kw))
dock_flow.clock=lambda:scheduler.time
reservations={}
# One pallet per inbound pickup bay: an arrival waits until the AGV has carried the previous load away.
pickup_bays=[asyncio.Semaphore(1) for _ in INBOUND_PICKUP_SLOTS]
pickup_maneuver_lock=asyncio.Lock()
in_ports=[asyncio.Lock() for _ in range(2)];out_ports=[asyncio.Lock() for _ in range(2)]
in_port_waiting=[0,0]
# Level buffer of an inbound port: one per (port, level), `inbound_buffer_slots` pallets each.
_IN_BUFFER_SLOTS={}
def _in_level_buffer(port,level):
    if (port,level) not in _IN_BUFFER_SLOTS:
        _IN_BUFFER_SLOTS[(port,level)]=asyncio.Semaphore(max(1,int(C.get('inbound_buffer_slots',1))))
    return _IN_BUFFER_SLOTS[(port,level)]
def _pick_inbound_port(preferred):
    p0=preferred%2;p1=1-p0
    if not in_ports[p0].locked() and in_port_waiting[p0]==0:return p0
    if not in_ports[p1].locked() and in_port_waiting[p1]==0:return p1
    if in_port_waiting[p1]<in_port_waiting[p0]:return p1
    if in_ports[p0].locked() and not in_ports[p1].locked():return p1
    return p0
out_buffers={(w,lvl):asyncio.Lock() for w in range(2) for lvl in range(9)}
# 2-slot outfeed roller buffer per floor & branch: corner (near lift) -> gate (near Z05).
out_corner_locks={(w,fl):asyncio.Lock() for w in range(2) for fl in range(4)}
out_gate_locks={(w,fl):asyncio.Lock() for w in range(2) for fl in range(4)}
out_floor_gates=out_gate_locks
shuttles=[asyncio.Lock() for _ in range(9)]
in_queue=asyncio.Queue();stored=asyncio.Queue();out_queue=asyncio.Queue()
inbound_active=0;outbound_active=0
completed=0;stored_count=0;max_pending=0;shuttle_route_log=[] if args.fast else deque(maxlen=2000)

async def drive_async(i,target,height=.02,payload=None,pickup=None):
    start=poses[f'agv_{i}'];target=tuple(start[k] if v is None else v for k,v in enumerate(target))
    target=target[:3]+(start[3]+wrap(target[3]-start[3]),)
    def base(q):return tuple(a+(b-a)*q for a,b in zip(start,target))
    agv_load[i]=payload;pickups[i]=pickup
    travel=SCurve(math.dist(start[:3],target[:3]),C['agv_speed'],C['agv_acceleration'],C['agv_jerk'])
    turn=SCurve(abs(target[3]-start[3]),C['agv_angular_speed'],C['agv_angular_acceleration'],C['agv_angular_jerk'])
    end_parts=assembly(i,target,height,payload)
    part_distance=max(math.dist(poses[n][:3],v[:3]) for n,v in end_parts.items())
    swing=SCurve(part_distance,C['agv_speed'],C['agv_acceleration'],C['agv_jerk'])
    # The slowest of travel / in-place turn / fork-and-load sweep governs the shape of the whole leg.
    governing=max([travel,turn,swing],key=lambda p:p.duration)
    duration=governing.duration;shape=governing.shape
    while True:
        now=scheduler.time;plan=Plan(start,target,now,duration,payload is not None,shape)
        compatible_all=True
        for peer_id in range(N_FORKLIFTS):
            if peer_id==i:
                continue
            peer=reservations.get(peer_id,Plan(poses[f'agv_{peer_id}'],poses[f'agv_{peer_id}'],now,.05,agv_load[peer_id] is not None))
            if not compatible(plan,peer,now,C['agv_following_gap_m']):
                compatible_all=False
                break
        if compatible_all:
            break
        # Once the run is stopping engine.until returns at once without yielding: leave instead of spinning forever.
        if STOP_REQUESTED or not engine.running:raise asyncio.CancelledError()
        await engine.until(scheduler.time+.1)
    reservations[i]=plan
    t_leg0=scheduler.time;start_xy=start[:2]
    try:
        await engine.move(end_parts,C['agv_speed'],duration=duration,kind='agv',transform=lambda q:assembly(i,base(q),height,payload),shape=shape)
    finally:
        reservations.pop(i,None)
        end_xy=poses[f'agv_{i}'][:2]
        tracker.record_agv_leg(f'agv_{i}',math.dist(start_xy,end_xy),payload is not None,max(0.0,scheduler.time-t_leg0))

async def settled(job,lift,target):
    start=scheduler.time
    event(job,'LIFT_SETTLING',lift=lift,target_z=target)
    await engine.until(start+C['lift_settle_s'])
    if abs(poses[lift][2]-target)>1e-6:raise RuntimeError('Lift is not aligned for conveyor transfer')
    event(job,'LIFT_READY',lift=lift,target_z=target,settle_elapsed_s=round(scheduler.time-start,5),velocity_m_s=0)

async def follow_async(job,i,route,height=.02,payload=None,pickup=None):
    for target,state in route:
        event(job,state,agv=i+1)
        await drive_async(i,target,height,payload,pickup)

def wheel_heights(s,axis):
    # The wheel set of the active travel axis is lowered onto its rail; the other set is raised 40 mm.
    x,y,z=poses[s][:3]
    return {wheel_name(s,w):(x,y,z+(0 if w==axis else .04)) for w in ['x','y']}

async def wheel_switch(s,axis):
    """4-way direction change at standstill: swap the lowered wheel set over shuttle_turn_s."""
    for n,v in wheel_heights(s,wheel_modes[s]).items():poses.setdefault(n,v)
    t0=scheduler.time
    try:
        await engine.move(wheel_heights(s,axis),kind='shuttle',duration=C['shuttle_turn_s'])
        wheel_modes[s]=axis
    finally:
        t1=scheduler.time
        tracker.record_shuttle_turn(s,max(0.0,t1-t0),t_start=t0,t_end=t1)

async def shuttle_async(s,end,z,pallet=None,extra_loads=None,speed=None):
    if STOP_REQUESTED:return
    route=LAYOUT.path(poses[s][:2],end)
    try:
        for a,b in zip(route,route[1:]):
            if STOP_REQUESTED:return
            axis='x' if abs(b[0]-a[0])>1e-7 else 'y'
            if axis!=wheel_modes[s]:await wheel_switch(s,axis)
            targets={s:tuple(b)+(z,)}
            if pallet:
                pz=z+max(0,deck_offsets[s])
                targets[pallet]=(b[0],b[1],pz,0)
                if extra_loads:
                    for c_name,dx,dy,dz in extra_loads:
                        targets[c_name]=(b[0]+dx,b[1]+dy,pz+dz,0)
            start_xy=poses[s][:2];t_leg0=scheduler.time
            try:
                await engine.move(targets,speed or C['shuttle_speed'])
            finally:
                t_leg1=scheduler.time
                tracker.record_shuttle_leg(s,math.dist(start_xy,poses[s][:2]),max(0.0,t_leg1-t_leg0),t_start=t_leg0,t_end=t_leg1)
        shuttle_route_log.append({'shuttle':s,'path':route})
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        tracker.record_shuttle_fault(s,str(exc))
        raise

async def deck_async(s,p,height,extra_loads=None):
    # Fine positioning over the slot/buffer, then raise or lower the deck with the pallet.
    if STOP_REQUESTED:return
    t0=scheduler.time
    try:
        await engine.until(scheduler.time+C['shuttle_positioning_s'])
        deck_offsets[s]=height;x,y,z=poses[s][:3]
        pz=z+max(0,height)
        targets={s:(x,y,z),deck_name(s):(x,y,z+height),p:(x,y,pz,0)}
        if extra_loads:
            for c_name,dx,dy,dz in extra_loads:
                targets[c_name]=(x+dx,y+dy,pz+dz,0)
        await engine.move(targets,duration=C['shuttle_lift_s'])
    finally:
        t1=scheduler.time
        tracker.record_shuttle_busy(s,max(0.0,t1-t0),t_start=t0,t_end=t1)

async def arrivals(total):
    # In continuous mode every Dock worker pre-stages 18 cartons continuously and takes any free Floor-1 slot.
    if total is None:
        cont_lock=asyncio.Lock()
        cont_job_seq=0
        cont_even_seq=0
        in_release_times=build_hourly_release_times(HOURLY_INBOUND_SCHEDULE) if HOURLY_INBOUND_SCHEDULE else None
        max_days=max(1,int(round(CYCLE_DURATION_S/DAY_DURATION_S))) if CYCLE_DURATION_S>0 else None
        def _cur_day():
            d_idx=int(scheduler.time//DAY_DURATION_S)
            return min(max_days-1,d_idx) if max_days is not None else d_idx
        def _even_limit_now():
            if INBOUND_TARGET>0:
                return (_cur_day()+1)*INBOUND_TARGET
            return len(in_release_times) if in_release_times is not None else None
        def _odd_limit_now():
            if INBOUND_ODD_TARGET>0:
                return (_cur_day()+1)*INBOUND_ODD_TARGET
            return None
        even_total_limit=(max_days*INBOUND_TARGET if (INBOUND_TARGET>0 and max_days is not None) else (len(in_release_times) if in_release_times is not None else None))
        even_buf=max(1,len(INBOUND_PICKUP_SLOTS))
        if in_release_times is not None:
            even_released=0
        else:
            even_released=(min(even_total_limit,even_buf) if even_total_limit is not None else even_buf) if INBOUND_EVEN_INTERVAL_S>0 else even_total_limit
        even_claimed=0
        odd_claimed=0
        def _reserve_even():
            nonlocal even_claimed
            even_claimed+=1
        def _reserve_odd():
            nonlocal odd_claimed
            odd_claimed+=1
        def _can_even():
            if (FREE_EVEN_PALLETS.empty() and not EXTEND_PALLET_POOL) or stored.qsize()>=MAX_STORED_INFLIGHT:
                return False
            if even_released is not None and even_claimed>=even_released:
                return False
            lim=_even_limit_now()
            if lim is not None and even_claimed>=lim:
                return False
            return True
        def _can_odd():
            lim=_odd_limit_now()
            if lim is not None and odd_claimed>=lim:
                return False
            return True
        async def _pace_even_inbound():
            nonlocal even_released
            if in_release_times is not None:
                lim=even_total_limit if even_total_limit is not None else len(in_release_times)
                for idx,t_rel in enumerate(in_release_times[:lim]):
                    if t_rel>scheduler.time:
                        await engine.until(t_rel)
                    if STOP_REQUESTED:break
                    even_released=idx+1
                    await SLOT_COORD.notify()
                return
            k=0
            while not STOP_REQUESTED and (even_total_limit is None or (even_buf+k)<=even_total_limit):
                if k>0:
                    await engine.until(k*INBOUND_EVEN_INTERVAL_S)
                if STOP_REQUESTED:break
                nxt=even_buf+k
                even_released=min(even_total_limit,nxt) if even_total_limit is not None else nxt
                k+=1
                await SLOT_COORD.notify()
        async def _pace_daily_boundaries():
            if INBOUND_TARGET<=0 and INBOUND_ODD_TARGET<=0:
                return
            d_next=1
            while not STOP_REQUESTED and (max_days is None or d_next<max_days):
                await engine.until(d_next*DAY_DURATION_S)
                if STOP_REQUESTED:break
                d_next+=1
                await SLOT_COORD.notify()
        even_pacer=asyncio.create_task(_pace_even_inbound()) if (in_release_times is not None or INBOUND_EVEN_INTERVAL_S>0) else None
        day_pacer=asyncio.create_task(_pace_daily_boundaries()) if (max_days is None or max_days>1) else None
        async def dock_pallet(dock_i,batch_k,desired_kind,next_desired_kind,count,next_count=None,odd_type=None,on_unloaded=None):
            """Build one pallet of `count` cartons at dock_i and deliver it to a buffer of its type.
            With truck_mode the type is fixed by the truck plan (known before unloading): the dock waits for a
            free buffer of that type instead of switching the pallet to the other flow."""
            nonlocal cont_job_seq,cont_even_seq
            global odd_pallet_seq,max_pending
            claimed_meta={'kind':None,'job_id':None,'slot_idx':None,'p_model':None,'cartons':None,'handed':False}
            async def claim_slot_fn(di,dock_id,k,n_cartons,prefer=desired_kind):
                nonlocal cont_job_seq,cont_even_seq
                global odd_pallet_seq,max_pending
                res=await SLOT_COORD.claim_next(
                    _can_even,
                    _can_odd,
                    on_even_claim=_reserve_even,
                    on_odd_claim=_reserve_odd,
                    dock_x=dock_flow.docks[di]['x'],
                    prefer_flow=prefer,
                    strict=TRUCK_MODE,
                )
                if res is None or STOP_REQUESTED:
                    return None
                flow,slot_idx=res
                async with cont_lock:
                    job_id=cont_job_seq;cont_job_seq+=1
                    if flow=='even':
                        even_idx=cont_even_seq;cont_even_seq+=1
                    else:
                        odd_idx=odd_pallet_seq;odd_pallet_seq+=1
                event(job_id,'INBOUND_ARRIVAL',dock=dock_id)
                if flow=='even':
                    p_model=_take_even_pallet_model()
                    JOB_PALLET_MODEL[job_id]=p_model
                    JOB_BAY_IDX[job_id]=slot_idx
                    BAY_JOB[slot_idx]=job_id
                    JOB_EVEN_SEQ[job_id]=even_idx
                    claimed_meta.update({'kind':'even','job_id':job_id,'slot_idx':slot_idx,'p_model':p_model,'handed':False})
                    bay_pos=INBOUND_PICKUP_SLOTS[slot_idx]
                    async def receive_even(_i,cartons,job_id=job_id,p_model=p_model,bay_pos=bay_pos):
                        global max_pending
                        send({n:poses[n][:2]+(-5,0) for n in cartons},transmit=not args.fast)
                        send({p_model:bay_pos},transmit=not args.fast)
                        claimed_meta['handed']=True
                        await SLOT_COORD.mark_staged(JOB_BAY_IDX.get(job_id,claimed_meta['slot_idx']))
                        event(job_id,'PICKUP_BAY_LOADED')
                        JOB_IN_QUEUE_T[job_id]=scheduler.time
                        await in_queue.put(job_id)
                        max_pending=max(max_pending,in_queue.qsize())
                    return ('even',bay_pos,None,receive_even)
                reserved_cartons=_alloc_loose_cartons(n_cartons)
                spot=LOOSE_SPOTS[slot_idx];stack=LG.stack_positions(spot,n_cartons,total_height=ODD_PALLET_HEIGHT_M)
                claimed_meta.update({'kind':'odd','job_id':job_id,'slot_idx':slot_idx,'cartons':reserved_cartons,'handed':False})
                async def receive_odd(_i,cartons,job_id=job_id,odd_idx=odd_idx,s=slot_idx,spot=spot,stack=stack,names=reserved_cartons):
                    send({n:poses[n][:2]+(-5,0) for n in cartons},transmit=not args.fast)
                    send({n:p+(spot[2],) for n,p in zip(names,stack)},transmit=not args.fast)
                    send({f'loose_pallet_{s}':spot[:2]+(0,0)},transmit=not args.fast)
                    claimed_meta['handed']=True
                    loose_event('LOOSE_PALLET_ON_SPOT',pallet=odd_idx,spot=s,odd_type=odd_type,cartons=len(names))
                    if odd_type:tracker.record_odd_pallet(odd_type,len(names))
                    await LOOSE_POOL.add(s,odd_idx,job_id,list(zip(names,stack)))
                return ('odd',spot,SpotHold(LOOSE_SPOT_FREE[slot_idx]),receive_odd)
            try:
                await dock_flow.prestage_and_deliver(dock_i,batch_k,count,claim_slot_fn,desired_kind=desired_kind,
                                                     next_desired_kind=next_desired_kind,next_count=next_count,on_unloaded=on_unloaded)
            except asyncio.CancelledError:
                raise
            except BaseException:
                if claimed_meta['kind']=='even' and not claimed_meta['handed']:
                    JOB_PALLET_MODEL.pop(claimed_meta['job_id'],None)
                    JOB_BAY_IDX.pop(claimed_meta['job_id'],None)
                    JOB_EVEN_SEQ.pop(claimed_meta['job_id'],None)
                    if claimed_meta['p_model'] is not None:
                        FREE_EVEN_PALLETS.put_nowait(claimed_meta['p_model'])
                    await SLOT_COORD.release_pickup(claimed_meta['slot_idx'])
                elif claimed_meta['kind']=='odd' and not claimed_meta['handed']:
                    for c_name in (claimed_meta.get('cartons') or ()):
                        FREE_CARTONS.put_nowait(c_name)
                    await SLOT_COORD.release_loose(claimed_meta['slot_idx'])
                raise
        async def dock_worker_loop(dock_i):
            """Legacy mode (truck_mode false): every dock builds 30-carton pallets non-stop, 60% odd / 40% even."""
            batch_k=0
            while not STOP_REQUESTED:
                desired_kind='even' if ((dock_i*2+batch_k)%5) in (0,2) else 'odd'
                next_desired_kind='even' if ((dock_i*2+batch_k+1)%5) in (0,2) else 'odd'
                await dock_pallet(dock_i,batch_k,desired_kind,next_desired_kind,LOOSE_PER)
                batch_k+=1
        # ---- truck_mode: trucks of the daily plan (truck_plan.py) arrive on schedule and queue for a free dock.
        truck_queue=asyncio.Queue()
        async def truck_arrivals():
            day=0;next_id=0
            while not STOP_REQUESTED and (max_days is None or day<max_days):
                plan=TP.build_day_plan(C,day,first_truck_id=next_id);next_id+=len(plan)
                for tr in plan:
                    if tr['arrival_s']>scheduler.time:await engine.until(tr['arrival_s'])
                    if STOP_REQUESTED:return
                    tracker.record_truck_arrival(tr,scheduler.time)
                    loose_event('TRUCK_ARRIVAL',truck=tr['truck_id']+1,day=day+1,pallets=len(tr['pallets']),cartons=tr['cartons'])
                    truck_queue.put_nowait(tr)
                day+=1
        def _show_truck(dock_i,visible):
            # The 3D truck at a door is shown only while a truck of the plan is docked there.
            x,y,z,yaw=truck_scene.truck_pose(dock_flow.docks[dock_i])
            send({f'truck_dock_{dock_i}':(x,y,z if visible else -50.0,yaw)},transmit=not args.fast)
        if TRUCK_MODE:
            for _di in range(len(dock_flow.docks)):_show_truck(_di,False)
        async def truck_dock_loop(dock_i):
            batch_k=0;dock_id=dock_flow.docks[dock_i]['id']
            while not STOP_REQUESTED:
                tr=await truck_queue.get()
                tid=tr['truck_id']
                tracker.record_truck_docked(tid,dock_id,scheduler.time)
                loose_event('TRUCK_DOCKED',truck=tid+1,dock=dock_id)
                _show_truck(dock_i,True)
                await dock_flow.acquire_primary(dock_i)   # shared dock crew: wait for a free worker
                # Odd pallets with > 10 cartons/SKU go to the automated-warehouse buffer like even pallets (pallet scan,
                # SKU entry, wrapping) when odd_gt10_destination is "kho" (decision 2026-11-29); otherwise to sorting.
                gt10_kho=str(C.get('odd_gt10_destination','sorting')).lower()=='kho'
                pals=[dict(p,kind='even') if (gt10_kho and p.get('odd_type')=='gt10') else p for p in tr['pallets']]
                for p_idx,pal in enumerate(pals):
                    nxt=pals[p_idx+1] if p_idx+1<len(pals) else None
                    def _unloaded(last=nxt is None,tid=tid):
                        if not last:return
                        # Truck released: its last carton is off the truck, the dock can take the next truck.
                        tracker.record_truck_departure(tid,scheduler.time)
                        loose_event('TRUCK_DEPARTED',truck=tid+1,dock=dock_id)
                        _show_truck(dock_i,False)
                    await dock_pallet(dock_i,batch_k,pal['kind'],nxt['kind'] if nxt else None,pal['cartons'],
                                      next_count=nxt['cartons'] if nxt else None,odd_type=pal['odd_type'],on_unloaded=_unloaded)
                    batch_k+=1
                await dock_flow.release_truck_crew(dock_i)   # crew members go back to the shared pool
        n_docks=len(dock_flow.docks) if getattr(dock_flow,'docks',None) else 0
        try:
            if n_docks>0 and TRUCK_MODE:
                await asyncio.gather(truck_arrivals(),*(truck_dock_loop(i) for i in range(n_docks)))
            elif n_docks>0:
                await asyncio.gather(*(dock_worker_loop(i) for i in range(n_docks)))
            else:
                while not STOP_REQUESTED:await asyncio.sleep(0.1)
        finally:
            if even_pacer is not None and not even_pacer.done():
                even_pacer.cancel()
            if day_pacer is not None and not day_pacer.done():
                day_pacer.cancel()
            if hasattr(dock_flow,'stop_all_bg'):
                dock_flow.stop_all_bg()
        return
    # Finite runs keep their configured cadence; a pallet is only placed once its pickup bay is empty.
    async def place(job):
        global max_pending
        flow=inbound_classification(job)
        if flow=='odd' and LOOSE_SPOTS:
            if pickup_bays:await pickup_bays[job%len(pickup_bays)].acquire()
            global odd_pallet_seq
            odd_idx=odd_pallet_seq;odd_pallet_seq+=1
            s=odd_idx%len(LOOSE_SPOTS);spot=LOOSE_SPOTS[s]
            stack=LG.stack_positions(spot,LOOSE_PER,total_height=ODD_PALLET_HEIGHT_M)
            async def receive_odd(dock_i,cartons):
                names=[await FREE_CARTONS.get() for _ in range(LOOSE_PER)]
                send({n:poses[n][:2]+(-5,0) for n in cartons},transmit=not args.fast)
                send({n:p+(spot[2],) for n,p in zip(names,stack)},transmit=not args.fast)
                send({f'loose_pallet_{s}':spot[:2]+(0,0)},transmit=not args.fast)
                loose_event('LOOSE_PALLET_ON_SPOT',pallet=odd_idx,spot=s)
                await LOOSE_POOL.add(s,odd_idx,job,list(zip(names,stack)))
            try:
                # The spot stays occupied from the pallet's arrival until its last carton is unpacked.
                await dock_flow.prepare('odd',job,spot,list(range(LOOSE_PER)),receive_odd,acquire_target=SpotHold(LOOSE_SPOT_FREE[s]))
            finally:
                if pickup_bays:pickup_bays[job%len(pickup_bays)].release()
            return
        use_pool=CONTINUOUS_MODE or job>=C['jobs']
        p_model=await FREE_EVEN_PALLETS.get() if use_pool else f'pallet_{job}'
        JOB_PALLET_MODEL[job]=p_model
        bay_acquired=False;handed=False
        async def receive(i,cartons):
            nonlocal handed
            send({n:poses[n][:2]+(-5,0) for n in cartons},transmit=not args.fast)
            send({p_model:inbound_pickup_position(job)},transmit=not args.fast)
            event(job,'PICKUP_BAY_LOADED');handed=True;JOB_IN_QUEUE_T[job]=scheduler.time;await in_queue.put(job)
        try:
            if pickup_bays:
                await pickup_bays[job%len(pickup_bays)].acquire()
                bay_acquired=True
            await dock_flow.prepare('even',job,inbound_pickup_position(job),list(range(LOOSE_PER or 30)),receive)
        except BaseException:
            if not handed and use_pool:
                JOB_PALLET_MODEL.pop(job,None)
                FREE_EVEN_PALLETS.put_nowait(p_model)
            if bay_acquired:
                pickup_bays[job%len(pickup_bays)].release()
            raise
        max_pending=max(max_pending,in_queue.qsize())
    placements=[]
    job=0
    while not STOP_REQUESTED and (total is None or job<total):
        await engine.until(job*C['inbound_interval_s'])
        if STOP_REQUESTED:break
        docks=truck_scene.selected_docks({**C,'truck_count_visible':C.get('dock_active_count',4)})
        event(job,'INBOUND_ARRIVAL',dock=docks[job%len(docks)]['id'] if docks else None)
        placements.append(asyncio.create_task(place(job)))
        if total is None and len(placements)>200:
            placements[:]=[t for t in placements if not t.done()]
        job+=1
    if total is not None:
        await asyncio.gather(*placements)
        for _ in range(N_FORKLIFTS):await in_queue.put(None)
    elif placements:
        await asyncio.gather(*placements,return_exceptions=True)

WAREHOUSE_CELLS = [{} for _ in range(9)]


def _lane_fronts(back):
    """Front cells the forklift chassis passes through to reach the back cell `back`: the front cell of its column and
    those of the neighbour columns (chassis 1.3 m + clearance, agv_motion.check_pose, vs a 1.05 m cell pitch)."""
    f=BAY_FRONT_OF[back];fronts=sorted(set(BAY_FRONT_OF.values()))
    k=fronts.index(f)
    return fronts[max(0,k-1):k+2]

async def _reachable_bay(job,bay,p):
    """2-deep palletising cells (CAD 5.2 1): the forklift picks a front cell directly and a back cell when the front
    cells on its way are empty (_lane_fronts); those stay closed to the dock crew until the forklift is out
    (released with SLOT_COORD.release_fronts). The even pallets of the area are interchangeable for the forklift
    (level and cell follow the job): when the job's own pallet cannot be reached, the forklift takes another waiting
    pallet it can reach and that pallet's job keeps this one. Returns (bay, pallet, held front cells)."""
    async def take(b):
        if b not in BAY_FRONT_OF:return []
        return await SLOT_COORD.hold_fronts(_lane_fronts(b))
    while not STOP_REQUESTED:
        held=await take(bay)
        if held is not None:return bay,p,held
        for b,other in sorted(BAY_JOB.items(),key=lambda e:e[0] in BAY_FRONT_OF):
            if other==job or b not in SLOT_COORD.staged or JOB_BAY_IDX.get(other)!=b:continue
            other_p=JOB_PALLET_MODEL.get(other)
            if other_p is None:continue
            held=await take(b)
            if held is None:continue
            JOB_BAY_IDX[other]=bay;JOB_PALLET_MODEL[other]=p
            BAY_JOB[bay]=other;BAY_JOB[b]=job
            return b,other_p,held
        await engine.until(scheduler.time+.5)
    return bay,p,[]

async def reserve_warehouse_cell(level, sequence, pallet):
    """Reserve a reachable rack cell before sending the pallet to the lift."""
    if not LAYOUT.cad52:
        return LAYOUT.job_slots[sequence % len(LAYOUT.job_slots)]
    occupied = WAREHOUSE_CELLS[level]
    count = len(INITIAL_STOCK_SLOTS)
    while not STOP_REQUESTED:
        for offset in range(count):
            sid = INITIAL_STOCK_SLOTS[(sequence + offset) % count]
            if sid not in occupied:
                occupied[sid] = pallet
                return sid
        await engine.until(scheduler.time + 5.)
    raise asyncio.CancelledError()


def release_warehouse_cell(level, sid, pallet):
    occupied = WAREHOUSE_CELLS[level]
    if occupied.get(sid) == pallet:
        del occupied[sid]


async def _run_inbound_job(lane,job,parked):
    """Run one inbound pallet cycle in its own frame so background closures never alias later jobs."""
    global stored_count
    t_in_q=JOB_IN_QUEUE_T.pop(job,None)
    if t_in_q is not None:
        tracker.record_stage_wait('pickup_to_agv',max(0.0,scheduler.time-t_in_q))
    p=JOB_PALLET_MODEL.pop(job,f'pallet_{job}');bay_idx=JOB_BAY_IDX.pop(job,(job%len(INBOUND_PICKUP_SLOTS)) if INBOUND_PICKUP_SLOTS else 0);even_seq=JOB_EVEN_SEQ.pop(job,None)
    level=(even_seq%9) if even_seq is not None else (job%9);z=C['storage_levels'][level];s=f'shuttle_{level}'
    pick_xy=INBOUND_PICKUP_SLOTS[bay_idx] if INBOUND_PICKUP_SLOTS else inbound_pickup_position(job)
    port_idx=_pick_inbound_port(even_seq if even_seq is not None else job)
    inp=LAYOUT.data['ports']['in'][port_idx];ix,iy=inp['lift'];bx,by=inp['buffer'];il=f'in_lift_{port_idx}'
    agv_span=(min(PARKS[lane][0],pick_xy[0])-1.5,
              max(PARKS[lane][0], pick_xy[0], *(port['drop'][0] for port in LAYOUT.data['ports']['in']))+1.5)
    t_tw0=scheduler.time
    traffic_held=False
    pm_held=False
    downstream_started=False
    fo_cross=None   # booking of the finished-trolley AGV lane while the forks are in the pickup bay (3D view)
    level_buf=None;buf_held=False
    slot_seq=even_seq if even_seq is not None else ((job//2) if CONTINUOUS_MODE else job)
    held_fronts=[]   # front cells kept empty while the forks are in a back cell
    if CONTINUOUS_MODE and BAY_FRONT_OF:
        bay_idx,p,held_fronts=await _reachable_bay(job,bay_idx,p)
        pick_xy=INBOUND_PICKUP_SLOTS[bay_idx]
    sid=await reserve_warehouse_cell(level,slot_seq,p)
    try:
        traffic=dock_flow.gate.agv(agv_span);await traffic.__aenter__()
        traffic_held=True
        await pickup_maneuver_lock.acquire()
        pm_held=True
        fg_wait=max(0.0,scheduler.time-t_tw0)
        tracker.record_agv_leg(f'agv_{lane}',0.0,False,0.0,wait_s=fg_wait)
        pick_loc=f"Ô Pickup {bay_idx+1} ({pick_xy[0]:.2f}, {pick_xy[1]:.2f})"
        drop_loc=f"Cửa nhập Kho 01 - Cổng {port_idx+1} ({ix:.2f}, {inp['drop'][1]:.2f})"
        tracker.start_agv_task(f'agv_{lane}',f'DK-AGV-{job+1:04d}','Khu Dock -> Kho 01','Chở pallet chẵn từ ô Pickup vào cửa nhập Kho 01',scheduler.time,pallet_or_item=p,dock_id=tracker.job_dock_map.get(job),pick_location=pick_loc,drop_location=drop_loc)
        if fg_wait>0.0 and f'agv_{lane}' in tracker._active_agv_tasks:
            tracker._active_agv_tasks[f'agv_{lane}']['wait_s']=round(tracker._active_agv_tasks[f'agv_{lane}'].get('wait_s',0.0)+fg_wait,3)
        route=route_to_pickup(lane,job,pick_xy)
        if not parked:
            cur_x=poses.get(f'agv_{lane}',(PARKS[lane][0],0))[0]
            yaw_pick=0.0 if pick_xy[0]>=cur_x else math.pi
            route=[((None,None,0,yaw_pick),'TURN_TOWARDS_PICKUP')]+route[PICKUP_LEGS_FROM_LANE:]
        # 3D view, CAD 5.2 1: the pickup bays lie just north of the finished-trolley AGV lane. The forks-in leg,
        # the pick and the reverse onto LOAD_Y book the lane at the bay column (FinishedOutbound.forklift_crossing).
        fo_flow=globals().get('FINISHED_OUTBOUND')
        if fo_flow is not None and route:
            await follow_async(job,lane,route[:-1],pickup=p)
            y_in=pick_xy[1]-OFFSET
            fo_cross=fo_flow.forklift_crossing(lane,pick_xy[0],abs(y_in-poses[f'agv_{lane}'][1]),abs(LOAD_Y-y_in),2.)
            await fo_cross.__aenter__()
            await follow_async(job,lane,route[-1:],pickup=p)
        else:
            await follow_async(job,lane,route,pickup=p)
        await engine.move(assembly(lane,poses[f'agv_{lane}'],.2,p),.4)
        event(job,'AGV_CARRY_TO_INBOUND',agv=lane+1)
        port_idx=_pick_inbound_port(port_idx)
        inp=LAYOUT.data['ports']['in'][port_idx];ix,iy=inp['lift'];bx,by=inp['buffer'];il=f'in_lift_{port_idx}'
        if f'agv_{lane}' in tracker._active_agv_tasks:
            tracker._active_agv_tasks[f'agv_{lane}']['drop_location']=f"Cửa nhập Kho 01 - Cổng {port_idx+1} ({ix:.2f}, {inp['drop'][1]:.2f})"
        # Signal level inbound priority early so outbound on this level yields before AGV reaches the lift.
        _LEVEL_INBOUND_WAITERS[level]=_LEVEL_INBOUND_WAITERS.get(level,0)+1
        inb_wait_reserved=True
        try:
            # Clear the narrow pickup bay maneuver (REVERSE + TURN onto LOAD_Y), then release pickup_maneuver_lock
            # so the next AGV can pick while this AGV travels eastbound along LOAD_Y.
            gate=route_to_gate(lane,ix,port_idx=port_idx,from_x=pick_xy[0])
            await follow_async(job,lane,gate[:2],.2,p)
            if fo_cross is not None:
                await fo_cross.__aexit__(None,None,None);fo_cross=None
            if held_fronts:
                await SLOT_COORD.release_fronts(held_fronts);held_fronts=[]
            if pm_held:
                pickup_maneuver_lock.release()
                pm_held=False
            await follow_async(job,lane,gate[2:-1],.2,p)
            if traffic_held:
                await traffic.__aexit__(None,None,None)
                traffic_held=False
            if CONTINUOUS_MODE:await SLOT_COORD.release_pickup(bay_idx)
            elif pickup_bays:pickup_bays[bay_idx%len(pickup_bays)].release()
            # Reserve the inbound port (chain + lift + level buffer) once clear at the gate.
            t_pw0=scheduler.time
            in_port_waiting[port_idx]+=1
            try:
                await in_ports[port_idx].acquire()
            finally:
                in_port_waiting[port_idx]=max(0,in_port_waiting[port_idx]-1)
        finally:
            if pm_held:
                pickup_maneuver_lock.release()
                pm_held=False
            if inb_wait_reserved:
                _LEVEL_INBOUND_WAITERS[level]=max(0,_LEVEL_INBOUND_WAITERS.get(level,0)-1)
                inb_wait_reserved=False
        t_pw1=scheduler.time
        in_lift_wait=max(0.0,t_pw1-t_pw0)
        tracker.record_agv_leg(f'agv_{lane}',0.0,True,0.0,wait_s=in_lift_wait)
        tracker.record_lift_wait(il,in_lift_wait)
        tracker.record_stage_wait('agv_to_in_lift',in_lift_wait)
        # The lift only starts when the buffer of the target level has room. Taken before the shuttle is called, so a
        # later pallet of this level can never hold the shuttle the pallet already on the buffer is waiting for.
        level_buf=_in_level_buffer(port_idx,level)
        t_lb0=scheduler.time
        await level_buf.acquire();buf_held=True
        if scheduler.time>t_lb0:
            tracker.record_lift_blocked_span(il,t_lb0,scheduler.time)
        prep_wait_box=[0.0]
        prep_done_box=[None]
        lease_box=[None]
        lease_tok=object()
        downstream_started=False
        async def prepare(z=z,level=level,ix=ix):
            t_sw0=scheduler.time
            lease=await acquire_shuttle_lease(level,priority='high',release_token=lease_tok)
            lease_box[0]=lease
            s_cur=lease.sid
            t_sw1=scheduler.time
            prep_wait=max(0.0,t_sw1-t_sw0)
            prep_wait_box[0]=prep_wait
            tracker.record_shuttle_wait(s_cur,prep_wait)
            if t_sw1>t_sw0:
                tracker.record_shuttle_wait_span(s_cur,t_sw0,t_sw1)
            await shuttle_async(s_cur,(ix,LAYOUT.data['road_y'][0]),z)
            prep_done_box[0]=scheduler.time
        ready=asyncio.create_task(prepare())
        lift_dn_end_box=[None]
        async def lift_down(job=job,il=il,ix=ix,iy=iy):
            z_dn0=(poses.get(il) or (ix,iy,.3))[2]
            t_dn0=scheduler.time
            await engine.move({il:(ix,iy,.3)},C['lift_speed'])
            try:
                await settled(job,il,.3)
            except Exception as exc:
                tracker.record_lift_fault(il,str(exc))
                raise
            t_dn1=scheduler.time
            lift_dn_end_box[0]=t_dn1
            tracker.record_lift_leg(il,abs(z_dn0-.3),max(0.0,t_dn1-t_dn0),t_start=t_dn0,t_end=t_dn1)
        lift_ready=asyncio.create_task(lift_down())
        await lift_ready  # interlock: lift at floor level and settled before approaching the chain
        tracker.pallet_lift_waits['nhap'].append(max(0.0,scheduler.time-t_pw0))
        outbound=globals().get('FINISHED_OUTBOUND')
        home_route=route_home(lane,ix)
        # 3D view only: the forklift lane crosses the ground-floor dock aisle of the finished trolleys. Each straight
        # leg over the aisle books it (the forklift waits only for an AGV already passing); the chain hand-over north
        # of the aisle leaves it free.
        approach_m=abs(gate[-1][0][1]-poses[f'agv_{lane}'][1])
        async with (outbound.forklift_crossing(lane,ix,approach_m) if outbound is not None else nullcontext()):
            await follow_async(job,lane,gate[-1:],.2,p)
        event(job,'AGV_HANDOVER_CHAIN',agv=lane+1)
        agv_load[lane]=None;pickups[lane]=p
        back_y=inp['drop'][1]-.5-.12-2.4
        back_m=(abs(poses[f'agv_{lane}'][1]-back_y),abs(back_y-home_route[0][0][1]))
        async with (outbound.forklift_crossing(lane,ix,*back_m) if outbound is not None else nullcontext()):
            await drive_async(lane,(ix,back_y,0,math.pi/2),.2,pickup=p)
            event(job,'FORKS_CLEAR')
            if outbound is not None:
                # Keep the crossing reserved until the forklift reaches the south return lane.
                await follow_async(job,lane,home_route[:1],height=.2,pickup=p)
        async def return_trip(job=job,p=p,ix=ix):
            await engine.move(assembly(lane,poses[f'agv_{lane}'],.02),.3)
            legs=home_route
            await follow_async(job,lane,legs[1 if outbound is not None else 0:3],pickup=p)
            pickups[lane]=None
            # Hot-redispatch: a pallet already waiting in the pickup buffer -> every forklift turns west on RETURN_Y
            # instead of parking. It then queues for the dock traffic gate + pickup maneuver lock on the lane; the
            # peer can only be on RETURN_Y behind it after releasing both (it frees them on its way to the gate).
            bat_now=tracker.get_agv_battery_pct(f'agv_{lane}',scheduler.time) if tracker is not None else 100.0
            human_fk=(C.get('forklift_type','human_driven')=='human_driven')
            needs_chg_now=(_check_agv_needs_charge(f'agv_{lane}',dry_run=True)[0] is not None) or ((not human_fk) and bat_now<CHARGE_THRESHOLD_PCT+0.5)
            if (not STOP_REQUESTED) and (not needs_chg_now) and (not in_queue.empty()):
                nxt=in_queue.get_nowait()
                if nxt is not None:
                    event(job,'AGV_RETURN_COMPLETE',hot_redispatch=True)
                    return nxt,False
                await in_queue.put(None)
            await follow_async(job,lane,legs[3:])
            event(job,'AGV_RETURN_COMPLETE')
            return 'wait',True
        home=asyncio.create_task(return_trip())
        async def downstream():
            global stored_count,inbound_active
            inbound_active+=1
            # Infeed turntable: the pallet arrives with its 1.2 m side along the forks (north-south) and is
            # turned 90 degrees so it enters the store as X = 1.2 m, Y = 1.0 m (agreed design).
            event(job,'INFEED_TURNTABLE')
            start_p=poses[p]
            def rotate_turntable(q,start_p=start_p):
                u=3*q*q-2*q*q*q
                yaw=start_p[3]+(0.-start_p[3])*u
                return {p:(start_p[0],start_p[1],start_p[2],yaw)}
            await engine.move({p:start_p[:3]+(0,)},kind='conveyor',duration=TURNTABLE_S,transform=rotate_turntable,exact=True)
            tracker.start_lift_task(il,'Nhập kho',f'LF-IN-{job+1:04d}',p)
            t_lc0=scheduler.time
            if lift_dn_end_box[0] is not None and t_lc0>lift_dn_end_box[0]:
                tracker.record_lift_wait_span(il,lift_dn_end_box[0],t_lc0)
            z_up0=(poses.get(il) or (ix,iy,.3))[2]
            event(job,'CHAIN_TO_INPUT_LIFT')
            await engine.move({p:(ix,iy,.3,0)},1)
            event(job,'INPUT_LIFT_ASCEND')
            await engine.move({il:(ix,iy,z),p:(ix,iy,z,0)},C['lift_speed'])
            try:
                await settled(job,il,z)
            except Exception as exc:
                tracker.record_lift_fault(il,str(exc))
                raise
            event(job,'INPUT_BUFFER_TRANSFER')
            await engine.move({p:(bx,by,z,0)},C['conveyor_speed'])
            t_lc1=scheduler.time
            tracker.record_lift_leg(il,abs(z-z_up0),max(0.0,t_lc1-t_lc0),t_start=t_lc0,t_end=t_lc1)
            tracker.finish_lift_task(il)
            event(job,'INPUT_BUFFER_RECEIVE')
            # The buffer works independently of the lift: the port is free again as soon as the pallet is on it.
            # inbound_lift_waits_pickup = true keeps the port until the shuttle has taken the pallet.
            waits_pickup=bool(C.get('inbound_lift_waits_pickup',False))
            buffer_taken=False
            if not waits_pickup:
                in_ports[port_idx].release()
            try:
                await ready
                s=lease_box[0].sid
                t_sh1=scheduler.time
                sh_wait=0.0
                if prep_done_box[0] is not None and t_sh1>prep_done_box[0]:
                    tracker.record_shuttle_wait_span(s,prep_done_box[0],t_sh1)
                tracker.record_stage_wait('buffer_to_in_shuttle',prep_wait_box[0]+sh_wait)
                slot=LAYOUT.slot_point(sid)
                wh_pick=f"Bàn đệm Nhập {port_idx+1} ({bx:.2f}, {by:.2f}, T{level+1})"
                wh_drop=f"Ô kệ {sid} ({slot[0]:.2f}, {slot[1]:.2f}, T{level+1})"
                tracker.start_shuttle_task(
                    s,'Nhập kho',f'WH-IN-{job+1:04d}',p,level,sid,scheduler.time,
                    job_id=job,pick_location=wh_pick,drop_location=wh_drop,wait_s=sh_wait,
                    lift_id=il,lift_wait_s=in_lift_wait,process_start_s=t_pw0,
                    process_shuttle_wait_s=prep_wait_box[0]+sh_wait,
                )
                await shuttle_async(s,inp['buffer'],z)
                await deck_async(s,p,.12)
                level_buf.release();buffer_taken=True
                if waits_pickup:
                    in_ports[port_idx].release()
                    if scheduler.time>t_lc1:
                        tracker.record_lift_blocked_span(il,t_lc1,scheduler.time)
                await shuttle_async(s,slot,z,p)
                await deck_async(s,p,-.06)
                access=(slot[0],min(LAYOUT.data['road_y'],key=lambda yy:abs(yy-slot[1])))
                await shuttle_async(s,access,z)
                tracker.finish_shuttle_task(s,scheduler.time)
                event(job,'PALLET_STORED',slot=sid)
                stored_count+=1;inbound_active-=1;await stored.put((job,level,sid,port_idx,p))
            except BaseException:
                release_warehouse_cell(level,sid,p)
                raise
            finally:
                if not buffer_taken:
                    level_buf.release()
                if lease_box[0] is not None:
                    await lease_box[0].release(lease_tok)
        downstream_started=True
        background_tasks.append(asyncio.create_task(downstream()))
        next_job,parked=await home
        tracker.finish_agv_task(f'agv_{lane}',scheduler.time)
        return next_job,parked
    finally:
        if not downstream_started:
            release_warehouse_cell(level,sid,p)
        if buf_held and not downstream_started:
            level_buf.release()
        if not downstream_started and 'ready' in locals():
            try:
                await ready
            except BaseException:
                pass
            if lease_box[0] is not None:
                await lease_box[0].release(lease_tok)
        if pm_held:
            pickup_maneuver_lock.release()
            pm_held=False
        if fo_cross is not None:
            await fo_cross.__aexit__(None,None,None)
        if traffic_held:
            await traffic.__aexit__(None,None,None)

async def agv_worker(lane):
    """AGV dispatch loop.

    Event-driven: an AGV starts towards a waiting pallet immediately. It does not wait
    for its inbound port before the pickup (the lift is lowered in parallel and is only
    awaited before the conveyor handover). On the way back it checks the queue when it
    reaches its parking column on the return lane (RETURN_Y): if a pallet is waiting and
    its battery does not need charging, it carries on west instead of entering the parking
    box. Lanes (agv_motion): RETURN_Y westbound empty, LOAD_Y eastbound loaded, both on floor 1.
    """
    global stored_count
    while not STOP_REQUESTED and _should_yield_to_peer_forklift(lane):
        await engine.until(scheduler.time+0.25)
    if STOP_REQUESTED:return
    job=await in_queue.get();parked=True
    while job is not None:
        _ACTIVE_FORKLIFT_JOBS.add(lane)
        try:
            job,parked=await _run_inbound_job(lane,job,parked)
        finally:
            _ACTIVE_FORKLIFT_JOBS.discard(lane)
        if not STOP_REQUESTED:
            t_chg_until,_=_check_agv_needs_charge(f'agv_{lane}')
            if t_chg_until is not None:
                await engine.until(t_chg_until)
                if not STOP_REQUESTED and scheduler.time+1e-6>=t_chg_until:
                    _complete_agv_charge(f'agv_{lane}')
        if STOP_REQUESTED:break
        if job=='wait':
            while not STOP_REQUESTED and _should_yield_to_peer_forklift(lane):
                await engine.until(scheduler.time+0.25)
            if STOP_REQUESTED:break
            job=await in_queue.get()

# ---------------------------------------------------------------- floor-1 loose goods (agreed process)
LOOSE_SPOTS=CAD52P.floor1_loose_spots(C.get('loose_pallet_spots',[]))   # CAD 5.2 1: shifted west of the palletising area
ODD_SPOT_LOCKS=[asyncio.Lock() for _ in LOOSE_SPOTS] or [asyncio.Lock()]
LOOSE_PALLETS=int(C.get('loose_pallets',0)) if LOOSE_SPOTS else 0
LOOSE_PER=int(C.get('loose_cartons_per_pallet',0))
ODD_PALLET_HEIGHT_M=float((C.get('odd_pallet_size') or [1.2,1.0,1.7])[2])
loose_stats={'pallets_unpacked':0,'cartons_on_belt':0,'cartons_delivered':0,'per_floor':{},'shared_picks':0}

LOOSE_SPOT_FREE=[asyncio.Semaphore(1) for _ in LOOSE_SPOTS]
_LOOSE_SPOT_ORDER=sorted(
    range(len(LOOSE_SPOTS)),
    key=lambda s:(0 if (LG.U758[0]-0.25)<=LOOSE_SPOTS[s][0]<=(LG.U758[2]+0.25) else 1,abs(LOOSE_SPOTS[s][0]-(-7.75))),
)

class SlotCoordinator:
    """Dynamic floor-1 input slot allocator: pairs any free Inbound Pickup Bay or
    Floor-1 Loose Unpack Spot with the next pre-staged Dock worker without forcing fixed 50/50 waiting."""
    def __init__(self,n_bays,n_spots,front_of=None):
        self.n_bays=max(0,int(n_bays))
        self.n_spots=max(0,int(n_spots))
        self.pickup_busy=[False]*self.n_bays
        # 2-deep cells (CAD 5.2 1, cad52_station_points.floor1_front_of): {back bay: front bay}. The dock crew reaches
        # a back cell only through an empty front cell; the forklift likewise (controller._reachable_bay).
        self.front_of=dict(front_of or {})
        self.staged=set()     # bays holding a delivered pallet
        self.loose_busy=[False]*self.n_spots
        self.last_flow='odd'
        self._cond=None
    def _c(self):
        if self._cond is None:self._cond=asyncio.Condition()
        return self._cond
    def _free_bay(self):
        if not self.front_of:
            for idx,busy in enumerate(self.pickup_busy):
                if not busy:return idx
            return None
        # fill the back cell of a column while its front cell is empty, then the front cells
        for b,f in self.front_of.items():
            if not self.pickup_busy[b] and not self.pickup_busy[f]:return b
        for idx,busy in enumerate(self.pickup_busy):
            if not busy and idx not in self.front_of:return idx
        return None
    def _free_spot(self):
        order=_LOOSE_SPOT_ORDER if len(_LOOSE_SPOT_ORDER)==self.n_spots else range(self.n_spots)
        for idx in order:
            if not self.loose_busy[idx]:return idx
        return None
    async def claim_next(self,can_even_fn,can_odd_fn=None,on_even_claim=None,on_odd_claim=None,dock_x=None,prefer_flow=None,strict=False):
        """strict: the pallet's type is fixed (known from the truck), so only a buffer of prefer_flow is accepted."""
        west_split=-21.0
        has_west=bool(dock_flow.docks) and any(d['x']<west_split for d in dock_flow.docks)
        has_east=bool(dock_flow.docks) and any(d['x']>=west_split for d in dock_flow.docks)
        async with self._c():
            while not STOP_REQUESTED:
                bay=self._free_bay() if can_even_fn() else None
                odd_ok=bool(LOOSE_SPOTS) and (True if can_odd_fn is None else can_odd_fn())
                spot=self._free_spot() if odd_ok else None
                if strict and prefer_flow in ('even','odd'):
                    pick=prefer_flow if (bay if prefer_flow=='even' else spot) is not None else None
                    if pick is None:
                        await self._c().wait()
                        continue
                elif prefer_flow=='odd':
                    pick='odd' if spot is not None else ('even' if bay is not None else None)
                    if pick is None:
                        await self._c().wait()
                        continue
                elif prefer_flow=='even':
                    pick='even' if bay is not None else ('odd' if spot is not None else None)
                    if pick is None:
                        await self._c().wait()
                        continue
                elif dock_x is not None and has_west and has_east:
                    # Prefer West Docks -> Pickup Bays and East Docks -> Loose Spots, falling back if preferred side is full/empty.
                    if dock_x<west_split:
                        pick='even' if bay is not None else ('odd' if spot is not None else None)
                    else:
                        pick='odd' if spot is not None else ('even' if bay is not None else None)
                    if pick is None:
                        await self._c().wait()
                        continue
                else:
                    if bay is not None and spot is not None:
                        pick='even' if self.last_flow=='odd' else 'odd'
                    elif bay is not None:
                        pick='even'
                    elif spot is not None:
                        pick='odd'
                    else:
                        await self._c().wait()
                        continue
                if pick=='even':
                    self.pickup_busy[bay]=True
                    self.last_flow='even'
                    if on_even_claim is not None:
                        on_even_claim()
                    return 'even',bay
                self.loose_busy[spot]=True
                self.last_flow='odd'
                if on_odd_claim is not None:
                    on_odd_claim()
                return 'odd',spot
            return None
    async def release_pickup(self,bay_idx):
        async with self._c():
            if 0<=bay_idx<self.n_bays:self.pickup_busy[bay_idx]=False
            self.staged.discard(bay_idx)
            self._c().notify_all()
    async def hold_fronts(self,fronts):
        """Forklift side: close the given empty front cells to the dock crew. None if one holds or awaits a pallet."""
        async with self._c():
            if any(self.pickup_busy[f] for f in fronts):return None
            for f in fronts:self.pickup_busy[f]=True
            return list(fronts)
    async def release_fronts(self,fronts):
        async with self._c():
            for f in fronts:self.pickup_busy[f]=False
            self._c().notify_all()
    async def mark_staged(self,bay_idx):
        async with self._c():
            self.staged.add(bay_idx)
            self._c().notify_all()
    async def release_loose(self,spot_idx):
        async with self._c():
            if 0<=spot_idx<self.n_spots:self.loose_busy[spot_idx]=False
            self._c().notify_all()
    async def notify(self):
        async with self._c():
            self._c().notify_all()
    def wake_all(self):
        if self._cond is None:return
        async def _wakeup():
            async with self._cond:
                self._cond.notify_all()
        try:asyncio.get_running_loop().create_task(_wakeup())
        except RuntimeError:pass

BAY_FRONT_OF=CAD52P.floor1_front_of(len(INBOUND_PICKUP_SLOTS))   # {back bay: front bay}, {} = one row of bays
BAY_JOB={}   # even bay -> job whose pallet is (or is being brought) there
SLOT_COORD=SlotCoordinator(len(INBOUND_PICKUP_SLOTS),len(LOOSE_SPOTS),BAY_FRONT_OF)

class SpotHold:
    """Acquired by the pallet-jack transfer before it enters a loose spot; deliberately NOT released when the
    transfer ends: LOOSE_POOL releases it once the last carton of that pallet has been unpacked."""
    def __init__(self,sem):self.sem=sem
    async def __aenter__(self):await self.sem.acquire()
    async def __aexit__(self,*exc):return False

class LoosePool:
    """Cartons of the pallets standing on the floor-1 loose spots. Both operators take cartons from it: each
    prefers the pallet on its own spot, and helps on the other pallet when its own spot is empty."""
    def __init__(self):self.pallets={};self.cond=None
    def _c(self):
        if self.cond is None:self.cond=asyncio.Condition()
        return self.cond
    async def add(self,s,odd_idx,job,items):
        async with self._c():
            self.pallets[s]={'odd':odd_idx,'job':job,'todo':list(items),'busy':0,'count':max(1,len(items))}
            self._c().notify_all()
    async def take(self,prefer):
        async with self._c():
            await self._c().wait_for(lambda:any(p['todo'] for p in self.pallets.values()))
            candidates=prefer if isinstance(prefer,(list,tuple)) else [prefer]
            s=next((k for k in candidates if k in self.pallets and self.pallets[k]['todo']),None)
            if s is None:
                s=next(k for k,p in self.pallets.items() if p['todo'])
            p=self.pallets[s];p['busy']+=1
            return s,p,p['todo'].pop(0)
    async def done(self,s):
        async with self._c():
            p=self.pallets[s];p['busy']-=1
            if p['todo'] or p['busy']:return
            del self.pallets[s]
        loose_stats['pallets_unpacked']+=1
        loose_event('LOOSE_PALLET_EMPTY',pallet=p['odd'],spot=s)
        send({f'loose_pallet_{s}':LOOSE_SPOTS[s][:2]+(-5,0)},transmit=not args.fast)
        LOOSE_SPOT_FREE[s].release()
        if CONTINUOUS_MODE:await SLOT_COORD.release_loose(s)
LOOSE_POOL=LoosePool()

def loose_spot_order_for_op(op):
    return sorted(
        range(len(LOOSE_SPOTS)),
        key=lambda s:(0 if (LG.U758[0]-0.25)<=LOOSE_SPOTS[s][0]<=(LG.U758[2]+0.25) else 1,abs(LOOSE_SPOTS[s][0]-op['x'])),
    )

def loose_home_spot(op):
    order=loose_spot_order_for_op(op)
    return order[0] if order else 0

async def loose_worker(k):
    """Operator k at the carton belt: unpack cartons from the loose pallets, one at a time, onto the belt."""
    op=LG.OPERATORS[k];pref_order=loose_spot_order_for_op(op);home=pref_order[0] if pref_order else 0
    while True:
        s,p,(n,pos)=await LOOSE_POOL.take(pref_order)
        if s!=home:
            loose_stats['shared_picks']+=1
            tracker.record_worker_activity(f'op_{k}',shared_pick=True)
        pallet_s=C.get('loose_unpack_pallet_s')
        unpack_s=(float(pallet_s)/p.get('count',LOOSE_PER or 1)) if pallet_s else sample_loose_unpack_s()
        # Two operators at one pallet stand side by side: the spot's own operator nearer the belt.
        await operator_cycle(k,op,LOOSE_SPOTS[s],n,pos,dy=.25 if s==home else -.25,unpack_s=unpack_s)
        dest=LG.floors()[loose_stats['cartons_on_belt']%len(LG.floors())]
        branch=loose_stats['cartons_on_belt']//len(LG.floors())
        loose_stats['cartons_on_belt']+=1
        loose_event('CARTON_ON_BELT',carton=n,pallet=p['job'],floor=dest,operator=k)
        background_tasks.append(asyncio.create_task(carton_trip(n,dest,branch)))
        await LOOSE_POOL.done(s)

def loose_event(state,**extra):
    global event_count
    record={'job':None,'loose':True,'state':state,'demo_time_s':round(scheduler.time,5),**extra}
    events.append(record);event_count+=1
    tracker.record_event(record)
    _write_event(record)
    if state=='P1_PACKED_CARTON_COMPLETED' and globals().get('FINISHED_OUTBOUND') is not None:
        FINISHED_OUTBOUND.packed(extra['floor'],extra.get('p1_station'))
    if 'pallet' in extra and state.startswith('LOOSE_PALLET'): print(f"Loose pallet {extra['pallet']+1:02d}: {state}")

async def _run_busy_worker(wid,worker_key,coro,wait_intervals=None):
    BUSY_WORKERS.add(wid)
    t0=scheduler.time
    try:return await coro
    finally:
        t1=scheduler.time
        if not wait_intervals:
            tracker.record_worker_activity(worker_key,duration_s=max(0.0,t1-t0),t_start=t0,t_end=t1)
        else:
            cur=t0
            for ws,we in sorted((max(t0,float(a)),min(t1,float(b))) for a,b in wait_intervals if b>a):
                if ws>cur:
                    tracker.record_worker_activity(worker_key,duration_s=ws-cur,t_start=cur,t_end=ws)
                if we>ws:
                    tracker.record_worker_wait_span(worker_key,ws,we)
                if we>cur:
                    cur=we
            if t1>cur:
                tracker.record_worker_activity(worker_key,duration_s=t1-cur,t_start=cur,t_end=t1)
        BUSY_WORKERS.discard(wid)

async def _tracked_agv_mission(agv_id,prefix,area,task_type,pallet_or_item,coro,pick_location='',drop_location=''):
    code=tracker.next_agv_code(prefix)
    tracker.start_agv_task(agv_id,code,area,task_type,scheduler.time,pallet_or_item=pallet_or_item,pick_location=pick_location,drop_location=drop_location)
    try:
        res=await coro
    except asyncio.CancelledError:
        raise
    except Exception:
        tracker.record_agv_fault(agv_id)
        raise
    tracker.finish_agv_task(agv_id,scheduler.time)
    return res

async def follow_path(name,pts,speed):
    """Constant-speed motion of one object along a polyline (cartons on belts / spirals)."""
    if globals().get('CONVEYOR_USAGE') is not None:
        CONVEYOR_USAGE.record(pts,speed,scheduler.time)
    total=LG.length(pts);path=LG.PolyPath(pts)   # segments built once per trip, not on every sub-step
    await engine.move({name:path.at(total)},speed,duration=max(.05,total/speed),kind='carton',
                      transform=lambda q:{name:path.at(q*total)},shape=lambda t:t)

STATION_WORKERS_BASE={}
for i,op in enumerate(LG.OPERATORS):
    sx,sy,syaw=LG.station(op)
    STATION_WORKERS_BASE[i]=(sx,sy,syaw,0.0)
for f in LG.floors():
    for b in range(len(LG.BRANCHES)):
        STATION_WORKERS_BASE[LG.u1_worker_id(f,b)]=LG.u1_station(f,b)
    for z_idx in range(len(LG.Z05_WORKERS)):
        STATION_WORKERS_BASE[LG.z05_worker_id(f,z_idx)]=LG.z05_station(f,z_idx)
    for u2_idx in range(len(LG.U2_WORKERS)):
        STATION_WORKERS_BASE[LG.u2_worker_id(f,u2_idx)]=LG.u2_station(f,u2_idx)
    for st_idx in range(len(LG.P1_STATIONS)):
        STATION_WORKERS_BASE[LG.p1_worker_id(f,st_idx)]=LG.p1_station(f,st_idx)

BUSY_WORKERS=set()

async def station_workers_ambient_loop():
    if args.fast:
        return
    POSTURES = [
        (0.200, 0.760, 0.000),   # Posture 0: Đặt tay trên mặt bàn thao tác/khay hàng, cúi nhẹ kiểm tra kiện
        (0.260, 0.880, 0.080),   # Posture 1: Hơi nghiêng người, nâng tay cầm máy quét barcode / kiểm tra tem
        (0.160, 0.660, -0.080),  # Posture 2: Đổi trọng tâm chân, một tay vịn bàn, mắt quan sát màn hình HMI
    ]
    TRANS_DUR = 1.00
    CYCLE_DUR = 5.00
    LOOP_INTERVAL = 0.20
    try:
        while engine.running:
            t = scheduler.time
            changes = {}
            for wid, (wx, wy, wyaw, wz) in STATION_WORKERS_BASE.items():
                if wid in BUSY_WORKERS:
                    continue
                phi = (wid * 1.6180339887) % (len(POSTURES) * CYCLE_DUR)
                t_eff = t + phi
                cycle_idx = int(t_eff // CYCLE_DUR)
                tau = t_eff % CYCLE_DUR
                k_cur = cycle_idx % len(POSTURES)
                k_nxt = (k_cur + 1) % len(POSTURES)

                w = 0.5 - 0.5 * math.cos(math.pi * tau / CYCLE_DUR)
                p_from = POSTURES[k_cur]
                p_to = POSTURES[k_nxt]
                breath = 0.015 * math.sin(tau * 3.14159)
                bend = p_from[0] + (p_to[0] - p_from[0]) * w + breath
                arm = p_from[1] + (p_to[1] - p_from[1]) * w + breath * 1.2
                dyaw = p_from[2] + (p_to[2] - p_from[2]) * w
                changes.update(LG.operator_pose(wid, wx, wy, wyaw + dyaw, bend, arm, 0.0, z0=wz, upper_only=True))
            if changes:
                send(changes, transmit=not args.fast)
            await asyncio.sleep(0 if args.fast else LOOP_INTERVAL)
    except (asyncio.CancelledError, Exception):
        pass

async def pallet_pick_supervisor_loop():
    slots_x=[-33.485,-32.440,-31.395,-30.335]
    py=-1.26
    if CAD52P.cad521_floor1_active():
        # CAD 5.2 1: walks the north side of the palletising area (east of the carton belt *U758, which ends at x -3.9)
        slots_x,py=list(LG.FF.PALLETISING_WALK_X),LG.FF.PALLETISING_WALK_Y
    step=0
    wid=500
    cur_x=slots_x[0]
    try:
        while p1_running and engine.running:
            tgt_x=slots_x[step%len(slots_x)]
            step+=1
            dist=abs(tgt_x-cur_x)
            if dist>0.05:
                dur=max(0.8,dist/sample_worker_walk_speed())
                walk_yaw=0.0 if tgt_x>cur_x else math.pi
                steps=max(2,int(dist/0.35))
                def walk_at(q):
                    wx=cur_x+(tgt_x-cur_x)*q
                    sw=0.30*math.sin(math.pi*steps*q)
                    return LG.operator_pose(wid,wx,py,walk_yaw,0.04,0.0,sw)
                await engine.move(walk_at(1.0),duration=dur,transform=walk_at,exact=True)
                cur_x=tgt_x
            def turn_at(q):
                u=3*q*q-2*q*q*q
                from_yaw=0.0 if tgt_x>cur_x else math.pi
                dyaw=math.atan2(math.sin(-math.pi/2-from_yaw),math.cos(-math.pi/2-from_yaw))
                return LG.operator_pose(wid,cur_x,py,from_yaw+dyaw*u,0.04,0.0,0.0)
            await engine.move(turn_at(1.0),duration=0.35,transform=turn_at,exact=True)
            def inspect_at(q):
                sw=math.sin(q*math.pi*3)
                b=0.12+0.03*sw
                a=0.35+0.04*sw
                return LG.operator_pose(wid,cur_x,py,-math.pi/2,b,a,0.02*sw,upper_only=True)
            await engine.move(inspect_at(1.0),duration=2.2,transform=inspect_at,exact=True)
    except (asyncio.CancelledError,Exception):pass

U1_PHASES=(.15,.10,.15,.20,.12,.10,.08,.10)

def _units_per_carton(models):
    """Units (lọ/hộp) handled one by one per carton. units_per_carton not set = the box models of the scene."""
    return int(C.get('units_per_carton') or models)

def _gesture_cycle(unit_s,min_s=1.4):
    """Length of one animated pick of the 3D view: whole units (lọ), at least min_s seconds."""
    if unit_s<=0:return 0.
    return math.ceil(min_s/unit_s-1e-9)*unit_s

async def _animate_for(total_s,gesture=None,cycle_s=0.):
    """Spend total_s seconds of work. 3D view: the worker repeats `gesture` (one pick -> place lasting cycle_s) for
    that time; only the part shorter than one gesture is spent standing. The end time is the same as without motion."""
    end=scheduler.time+max(0.,float(total_s))
    if gesture is not None and not args.fast and cycle_s>0:
        while end-scheduler.time>=cycle_s-1e-6 and not STOP_REQUESTED:
            await gesture(cycle_s)
    await engine.until(end)

async def _wait_extra_units(models,seconds_per_unit,gesture=None):
    """3D view: `models` boxes are animated with their own models; for the other units of the carton the worker
    repeats the pick -> place motion (gesture) without box models."""
    extra=_units_per_carton(models)-models
    if extra>0:await _animate_for(extra*seconds_per_unit,gesture,_gesture_cycle(seconds_per_unit))

def _worker_phases(wid,x,y,yaw,z0):
    """3D view: pose animator of one worker (same motion as the phase() of the operator cycles). Returns phase(dur, ...)
    and its state. Every phase lasts exactly `dur`."""
    state={'x':x,'y':y,'yaw':yaw,'bend':0.,'arm':0.}
    async def phase(dur,x=None,y=None,yaw=None,bend=None,arm=None,carry=None,item_to=None,walk=False):
        a=dict(state);b={'x':a['x'] if x is None else x,'y':a['y'] if y is None else y,
             'yaw':a['yaw'] if yaw is None else a['yaw']+math.atan2(math.sin(yaw-a['yaw']),math.cos(yaw-a['yaw'])),
             'bend':a['bend'] if bend is None else bend,'arm':a['arm'] if arm is None else arm}
        dist_w=math.hypot(b['x']-a['x'],b['y']-a['y'])
        steps=max(1,round(dist_w/STEP)) if (walk and dist_w>1e-3) else 0
        i0=poses.get(item_to[0]) if item_to else None
        def at(q):
            k={key:a[key]+(b[key]-a[key])*q for key in a}
            out=LG.operator_pose(wid,k['x'],k['y'],k['yaw'],k['bend'],k['arm'],.30*math.sin(math.pi*steps*q) if steps else 0.,
                                 z0=z0,upper_only=not steps)
            if carry:
                out[carry]=LG.held_carton(k['x'],k['y'],k['yaw'],k['bend'],k['arm'],z0=z0)
            elif item_to is not None and i0 is not None:
                t_name,t_pose=item_to
                cz=i0[2]+(t_pose[2]-i0[2])*q+.06*math.sin(math.pi*q)
                out[t_name]=(i0[0]+(t_pose[0]-i0[0])*q,i0[1]+(t_pose[1]-i0[1])*q,cz,i0[3]+(t_pose[3]-i0[3])*q)
            return out
        await engine.move(at(1.),duration=max(.04,dur),transform=at,shape=(lambda t:t) if steps else blend,exact=True)
        state.update(b)
    return phase,state

_U1_PACE_T={}

async def _u1_operator_cycle(floor,branch,carton,rack_pose,rack_idx,trolley_slot,tray_slot=0):
    """U1 sorting worker at the end of branch (*U632):
    1. Opens carton on the belt end, revealing 3 yellow medicine boxes inside.
    2. Picks each yellow medicine box (3 turns), turns 180 deg, and places it into the hollow blue tray on the U1 rack.
    3. Picks up the empty carton shell and places it into the empty Trolley standing next to the worker."""
    wid=LG.u1_worker_id(floor,branch)
    sx,sy,syaw,z0=LG.u1_station(floor,branch)
    open_s=float(C.get('u1_open_carton_s',4.0))
    pick_s=float(C.get('u1_pick_box_s',C.get('u1_place_s',6.0)))
    d=[f*pick_s for f in U1_PHASES]
    pick_y=11.85;pick_bend,pick_arm=.38,.72
    place_y=12.06;place_bend,place_arm=.14,1.14
    med_count=int(C.get('u1_med_boxes_per_carton',LG.U1_MED_PER_CARTON))
    med_offset=tray_slot*med_count
    med_names=[f'u1_med_{floor}_{branch}_{rack_idx}_{med_offset+m}' for m in range(med_count)]
    # u1_workers_per_station: N workers share one branch-end station (same rack / trolley): one carton takes 1/N of the time.
    n_workers=max(1,int(C.get('u1_workers_per_station') or 1))
    if args.fast and getattr(args,'step_dt',None) and args.step_dt>=0.25:
        total_dur=(open_s+_units_per_carton(med_count)*pick_s+sum(U1_PHASES[:7])*pick_s)/n_workers
        base_t=max(scheduler.time,_U1_PACE_T.get((floor,branch),scheduler.time))
        tgt_t=base_t+total_dur
        _U1_PACE_T[(floor,branch)]=tgt_t
        await engine.until(tgt_t)
        placed=[]
        updates={}
        for m,m_name in enumerate(med_names):
            box_i=1 if med_count==1 else m
            target_on_rack=LG.u1_med_on_rack(rack_pose,box_i,tray_slot)
            updates[m_name]=target_on_rack
            placed.append((m_name,box_i,tray_slot))
            loose_event('MED_BOX_PLACED_IN_TRAY',carton=carton,med_box=m_name,box_index=m,floor=floor,branch=branch)
        t_pose=LG.u1_trolley_pose(floor,branch)
        updates[carton]=LG.trolley_carton_pose(t_pose,trolley_slot)
        send(updates,transmit=False)
        loose_event('EMPTY_CARTON_IN_TROLLEY',carton=carton,floor=floor,branch=branch,slot=trolley_slot)
        return placed
    c_pose=poses[carton]
    state={'x':sx,'y':sy,'yaw':syaw,'bend':0.,'arm':0.}
    async def phase(dur,x=None,y=None,yaw=None,bend=None,arm=None,carry_item=None,item_to=None,walk=False):
        a=dict(state);b={'x':a['x'] if x is None else x,'y':a['y'] if y is None else y,
             'yaw':a['yaw'] if yaw is None else a['yaw']+math.atan2(math.sin(yaw-a['yaw']),math.cos(yaw-a['yaw'])),
             'bend':a['bend'] if bend is None else bend,'arm':a['arm'] if arm is None else arm}
        dist_w=math.hypot(b['x']-a['x'],b['y']-a['y'])
        steps=max(1,round(dist_w/STEP)) if walk else 0
        eff_dur=max(dur,dist_w/sample_worker_walk_speed()) if (walk and dist_w>1e-3) else dur
        upper_only=not walk
        item_name=carry_item or (item_to[0] if item_to else None)
        i0=poses[item_name] if item_name else None
        def at(q):
            k={key:a[key]+(b[key]-a[key])*q for key in a}
            out=LG.operator_pose(wid,k['x'],k['y'],k['yaw'],k['bend'],k['arm'],.30*math.sin(math.pi*steps*q) if walk else 0.,z0=z0,upper_only=upper_only)
            if carry_item:
                out[carry_item]=LG.held_carton(k['x'],k['y'],k['yaw'],k['bend'],k['arm'],z0=z0)
            elif item_to is not None:
                t_name,t_pose=item_to
                arc_z=0.06*math.sin(math.pi*q) if ('med' in t_name or 'carton' in t_name) else 0.
                cz=i0[2]+(t_pose[2]-i0[2])*q+arc_z
                out[t_name]=(i0[0]+(t_pose[0]-i0[0])*q,i0[1]+(t_pose[1]-i0[1])*q,cz,i0[3]+(t_pose[3]-i0[3])*q)
            return out
        end=at(1.)
        await engine.move(end,duration=max(.04,eff_dur),transform=at,shape=(lambda t:t) if walk else blend,exact=True)
        state.update(b)
    # 1. Step to conveyor end and open the carton, revealing the yellow medicine boxes inside
    await phase(open_s*.45,y=pick_y,bend=pick_bend,arm=pick_arm,walk=True)
    send({med_names[m]:LG.u1_med_in_carton(c_pose,m) for m in range(med_count)},transmit=not args.fast)
    await phase(open_s*.55,y=pick_y,bend=pick_bend-.06,arm=pick_arm+.12)
    # 2. Pick each yellow medicine box one by one, turn 180 deg, and place into the hollow blue tray on the U1 rack
    placed=[]
    for m,m_name in enumerate(med_names):
        box_i=1 if med_count==1 else m
        target_on_rack=LG.u1_med_on_rack(rack_pose,box_i,tray_slot)
        place_yaw=math.atan2(target_on_rack[1]-sy,target_on_rack[0]-sx)
        await phase(d[0],y=pick_y,yaw=syaw,bend=pick_bend,arm=pick_arm,walk=True)
        grab=LG.held_carton(sx,pick_y,syaw,pick_bend,pick_arm,z0=z0)
        await phase(d[1],item_to=(m_name,grab))
        await phase(d[2],y=sy,bend=CARRY[0],arm=CARRY[1],carry_item=m_name,walk=True)
        await phase(d[3],yaw=place_yaw,carry_item=m_name)
        await phase(d[4],y=place_y,bend=place_bend,arm=place_arm,carry_item=m_name,walk=True)
        await phase(d[5],item_to=(m_name,target_on_rack))
        placed.append((m_name,box_i,tray_slot))
        loose_event('MED_BOX_PLACED_IN_TRAY',carton=carton,med_box=m_name,box_index=m,floor=floor,branch=branch)
        await phase(d[6],y=sy,bend=0.,arm=0.,walk=True)
        await phase(d[7],yaw=syaw)
    # The other units of the carton: same pick at the belt -> turn -> place on the rack (no box models).
    rest_on_rack=LG.u1_med_on_rack(rack_pose,1,tray_slot)
    rest_yaw=math.atan2(rest_on_rack[1]-sy,rest_on_rack[0]-sx)
    async def gesture(g):
        await phase(g*.22,yaw=syaw,bend=pick_bend,arm=pick_arm)
        await phase(g*.13,bend=CARRY[0],arm=CARRY[1])
        await phase(g*.22,yaw=rest_yaw)
        await phase(g*.18,bend=place_bend,arm=place_arm)
        await phase(g*.25,yaw=syaw,bend=0.,arm=0.)
    await _wait_extra_units(med_count,pick_s/n_workers,gesture)
    # 3. Pick up the empty carton shell and place it into the adjacent U1 Trolley
    t_pose=LG.u1_trolley_pose(floor,branch)
    target_in_trolley=LG.trolley_carton_pose(t_pose,trolley_slot)
    t_yaw=math.atan2(target_in_trolley[1]-sy,target_in_trolley[0]-sx)
    await phase(d[0],y=pick_y,yaw=syaw,bend=pick_bend,arm=pick_arm,walk=True)
    grab_c=LG.held_carton(sx,pick_y,syaw,pick_bend,pick_arm,z0=z0)
    await phase(d[1],item_to=(carton,grab_c))
    await phase(d[2],y=sy,bend=CARRY[0],arm=CARRY[1],carry_item=carton,walk=True)
    await phase(d[3],yaw=t_yaw,carry_item=carton)
    reach_bend,reach_arm=LG.reach_for(target_in_trolley[2]-z0)
    await phase(d[4],bend=reach_bend,arm=reach_arm,carry_item=carton)
    await phase(d[5],item_to=(carton,target_in_trolley))
    await phase(d[6],x=sx,y=sy,yaw=syaw,bend=0.,arm=0.)
    loose_event('EMPTY_CARTON_IN_TROLLEY',carton=carton,floor=floor,branch=branch,slot=trolley_slot)
    return placed

async def u1_operator_cycle(floor,branch,*args,**kwargs):
    return await _run_busy_worker(LG.u1_worker_id(floor,branch),f'u1_{floor}_{branch}',_u1_operator_cycle(floor,branch,*args,**kwargs))

# ---------------------------------------------------------------- 4-floor AGVs: CAD path network, traffic, drop positions
def _ff_agv_targets():
    t=[(c['x'],c['y']) for c in LG.L['rack_cells']]
    for b in range(len(LG.BRANCHES)):t+=[LG.u1_rack_pose(1,b)[:2],LG.u1_trolley_pose(1,b)[:2]]
    for u in range(len(LG.U2_WORKERS)):t+=[LG.u2_rack_pose(1,u)[:2],LG.u2_trolley_pose(1,u)[:2]]
    for s in range(len(LG.P1_STATIONS)):t+=[LG.p1_rack_pose(1,s)[:2],LG.p1_trolley_pose(1,s)[:2]]
    return t+list(LG.K06_SLOTS_XY)
def _finished_agv_lanes(key):
    """Access lanes lift -> network and network -> P1 finished trolley (tools/finished_agv_paths.py, searched around
    the static models of the 3D world). Only with the CAD 5.2 warehouse (tong_hop), where the finished AGVs run."""
    path=ROOT/'finished_agv_paths.json'
    if not CAD52P.cad521_floor1_active() or not path.exists():return []
    return [tuple(s) for s in json.loads(path.read_text(encoding='utf-8')).get(key,[])]
AGV_NET=AN.Network(AN.segments()+_finished_agv_lanes('upper'),_ff_agv_targets())
AGV_NET_FLOOR1=AN.Network(AN.segments(1)+_finished_agv_lanes('floor1'),_ff_agv_targets())
AGV_TRAFFIC={f:AN.Traffic(AGV_NET_FLOOR1 if f==1 else AGV_NET) for f in LG.floors()}
AGV_SPOTS={f:AN.Spots() for f in LG.floors()}
K06_READY={f:[] for f in LG.floors()}          # (slot key, trolley) waiting in Khu 06, oldest first
K06_COND={}
LOAD_LIFT=.03;LOAD_LIFT_S=.5
agv_traffic_stats={'trips':0,'wait_s':0.,'max_wait_s':0.}

def cell_key(c):return ('cell',round(c['x'],3),round(c['y'],3))
def k06_key(slot):return ('k06',slot)

class Load:
    """A rack / trolley carried on top of an AGV. yaw_to: its yaw once set down; contents(pose) -> poses of the
    items riding on it (medicine boxes, cartons)."""
    def __init__(self,name,yaw_to,contents=None):
        self.name=name;self.yaw_to=yaw_to;self.contents=contents

# AGV trips repeat the same legs (same length, same node offsets): the S-curve of a leg and the time to reach each
# node are pure functions of those numbers, so they are kept instead of rebuilt (20 bisection steps per node) per trip.
_TRIP_SCURVES={}
def _trip_scurve(L,speed):
    key=(L,speed,C['agv_acceleration'],C['agv_jerk'])
    prof=_TRIP_SCURVES.get(key)
    if prof is None:
        if len(_TRIP_SCURVES)>=50000:_TRIP_SCURVES.clear()
        prof=_TRIP_SCURVES[key]=SCurve(*key);prof._t_at={}
    return prof

def _scurve_time_for_dist(prof,target_d):
    if prof.d<=1e-9 or target_d<=0.0:return 0.0
    if target_d>=prof.d:return prof.T
    memo=getattr(prof,'_t_at',None)
    if memo is not None:
        t=memo.get(target_d)
        if t is not None:return t
    lo,hi=0.0,prof.T
    for _ in range(20):
        mid=0.5*(lo+hi)
        if prof.position(mid)<target_d:lo=mid
        else:hi=mid
    t=0.5*(lo+hi)
    if memo is not None:memo[target_d]=t
    return t

def _agv_trip_windows(pts,keys,cum,start_yaw,end_yaw,speed,load):
    dt_tick,_,_=_sim_step_params()
    def qdur(d):return max(1,math.ceil((max(1e-6,d)-1e-9)/dt_tick))*dt_tick
    w=float(C.get('ff_agv_angular_speed',C['agv_angular_speed']))
    t_cur=qdur(LOAD_LIFT_S) if load else 0.0
    node_span={}
    def touch(nk,t0,t1):
        if nk is None:return
        if nk in node_span:
            prev=node_span[nk]
            if t0<prev[0]:prev[0]=t0
            if t1>prev[1]:prev[1]=t1
        else:
            node_span[nk]=[t0,t1]
    yaw=start_yaw;i=0
    while i<len(pts)-1:
        hd=math.atan2(pts[i+1][1]-pts[i][1],pts[i+1][0]-pts[i][0]);j=i+1
        while j+1<len(pts) and abs(math.remainder(math.atan2(pts[j+1][1]-pts[j][1],pts[j+1][0]-pts[j][0])-hd,2*math.pi))<1e-3:j+=1
        dyaw=math.remainder(hd-yaw,2*math.pi)
        if abs(dyaw)>math.pi/2+1e-6:dyaw=math.remainder(hd+math.pi-yaw,2*math.pi)
        t_turn0=t_cur
        if abs(dyaw)>1e-3:
            t_cur+=qdur(abs(dyaw)/w)
            touch(keys[i],t_turn0,t_cur)
        yaw+=dyaw
        L=cum[j]-cum[i]
        prof=_trip_scurve(L,speed)
        seg_dur=qdur(max(.05,prof.duration))
        for m in range(i,j+1):
            if keys[m] is not None:
                d_m=cum[m]-cum[i]
                frac=(_scurve_time_for_dist(prof,d_m)/prof.T) if prof.T>0 else (d_m/max(1e-9,L))
                t_m=t_cur+frac*seg_dur
                touch(keys[m],t_m,t_m)
        t_cur+=seg_dur;i=j
    return [(k,max(0.0,t0-1.2),t1+1.4) for k,(t0,t1) in node_span.items()]

async def agv_trip(floor,agv,end_xy,end_yaw=None,speed=1.,load=None,traffic=None,record=True):
    """Drive a 4-floor AGV along the CAD path network to end_xy using time-space window reservations.
    traffic: another path network of this floor (default AGV_TRAFFIC[floor]); record=False keeps a display-only AGV
    out of the AGV statistics of the report."""
    z0=LG.LEVELS[floor-1];tr=AGV_TRAFFIC[floor] if traffic is None else traffic
    record_leg=tracker.record_agv_leg if record else (lambda *a,**k:None)
    p=poses[agv];sx,sy=p[:2];yaw=p[3] if len(p)>3 else 0.
    pts,keys=tr.net.plan((sx,sy),tuple(end_xy[:2]))
    lyaw0=poses[load.name][3] if load and len(poses[load.name])>3 else 0.
    def frame(x,y,ayaw,lz,lyaw):
        out={agv:(x,y,z0,ayaw)}
        if load:
            lp=(x,y,z0+lz,lyaw);out[load.name]=lp
            if load.contents:out.update(load.contents(lp))
        return out
    cum=[0.]
    for a,b in zip(pts,pts[1:]):cum.append(cum[-1]+math.dist(a,b))
    windows=_agv_trip_windows(pts,keys,cum,yaw,end_yaw,speed,load)
    t_req=scheduler.time
    await tr.acquire_timed(agv,windows,lambda:scheduler.time,engine.until,lambda:STOP_REQUESTED)
    waited=max(0.0,scheduler.time-t_req)
    if record:
        agv_traffic_stats['trips']+=1;agv_traffic_stats['wait_s']+=waited
        agv_traffic_stats['max_wait_s']=max(agv_traffic_stats['max_wait_s'],waited)
    record_leg(agv,0.0,load is not None,0.0,wait_s=waited)
    w=float(C.get('ff_agv_angular_speed',C['agv_angular_speed']))
    lift=LOAD_LIFT if load else 0.
    is_loaded=load is not None
    try:
        if STOP_REQUESTED:return
        if load:
            t_lift0=scheduler.time
            try:await engine.move(frame(sx,sy,yaw,lift,lyaw0),duration=LOAD_LIFT_S,transform=lambda q:frame(sx,sy,yaw,lift*q,lyaw0),exact=True)
            finally:record_leg(agv,0.0,True,max(0.0,scheduler.time-t_lift0))
        x,y=sx,sy;i=0
        while i<len(pts)-1:
            hd=math.atan2(pts[i+1][1]-pts[i][1],pts[i+1][0]-pts[i][0]);j=i+1
            while j+1<len(pts) and abs(math.remainder(math.atan2(pts[j+1][1]-pts[j][1],pts[j+1][0]-pts[j][0])-hd,2*math.pi))<1e-3:j+=1
            dyaw=math.remainder(hd-yaw,2*math.pi)
            if abs(dyaw)>math.pi/2+1e-6:dyaw=math.remainder(hd+math.pi-yaw,2*math.pi)   # latent AGVs drive both ways
            if abs(dyaw)>1e-3:
                y0=yaw;t_turn0=scheduler.time
                try:
                    await engine.move(frame(x,y,y0+dyaw,lift,lyaw0),duration=abs(dyaw)/w,
                                      transform=lambda q,y0=y0,d=dyaw,x=x,y=y:frame(x,y,y0+d*q,lift,lyaw0),exact=True)
                finally:record_leg(agv,0.0,is_loaded,max(0.0,scheduler.time-t_turn0))
                yaw=y0+dyaw
            a,b=pts[i],pts[j];L=cum[j]-cum[i]
            prof=_trip_scurve(L,speed)
            def at(q,a=a,b=b,L=L,yaw=yaw):
                return frame(a[0]+(b[0]-a[0])*q,a[1]+(b[1]-a[1])*q,yaw,lift,lyaw0)
            seg_start=poses[agv][:2];t_seg0=scheduler.time
            try:await engine.move(at(1.),duration=max(.05,prof.duration),transform=at,shape=prof.shape,exact=True)
            finally:record_leg(agv,math.dist(seg_start,poses[agv][:2]),is_loaded,max(0.0,scheduler.time-t_seg0))
            x,y=b;i=j
        tyaw=yaw if end_yaw is None else yaw+math.remainder(end_yaw-yaw,2*math.pi)
        lyaw1=lyaw0 if not load or load.yaw_to is None else lyaw0+math.remainder(load.yaw_to-lyaw0,2*math.pi)
        turn=max(abs(tyaw-yaw),abs(lyaw1-lyaw0))
        if turn>1e-3:
            t_fturn0=scheduler.time
            try:
                await engine.move(frame(x,y,tyaw,lift,lyaw1),duration=turn/w,
                                  transform=lambda q:frame(x,y,yaw+(tyaw-yaw)*q,lift,lyaw0+(lyaw1-lyaw0)*q),exact=True)
            finally:record_leg(agv,0.0,is_loaded,max(0.0,scheduler.time-t_fturn0))
        if load:
            t_drop0=scheduler.time
            try:await engine.move(frame(x,y,tyaw,0.,lyaw1),duration=LOAD_LIFT_S,transform=lambda q:frame(x,y,tyaw,lift*(1-q),lyaw1),exact=True)
            finally:record_leg(agv,0.0,True,max(0.0,scheduler.time-t_drop0))
    finally:
        tr.release_timed(agv)

class AgvZonePool:
    """Dynamic shared AGV dispatcher per zone/row on each floor (reduces 104 4-floor AGVs to 10/floor)."""
    def __init__(self, entries):
        self.entries=list(entries)
        self.busy={aid:False for aid,_ in self.entries}
        self.to_charger=set()   # AGVs still driving to the charging bay: not free even if the shift-end recharge ended the charge
        self._cond=None
    def _c(self):
        if self._cond is None:self._cond=asyncio.Condition()
        return self._cond
    async def acquire(self,home_xy):
        async with self._c():
            while not STOP_REQUESTED:
                free=[aid for aid,is_busy in self.busy.items() if not is_busy and not _is_agv_charging(aid) and aid not in self.to_charger]
                if free:
                    # Prefer any free AGV already sitting right at this station rack before moving another AGV.
                    at_home=[aid for aid in free if aid in poses and math.dist(poses[aid][:2],home_xy[:2])<0.05]
                    best=at_home[0] if at_home else min(free,key=lambda aid:math.dist(poses[aid][:2],home_xy[:2]) if aid in poses else 1e9)
                    self.busy[best]=True
                    return best
                await self._c().wait()
            return None
    async def release(self,agv_id):
        if agv_id is None or self._cond is None:return
        t_chg_until=None
        if not STOP_REQUESTED:
            t_chg_until,_=_check_agv_needs_charge(agv_id)
        if t_chg_until is not None and not STOP_REQUESTED:
            self.to_charger.add(agv_id)
        async with self._c():
            if agv_id in self.busy:self.busy[agv_id]=False
            self._c().notify_all()
        if t_chg_until is not None and not STOP_REQUESTED:
            async def _wait_charge(aid=agv_id,tu=t_chg_until,pool=self):
                # Move picking/unpack AGV to its floor's perimeter charging bay while charging
                parts=[int(tok) for tok in aid.split('_') if tok.isdigit()]
                fl=parts[0] if parts else 1
                bay_xy=LG.FF.AGV_CHARGING_BAYS_XY[sum(parts)%len(LG.FF.AGV_CHARGING_BAYS_XY)]
                try:
                    await agv_trip(fl,aid,bay_xy,math.pi/2,float(C.get('u1_agv_speed',.45)))
                except Exception:
                    pass
                finally:
                    pool.to_charger.discard(aid)
                    pool.wake_all()
                await engine.until(tu)
                if not STOP_REQUESTED and scheduler.time+1e-6>=tu:
                    _complete_agv_charge(aid)
                    pool.wake_all()
            background_tasks.append(asyncio.create_task(_wait_charge()))
    def wake_all(self):
        if self._cond is None:return
        async def _wakeup():
            async with self._cond:
                self._cond.notify_all()
        try:asyncio.get_running_loop().create_task(_wakeup())
        except RuntimeError:pass

async def rack_swap(floor,agv,home,full_rack,full_contents,store_cell,next_rack,spare_cell,next_contents=None,speed=1.,on_stored=None,on_pickup_spare=None):
    """Shared/station AGV drives empty to home=(x, y, agv_yaw, rack_yaw) if needed, stores full_rack in
    store_cell (claimed empty first), fetches next_rack from spare_cell and brings it back to home."""
    spots=AGV_SPOTS[floor]
    if agv in poses and math.dist(poses[agv][:2],home[:2])>0.05:
        await agv_trip(floor,agv,home[:2],None,speed)
    if STOP_REQUESTED:return
    await spots.claim([cell_key(store_cell)],full_rack)
    await agv_trip(floor,agv,(store_cell['x'],store_cell['y']),None,speed,Load(full_rack,store_cell.get('yaw',0.),full_contents))
    if on_stored:on_stored()
    await agv_trip(floor,agv,(spare_cell['x'],spare_cell['y']),None,speed)
    if on_pickup_spare:on_pickup_spare()
    await agv_trip(floor,agv,home[:2],home[2],speed,Load(next_rack,home[3],next_contents))
    spots.free(cell_key(spare_cell))

K06_TROLLEY_CARTONS={f:{} for f in LG.floors()}

def _k06_release_trolley_cartons(floor,trolley):
    """Hide U1/U2 empty cartons stored on a Khu 06 trolley and return them to their pools when picked up."""
    entry=K06_TROLLEY_CARTONS[floor].pop(trolley,None)
    if not entry:return
    kind,cartons=entry
    tp=poses.get(trolley,(0.,0.,0.,0.))
    send({c:(tp[0],tp[1],-5.,0.) for c in cartons},transmit=not args.fast)
    if kind=='u1':
        for c in cartons:FREE_CARTONS.put_nowait(c)
        if CONTINUOUS_MODE:SLOT_COORD.wake_all()
    elif kind=='u2':
        for c in cartons:FREE_Z05_CARTONS[floor].put_nowait(c)

async def _k06_take_ready(floor,exclude,prefer_loaded=None):
    cond=K06_COND.setdefault(floor,asyncio.Condition())
    async with cond:
        await cond.wait_for(lambda:any(t!=exclude for _,t in K06_READY[floor]))
        loaded_map=K06_TROLLEY_CARTONS[floor]
        k=None
        if prefer_loaded is True:
            k=next((i for i,(_,t) in enumerate(K06_READY[floor]) if t!=exclude and loaded_map.get(t)),None)
        elif prefer_loaded is False:
            k=next((i for i,(_,t) in enumerate(K06_READY[floor]) if t!=exclude and not loaded_map.get(t)),None)
        if k is None:
            k=next(i for i,(_,t) in enumerate(K06_READY[floor]) if t!=exclude)
        return K06_READY[floor].pop(k)

async def _k06_put_ready(floor,slot,trolley):
    cond=K06_COND.setdefault(floor,asyncio.Condition())
    async with cond:
        K06_READY[floor].append((slot,trolley));cond.notify_all()

async def trolley_exchange(floor,agv,home,trolley_pose,trolley,out_contents=None,on_drop=None,in_contents=None,on_pick=None,speed=1.,prefer_loaded=None):
    """Take the station trolley to a free Khu 06 slot, leave it there, collect a waiting trolley from another
    slot and park it at the station mark. Returns the trolley now at the station."""
    spots=AGV_SPOTS[floor];tx,ty,_,tyaw=trolley_pose
    await agv_trip(floor,agv,(tx,ty),None,speed)
    key=await spots.claim([k06_key(s) for s in range(len(LG.K06_SLOTS_XY))],trolley)
    kx,ky,_,kyaw=LG.k06_slot_pose(floor,key[1])
    await agv_trip(floor,agv,(kx,ky),None,speed,Load(trolley,kyaw,out_contents))
    if on_drop:on_drop()
    await _k06_put_ready(floor,key,trolley)
    rkey,rtrolley=await _k06_take_ready(floor,trolley,prefer_loaded=prefer_loaded)
    rx,ry,_,_=LG.k06_slot_pose(floor,rkey[1])
    await agv_trip(floor,agv,(rx,ry),None,speed)
    if on_pick:on_pick(rtrolley)
    await agv_trip(floor,agv,(tx,ty),None,speed,Load(rtrolley,tyaw,in_contents))
    spots.free(rkey)
    await agv_trip(floor,agv,home[:2],home[2],speed)
    return rtrolley

def u1_home(floor,b):
    bx,u1_y,_,_=LG.u1_rack_pose(floor,b);return (bx,u1_y,math.pi/2,0.)
def u2_home(floor,u):
    rx,ry,_,ryaw=LG.u2_rack_pose(floor,u);return (rx,ry,0.,ryaw)
def p1_home(floor,s):
    rx,ry,_,ryaw=LG.p1_rack_pose(floor,s);return (rx,ry,-math.pi/2 if LG.FF.p1_row(s)==0 else 0.,ryaw)

U1_AGV_POOLS={f:AgvZonePool([(f'u1_agv_{f}_{k}',u1_home(f,hb)) for k,hb in enumerate(LG.U1_AGV_HOME_BRANCHES)]) for f in LG.floors()}
U2_AGV_POOLS={f:AgvZonePool([(f'u2_agv_{f}_{k}',u2_home(f,hs)) for k,hs in enumerate(LG.U2_AGV_HOME_STATIONS)]) for f in LG.floors()}
P1_AGV_POOLS={
    (f,row):AgvZonePool([
        (f'p1_agv_{f}_{k}',p1_home(f,hs))
        for k,hs in enumerate(LG.P1_AGV_HOME_STATIONS)
        if LG.FF.p1_row(hs)==row
    ])
    for f in LG.floors() for row in (0,1)
}
for _f in LG.floors():
    if not P1_AGV_POOLS[(_f,0)].entries or not P1_AGV_POOLS[(_f,1)].entries:
        _all_p1=[(f'p1_agv_{_f}_{k}',p1_home(_f,hs)) for k,hs in enumerate(LG.P1_AGV_HOME_STATIONS)]
        P1_AGV_POOLS[(_f,0)]=AgvZonePool(_all_p1)
        P1_AGV_POOLS[(_f,1)]=P1_AGV_POOLS[(_f,0)]

def _init_agv_positions():
    """Initial occupancy: spare racks in their Kho 04 cells; movable trolleys waiting in Khu 06."""
    for f in LG.floors():
        sp=AGV_SPOTS[f]
        for STATE in (U1_STATE,U2_STATE,P1_STATE):
            for (fl,_),st in STATE.items():
                if fl!=f:continue
                for item in st['spares']:sp.occupy(cell_key(item[2]),item[0])
        for k,slot in enumerate(LG.K06_INITIAL_SLOTS):
            name=LG.k06_trolley_name(f,k);poses[name]=LG.k06_slot_pose(f,slot)
            sp.occupy(k06_key(slot),name);K06_READY[f].append((k06_key(slot),name))

async def u1_trolley_swap_cycle(floor,branch,cartons_in_trolley):
    """When the U1 trolley holds 5 empty cartons, a pooled U1 AGV takes it to Khu 06 and brings a waiting trolley back."""
    st=U1_STATE[(floor,branch)];trolley=st['active_trolley']
    def drop():
        # Keep top 2 empty cartons visibly stacked on the trolley in Khu 06; return any extras immediately to FREE_CARTONS.
        kept=list(cartons_in_trolley[-2:])
        for extra_c in cartons_in_trolley[:-2]:
            send({extra_c:(0.,0.,-5.,0.)},transmit=not args.fast)
            FREE_CARTONS.put_nowait(extra_c)
        if cartons_in_trolley[:-2] and CONTINUOUS_MODE:
            SLOT_COORD.wake_all()
        K06_TROLLEY_CARTONS[floor][trolley]=('u1',kept)
        loose_event('U1_TROLLEY_DELIVERED_TO_K06',floor=floor,branch=branch,trolley=trolley)
    hp=u1_home(floor,branch)
    tp=LG.u1_trolley_pose(floor,branch)
    pool=U1_AGV_POOLS[floor]
    agv_id=await pool.acquire(hp[:2])
    if agv_id is None:return
    try:
        st['active_trolley']=await _tracked_agv_mission(
            agv_id,f'UNP-U1T-T{floor}N{branch+1}','Khu Unpack U1','Đổi xe trolley rỗng tại Khu 06',trolley,
            trolley_exchange(floor,agv_id,hp,tp,trolley,
                out_contents=lambda tp:{c:LG.trolley_carton_pose(tp,i) for i,c in enumerate(cartons_in_trolley)},on_drop=drop,
                on_pick=lambda t:_k06_release_trolley_cartons(floor,t),prefer_loaded=False,
                speed=float(C.get('u1_agv_speed',.45))),
            pick_location=f"Bàn U1-T{floor}-N{branch+1} ({tp[0]:.2f}, {tp[1]:.2f})",
            drop_location=f"Khu 06 <-> Bàn U1-T{floor}-N{branch+1}")
    finally:
        await pool.release(agv_id)
    st['trolley_cartons']=[];st['trolley_swaps']+=1
    loose_event('U1_REPLACEMENT_TROLLEY_READY',floor=floor,branch=branch,trolley=st['active_trolley'])

async def u1_agv_swap_cycle(floor,branch,full_rack,meds_on_rack,store_cell,next_rack,spare_cell,old_spare_meds=()):
    """Pooled U1 AGV stores the full rack (+ medicine boxes) in an empty Kho 04 cell and brings the spare rack back."""
    def stored():
        # Keep yellow medicine boxes on full_rack in Kho 04 intact!
        loose_event('AGV_RACK_STORED',floor=floor,branch=branch,rack=full_rack,warehouse='04',cell=[round(store_cell['x'],3),round(store_cell['y'],3)])
    def pickup_spare():
        # Only clear old_spare_meds when AGV actually arrives at spare_cell to pick up next_rack for reuse.
        if old_spare_meds:
            send({m:(spare_cell['x'],spare_cell['y'],-5,0) for m,_,_ in old_spare_meds},transmit=not args.fast)
    loose_event('AGV_REPLACEMENT_RACK_PICKUP',floor=floor,branch=branch,rack=next_rack,from_cell=[round(spare_cell['x'],3),round(spare_cell['y'],3)])
    hp=u1_home(floor,branch)
    pool=U1_AGV_POOLS[floor]
    agv_id=await pool.acquire(hp[:2])
    if agv_id is None:return
    try:
        await _tracked_agv_mission(
            agv_id,f'UNP-U1R-T{floor}N{branch+1}','Khu Unpack U1','Cất rack đầy vào Kho 04 & lấy rack rỗng',full_rack,
            rack_swap(floor,agv_id,hp,full_rack,
                lambda rp:{m:LG.u1_med_on_rack(rp,mi,ts) for m,mi,ts in meds_on_rack},store_cell,next_rack,spare_cell,
                speed=float(C.get('u1_agv_speed',.45)),on_stored=stored,on_pickup_spare=pickup_spare),
            pick_location=f"Bàn U1-T{floor}-N{branch+1} ({hp[0]:.2f}, {hp[1]:.2f})",
            drop_location=f"Kho 04 ({store_cell['x']:.2f}, {store_cell['y']:.2f}) & đổi {next_rack}")
    finally:
        await pool.release(agv_id)
    loose_event('AGV_REPLACEMENT_RACK_READY',floor=floor,branch=branch,rack=next_rack)

_DIVERTER_LOCKS={}

async def sorting_carton_route(name,dest,branch,pts):
    """Belt travel plus an exclusive raise/90-degree transfer/lower cycle per branch."""
    if 'diverter_speed_mps' not in C:
        return await follow_path(name,pts,C['carton_conveyor_speed'])
    await follow_path(name,pts[:-2],C['carton_conveyor_speed'])
    lock=_DIVERTER_LOCKS.setdefault((dest,branch),asyncio.Lock())
    async with lock:
        loose_event('DIVERTER_CYCLE_START',carton=name,floor=dest,branch=branch)
        await engine.until(scheduler.time+float(C['diverter_raise_s']))
        await follow_path(name,pts[-3:-1],float(C['diverter_speed_mps']))
        await engine.until(scheduler.time+float(C['diverter_lower_s']))
        loose_event('DIVERTER_CYCLE_END',carton=name,floor=dest,branch=branch)
    await follow_path(name,pts[-2:],C['carton_conveyor_speed'])

_BELT_NEXT_ENTRY=[0.0]

async def carton_trip(name,dest,branch):
    # Carton belt infeed: one carton per carton_belt_pitch_m of belt (carton length + gap), so a carton waits at the
    # entry until the previous one has moved far enough. All cartons share the belt from the unpack area to the spirals.
    pitch=float(C.get('carton_belt_pitch_m') or 0)
    if pitch>0:
        t_in=max(scheduler.time,_BELT_NEXT_ENTRY[0])
        _BELT_NEXT_ENTRY[0]=t_in+pitch/float(C['carton_conveyor_speed'])
        if t_in>scheduler.time:
            await engine.until(t_in)
    b=branch%len(LG.BRANCHES)
    manual=globals().get('MANUAL_SORTING')
    zone=manual.select(dest) if manual is not None else None
    if zone is not None:
        b=manual.branch
    pts=LG.route(dest,poses[name][0],b)
    await sorting_carton_route(name,dest,b,pts)
    if zone is not None:
        await manual.deliver(dest,b,zone,name)
        return
    # Stop at the sorting-belt end, then worker opens carton and places yellow medicine boxes into the hollow blue tray on the U1 rack.
    loose_event('CARTON_WAITING_UNPACK',carton=name,floor=dest,branch=b)
    u1_wkey=f'u1_{dest}_{b}'
    t_arr_u1=scheduler.time
    async with U1_LOCKS[(dest,b)]:
        t_got_u1=scheduler.time
        if t_got_u1>t_arr_u1:
            tracker.record_worker_wait_span(u1_wkey,t_arr_u1,t_got_u1)
        st=U1_STATE[(dest,b)]
        rack=st['active_rack']
        rack_idx=st['active_rack_idx']
        tray_slot=len(st['cartons'])
        trolley_slot=len(st['trolley_cartons'])%max(1,min(6,TROLLEY_CAP))
        rack_pose=LG.u1_rack_pose(dest,b)
        loose_event('WORKER_OPEN_CARTON',carton=name,floor=dest,branch=b,rack=rack)
        placed_meds=await u1_operator_cycle(dest,b,name,rack_pose,rack_idx,trolley_slot,tray_slot)
        st['cartons'].append((name,placed_meds))
        st['trolley_cartons'].append(name)
        st['trolley_total']=st.get('trolley_total',0)+1
        # Keep top 2 empty cartons visible in the U1 trolley; recycle buried ones immediately so 30-carton odd pallets never starve FREE_CARTONS.
        while len(st['trolley_cartons'])>2:
            recycled_c=st['trolley_cartons'].pop(0)
            send({recycled_c:(0.,0.,-5.,0.)},transmit=not args.fast)
            FREE_CARTONS.put_nowait(recycled_c)
            if CONTINUOUS_MODE:SLOT_COORD.wake_all()
        loose_event('CARTON_PLACED_ON_RACK',carton=name,floor=dest,branch=b,rack=rack,slot=tray_slot,med_boxes=[m[0] for m in placed_meds])
        if len(st['cartons'])>=U1_PER_RACK:
            store_cell=st['empty_cell']
            next_rack,next_rack_idx,spare_cell,old_meds=st['spares'].pop(0)
            carried_meds=[item for _,meds in st['cartons'] for item in meds]
            loose_event('AGV_RACK_PICKUP',floor=dest,branch=b,rack=rack,cartons=[c for c,_ in st['cartons']])
            t_swap0=scheduler.time
            await u1_agv_swap_cycle(dest,b,rack,carried_meds,store_cell,next_rack,spare_cell,old_meds)
            t_swap1=scheduler.time
            if t_swap1>t_swap0:
                tracker.record_worker_wait_span(u1_wkey,t_swap0,t_swap1)
            st['spares'].append((rack,rack_idx,store_cell,carried_meds))
            st['active_rack']=next_rack
            st['active_rack_idx']=next_rack_idx
            st['empty_cell']=spare_cell
            st['cartons']=[]
            st['swaps']+=1
        if st.get('trolley_total',0)>=TROLLEY_CAP:
            st['trolley_total']=0
            t_swap0=scheduler.time
            await u1_trolley_swap_cycle(dest,b,list(st['trolley_cartons']))
            t_swap1=scheduler.time
            if t_swap1>t_swap0:
                tracker.record_worker_wait_span(u1_wkey,t_swap0,t_swap1)
    loose_stats['cartons_delivered']+=1
    loose_stats['per_floor'][dest]=loose_stats['per_floor'].get(dest,0)+1

# ---------------------------------------------------------------- Zone 05 (Unpack Pallet) -> U2 -> Kho 04
async def _z05_move_worker(floor,worker_idx,dur,x=None,y=None,yaw=None,bend=None,arm=None,carry_carton=None,carton_to=None,walk=False):
    wid=LG.z05_worker_id(floor,worker_idx)
    z0=LG.LEVELS[floor-1]
    state=Z05_FLOOR_STATE[floor]['worker_poses'][worker_idx]
    a=dict(state)
    b={'x':a['x'] if x is None else x,'y':a['y'] if y is None else y,
       'yaw':a['yaw'] if yaw is None else a['yaw']+math.atan2(math.sin(yaw-a['yaw']),math.cos(yaw-a['yaw'])),
       'bend':a['bend'] if bend is None else bend,'arm':a['arm'] if arm is None else arm}
    dist=math.hypot(b['x']-a['x'],b['y']-a['y'])
    if walk:
        walk_speed=sample_worker_walk_speed('z05_walk_speed',0.7)
        dur=max(.04,dist/walk_speed)
    steps=max(1,round(dist/STEP)) if walk else 0
    upper_only=(not walk and abs(b['yaw']-a['yaw'])<1e-6 and dist<1e-6)
    c_name=carry_carton or (carton_to[0] if carton_to else None)
    c0=poses[c_name] if c_name else None
    def at(q):
        k={key:a[key]+(b[key]-a[key])*q for key in a}
        out=LG.operator_pose(wid,k['x'],k['y'],k['yaw'],k['bend'],k['arm'],.35*math.sin(math.pi*steps*q) if walk else 0.,z0=z0,upper_only=upper_only)
        if carry_carton:
            out[carry_carton]=LG.held_carton(k['x'],k['y'],k['yaw'],k['bend'],k['arm'],z0=z0)
        elif carton_to is not None:
            t_name,t_pose=carton_to
            out[t_name]=tuple(c0[j]+(t_pose[j]-c0[j])*q for j in range(4))
        return out
    end=at(1.)
    await engine.move(end,duration=max(.04,dur),transform=at,shape=(lambda t:t) if walk else blend,exact=True)
    state.update(b)

_Z05_PACE_T={}

async def _z05_operator_deliver_one(floor,worker_idx,batch,carton,stack_pos,u2_idx,wait_intervals=None):
    """Zone 05 worker_idx (0 or 1) walks at constant speed z05_walk_speed to batch['spot_xy'] (whichever Zone 05
    unpack zone has goods), picks carton, walks at constant speed z05_walk_speed to U2 station u2_idx (0..5),
    and places the carton on the floor in front of the U2 worker."""
    z0=LG.LEVELS[floor-1]
    state=Z05_FLOOR_STATE[floor]['worker_poses'][worker_idx]
    px,py,pyaw=LG.z05_pallet_side(batch['spot_xy'],worker_idx)
    raw_drop=LG.u2_carton_drop_pose(floor,u2_idx)
    dx_stand,dy_stand,dyaw=raw_drop[0]+.52,raw_drop[1],math.pi
    reach=LG.reach_for(stack_pos[2]-z0)
    drop_bend,drop_arm=.84,.54
    if args.fast and getattr(args,'step_dt',None) and args.step_dt>=0.25:
        walk_speed=sample_worker_walk_speed('z05_walk_speed',0.7)
        d1=math.hypot(px-state['x'],py-state['y'])
        t_pick=(0.22+d1/walk_speed if d1>1e-3 else 0.0)+0.18+0.55+0.25+0.40
        base_t=max(scheduler.time,_Z05_PACE_T.get((floor,worker_idx),scheduler.time))
        tgt1=base_t+t_pick
        _Z05_PACE_T[(floor,worker_idx)]=tgt1
        await engine.until(tgt1)
        if not batch['items']:
            if not batch.get('is_partial') and batch.get('hide_deck_on_picked',True):
                send({batch['deck']:(batch['spot_xy'][0],batch['spot_xy'][1],-5,0)},transmit=False)
            pe=batch.get('picked_event')
            if pe is not None:
                pe.set()
        d2=math.hypot(dx_stand-px,dy_stand-py)
        t_walk=0.22+(d2/walk_speed if d2>1e-3 else 0.04)+0.18
        tgt2=max(scheduler.time,tgt1+t_walk)
        _Z05_PACE_T[(floor,worker_idx)]=tgt2
        await engine.until(tgt2)
        t_u2w0=scheduler.time
        async with U2_DELIVERY_LOCKS[(floor,u2_idx)]:
            t_u2w1=scheduler.time
            if wait_intervals is not None and t_u2w1>t_u2w0:
                wait_intervals.append((t_u2w0,t_u2w1))
            tgt3=max(scheduler.time,_Z05_PACE_T[(floor,worker_idx)]+0.95)
            _Z05_PACE_T[(floor,worker_idx)]=tgt3
            await engine.until(tgt3)
            slot_off=(0.0,-0.28,0.28)[Z05_FLOOR_STATE[floor]['u2_queued'][u2_idx]%3]
            drop_pose=(raw_drop[0],raw_drop[1]+slot_off,raw_drop[2],raw_drop[3])
            send({carton:drop_pose},transmit=False)
            state.update({'x':dx_stand,'y':dy_stand,'yaw':dyaw,'bend':0.,'arm':0.})
            Z05_FLOOR_STATE[floor]['u2_queued'][u2_idx]+=1
            loose_event('Z05_CARTON_DELIVERED_TO_U2',job=batch['job'],floor=floor,zone=batch['zone'],worker=worker_idx,carton=carton,u2_station=u2_idx)
            t=asyncio.create_task(u2_carton_trip(floor,u2_idx,carton,batch['job']))
            Z05_FLOOR_STATE[floor]['u2_active_task'][u2_idx]=t
            background_tasks.append(t)
            batch['u2_tasks'].append(t)
            if len(batch['u2_tasks'])>=batch['total_items']:
                batch['done_event'].set()
        return
    if math.hypot(px-state['x'],py-state['y'])>1e-3:
        head_to_pallet=math.atan2(py-state['y'],px-state['x'])
        await _z05_move_worker(floor,worker_idx,.22,yaw=head_to_pallet)
        await _z05_move_worker(floor,worker_idx,0.,x=px,y=py,walk=True)
    await _z05_move_worker(floor,worker_idx,.18,yaw=pyaw)
    await _z05_move_worker(floor,worker_idx,.55,bend=reach[0],arm=reach[1])
    grab=LG.held_carton(px,py,pyaw,*reach,z0=z0)
    await _z05_move_worker(floor,worker_idx,.25,carton_to=(carton,grab))
    await _z05_move_worker(floor,worker_idx,.40,bend=CARRY[0],arm=CARRY[1],carry_carton=carton)
    if not batch['items']:
        if not batch.get('is_partial') and batch.get('hide_deck_on_picked',True):
            send({batch['deck']:(batch['spot_xy'][0],batch['spot_xy'][1],-5,0)},transmit=not args.fast)
        pe=batch.get('picked_event')
        if pe is not None:
            pe.set()
    head_to_u2=math.atan2(dy_stand-py,dx_stand-px)
    await _z05_move_worker(floor,worker_idx,.22,yaw=head_to_u2,carry_carton=carton)
    await _z05_move_worker(floor,worker_idx,0.,x=dx_stand,y=dy_stand,carry_carton=carton,walk=True)
    await _z05_move_worker(floor,worker_idx,.18,yaw=dyaw,carry_carton=carton)
    t_u2w0=scheduler.time
    async with U2_DELIVERY_LOCKS[(floor,u2_idx)]:
        t_u2w1=scheduler.time
        if wait_intervals is not None and t_u2w1>t_u2w0:
            wait_intervals.append((t_u2w0,t_u2w1))
        slot_off=(0.0,-0.28,0.28)[Z05_FLOOR_STATE[floor]['u2_queued'][u2_idx]%3]
        drop_pose=(raw_drop[0],raw_drop[1]+slot_off,raw_drop[2],raw_drop[3])
        await _z05_move_worker(floor,worker_idx,.40,bend=drop_bend,arm=drop_arm,carry_carton=carton)
        await _z05_move_worker(floor,worker_idx,.25,carton_to=(carton,drop_pose))
        await _z05_move_worker(floor,worker_idx,.30,bend=0.,arm=0.)
        Z05_FLOOR_STATE[floor]['u2_queued'][u2_idx]+=1
        loose_event('Z05_CARTON_DELIVERED_TO_U2',job=batch['job'],floor=floor,zone=batch['zone'],worker=worker_idx,carton=carton,u2_station=u2_idx)
        t=asyncio.create_task(u2_carton_trip(floor,u2_idx,carton,batch['job']))
        Z05_FLOOR_STATE[floor]['u2_active_task'][u2_idx]=t
        background_tasks.append(t)
        batch['u2_tasks'].append(t)
        if len(batch['u2_tasks'])>=batch['total_items']:
            batch['done_event'].set()

async def z05_operator_deliver_one(floor,worker_idx,*args,**kwargs):
    wait_intervals=[]
    return await _run_busy_worker(LG.z05_worker_id(floor,worker_idx),f'z05_{floor}_{worker_idx}',_z05_operator_deliver_one(floor,worker_idx,*args,wait_intervals=wait_intervals,**kwargs),wait_intervals=wait_intervals)

async def z05_worker_loop(floor,worker_idx):
    """Flexible Zone 05 worker coroutine: moves to whichever Zone 05 unpack zone (0 or 1) has cartons waiting,
    acquires Z05_WORKER_LOCKS per single carton (never across whole batches or U2 waits), and yields immediately
    whenever a pallet jack job needs to pull a waiting pallet from the output gate or return a partial pallet."""
    fst=Z05_FLOOR_STATE[floor]
    n_u2=len(LG.U2_WORKERS)
    while not STOP_REQUESTED:
        if Z05_JACK_PENDING[(floor,worker_idx)]>0:
            async with _z05_jack_cond():
                while Z05_JACK_PENDING[(floor,worker_idx)]>0 and not STOP_REQUESTED:
                    await _z05_jack_cond().wait()
            if STOP_REQUESTED:break
        batch=None
        n_zones=max(1,len(UNPACK_SPOTS))
        w_per_zone=max(1,len(LG.Z05_WORKERS)//n_zones)
        own_zone=min(n_zones-1,worker_idx//w_per_zone)
        zone_order=[own_zone]+[z for z in range(n_zones) if z!=own_zone]
        local_slot=worker_idx%w_per_zone
        for z_cand in zone_order:
            n_sp=len(UNPACK_SPOTS[z_cand])
            spot_order=sorted(range(n_sp),key=lambda s:(s-local_slot)%max(1,n_sp))
            for s_cand in spot_order:
                b_cand=fst['spots'].get((z_cand,s_cand))
                if b_cand is not None and b_cand['items']:
                    batch=b_cand
                    break
            if batch is not None:
                break
        if batch is None:
            if Z05_JACK_PENDING[(floor,worker_idx)]==0:
                async with Z05_WORKER_LOCKS[(floor,worker_idx)]:
                    if Z05_JACK_PENDING[(floor,worker_idx)]==0 and not any(
                        b_c is not None and b_c['items'] for b_c in fst['spots'].values()
                    ):
                        sx,sy,syaw,_=LG.z05_station(floor,worker_idx)
                        state=fst['worker_poses'][worker_idx]
                        if math.hypot(sx-state['x'],sy-state['y'])>1e-3:
                            head_home=math.atan2(sy-state['y'],sx-state['x'])
                            await _z05_move_worker(floor,worker_idx,.22,yaw=head_home)
                            await _z05_move_worker(floor,worker_idx,0.,x=sx,y=sy,walk=True)
                        await _z05_move_worker(floor,worker_idx,.18,yaw=syaw,bend=0.,arm=0.)
            if not any(b_c is not None and b_c['items'] for b_c in fst['spots'].values()):
                break
            continue
        u2_idx=None
        t_fw0=scheduler.time
        cond=_u2_floor_cond(floor)
        while u2_idx is None and not STOP_REQUESTED:
            if Z05_JACK_PENDING[(floor,worker_idx)]>0:
                break
            best_cand=None;best_load=U2_STAGING_CAP
            for k in range(n_u2):
                cand=(fst['next_u2']+k)%n_u2
                load=fst['u2_queued'][cand]+(1 if fst['u2_reserved'][cand] else 0)
                if load<best_load:
                    best_load=load;best_cand=cand
                    if load==0:
                        break
            if best_cand is not None:
                u2_idx=best_cand
                fst['u2_reserved'][u2_idx]=True
                fst['next_u2']=(u2_idx+1)%n_u2
                break
            async with cond:
                if STOP_REQUESTED or Z05_JACK_PENDING[(floor,worker_idx)]>0:
                    break
                if any((fst['u2_queued'][c]+(1 if fst['u2_reserved'][c] else 0))<U2_STAGING_CAP for c in range(n_u2)):
                    continue
                await cond.wait()
        t_fw1=scheduler.time
        if t_fw1>t_fw0:
            tracker.record_worker_wait_span(f'z05_{floor}_{worker_idx}',t_fw0,t_fw1)
        if STOP_REQUESTED:
            if u2_idx is not None:
                fst['u2_reserved'][u2_idx]=False
            break
        if u2_idx is None:
            continue
        try:
            if Z05_JACK_PENDING[(floor,worker_idx)]>0 or not batch['items']:
                continue
            async with Z05_WORKER_LOCKS[(floor,worker_idx)]:
                if Z05_JACK_PENDING[(floor,worker_idx)]>0 or not batch['items']:
                    continue
                carton,stack_pos=batch['items'].pop(0)
                await z05_operator_deliver_one(floor,worker_idx,batch,carton,stack_pos,u2_idx)
        finally:
            fst['u2_reserved'][u2_idx]=False

_U2_PACE_T={}

async def _u2_operator_cycle(floor,u2_idx,carton,rack_pose,rack_idx,trolley_slot,tray_slot=0):
    """U2 put-away worker at (floor, u2_idx):
    1. Bends down and opens the carton placed on the floor in front of them, revealing 3 yellow medicine boxes inside.
    2. Picks each yellow medicine box (3 turns) from the carton on the ground, turns 180 deg, and places it into the hollow blue tray on the U2 rack behind them.
    3. Picks up the empty carton shell from the floor and places it into the adjacent U2 Trolley."""
    wid=LG.u2_worker_id(floor,u2_idx)
    sx,sy,syaw,z0=LG.u2_station(floor,u2_idx)
    open_s=float(C.get('u2_open_carton_s',4.0))
    pick_s=float(C.get('u2_pick_box_s',6.0))
    d=[f*pick_s for f in U1_PHASES]
    pick_x=sx+.22;pick_bend,pick_arm=.86,.52
    place_x=sx-.10;place_bend,place_arm=.14,1.14
    med_count=int(C.get('u2_med_boxes_per_carton',LG.U1_MED_PER_CARTON))
    med_offset=tray_slot*med_count
    med_names=[f'u2_med_{floor}_{u2_idx}_{rack_idx}_{med_offset+m}' for m in range(med_count)]
    # u2_workers_per_station: N workers share one U2 station (same rack / trolley), so one carton takes 1/N of the time.
    n_workers=max(1,int(C.get('u2_workers_per_station') or 1))
    if args.fast and getattr(args,'step_dt',None) and args.step_dt>=0.25:
        total_dur=(open_s+_units_per_carton(med_count)*pick_s+sum(U1_PHASES[:7])*pick_s)/n_workers
        base_t=max(scheduler.time,_U2_PACE_T.get((floor,u2_idx),scheduler.time))
        tgt_t=base_t+total_dur
        _U2_PACE_T[(floor,u2_idx)]=tgt_t
        await engine.until(tgt_t)
        placed=[];updates={}
        for m,m_name in enumerate(med_names):
            box_i=1 if med_count==1 else m
            updates[m_name]=LG.u1_med_on_rack(rack_pose,box_i,tray_slot)
            placed.append((m_name,box_i,tray_slot))
            loose_event('U2_MED_BOX_PLACED_IN_TRAY',carton=carton,med_box=m_name,box_index=m,floor=floor,u2_station=u2_idx)
        t_pose=LG.u2_trolley_pose(floor,u2_idx)
        updates[carton]=LG.trolley_carton_pose(t_pose,trolley_slot)
        send(updates,transmit=False)
        loose_event('U2_EMPTY_CARTON_IN_TROLLEY',carton=carton,floor=floor,u2_station=u2_idx,slot=trolley_slot)
        return placed
    c_pose=poses[carton]
    state={'x':sx,'y':sy,'yaw':syaw,'bend':0.,'arm':0.}
    async def phase(dur,x=None,y=None,yaw=None,bend=None,arm=None,carry_item=None,item_to=None,walk=False):
        a=dict(state);b={'x':a['x'] if x is None else x,'y':a['y'] if y is None else y,
             'yaw':a['yaw'] if yaw is None else a['yaw']+math.atan2(math.sin(yaw-a['yaw']),math.cos(yaw-a['yaw'])),
             'bend':a['bend'] if bend is None else bend,'arm':a['arm'] if arm is None else arm}
        dist_w=math.hypot(b['x']-a['x'],b['y']-a['y'])
        steps=max(1,round(dist_w/STEP)) if walk else 0
        eff_dur=max(dur,dist_w/sample_worker_walk_speed()) if (walk and dist_w>1e-3) else dur
        upper_only=not walk
        item_name=carry_item or (item_to[0] if item_to else None)
        i0=poses[item_name] if item_name else None
        def at(q):
            k={key:a[key]+(b[key]-a[key])*q for key in a}
            out=LG.operator_pose(wid,k['x'],k['y'],k['yaw'],k['bend'],k['arm'],.30*math.sin(math.pi*steps*q) if walk else 0.,z0=z0,upper_only=upper_only)
            if carry_item:
                out[carry_item]=LG.held_carton(k['x'],k['y'],k['yaw'],k['bend'],k['arm'],z0=z0)
            elif item_to is not None:
                t_name,t_pose=item_to
                arc_z=0.06*math.sin(math.pi*q) if ('med' in t_name or 'carton' in t_name) else 0.
                cz=i0[2]+(t_pose[2]-i0[2])*q+arc_z
                out[t_name]=(i0[0]+(t_pose[0]-i0[0])*q,i0[1]+(t_pose[1]-i0[1])*q,cz,i0[3]+(t_pose[3]-i0[3])*q)
            return out
        end=at(1.)
        await engine.move(end,duration=max(.04,eff_dur),transform=at,shape=(lambda t:t) if walk else blend,exact=True)
        state.update(b)
    # 1. Step to carton on the ground and bend down to open it, revealing 3 yellow medicine boxes inside
    await phase(open_s*.45,x=pick_x,bend=pick_bend,arm=pick_arm,walk=True)
    send({med_names[m]:LG.u2_med_in_carton(c_pose,m) for m in range(med_count)},transmit=not args.fast)
    await phase(open_s*.55,x=pick_x,bend=pick_bend-.06,arm=pick_arm+.12)
    # 2. Pick each yellow medicine box (3 turns), turn 180 deg, and place into the hollow blue tray on the U2 rack
    placed=[]
    for m,m_name in enumerate(med_names):
        box_i=1 if med_count==1 else m
        target_on_rack=LG.u1_med_on_rack(rack_pose,box_i,tray_slot)
        place_yaw=math.atan2(target_on_rack[1]-sy,target_on_rack[0]-sx)
        await phase(d[0],x=pick_x,y=sy,yaw=syaw,bend=pick_bend,arm=pick_arm,walk=True)
        grab=LG.held_carton(pick_x,sy,syaw,pick_bend,pick_arm,z0=z0)
        await phase(d[1],item_to=(m_name,grab))
        await phase(d[2],x=sx,y=sy,bend=CARRY[0],arm=CARRY[1],carry_item=m_name,walk=True)
        await phase(d[3],yaw=place_yaw,carry_item=m_name)
        await phase(d[4],x=place_x,y=target_on_rack[1],bend=place_bend,arm=place_arm,carry_item=m_name,walk=True)
        await phase(d[5],item_to=(m_name,target_on_rack))
        placed.append((m_name,box_i,tray_slot))
        loose_event('U2_MED_BOX_PLACED_IN_TRAY',carton=carton,med_box=m_name,box_index=m,floor=floor,u2_station=u2_idx)
        await phase(d[6],x=sx,y=sy,bend=0.,arm=0.,walk=True)
        await phase(d[7],yaw=syaw)
    # The other units of the carton: same pick from the carton -> turn -> place on the rack (no box models).
    rest_on_rack=LG.u1_med_on_rack(rack_pose,1,tray_slot)
    rest_yaw=math.atan2(rest_on_rack[1]-sy,rest_on_rack[0]-sx)
    async def gesture(g):
        await phase(g*.22,yaw=syaw,bend=pick_bend,arm=pick_arm)
        await phase(g*.13,bend=CARRY[0],arm=CARRY[1])
        await phase(g*.22,yaw=rest_yaw)
        await phase(g*.18,bend=place_bend,arm=place_arm)
        await phase(g*.25,yaw=syaw,bend=0.,arm=0.)
    await _wait_extra_units(med_count,pick_s/n_workers,gesture)
    # 3. Pick up the empty carton shell from the floor and place it into the adjacent U2 Trolley
    t_pose=LG.u2_trolley_pose(floor,u2_idx)
    target_in_trolley=LG.trolley_carton_pose(t_pose,trolley_slot)
    t_yaw=math.atan2(target_in_trolley[1]-sy,target_in_trolley[0]-sx)
    await phase(d[0],x=pick_x,y=sy,yaw=syaw,bend=pick_bend,arm=pick_arm,walk=True)
    grab_c=LG.held_carton(pick_x,sy,syaw,pick_bend,pick_arm,z0=z0)
    await phase(d[1],item_to=(carton,grab_c))
    await phase(d[2],x=sx,y=sy,bend=CARRY[0],arm=CARRY[1],carry_item=carton,walk=True)
    await phase(d[3],yaw=t_yaw,carry_item=carton)
    reach_bend,reach_arm=LG.reach_for(target_in_trolley[2]-z0)
    await phase(d[4],bend=reach_bend,arm=reach_arm,carry_item=carton)
    await phase(d[5],item_to=(carton,target_in_trolley))
    await phase(d[6],x=sx,y=sy,yaw=syaw,bend=0.,arm=0.)
    loose_event('U2_EMPTY_CARTON_IN_TROLLEY',carton=carton,floor=floor,u2_station=u2_idx,slot=trolley_slot)
    return placed

async def u2_operator_cycle(floor,u2_idx,*args,**kwargs):
    return await _run_busy_worker(LG.u2_worker_id(floor,u2_idx),f'u2_{floor}_{u2_idx}',_u2_operator_cycle(floor,u2_idx,*args,**kwargs))

async def u2_trolley_swap_cycle(floor,u2_idx,cartons_in_trolley,background=False):
    """When the U2 trolley holds 5 empty cartons, a pooled U2 AGV takes it to Khu 06 and brings a waiting trolley back."""
    st=U2_STATE[(floor,u2_idx)];trolley=st['active_trolley']
    def drop():
        # Keep top 2 empty cartons visibly stacked on the trolley in Khu 06; return extras immediately to FREE_Z05_CARTONS.
        kept=list(cartons_in_trolley[-2:])
        for extra_c in cartons_in_trolley[:-2]:
            send({extra_c:(0.,0.,-5.,0.)},transmit=not args.fast)
            FREE_Z05_CARTONS[floor].put_nowait(extra_c)
        K06_TROLLEY_CARTONS[floor][trolley]=('u2',kept)
        loose_event('U2_TROLLEY_DELIVERED_TO_K06',floor=floor,u2_station=u2_idx,trolley=trolley)
    hp=u2_home(floor,u2_idx)
    tp=LG.u2_trolley_pose(floor,u2_idx)
    pool=U2_AGV_POOLS[floor]
    agv_id=await pool.acquire(hp[:2])
    if agv_id is None:return
    try:
        st['active_trolley']=await _tracked_agv_mission(
            agv_id,f'UNP-U2T-T{floor}S{u2_idx+1}','Khu Unpack U2 (Zone 05)','Đổi xe trolley rỗng U2 tại Khu 06',trolley,
            trolley_exchange(floor,agv_id,hp,tp,trolley,
                out_contents=lambda tp:{c:LG.trolley_carton_pose(tp,i) for i,c in enumerate(cartons_in_trolley)},on_drop=drop,
                on_pick=lambda t:_k06_release_trolley_cartons(floor,t),prefer_loaded=False,
                speed=float(C.get('u2_agv_speed',C.get('u1_agv_speed',.45)))),
            pick_location=f"Trạm U2-T{floor}-S{u2_idx+1} ({tp[0]:.2f}, {tp[1]:.2f})",
            drop_location=f"Khu 06 <-> Trạm U2-T{floor}-S{u2_idx+1}")
    finally:
        await pool.release(agv_id)
    if not background:   # background swap: the station already started an empty list on its spare trolley
        st['trolley_cartons']=[]
    st['trolley_swaps']+=1
    loose_event('U2_REPLACEMENT_TROLLEY_READY',floor=floor,u2_station=u2_idx,trolley=st['active_trolley'])

async def u2_agv_swap_cycle(floor,u2_idx,full_rack,meds_on_rack,store_cell,next_rack,spare_cell,old_spare_meds=()):
    """Pooled U2 AGV stores the full rack (+ medicine boxes) in an empty Kho 04 cell and brings the spare rack back."""
    def stored():
        # Keep yellow medicine boxes on full_rack in Kho 04 intact!
        loose_event('U2_AGV_RACK_STORED',floor=floor,u2_station=u2_idx,rack=full_rack,warehouse='04',cell=[round(store_cell['x'],3),round(store_cell['y'],3)])
    def pickup_spare():
        # Only clear old_spare_meds when AGV actually arrives at spare_cell to pick up next_rack for reuse.
        if old_spare_meds:
            send({m:(spare_cell['x'],spare_cell['y'],-5,0) for m,_,_ in old_spare_meds},transmit=not args.fast)
    loose_event('U2_AGV_REPLACEMENT_RACK_PICKUP',floor=floor,u2_station=u2_idx,rack=next_rack,from_cell=[round(spare_cell['x'],3),round(spare_cell['y'],3)])
    hp=u2_home(floor,u2_idx)
    pool=U2_AGV_POOLS[floor]
    agv_id=await pool.acquire(hp[:2])
    if agv_id is None:return
    try:
        await _tracked_agv_mission(
            agv_id,f'UNP-U2R-T{floor}S{u2_idx+1}','Khu Unpack U2 (Zone 05)','Cất rack U2 vào Kho 04 & lấy rack rỗng',full_rack,
            rack_swap(floor,agv_id,hp,full_rack,
                lambda rp:{m:LG.u1_med_on_rack(rp,mi,ts) for m,mi,ts in meds_on_rack},store_cell,next_rack,spare_cell,
                speed=float(C.get('u2_agv_speed',C.get('u1_agv_speed',.45))),on_stored=stored,on_pickup_spare=pickup_spare),
            pick_location=f"Trạm U2-T{floor}-S{u2_idx+1} ({hp[0]:.2f}, {hp[1]:.2f})",
            drop_location=f"Kho 04 ({store_cell['x']:.2f}, {store_cell['y']:.2f}) & đổi {next_rack}")
    finally:
        await pool.release(agv_id)
    loose_event('U2_AGV_REPLACEMENT_RACK_READY',floor=floor,u2_station=u2_idx,rack=next_rack)

async def u2_carton_trip(floor,u2_idx,carton,job):
    """U2 station cycle once a carton has been placed on the floor in front of U2 worker u2_idx."""
    u2_wkey=f'u2_{floor}_{u2_idx}'
    fst=Z05_FLOOR_STATE[floor]
    try:
        t_arr_u2=scheduler.time
        async with U2_LOCKS[(floor,u2_idx)]:
            t_got_u2=scheduler.time
            if t_got_u2>t_arr_u2:
                tracker.record_worker_wait_span(u2_wkey,t_arr_u2,t_got_u2)
            st=U2_STATE[(floor,u2_idx)]
            rack=st['active_rack']
            rack_idx=st['active_rack_idx']
            tray_slot=len(st['cartons'])
            trolley_slot=len(st['trolley_cartons'])%max(1,min(6,TROLLEY_CAP))
            rack_pose=LG.u2_rack_pose(floor,u2_idx)
            loose_event('U2_WORKER_OPEN_CARTON',job=job,carton=carton,floor=floor,u2_station=u2_idx,rack=rack)
            placed_meds=await u2_operator_cycle(floor,u2_idx,carton,rack_pose,rack_idx,trolley_slot,tray_slot)
            st['cartons'].append((carton,placed_meds))
            st['trolley_cartons'].append(carton)
            st['trolley_total']=st.get('trolley_total',0)+1
            while len(st['trolley_cartons'])>2:
                recycled_c=st['trolley_cartons'].pop(0)
                send({recycled_c:(0.,0.,-5.,0.)},transmit=not args.fast)
                FREE_Z05_CARTONS[floor].put_nowait(recycled_c)
            loose_event('U2_CARTON_PLACED_ON_RACK',job=job,carton=carton,floor=floor,u2_station=u2_idx,rack=rack,slot=tray_slot,med_boxes=[m[0] for m in placed_meds])
            spare=bool(C.get('u2_spare_rack_trolley'))
            async def _wait_exchange(key):
                # the spare is in use and the AGV has not brought the next one yet: the worker waits for it
                prev=st.get(key)
                if prev is not None and not prev.done():
                    t_sw0=scheduler.time
                    await prev
                    if scheduler.time>t_sw0:tracker.record_worker_wait_span(u2_wkey,t_sw0,scheduler.time)
            if len(st['cartons'])>=U2_PER_RACK:
                if spare:await _wait_exchange('rack_swap_task')
                store_cell=st['empty_cell']
                next_rack,next_rack_idx,spare_cell,old_meds=st['spares'].pop(0)
                carried_meds=[item for _,meds in st['cartons'] for item in meds]
                loose_event('U2_AGV_RACK_PICKUP',job=job,floor=floor,u2_station=u2_idx,rack=rack,cartons=[c for c,_ in st['cartons']])
                if spare:
                    # Spare rack position: the worker goes on with the spare rack at once; the AGV takes the full rack to
                    # Kho 04 and brings the next spare behind the worker.
                    async def _rack_swap_bg(rack=rack,rack_idx=rack_idx,carried=carried_meds,store_cell=store_cell,
                                            next_rack=next_rack,spare_cell=spare_cell,old_meds=old_meds):
                        async with st['swap_lock']:
                            await u2_agv_swap_cycle(floor,u2_idx,rack,carried,store_cell,next_rack,spare_cell,old_meds)
                        st['spares'].append((rack,rack_idx,store_cell,carried))
                    st['rack_swap_task']=asyncio.create_task(_rack_swap_bg())
                    background_tasks.append(st['rack_swap_task'])
                else:
                    t_swap0=scheduler.time
                    await u2_agv_swap_cycle(floor,u2_idx,rack,carried_meds,store_cell,next_rack,spare_cell,old_meds)
                    t_swap1=scheduler.time
                    if t_swap1>t_swap0:
                        tracker.record_worker_wait_span(u2_wkey,t_swap0,t_swap1)
                    st['spares'].append((rack,rack_idx,store_cell,carried_meds))
                st['active_rack']=next_rack
                st['active_rack_idx']=next_rack_idx
                st['empty_cell']=spare_cell
                st['cartons']=[]
                st['swaps']+=1
            if st.get('trolley_total',0)>=TROLLEY_CAP:
                st['trolley_total']=0
                if spare:
                    # Spare trolley: the full trolley of empty cartons leaves while the worker fills the spare one.
                    await _wait_exchange('trolley_swap_task')
                    snap=list(st['trolley_cartons']);st['trolley_cartons']=[]
                    async def _trolley_swap_bg(snap=snap):
                        async with st['swap_lock']:
                            await u2_trolley_swap_cycle(floor,u2_idx,snap,background=True)
                    st['trolley_swap_task']=asyncio.create_task(_trolley_swap_bg())
                    background_tasks.append(st['trolley_swap_task'])
                else:
                    t_swap0=scheduler.time
                    await u2_trolley_swap_cycle(floor,u2_idx,list(st['trolley_cartons']))
                    t_swap1=scheduler.time
                    if t_swap1>t_swap0:
                        tracker.record_worker_wait_span(u2_wkey,t_swap0,t_swap1)
    finally:
        fst['u2_queued'][u2_idx]=max(0,fst['u2_queued'][u2_idx]-1)
        cond=fst.get('u2_cond')
        if cond is not None:
            async with cond:
                cond.notify_all()

# ---------------------------------------------------------------- Khu P1 (14 Picking Stations: North 0..6 & West 7..13) <-> Kho 04 & Khu 06
_P1_PACE_T={}

async def _p1_operator_cycle(floor,st_idx,carton,rack_idx,tray_slot=0):
    """P1 picking worker at (floor, st_idx):
    1. Turns to the P1 Trolley (at st['mark']), picks 1 empty carton shell, and places it onto the working edge of the desk.
    2. Picks 3 yellow medicine box clusters (m=0..2) from tray_slot on the loaded Rack in front of the station and places them into the carton on the desk.
    3. Picks up the packed carton, moves it aside onto the far end of the desk, and the packed carton disappears."""
    wid=LG.p1_worker_id(floor,st_idx)
    st=P1_STATE[(floor,st_idx)]
    sx,sy,syaw,z0=LG.p1_station(floor,st_idx)
    rx,ry,_,_=LG.p1_rack_pose(floor,st_idx)
    tx,ty,_,_=LG.p1_trolley_pose(floor,st_idx)
    active_c_pose=LG.p1_active_carton_pose(floor,st_idx)
    aside_c_pose=LG.p1_aside_carton_pose(floor,st_idx)
    if st.get('aside_carton'):
        prev_c,prev_meds=st.pop('aside_carton')
        send({prev_c:(aside_c_pose[0],aside_c_pose[1],-5,0),**{m:(aside_c_pose[0],aside_c_pose[1],-5,0) for m in prev_meds}},transmit=not args.fast)
    pick_s=float(C.get('p1_pick_box_s',4.5))
    d=[f*pick_s for f in U1_PHASES]
    med_count=int(C.get('p1_med_boxes_per_carton',LG.U1_MED_PER_CARTON))
    med_offset=tray_slot*med_count
    med_names=[f'p1_med_{floor}_{st_idx}_{med_offset+m}' for m in range(med_count)]
    if args.fast and getattr(args,'step_dt',None) and args.step_dt>=0.25:
        total_dur=_p1_pack_carton_s() or (_units_per_carton(med_count)+2)*sum(U1_PHASES[:5])*pick_s/_p1_workers()
        walking=_p1_walk_breakdown(floor,st_idx) if C.get('measure_p1_walking') else None
        if walking:
            total_dur+=max(0.,walking[1]-float(C.get('p1_carton_handle_s') or 0))/_p1_workers()
        base_t=max(scheduler.time,_P1_PACE_T.get((floor,st_idx),scheduler.time))
        tgt_t=base_t+total_dur
        _P1_PACE_T[(floor,st_idx)]=tgt_t
        await engine.until(tgt_t)
        if walking:
            P1_WALK_RECORDS.append({'floor':floor,'station':st_idx,'end_s':scheduler.time,
                                    'distance_m':walking[0],'walking_s':walking[1]/_p1_workers()})
        send({carton:aside_c_pose,**{m_name:LG.p1_med_in_carton(aside_c_pose,m) for m,m_name in enumerate(med_names)}},transmit=False)
        loose_event('P1_PACKED_CARTON_COMPLETED',floor=floor,p1_station=st_idx,carton=carton)
        st['aside_carton']=(carton,list(med_names))
        return
    state={'x':sx,'y':sy,'yaw':syaw,'bend':0.,'arm':0.}
    async def phase(dur,x=None,y=None,yaw=None,bend=None,arm=None,carry_item=None,item_to=None,walk=False,pack_meds=False):
        a=dict(state);b={'x':a['x'] if x is None else x,'y':a['y'] if y is None else y,
             'yaw':a['yaw'] if yaw is None else a['yaw']+math.atan2(math.sin(yaw-a['yaw']),math.cos(yaw-a['yaw'])),
             'bend':a['bend'] if bend is None else bend,'arm':a['arm'] if arm is None else arm}
        dist_w=math.hypot(b['x']-a['x'],b['y']-a['y'])
        steps=max(1,round(dist_w/STEP)) if walk else 0
        eff_dur=max(dur,dist_w/sample_worker_walk_speed()) if (walk and dist_w>1e-3) else dur
        upper_only=not walk
        item_name=carry_item or (item_to[0] if item_to else None)
        i0=poses[item_name] if item_name else None
        def at(q):
            k={key:a[key]+(b[key]-a[key])*q for key in a}
            out=LG.operator_pose(wid,k['x'],k['y'],k['yaw'],k['bend'],k['arm'],.30*math.sin(math.pi*steps*q) if walk else 0.,z0=z0,upper_only=upper_only)
            if carry_item:
                out[carry_item]=LG.held_carton(k['x'],k['y'],k['yaw'],k['bend'],k['arm'],z0=z0)
                if pack_meds and carry_item==carton:
                    for m,m_name in enumerate(med_names):
                        out[m_name]=LG.p1_med_in_carton(out[carton],m)
            elif item_to is not None:
                t_name,t_pose=item_to
                arc_z=0.06*math.sin(math.pi*q) if ('med' in t_name or 'carton' in t_name) else 0.
                cz=i0[2]+(t_pose[2]-i0[2])*q+arc_z
                out[t_name]=(i0[0]+(t_pose[0]-i0[0])*q,i0[1]+(t_pose[1]-i0[1])*q,cz,i0[3]+(t_pose[3]-i0[3])*q)
                if pack_meds and t_name==carton:
                    for m,m_name in enumerate(med_names):
                        out[m_name]=LG.p1_med_in_carton(out[carton],m)
            return out
        end=at(1.)
        await engine.move(end,duration=max(.04,eff_dur),transform=at,shape=(lambda t:t) if walk else blend,exact=True)
        state.update(b)
    # 1. Pick 1 empty carton from the P1 Trolley and place it on the working edge of the desk
    trolley_yaw=math.atan2(ty-sy,tx-sx)
    desk_yaw=math.atan2(active_c_pose[1]-sy,active_c_pose[0]-sx)
    await phase(d[0],yaw=trolley_yaw,bend=.22,arm=.88)
    grab_c=LG.held_carton(sx,sy,trolley_yaw,.22,.88,z0=z0)
    await phase(d[1],item_to=(carton,grab_c))
    await phase(d[2],yaw=desk_yaw,bend=CARRY[0],arm=CARRY[1],carry_item=carton)
    await phase(d[3],bend=.25,arm=.85,carry_item=carton)
    await phase(d[4],item_to=(carton,active_c_pose))
    loose_event('P1_EMPTY_CARTON_PLACED_ON_DESK',floor=floor,p1_station=st_idx,carton=carton)
    # 2. Pick 3 yellow medicine box clusters from the P1 Rack and place them into the carton on the desk
    rack_yaw=math.atan2(ry-sy,rx-sx)
    for m,m_name in enumerate(med_names):
        target_in_c=LG.p1_med_in_carton(active_c_pose,m)
        await phase(d[0],yaw=rack_yaw,bend=.14,arm=1.10)
        grab_m=LG.held_carton(sx,sy,rack_yaw,.14,1.10,z0=z0)
        await phase(d[1],item_to=(m_name,grab_m))
        await phase(d[2],yaw=desk_yaw,bend=CARRY[0],arm=CARRY[1],carry_item=m_name)
        await phase(d[3],bend=.26,arm=.82,carry_item=m_name)
        await phase(d[4],item_to=(m_name,target_in_c))
        loose_event('P1_MED_BOX_PACKED',floor=floor,p1_station=st_idx,carton=carton,med_box=m_name,box_index=m)
    # The other units of the carton: rack -> carton on the desk, without box models.
    async def gesture(g):
        await phase(g*.25,yaw=rack_yaw,bend=.14,arm=1.10)
        await phase(g*.15,bend=CARRY[0],arm=CARRY[1])
        await phase(g*.25,yaw=desk_yaw)
        await phase(g*.35,bend=.26,arm=.82)
    pack_s=_p1_pack_carton_s()
    if pack_s:   # 3D view: the rest of the carton time after the animated boxes
        rest=pack_s-(med_count+2)*sum(U1_PHASES[:5])*pick_s
        unit_s=float(C['p1_pack_unit_s'])/_p1_workers()
        await _animate_for(rest,gesture,_gesture_cycle(unit_s))
    else:await _wait_extra_units(med_count,sum(U1_PHASES[:5])*pick_s/_p1_workers(),gesture)
    # 3. Move the packed carton to the finished-carton trolley.
    aside_yaw=math.atan2(aside_c_pose[1]-sy,aside_c_pose[0]-sx)
    await phase(d[0],yaw=desk_yaw,bend=.25,arm=.85)
    grab_packed=LG.held_carton(sx,sy,desk_yaw,.25,.85,z0=z0)
    await phase(d[1],item_to=(carton,grab_packed),pack_meds=True)
    lean_x=sx+.25*math.cos(aside_yaw)
    lean_y=sy+.25*math.sin(aside_yaw)
    await phase(d[2],x=lean_x,y=lean_y,yaw=aside_yaw,bend=.36,arm=1.10,carry_item=carton,walk=True,pack_meds=True)
    await phase(d[3],item_to=(carton,aside_c_pose),pack_meds=True)
    loose_event('P1_PACKED_CARTON_COMPLETED',floor=floor,p1_station=st_idx,carton=carton)
    await phase(d[4],x=sx,y=sy,yaw=syaw,bend=0.,arm=0.,walk=True)
    st['aside_carton']=(carton,list(med_names))

_P1_DEMAND_COUNT={}
P1_WALK_RECORDS=[]

def _p1_walk_breakdown(floor,station):
    sx,sy,_,_=LG.p1_station(floor,station)
    tx,ty,_,_=LG.p1_trolley_pose(floor,station)
    # Empty-carton trolley at the worker's end of the desk: within 0.55 m reach and back. Finished-carton trolley at
    # the far end: around the desk to it and back (LG.p1_finished_walk).
    distance=2*max(0.,math.hypot(tx-sx,ty-sy)-.55)+2*LG.length(LG.p1_finished_walk(floor,station))
    speed=float(C.get('p1_walk_speed_mps',.7))
    return distance,distance/speed

def _p1_pack_carton_s():
    """P1 packs units_per_pack_carton units from the AGV rack into one carton. None = not set (former timing)."""
    units=C.get('units_per_pack_carton')
    if not units:return None
    return (int(units)*float(C['p1_pack_unit_s'])+float(C.get('p1_carton_handle_s') or 0))/_p1_workers()

def _p1_workers():
    """p1_workers_per_station: N workers share one picking desk (same rack / trolley): one carton takes 1/N of the time."""
    return max(1,int(C.get('p1_workers_per_station') or 1))

async def _p1_take_units(floor,st_idx,st,row_sem,p1_wkey):
    """Take one packing carton's units off the rack at the desk (P1_PER_RACK totes x units_per_carton). A rack that
    runs out in the middle of a carton is exchanged first. Returns the tote position the carton is picked from."""
    per_rack=P1_PER_RACK*_units_per_carton(1)
    need=int(C['units_per_pack_carton'])
    left=st.get('rack_units',per_rack)
    while need>left and p1_running:
        need-=left
        await _p1_do_rack_swap(floor,st_idx,st,row_sem,p1_wkey)
        left=per_rack
    tote=min(P1_PER_RACK-1,max(0,per_rack-left)*P1_PER_RACK//per_rack)
    st['rack_units']=max(0,left-need)
    st['rack_remaining']=[tote] if st['rack_units'] else []
    return tote

async def p1_operator_cycle(floor,st_idx,*args,**kwargs):
    # P1 order demand (p1_cartons_per_station_per_shift): carton k of a station is released at k x (shift / demand)
    # within its shift. Not set = continuous packing (capacity), the former behaviour.
    demand=C.get('p1_cartons_per_station_per_shift')
    if demand:
        k=_P1_DEMAND_COUNT.get((floor,st_idx),0);_P1_DEMAND_COUNT[(floor,st_idx)]=k+1
        shift_s=float(C.get('cycle_duration_s',28800) or 28800)
        day,j=divmod(k,int(demand))
        await engine.until(day*shift_s+j*(shift_s-float(C.get('last_order_before_end_s') or 0))/float(demand))
    return await _run_busy_worker(LG.p1_worker_id(floor,st_idx),f'p1_{floor}_{st_idx}',_p1_operator_cycle(floor,st_idx,*args,**kwargs))

def _take_k04_stock(floor,st_idx):
    """Pop an available Kho 04 loaded stock rack (preferring the station's own corridor row) for P1 outbound picking."""
    pool=K04_STOCK_POOL.get(floor,[])
    if not pool:return None
    _,_,corr_y=LG.P1_CELL_MAP[st_idx]
    rx,ry,_,_=LG.p1_rack_pose(floor,st_idx)
    best_i=min(range(len(pool)),key=lambda i:(0 if abs(LG._cell_corridor_y(pool[i][1]['y'],corr_y)-corr_y)<0.1 else 1,math.hypot(pool[i][1]['x']-rx,pool[i][1]['y']-ry)))
    return pool.pop(best_i)

async def p1_agv_rack_swap_cycle(floor,st_idx,empty_rack,store_cell,next_rack,next_rack_idx,spare_cell,from_k04_stock=False,shell_rack=None):
    """After ALL trays on the P1 rack are picked empty, a pooled P1 AGV stores the empty rack in Kho 04 and brings
    the loaded stock rack (yellow medicine boxes) from Kho 04 to the station."""
    med_count=int(C.get('p1_med_boxes_per_carton',LG.U1_MED_PER_CARTON))
    total_meds=P1_PER_RACK*med_count
    next_meds=[f'p1_med_{floor}_{st_idx}_{k}' for k in range(total_meds)]
    def stored():
        loose_event('P1_AGV_EMPTY_RACK_STORED',floor=floor,p1_station=st_idx,rack=empty_rack,warehouse='04',cell=[round(store_cell['x'],3),round(store_cell['y'],3)])
        if not from_k04_stock:
            sp=(spare_cell['x'],spare_cell['y'],LG.LEVELS[floor-1],poses[next_rack][3] if len(poses[next_rack])>3 else 0.)
            send({m:LG.u1_med_on_rack(sp,1 if med_count==1 else (k%med_count),k//med_count) for k,m in enumerate(next_meds)},transmit=not args.fast)
        loose_event('P1_AGV_LOADED_RACK_PICKUP',floor=floor,p1_station=st_idx,rack=next_rack,from_cell=[round(spare_cell['x'],3),round(spare_cell['y'],3)])
    hp=p1_home(floor,st_idx)
    row=LG.FF.p1_row(st_idx)
    pool=P1_AGV_POOLS[(floor,row)]
    agv_id=await pool.acquire(hp[:2])
    if agv_id is None:return
    try:
        next_contents=None if from_k04_stock else (lambda rp:{m:LG.u1_med_on_rack(rp,1 if med_count==1 else (k%med_count),k//med_count) for k,m in enumerate(next_meds)})
        await _tracked_agv_mission(
            agv_id,f'PK-P1R-T{floor}S{st_idx+1:02d}','Khu Đóng Gói P1','Cất rack rỗng vào Kho 04 & lấy rack hàng',empty_rack,
            rack_swap(floor,agv_id,hp,empty_rack,None,store_cell,next_rack,spare_cell,
                next_contents=next_contents,
                speed=float(C.get('p1_agv_speed',C.get('u1_agv_speed',.45))),on_stored=stored),
            pick_location=f"Trạm P1-T{floor}-S{st_idx+1:02d} ({hp[0]:.2f}, {hp[1]:.2f})",
            drop_location=f"Kho 04 ({store_cell['x']:.2f}, {store_cell['y']:.2f}) & lấy {next_rack}")
        if from_k04_stock and shell_rack is not None:
            rx,ry,z0,ryaw=LG.p1_rack_pose(floor,st_idx)
            rp=(rx,ry,z0,ryaw)
            swap_poses={next_rack:(spare_cell['x'],spare_cell['y'],-5.,0.),shell_rack:rp}
            for k,m in enumerate(next_meds):
                swap_poses[m]=LG.u1_med_on_rack(rp,1 if med_count==1 else (k%med_count),k//med_count)
            send(swap_poses,transmit=not args.fast)
    finally:
        await pool.release(agv_id)
    loose_event('P1_AGV_LOADED_RACK_READY',floor=floor,p1_station=st_idx,rack=shell_rack or next_rack)

async def p1_agv_trolley_swap_cycle(floor,st_idx,refill=True):
    """When all 5 empty cartons of the P1 trolley are used, a pooled P1 AGV takes it to Khu 06 and brings back a
    waiting trolley loaded with 5 empty cartons."""
    st=P1_STATE[(floor,st_idx)];trolley=st['active_trolley']
    # refill=False: exchange behind a picker who goes on packing (p1_trolley_never_blocks). The desk's carton models
    # stay with the picker (3D: a model has one mover); the new trolley shows its cartons once the picker takes them.
    carton_names=_p1_carton_models(floor,st_idx) if refill else []
    def pick(t):   # restocked trolley in Khu 06: hand off U1/U2 cartons to P1 station carton models seamlessly
        _k06_release_trolley_cartons(floor,t)
        tp=poses[t];send({c:LG.trolley_carton_pose(tp,i) for i,c in enumerate(carton_names)},transmit=not args.fast)
    def drop():
        loose_event('P1_EMPTY_TROLLEY_RETURNED_TO_K06',floor=floor,p1_station=st_idx,trolley=trolley)
    hp=p1_home(floor,st_idx)
    tp=LG.p1_trolley_pose(floor,st_idx)
    if _p1_visit_mode():   # the desk spot may hold the AGV waiting under a rack: finish at the trolley mark
        hp=(tp[0],tp[1],None,tp[3])
    row=LG.FF.p1_row(st_idx)
    pool=P1_AGV_POOLS[(floor,row)]
    agv_id=await pool.acquire(hp[:2])
    if agv_id is None:return
    try:
        st['active_trolley']=await _tracked_agv_mission(
            agv_id,f'PK-P1T-T{floor}S{st_idx+1:02d}','Khu Đóng Gói P1','Đổi trolley thùng rỗng P1 tại Khu 06',trolley,
            trolley_exchange(floor,agv_id,hp,tp,trolley,
                on_drop=drop,in_contents=lambda tp:{c:LG.trolley_carton_pose(tp,i) for i,c in enumerate(carton_names)},on_pick=pick,
                prefer_loaded=True,
                speed=float(C.get('p1_agv_speed',C.get('u1_agv_speed',.45)))),
            pick_location=f"Trạm P1-T{floor}-S{st_idx+1:02d} ({tp[0]:.2f}, {tp[1]:.2f})",
            drop_location=f"Khu 06 <-> Trạm P1-T{floor}-S{st_idx+1:02d}")
    finally:
        await pool.release(agv_id)
    if refill:st['trolley_remaining']=_p1_trolley_carton_queue(floor,st_idx)
    st['trolley_swaps']+=1
    loose_event('P1_FULL_TROLLEY_READY',floor=floor,p1_station=st_idx,trolley=st['active_trolley'])

async def _p1_do_rack_swap(floor,st_idx,st,row_sem,p1_wkey):
    store_cell=st['empty_cell']
    stock_pick=_take_k04_stock(floor,st_idx) if st.get('reserve_shells') else None
    if stock_pick is not None:
        next_rack,spare_cell=stock_pick
        shell_rack,next_rack_idx=st['reserve_shells'].pop(0)
        from_k04=True
    else:
        next_rack,next_rack_idx,spare_cell=st['spares'].pop(0)
        shell_rack=None
        from_k04=False
    t_swap0=scheduler.time
    async with row_sem:
        await p1_agv_rack_swap_cycle(floor,st_idx,st['active_rack'],store_cell,next_rack,next_rack_idx,spare_cell,from_k04_stock=from_k04,shell_rack=shell_rack)
    t_swap1=scheduler.time
    if t_swap1>t_swap0:
        tracker.record_worker_wait_span(p1_wkey,t_swap0,t_swap1)
    st['spares'].append((st['active_rack'],st['active_rack_idx'],store_cell))
    st['active_rack']=shell_rack if from_k04 else next_rack
    st['active_rack_idx']=next_rack_idx
    st['empty_cell']=spare_cell
    st['rack_remaining']=list(range(P1_PER_RACK))
    st.pop('rack_units',None)   # full rack again
    st['rack_swaps']+=1

# ---------------------------------------------------------------- P1 goods-to-person: AGV waits under the rack while picking
# Mode on when p1_rack_visits_per_floor_per_shift is set. One visit: a pooled AGV drives to a random stock rack of Kho 04,
# carries it to the picking desk, stays under it while the worker picks the visit's units, then carries it back to the
# same cell. While one rack is at the desk, another AGV already brings the next visit's rack and waits at its cell.
# Units per visit = storage_out_units_per_day / floors / visits (e.g. 200,000 / 3,000 = 66.7 units). Empty racks also go
# back to their own cell; stock replenishment of Kho 04 racks is not limiting (as before: out-flow is not tied to in-flow).
P1_RACK_OUT={}          # floor -> set of Kho 04 stock cell indexes whose rack is out at a desk
P1_BAY_LOCKS={}         # (floor, station) -> one rack under the desk at a time
P1_VISIT_RECORDS=[]     # per finished visit: time the desk waited for the rack, time the rack stood at the desk
P1_VISIT_RNG=random.Random(20261205)

def _p1_visit_mode():
    return bool(C.get('p1_rack_visits_per_floor_per_shift'))

def _p1_units_per_visit():
    """Average units picked from one rack visit: daily storage output of one floor / rack visits of one floor."""
    per_floor=float(C.get('storage_out_units_per_day') or 0)/max(1,len(LG.floors()))
    if per_floor<=0:   # no output target: one packing carton per visit
        return float(C.get('units_per_pack_carton') or _units_per_carton(1))
    return per_floor/float(C['p1_rack_visits_per_floor_per_shift'])

def _p1_rack_for(floor,cell_idx):
    """Model name of the Kho 04 stock rack in cell_idx (movable 3D rack where there is one, a named rack otherwise)."""
    cell=LG.FF.K04_STOCK_CELLS[cell_idx]
    name=next((n for n,c in K04_STOCK_POOL_ALL[floor] if abs(c['x']-cell['x'])<1e-3 and abs(c['y']-cell['y'])<1e-3),
              f'k04_sku_{floor}_{cell_idx}')
    if name not in poses or len(poses[name])<4:
        pose=(cell['x'],cell['y'],LG.LEVELS[floor-1],cell.get('yaw',0.))
        poses[name]=pose;last_tx_poses.setdefault(name,pose)
    return name,cell

K04_STOCK_POOL_ALL={f:list(K04_STOCK_POOL[f]) for f in LG.floors()}
_K04_MOVABLE_CENTRES = {(c['x'],c['y']) for c in LG.FF.K04_MOVABLE_STOCK_CELLS}
P1_VISIBLE_STOCK = tuple(i for i,c in enumerate(LG.FF.K04_STOCK_CELLS)
                         if (c['x'],c['y']) in _K04_MOVABLE_CENTRES)

P1_WAIT_SLOTS={}        # (floor, station) -> waiting places beside the desk in use (3D view)

async def _p1_show_waiting(floor,st_idx,agv_id,rack,taken=None):
    """3D view only: draw a rack that waits for the desk on a free place beside it instead of inside the rack at
    the desk (ASSUMED places; not part of the traffic plan). taken=None moves out, else moves back from `taken`."""
    used=P1_WAIT_SLOTS.setdefault((floor,st_idx),set())
    places=((-1.35,0.),(1.35,0.),(0.,-1.0)) if LG.FF.p1_row(st_idx)==0 else ((0.,-1.35),(0.,1.35),(1.0,0.))
    if taken is None:
        free=[i for i in range(len(places)) if i not in used]
        if not free:return None
        slot=free[0];used.add(slot);dx,dy=places[slot]
    else:
        slot=taken;dx,dy=-places[slot][0],-places[slot][1]
    targets={n:(poses[n][0]+dx,poses[n][1]+dy)+tuple(poses[n][2:]) for n in (agv_id,rack)}
    await engine.move(targets,duration=2.0,exact=True)
    if taken is not None:used.discard(slot)
    return slot

def _p1_racks_ahead():
    """Racks called ahead of the one at the desk (0 = former rule: one, called when the current rack arrives,
    waiting in its Kho 04 cell)."""
    return max(0,int(C.get('p1_racks_called_ahead') or 0))

async def _p1_fetch_rack(floor,st_idx,units,t_release):
    """A pooled AGV brings a random Kho 04 stock rack to the desk of (floor, st_idx) and stays under it.
    Returns the visit, or None when the run stops."""
    await engine.until(t_release)
    if not p1_running:return None
    out=P1_RACK_OUT.setdefault(floor,set())
    visible_only = C.get('p1_visible_stock_only')
    candidates = P1_VISIBLE_STOCK if visible_only else range(len(LG.FF.K04_STOCK_CELLS))
    free=[i for i in candidates if i not in out]
    if not free:return None
    cell_idx=P1_VISIT_RNG.choice(free)
    if not visible_only:
        out.add(cell_idx)
    cell=LG.FF.K04_STOCK_CELLS[cell_idx]
    hp=p1_home(floor,st_idx);pool=P1_AGV_POOLS[(floor,LG.FF.p1_row(st_idx))]
    speed=float(C.get('p1_agv_speed',C.get('u1_agv_speed',.45)))
    t_call=scheduler.time
    agv_id=await pool.acquire((cell['x'],cell['y']))
    if agv_id is None:
        if not visible_only:
            out.discard(cell_idx)
        return None
    if visible_only:
        # A request waiting for a vehicle must not reserve a visible rack.
        if cell_idx in out:
            cell_idx=P1_VISIT_RNG.choice([i for i in candidates if i not in out])
        out.add(cell_idx)
    rack,cell=_p1_rack_for(floor,cell_idx)
    t_agv=scheduler.time
    code=tracker.next_agv_code(f'PK-P1V-T{floor}S{st_idx+1:02d}')
    tracker.start_agv_task(agv_id,code,'Khu Đóng Gói P1','Đưa rack hàng ra trạm, chờ pick dưới gầm, đưa rack về ô cũ',scheduler.time,
                           pallet_or_item=rack,pick_location=f"Kho 04 ({cell['x']:.2f}, {cell['y']:.2f})",
                           drop_location=f"Trạm P1-T{floor}-S{st_idx+1:02d} ({hp[0]:.2f}, {hp[1]:.2f}) rồi về ô cũ")
    tracker._active_agv_tasks[agv_id]['units']=units
    visit={'agv':agv_id,'rack':rack,'cell':cell,'cell_idx':cell_idx,'units':units,'pool':pool,'floor':floor,'st_idx':st_idx,'code':code}
    bay=P1_BAY_LOCKS.setdefault((floor,st_idx),asyncio.Lock())
    try:
        await agv_trip(floor,agv_id,(cell['x'],cell['y']),None,speed)   # empty, under the rack in its cell
        t_cell=scheduler.time
        loose_event('P1_AGV_LOADED_RACK_PICKUP',floor=floor,p1_station=st_idx,rack=rack,from_cell=[round(cell['x'],3),round(cell['y'],3)])
        beside=_p1_racks_ahead()>0 and not visible_only
        async def wait_for_desk():
            t_queue=scheduler.time
            await bay.acquire()
            tracker.record_agv_queue(agv_id,scheduler.time-t_queue)
            visit['bay']=bay
            return scheduler.time-t_queue
        queued=0.0 if beside else await wait_for_desk()   # without a waiting place the next rack waits in its cell
        t_depart=scheduler.time;traffic0=tracker.agvs[agv_id].get('traffic_s',0.0)
        await agv_trip(floor,agv_id,hp[:2],hp[2],speed,Load(rack,hp[3]))
        travel=scheduler.time-t_depart;traffic=tracker.agvs[agv_id].get('traffic_s',0.0)-traffic0;swap=0.0
        if beside:
            slot=await _p1_show_waiting(floor,st_idx,agv_id,rack) if not args.fast and bay.locked() else None
            queued=await wait_for_desk()
            swap=float(C.get('p1_rack_swap_in_s') or 0)
            if slot is not None:
                await _p1_show_waiting(floor,st_idx,agv_id,rack,slot);swap_left=max(0.,swap-2.0)
            else:swap_left=swap
            if swap_left>0:await engine.until(scheduler.time+swap_left)   # from the waiting place into the picking position
        visit['legs']={'cho_xe_s':t_agv-t_call,'di_lay_s':t_cell-t_agv,'cho_tram_s':queued if beside else t_depart-t_cell,
                       'cho_ra_s':travel,'cho_ra_traffic_s':traffic,'doi_vao_s':swap}
        visit['t_depart']=t_depart
    except BaseException:
        if visit.get('bay'):bay.release()
        tracker.finish_agv_task(agv_id,scheduler.time);out.discard(cell_idx);await pool.release(agv_id)
        raise
    visit['t_arrive']=scheduler.time
    loose_event('P1_AGV_LOADED_RACK_READY',floor=floor,p1_station=st_idx,rack=rack)
    return visit

async def _p1_return_rack(visit):
    """The AGV that waited under the rack carries it back to the same Kho 04 cell."""
    floor,agv_id,cell=visit['floor'],visit['agv'],visit['cell']
    speed=float(C.get('p1_agv_speed',C.get('u1_agv_speed',.45)))
    tracker.record_agv_hold(agv_id,max(0.0,scheduler.time-visit['t_arrive']))
    visit['bay'].release()
    try:
        await agv_trip(floor,agv_id,(cell['x'],cell['y']),None,speed,Load(visit['rack'],cell.get('yaw',0.)))
        loose_event('P1_AGV_EMPTY_RACK_STORED',floor=floor,p1_station=visit['st_idx'],rack=visit['rack'],warehouse='04',
                    cell=[round(cell['x'],3),round(cell['y'],3)])
    finally:
        tracker.finish_agv_task(agv_id,scheduler.time)
        P1_RACK_OUT.get(floor,set()).discard(visit['cell_idx'])
        await visit['pool'].release(agv_id)

P1_TROLLEY_BEHIND={}    # (floor, station) -> last trolley exchange running behind the picker

def _p1_trolley_never_blocks():
    """Default: neither trolley at the desk holds picking / packing (empty-carton trolley exchanged behind the picker,
    finished-carton trolley taken away while a spare one stands at the desk)."""
    return bool(C.get('p1_trolley_never_blocks',True))

def _p1_swap_trolley_behind(floor,st_idx,row_sem):
    """ASSUMED spare empty cartons at the desk: picking goes on at once, an AGV exchanges the used trolley behind
    (one exchange of a desk after the other; the picker never waits for it)."""
    key=(floor,st_idx);st=P1_STATE[key]
    st['trolley_remaining']=_p1_trolley_carton_queue(floor,st_idx)
    prev=P1_TROLLEY_BEHIND.get(key)
    async def run():
        if prev and not prev.done():await asyncio.wait([prev])
        if not p1_running:return
        async with row_sem:
            await p1_agv_trolley_swap_cycle(floor,st_idx,refill=False)
    task=asyncio.create_task(run());P1_TROLLEY_BEHIND[key]=task;background_tasks.append(task)

def _p1_desk_frame(floor,st_idx):
    sx,sy,syaw,z0=LG.p1_station(floor,st_idx)
    rx,ry,_,_=LG.p1_rack_pose(floor,st_idx)
    desk=LG.p1_active_carton_pose(floor,st_idx)
    return sx,sy,syaw,z0,math.atan2(ry-sy,rx-sx),math.atan2(desk[1]-sy,desk[0]-sx),desk

async def _p1_pick_motion(floor,st_idx,st,total_s,unit_s):
    """P1 picker, goods-to-person: total_s seconds of picking units from the rack at the desk into the open carton.
    3D view: a carton not yet on the desk is first taken from the empty-carton trolley (within the same time), then
    the worker repeats rack -> carton picks. Fast run: only the time."""
    if args.fast:
        await engine.until(scheduler.time+total_s);return
    end=scheduler.time+total_s
    sx,sy,syaw,z0,rack_yaw,desk_yaw,desk=_p1_desk_frame(floor,st_idx)
    phase,_=_worker_phases(LG.p1_worker_id(floor,st_idx),sx,sy,syaw,z0)
    carton=st.get('carton')
    if carton and math.dist(poses.get(carton,(0.,0.,HIDDEN_Z))[:3],desk[:3])>.02:
        idx=int(carton.rsplit('_',1)[1])
        send({carton:LG.trolley_carton_pose(LG.p1_trolley_pose(floor,st_idx),idx)},transmit=True)
        f=min(3.,total_s*.5)
        if f>=.8:
            tx,ty,_,_=LG.p1_trolley_pose(floor,st_idx);t_yaw=math.atan2(ty-sy,tx-sx)
            await phase(f*.3,yaw=t_yaw,bend=.22,arm=.88)
            await phase(f*.15,item_to=(carton,LG.held_carton(sx,sy,t_yaw,.22,.88,z0=z0)))
            await phase(f*.3,yaw=desk_yaw,bend=CARRY[0],arm=CARRY[1],carry=carton)
            await phase(f*.25,item_to=(carton,desk))
        else:send({carton:desk})
    async def gesture(g):
        await phase(g*.25,yaw=rack_yaw,bend=.14,arm=1.10)
        await phase(g*.15,bend=CARRY[0],arm=CARRY[1])
        await phase(g*.25,yaw=desk_yaw)
        await phase(g*.35,bend=.26,arm=.82)
    await _animate_for(end-scheduler.time,gesture,_gesture_cycle(unit_s,2.0))

async def _p1_finish_motion(floor,st_idx,carton,slot,total_s):
    """P1 picker: handling of one full carton (total_s seconds). 3D view: carry it around the desk to the finished-carton
    trolley (LG.p1_finished_walk), set it on its slot, walk back and close / label the next carton at the desk."""
    if args.fast:
        await engine.until(scheduler.time+total_s);return
    end=scheduler.time+total_s
    sx,sy,syaw,z0,rack_yaw,desk_yaw,desk=_p1_desk_frame(floor,st_idx)
    phase,state=_worker_phases(LG.p1_worker_id(floor,st_idx),sx,sy,syaw,z0)
    path=LG.p1_finished_walk(floor,st_idx)
    target=LG.p1_aside_carton_pose(floor,st_idx,slot)
    speed=float(C.get('p1_walk_speed_mps',.7))
    walk_s=LG.length(path)/speed
    grab_s=place_s=.8
    k=min(1.,.8*total_s/(2*walk_s+grab_s+place_s)) if walk_s>0 else 1.   # never longer than the handling time
    await phase(grab_s*k*.5,yaw=desk_yaw,bend=.25,arm=.85)
    await phase(grab_s*k*.5,item_to=(carton,LG.held_carton(sx,sy,desk_yaw,.25,.85,z0=z0)))
    def legs(points):
        return [(a,b,math.dist(a,b)) for a,b in zip(points,points[1:]) if math.dist(a,b)>1e-3]
    for a,b,dist in legs(path):
        await phase(dist/speed*k,x=b[0],y=b[1],yaw=math.atan2(b[1]-a[1],b[0]-a[0]),bend=CARRY[0],arm=CARRY[1],carry=carton,walk=True)
    f_yaw=math.atan2(target[1]-state['y'],target[0]-state['x'])
    await phase(place_s*k*.5,yaw=f_yaw,bend=.36,arm=1.10,carry=carton)
    await phase(place_s*k*.5,item_to=(carton,target))
    for a,b,dist in legs(path[::-1]):
        await phase(dist/speed*k,x=b[0],y=b[1],yaw=math.atan2(b[1]-a[1],b[0]-a[0]),bend=0.,arm=0.,walk=True)
    left=end-scheduler.time
    if left>.5:   # close / label at the desk, then face the rack again
        await phase(left*.3,yaw=desk_yaw,bend=.26,arm=.82)
        await phase(left*.4,bend=.30,arm=.70)
        await phase(left*.3-.01,yaw=syaw,bend=0.,arm=0.)
    await engine.until(end)

async def _p1_pick_visit(floor,st_idx,st,units,row_sem,p1_wkey):
    """Worker picks `units` from the rack at the desk into packing cartons (units_per_pack_carton each). Returns the
    number of cartons that became full and still need their handling (done after the rack has left)."""
    wid=LG.p1_worker_id(floor,st_idx);W=_p1_workers()
    per=int(C.get('units_per_pack_carton') or _units_per_carton(1))
    unit_s=float(C.get('p1_pack_unit_s') or .5)/W
    left=units;full=0
    while left>0 and p1_running:
        if st.get('carton') is None:
            if not st['trolley_remaining']:
                if _p1_trolley_never_blocks():
                    _p1_swap_trolley_behind(floor,st_idx,row_sem)
                else:
                    t0=scheduler.time
                    async with row_sem:
                        await p1_agv_trolley_swap_cycle(floor,st_idx)
                    if scheduler.time>t0:tracker.record_worker_wait_span(p1_wkey,t0,scheduler.time)
            st['carton']=st['trolley_remaining'].pop(0);st['carton_units']=0
        take=min(left,per-st['carton_units'])
        await _run_busy_worker(wid,p1_wkey,_p1_pick_motion(floor,st_idx,st,take*unit_s,unit_s))
        left-=take;st['carton_units']+=take
        if st['carton_units']>=per:
            full+=1
            if left>0:   # the rack is still needed: this carton is handled before the next pick
                await _p1_finish_carton(floor,st_idx,st)
                full-=1
    st['visit_units']=st.get('visit_units',0)+units
    return full

async def _p1_finish_carton(floor,st_idx,st):
    """Handle one full packing carton (take the next empty one / set the packed one aside) and count it."""
    wid=LG.p1_worker_id(floor,st_idx);W=_p1_workers()
    handle=float(C.get('p1_carton_handle_s') or 0)
    walking=_p1_walk_breakdown(floor,st_idx) if C.get('measure_p1_walking') else None
    if walking:handle+=max(0.,walking[1]-float(C.get('p1_carton_handle_s') or 0))
    carton=st['carton']
    slot=P1_CARTON_MODELS-1-int(carton.rsplit('_',1)[1])   # the finished trolley fills from its bottom slot
    await _run_busy_worker(wid,f'p1_{floor}_{st_idx}',_p1_finish_motion(floor,st_idx,carton,slot,handle/W))
    if walking:
        P1_WALK_RECORDS.append({'floor':floor,'station':st_idx,'end_s':scheduler.time,'distance_m':walking[0],'walking_s':walking[1]/W})
    send({carton:LG.p1_aside_carton_pose(floor,st_idx,slot)},transmit=not args.fast)
    loose_event('P1_PACKED_CARTON_COMPLETED',floor=floor,p1_station=st_idx,carton=st['carton'])
    st['cartons_packed']+=1;st['carton']=None;st['carton_units']=0

async def _p1_serve_visit(floor,st_idx,st,visit,t_w0,row_sem,p1_wkey):
    """Pick from the rack that has just reached the desk, send it back and finish the cartons that became full."""
    t_pick0=scheduler.time
    full=await _p1_pick_visit(floor,st_idx,st,visit['units'],row_sem,p1_wkey)
    P1_VISIT_RECORDS.append({'floor':floor,'station':st_idx,'wait_s':t_pick0-t_w0,'pick_s':scheduler.time-t_pick0,'end_s':scheduler.time,
                             'wait_not_left_s':max(0.0,min(visit['t_depart'],t_pick0)-t_w0),**visit['legs']})
    background_tasks.append(asyncio.create_task(_p1_return_rack(visit)))   # rack goes back to its own cell
    for _ in range(full):
        await _p1_finish_carton(floor,st_idx,st)
    st['rack_swaps']+=1

async def p1_visit_station_loop(floor,st_idx):
    """Picking desk (floor, st_idx), goods-to-person: visits released evenly over each shift; the next rack is fetched
    by another AGV as soon as its visit is released, so it is waiting when the current rack leaves."""
    row_sem=P1_ROW_SEMAPHORES[(floor,LG.FF.p1_row(st_idx))]
    p1_wkey=f'p1_{floor}_{st_idx}'
    st=P1_STATE[(floor,st_idx)];st['carton']=None;st['carton_units']=0
    shift_s=float(C.get('cycle_duration_s',28800) or 28800)
    window=shift_s-float(C.get('last_order_before_end_s') or 0)
    n_visits=max(1,round(float(C['p1_rack_visits_per_floor_per_shift'])/len(LG.P1_STATIONS)))
    upv=_p1_units_per_visit()
    def plan(k):   # release time and units of visit k (units rounded so the floor total stays exact)
        day,j=divmod(k,n_visits)
        return day*shift_s+(j+.5)*window/n_visits,int(math.floor((k+1)*upv)-math.floor(k*upv))
    per=int(C.get('units_per_pack_carton') or _units_per_carton(1))
    def capacity():   # units the empty cartons at the desk can still take (open carton + trolley)
        return (per-st['carton_units'] if st.get('carton') else 0)+per*len(st['trolley_remaining'])
    async def trolley_first():
        # Exchange the carton trolley while no AGV of this desk is held (an AGV waiting under a rack would otherwise
        # wait for a worker who waits for a trolley that needs a free AGV).
        t0=scheduler.time
        async with row_sem:
            await p1_agv_trolley_swap_cycle(floor,st_idx)
        if scheduler.time>t0:tracker.record_worker_wait_span(p1_wkey,t0,scheduler.time)
    ahead=_p1_racks_ahead()
    if ahead:
        # Up to `ahead` racks are on the way or waiting beside the desk; a new one is called the moment one of them
        # enters the desk, so a call never waits for the rack at the desk. They are served in order of arrival.
        k=0;pending={}
        def call(held=0):
            nonlocal k
            while len(pending)<ahead and p1_running:
                t_rel,units=plan(k)
                if not _p1_trolley_never_blocks() and capacity()-held-sum(pending.values())<units:break
                task=asyncio.create_task(_p1_fetch_rack(floor,st_idx,units,t_rel))
                pending[task]=units;background_tasks.append(task);k+=1
        while p1_running:
            if not pending:
                if not _p1_trolley_never_blocks() and capacity()<plan(k)[1]:await trolley_first()
                call()
                if not pending:break
            t_w0=scheduler.time
            done,_=await asyncio.wait(list(pending),return_when=asyncio.FIRST_COMPLETED)
            task=done.pop();pending.pop(task);visit=task.result()
            if visit is None:break
            if scheduler.time-t_w0>1e-6:tracker.record_worker_wait_span(p1_wkey,t_w0,scheduler.time)
            call(visit['units'])
            await _p1_serve_visit(floor,st_idx,st,visit,t_w0,row_sem,p1_wkey)
        for task in pending:task.cancel()
        return
    k=0
    t_rel,units=plan(0)
    if capacity()<units:await trolley_first()
    nxt=asyncio.create_task(_p1_fetch_rack(floor,st_idx,units,t_rel))
    while p1_running:
        t_w0=scheduler.time
        visit=await nxt
        if visit is None:break
        if scheduler.time>t_w0 and scheduler.time-t_w0>1e-6:
            tracker.record_worker_wait_span(p1_wkey,t_w0,scheduler.time)
        k+=1
        t_rel,units=plan(k)
        # another AGV brings the next rack and waits, if the cartons at the desk are enough for that visit too
        nxt=asyncio.create_task(_p1_fetch_rack(floor,st_idx,units,t_rel)) if capacity()-visit['units']>=units else None
        if nxt:background_tasks.append(nxt)
        await _p1_serve_visit(floor,st_idx,st,visit,t_w0,row_sem,p1_wkey)
        if nxt is None and p1_running:
            if capacity()<units:await trolley_first()
            nxt=asyncio.create_task(_p1_fetch_rack(floor,st_idx,units,t_rel))
    if nxt and not nxt.done():nxt.cancel()

async def p1_station_loop(floor,st_idx):
    """Continuous picking loop for P1 station (floor, st_idx) across both North (0..6) and West (7..13) rows."""
    if _p1_visit_mode():
        return await p1_visit_station_loop(floor,st_idx)
    row=LG.FF.p1_row(st_idx)
    row_sem=P1_ROW_SEMAPHORES[(floor,row)]
    p1_wkey=f'p1_{floor}_{st_idx}'
    await engine.until(.5+.60*(st_idx%7)+.4*(floor-1))
    while p1_running:
        async with P1_LOCKS[(floor,st_idx)]:
            if not p1_running:break
            st=P1_STATE[(floor,st_idx)]
            async def next_trolley():
                if _p1_trolley_never_blocks():
                    _p1_swap_trolley_behind(floor,st_idx,row_sem);return
                t_swap0=scheduler.time
                async with row_sem:
                    await p1_agv_trolley_swap_cycle(floor,st_idx)
                t_swap1=scheduler.time
                if t_swap1>t_swap0:
                    tracker.record_worker_wait_span(p1_wkey,t_swap0,t_swap1)
            if not st['trolley_remaining']:
                await next_trolley()
            if not st['rack_remaining'] and p1_running:
                await _p1_do_rack_swap(floor,st_idx,st,row_sem,p1_wkey)
            if not p1_running or not st['trolley_remaining'] or not st['rack_remaining']:
                break
            carton=st['trolley_remaining'].pop(0)
            if C.get('units_per_pack_carton'):
                tray_slot=await _p1_take_units(floor,st_idx,st,row_sem,p1_wkey)
            else:
                tray_slot=st['rack_remaining'].pop(0)
            await p1_operator_cycle(floor,st_idx,carton,st['active_rack_idx'],tray_slot=tray_slot)
            st['cartons_packed']+=1
            # Call P1 AGV ONLY when the entire rack (all 4 trays / 12 boxes) or full 5-carton trolley is empty.
            if not st['rack_remaining'] and p1_running:
                await _p1_do_rack_swap(floor,st_idx,st,row_sem,p1_wkey)
            if not st['trolley_remaining'] and p1_running:
                await next_trolley()
        await engine.until(scheduler.time+.1)

_z05_pallet_seq=0

async def _pick_z05_worker(floor,preferred=0):
    """Pick the least-busy Zone 05 worker index on floor, preferring workers stationed in `preferred` zone."""
    if globals().get('Z05_TRANSPORT') is not None:
        return 0  # Compatibility token; the AGV has its own lock and never reserves worker 0.
    n_w=len(LG.Z05_WORKERS)
    n_zones=max(1,len(UNPACK_SPOTS))
    w_per_zone=max(1,n_w//n_zones)
    base=((preferred%n_zones)*w_per_zone)%n_w
    order=[((base+i)%n_w) for i in range(n_w)]
    for w_i in order:
        if not Z05_WORKER_LOCKS[(floor,w_i)].locked() and Z05_JACK_PENDING[(floor,w_i)]==0:
            return w_i
    return min(order,key=lambda w_i:(Z05_JACK_PENDING[(floor,w_i)],1 if Z05_WORKER_LOCKS[(floor,w_i)].locked() else 0))

async def _z05_jack_transfer(floor,w_idx,from_xy,to_xy,load_poses_fn=None,z_load_start=None,z_load_end=None,return_home=True,on_cleared_from=None):
    """Move manual pallet jack z05_jack_{floor}_{w_idx} with Zone 05 worker between from_xy and to_xy along x=-2.95."""
    if globals().get('Z05_TRANSPORT') is not None:
        return await Z05_TRANSPORT.transfer(floor,from_xy,to_xy,load_poses_fn,z_load_start,z_load_end,return_home,on_cleared_from)
    z0=LG.LEVELS[floor-1]
    jack=f'z05_jack_{floor}_{w_idx}'
    wid=LG.z05_worker_id(floor,w_idx)
    state=Z05_FLOOR_STATE[floor]['worker_poses'][w_idx]
    jx,jy,_,jyaw=poses.get(jack,LG.z05_jack_home(floor,w_idx))
    x_corr=-2.95
    pallet_speed=max(.3,float(C.get('dock_pallet_speed',1.0)))
    walk_speed=sample_worker_walk_speed('dock_worker_speed',0.7)
    z_a=z0 if z_load_start is None else z_load_start
    z_b=z0 if z_load_end is None else z_load_end

    async def _move_jack_chain(pts,carry_load):
        total_len=0.0
        leg_list=[]
        px0,py0=poses.get(jack,(jx,jy,z0,jyaw))[:2]
        for bx,by in pts:
            d=math.hypot(bx-px0,by-py0)
            if d>=1e-3:
                leg_list.append((px0,py0,bx,by,d))
                total_len+=d
                px0,py0=bx,by
        walked=0.0
        for ax,ay,bx,by,dist in leg_list:
            yaw=math.atan2(by-ay,bx-ax)
            dur=max(.15,dist/(pallet_speed if carry_load else walk_speed))
            steps=max(1,round(dist/STEP))
            def frame(q,ax=ax,ay=ay,bx=bx,by=by,dist=dist,walked=walked,yaw=yaw,steps=steps,carry_load=carry_load):
                px=ax+(bx-ax)*q;py=ay+(by-ay)*q
                pz=z0+(.05 if carry_load else 0.)
                wx=px-1.05*math.cos(yaw);wy=py-1.05*math.sin(yaw)
                swing=.25*math.sin(q*math.pi*steps)
                out={jack:(px,py,pz,yaw)}
                out.update(LG.operator_pose(wid,wx,wy,yaw,.06,-.42 if carry_load else .55,swing,z0=z0))
                if carry_load and load_poses_fn is not None:
                    frac=min(1.,max(0.,(walked+dist*q)/max(1e-6,total_len)))
                    lz=z_a+(z_b-z_a)*frac+.05
                    out.update(load_poses_fn(px,py,lz))
                return out
            await engine.move(frame(1.),duration=dur,transform=frame,exact=True)
            walked+=dist
            state.update({'x':bx-1.05*math.cos(yaw),'y':by-1.05*math.sin(yaw),'yaw':yaw,'bend':0.,'arm':0.})

    head_to_jack=math.atan2(jy-state['y'],(jx-1.05*math.cos(jyaw))-state['x'])
    await _z05_move_worker(floor,w_idx,.18,yaw=head_to_jack)
    await _z05_move_worker(floor,w_idx,0.,x=jx-1.05*math.cos(jyaw),y=jy-1.05*math.sin(jyaw),walk=True)
    await _move_jack_chain([(x_corr,jy),(x_corr,from_xy[1]),(from_xy[0],from_xy[1])],False)
    if load_poses_fn is not None:
        await engine.move({jack:(from_xy[0],from_xy[1],z0+.05,poses[jack][3]),**load_poses_fn(from_xy[0],from_xy[1],z_a+.05)},duration=.25,exact=True)
    await _move_jack_chain([(x_corr,from_xy[1])],True)
    if on_cleared_from is not None:
        on_cleared_from()
    await _move_jack_chain([(x_corr,to_xy[1]),(to_xy[0],to_xy[1])],True)
    if load_poses_fn is not None:
        await engine.move({jack:(to_xy[0],to_xy[1],z0,poses[jack][3]),**load_poses_fn(to_xy[0],to_xy[1],z_b)},duration=.25,exact=True)
    if return_home:
        await _z05_return_jack_home(floor,w_idx,to_xy[1])

async def _z05_return_jack_home(floor,w_idx,cur_y=None):
    """Walk empty Zone 05 pallet jack back along x=-2.95 to its parked bay."""
    if globals().get('Z05_TRANSPORT') is not None:
        return await Z05_TRANSPORT.return_home(floor)
    z0=LG.LEVELS[floor-1]
    jack=f'z05_jack_{floor}_{w_idx}'
    wid=LG.z05_worker_id(floor,w_idx)
    state=Z05_FLOOR_STATE[floor]['worker_poses'][w_idx]
    hjx,hjy,_,hjyaw=LG.z05_jack_home(floor,w_idx)
    x_corr=-2.95
    walk_speed=sample_worker_walk_speed('dock_worker_speed',0.7)
    px0,py0,_,pyaw0=poses.get(jack,(hjx,hjy,z0,hjyaw))
    y_start=py0 if cur_y is None else cur_y
    pts=[(x_corr,y_start),(x_corr,hjy),(hjx,hjy)]
    for bx,by in pts:
        d=math.hypot(bx-px0,by-py0)
        if d<1e-3:continue
        yaw=math.atan2(by-py0,bx-px0)
        dur=max(.15,d/walk_speed)
        steps=max(1,round(d/STEP))
        def frame(q,ax=px0,ay=py0,bx=bx,by=by,yaw=yaw,steps=steps):
            px=ax+(bx-ax)*q;py=ay+(by-ay)*q
            wx=px-1.05*math.cos(yaw);wy=py-1.05*math.sin(yaw)
            swing=.25*math.sin(q*math.pi*steps)
            out={jack:(px,py,z0,yaw)}
            out.update(LG.operator_pose(wid,wx,wy,yaw,.06,.55,swing,z0=z0))
            return out
        await engine.move(frame(1.),duration=dur,transform=frame,exact=True)
        state.update({'x':bx-1.05*math.cos(yaw),'y':by-1.05*math.sin(yaw),'yaw':yaw,'bend':0.,'arm':0.})
        px0,py0=bx,by
    poses[jack]=(hjx,hjy,z0,hjyaw)
    send({jack:poses[jack]},transmit=not args.fast)

def _z05_transport_lock(floor,worker):
    transport=globals().get('Z05_TRANSPORT')
    return transport.locks[floor] if transport is not None else Z05_WORKER_LOCKS[(floor,worker)]

def _z05_transport_pending():
    transport=globals().get('Z05_TRANSPORT')
    return transport.pending if transport is not None else Z05_JACK_PENDING

async def _run_z05_transport(floor,worker,coro):
    transport=globals().get('Z05_TRANSPORT')
    if transport is not None:
        return await transport.run(floor,coro)
    return await _run_busy_worker(LG.z05_worker_id(floor,worker),f'z05_{floor}_{worker}',coro)

async def _z05_pull_from_gate(floor,preferred_worker,gate_xy,spot_xy,pallet_model,job,on_gate_cleared=None):
    """Zone 05 worker uses manual pallet jack to pull outbound pallet from output gate to Zone 05 unpack spot."""
    z0=LG.LEVELS[floor-1];oz=z0+.3
    w_idx=await _pick_z05_worker(floor,preferred_worker)
    _z05_transport_pending()[(floor,w_idx)]+=1
    try:
        async with _z05_transport_lock(floor,w_idx):
            loose_event('Z05_JACK_PULL_FROM_GATE',job=job,floor=floor,worker=w_idx)
            async def _run():
                await _z05_jack_transfer(
                    floor,w_idx,gate_xy,spot_xy,
                    load_poses_fn=lambda px,py,lz:{pallet_model:(px,py,lz,0.)},
                    z_load_start=oz,z_load_end=oz,on_cleared_from=on_gate_cleared,
                )
            await _run_z05_transport(floor,w_idx,_run())
    finally:
        if on_gate_cleared is not None:
            on_gate_cleared()
        _z05_transport_pending()[(floor,w_idx)]=max(0,_z05_transport_pending()[(floor,w_idx)]-1)
        async with _z05_jack_cond():
            _z05_jack_cond().notify_all()

async def _z05_return_partial_pallet(floor,zone,spot_xy,spot_idx,pallet_model,deck,leftover_items,job,level,sid,lane,on_staged=None):
    """Stage leftover pallet beside the output gate first (no lift lock held), then acquire strict
    lock order (buf -> port -> corner -> gate -> worker), push onto the 2-slot outfeed roller, release
    roller & lift locks as soon as each slot clears, and return empty jack home in the background."""
    ret_label='Hoàn kho (Hàng dư Z05)'
    fl0=floor-1;z0=LG.LEVELS[fl0];oz=z0+.3
    out=LAYOUT.data['ports']['out'][zone];ox,oy=out['lift'];bx,by=out['buffer'];ol=f'out_lift_{zone}'
    z=C['storage_levels'][level]
    buf_lock=out_buffers[(zone,level)]
    corner_lock=out_corner_locks[(zone,fl0)]
    gate_lock=out_gate_locks[(zone,fl0)]
    gx,gy=out['gate']
    stage_xy=(-2.10,gy+(-1.35 if zone==0 else 1.35))
    carton_offsets=[(c,p[0]-spot_xy[0],p[1]-spot_xy[1],p[2]-z0) for c,p in leftover_items]
    def load_fn(px,py,lz):
        d={deck:(px,py,lz,0.)}
        for c,dx,dy,dz in carton_offsets:
            d[c]=(px+dx,py+dy,lz+dz,0.)
        return d

    spot_released=False
    buf_held=False;port_held=False;corner_held=False;gate_held=False
    ret_deck=None
    ret_handed_bg=False
    leftover_returned=False
    t_ret0=scheduler.time
    # Phase 1: move leftover pallet from Zone 05 spot -> adjacent floor staging WITHOUT holding any lift/conveyor lock.
    w_stage=await _pick_z05_worker(floor,zone)
    _z05_transport_pending()[(floor,w_stage)]+=1
    try:
        async with _z05_transport_lock(floor,w_stage):
            async def _stage_partial():
                await _z05_jack_transfer(
                    floor,w_stage,spot_xy,stage_xy,
                    load_poses_fn=load_fn,z_load_start=z0,z_load_end=z0,return_home=True,
                )
            await _run_z05_transport(floor,w_stage,_stage_partial())
    finally:
        _z05_transport_pending()[(floor,w_stage)]=max(0,_z05_transport_pending()[(floor,w_stage)]-1)
        async with _z05_jack_cond():
            _z05_jack_cond().notify_all()
    if on_staged is not None:
        on_staged()
    if spot_idx is not None:
        spot_released=True
        await _release_z05_spot(floor,zone,spot_idx)

    # Yield at staging beside the gate (holding zero locks) while full outbound deliveries need this port.
    t_yield_limit=scheduler.time+120.0
    while OUT_MAIN_INFLIGHT.get(zone,0)>0 and not STOP_REQUESTED and scheduler.time<t_yield_limit:
        await engine.until(scheduler.time+0.5)

    # Phase 2: strict lock rank order: buf_lock (1) -> out_ports (2) -> out_corner_locks (3) -> out_gate_locks (4) -> Z05_WORKER_LOCKS (5).
    await buf_lock.acquire();buf_held=True
    try:
        t_pw0=scheduler.time
        await out_ports[zone].acquire();port_held=True
        port_wait=max(0.,scheduler.time-t_pw0)
        try:
            await corner_lock.acquire();corner_held=True
            try:
                await gate_lock.acquire();gate_held=True
                try:
                    w_idx=await _pick_z05_worker(floor,zone)
                    _z05_transport_pending()[(floor,w_idx)]+=1
                    jack_ret_handed=False
                    try:
                        async with _z05_transport_lock(floor,w_idx):
                            async def _push_staged_to_gate():
                                await _z05_jack_transfer(
                                    floor,w_idx,stage_xy,(gx,gy),
                                    load_poses_fn=load_fn,z_load_start=z0,z_load_end=oz,return_home=False,
                                )
                            await _run_z05_transport(floor,w_idx,_push_staged_to_gate())
                            # Swap to a dedicated return pallet deck while keeping the actual leftover cartons visibly on top!
                            ret_deck=await FREE_RET_DECKS.get()
                            def partial_targets(px,py,pz,r_deck=ret_deck):
                                d={r_deck:(px,py,pz,0.)}
                                for c,dx,dy,dz in carton_offsets:
                                    d[c]=(px+dx,py+dy,pz+dz,0.)
                                return d
                            send({deck:(spot_xy[0],spot_xy[1],-5,0),**partial_targets(gx,gy,oz)},transmit=not args.fast)
                        # Spawn jack return home in background holding Z05_WORKER_LOCKS so out_gate/lift NEVER waits on human walking!
                        async def _ret_jack_bg(floor=floor,w_idx=w_idx,gy=gy):
                            try:
                                async with _z05_transport_lock(floor,w_idx):
                                    await _run_z05_transport(floor,w_idx,_z05_return_jack_home(floor,w_idx,gy))
                            finally:
                                _z05_transport_pending()[(floor,w_idx)]=max(0,_z05_transport_pending()[(floor,w_idx)]-1)
                                async with _z05_jack_cond():
                                    _z05_jack_cond().notify_all()
                        background_tasks.append(asyncio.create_task(_ret_jack_bg()))
                        jack_ret_handed=True
                    finally:
                        if not jack_ret_handed:
                            _z05_transport_pending()[(floor,w_idx)]=max(0,_z05_transport_pending()[(floor,w_idx)]-1)
                            async with _z05_jack_cond():
                                _z05_jack_cond().notify_all()
                    await engine.move(partial_targets(out['corner'][0],out['corner'][1],oz),1)
                finally:
                    if gate_held:
                        gate_lock.release();gate_held=False
                tracker.start_lift_task(ol,ret_label,f'LF-RET-{job+1:04d}',pallet_model)
                t_ol0=scheduler.time
                z_ol0=(poses.get(ol) or (ox,oy,oz))[2]
                await engine.move({ol:(ox,oy,oz)},C['lift_speed'])
                await settled(job,ol,oz)
                await engine.move(partial_targets(ox,oy,oz),1)
            finally:
                if corner_held:
                    corner_lock.release();corner_held=False
            async def _finish_lift_and_shuttle(r_deck=ret_deck,p_targets=partial_targets):
                nonlocal leftover_returned
                b_held=True;p_held=True
                try:
                    try:
                        await engine.move({ol:(ox,oy,z),**p_targets(ox,oy,z)},C['lift_speed'])
                        await settled(job,ol,z)
                        await engine.move(p_targets(bx,by,z),C['conveyor_speed'])
                        t_ol1=scheduler.time
                        tracker.record_lift_leg(ol,abs(oz-z_ol0)+abs(z-oz),max(0.,t_ol1-t_ol0),t_start=t_ol0,t_end=t_ol1)
                        tracker.finish_lift_task(ol)
                    finally:
                        if p_held:
                            out_ports[zone].release();p_held=False
                    t_shw=scheduler.time
                    async with acquire_level_shuttle(level) as s:
                        sh_wait=max(0.,scheduler.time-t_shw)
                        slot_pt=LAYOUT.slot_point(sid)
                        wh_pick=f"Bàn đệm Xuất {zone+1} ({bx:.2f}, {by:.2f}, T{level+1})"
                        wh_drop=f"Ô kệ {sid} ({slot_pt[0]:.2f}, {slot_pt[1]:.2f}, T{level+1})"
                        tracker.start_shuttle_task(
                            s,ret_label,f'WH-RET-{job+1:04d}',pallet_model,level,sid,scheduler.time,
                            job_id=job,pick_location=wh_pick,drop_location=wh_drop,wait_s=sh_wait,
                            lift_id=ol,lift_wait_s=port_wait,process_start_s=t_ret0,
                        )
                        await shuttle_async(s,out['buffer'],z)
                        await deck_async(s,r_deck,.12,extra_loads=carton_offsets)
                        if b_held:
                            buf_lock.release();b_held=False
                        await shuttle_async(s,slot_pt,z,r_deck,extra_loads=carton_offsets)
                        await deck_async(s,r_deck,-.06,extra_loads=carton_offsets)
                        access=(slot_pt[0],min(LAYOUT.data['road_y'],key=lambda yy:abs(yy-slot_pt[1])))
                        await shuttle_async(s,access,z)
                        tracker.finish_shuttle_task(s,scheduler.time)
                        # Swap partial return deck into stored pallet_model once tucked back inside Kho 01 rack slot
                        send({
                            r_deck:(spot_xy[0],spot_xy[1],-5,0),
                            **{c:(spot_xy[0],spot_xy[1],-5,0) for c,_ in leftover_items},
                            pallet_model:(slot_pt[0],slot_pt[1],z,0.),
                        },transmit=not args.fast)
                        event(job,'PALLET_RETURNED_TO_STORAGE',slot=sid,remaining_cartons=len(leftover_items))
                        if len(leftover_items)<int(C.get('z05_cartons_per_pallet',LG.Z05_CARTONS_PER_PALLET)):
                            PALLET_CARTONS[pallet_model]=len(leftover_items)
                        else:
                            PALLET_CARTONS.pop(pallet_model,None)
                        await stored.put((job,level,sid,lane,pallet_model))
                finally:
                    if p_held:out_ports[zone].release()
                    if b_held:buf_lock.release()
                    if r_deck is not None:
                        FREE_RET_DECKS.put_nowait(r_deck)
                    if not leftover_returned:
                        leftover_returned=True
                        for c,_ in leftover_items:
                            FREE_Z05_CARTONS[floor].put_nowait(c)
            ret_task=asyncio.create_task(_finish_lift_and_shuttle())
            ret_handed_bg=True
            port_held=False;buf_held=False
            background_tasks.append(ret_task)
        finally:
            if port_held:
                out_ports[zone].release();port_held=False
    finally:
        if buf_held:buf_lock.release()
        if not ret_handed_bg:
            if ret_deck is not None:
                FREE_RET_DECKS.put_nowait(ret_deck)
            if not leftover_returned:
                leftover_returned=True
                for c,_ in leftover_items:
                    FREE_Z05_CARTONS[floor].put_nowait(c)
        if spot_idx is not None and not spot_released:
            await _release_z05_spot(floor,zone,spot_idx)

async def z05_unpack_pallet(floor,zone,spot_xy,pallet_model,job,spot_idx=None,level=0,sid='',lane=0,is_partial_override=None,
                            wait_xy=None,heading=False,wait_slot=None):
    """Zone 05 unpack at (floor, zone, spot_xy): unpacks each Z05 spot independently in parallel,
    releases empty spots as soon as cartons leave the pallet, and supports partial return to Kho 01.
    spot_xy: the buffer place the pallet stands on (it is unpacked there); wait_slot: that place's number, freed when
    the pallet leaves it. wait_xy (legacy): the pallet is pulled from wait_xy onto spot_xy when the station is free."""
    global _z05_pallet_seq,completed
    spot_i=0 if spot_idx is None else spot_idx
    spot_released=False
    is_partial=False
    owns_zone_deck=False
    fst=Z05_FLOOR_STATE[floor]
    try:
        # a pallet already being pulled straight onto the spot goes first
        while wait_xy is not None and Z05_SPOT_HEADING[(floor,zone,spot_i)]>0 and not STOP_REQUESTED:
            await engine.until(scheduler.time+1.0)
        # The spot lock is freed as soon as the pallet has physically left the spot (a partial pallet frees it once
        # staged beside the gate, not after its whole return trip into the warehouse).
        spot_lock=Z05_SPOT_LOCKS[(floor,zone,spot_i)]
        await spot_lock.acquire();lock_state={'held':True}
        def _free_place():
            # the pallet has left its buffer place (emptied, or a partial pallet staged at the gate)
            nonlocal wait_slot
            if wait_slot is not None and wait_xy is None:
                Z05_WAITING_SLOTS[(floor,zone,spot_i)].discard(wait_slot);wait_slot=None
        def _free_spot_lock():
            _free_place()
            if lock_state['held']:
                lock_state['held']=False;spot_lock.release()
        try:
            if heading:
                Z05_SPOT_HEADING[(floor,zone,spot_i)]=max(0,Z05_SPOT_HEADING[(floor,zone,spot_i)]-1)
            if wait_xy is not None and not STOP_REQUESTED:
                loose_event('Z05_PALLET_FROM_WAITING',job=job,floor=floor,zone=zone,spot=spot_i)
                await _z05_pull_from_gate(floor,zone,wait_xy,spot_xy,pallet_model,job)
                if wait_slot is not None:
                    Z05_WAITING_SLOTS[(floor,zone,spot_i)].discard(wait_slot)
                    wait_slot=None
            _z05_pallet_seq+=1
            seq=_z05_pallet_seq
            z0=LG.LEVELS[floor-1]
            z05_per=int(C.get('z05_cartons_per_pallet',LG.Z05_CARTONS_PER_PALLET))
            on_pallet=PALLET_CARTONS.pop(pallet_model,z05_per)   # part-empty returned pallets hold fewer cartons
            if is_partial_override is not None:
                is_partial_flag=bool(is_partial_override) and 0<Z05_PARTIAL_CARTONS<z05_per and bool(sid)
            else:
                is_partial_flag=Z05_PARTIAL_EVERY>0 and (seq%Z05_PARTIAL_EVERY==(2%Z05_PARTIAL_EVERY)) and 0<Z05_PARTIAL_CARTONS<z05_per and bool(sid)
            if is_partial_flag and on_pallet>Z05_PARTIAL_CARTONS:
                take_n=Z05_PARTIAL_CARTONS
                is_partial=True
            else:
                take_n=on_pallet
            if not fst['deck_in_use'][zone]:
                fst['deck_in_use'][zone]=True
                owns_zone_deck=True
                deck=f'z05_deck_{floor}_{zone}'
            else:
                deck=pallet_model
            cartons=_alloc_z05_cartons(floor,on_pallet)
            stack=LG.z05_stack_positions(spot_xy,floor,on_pallet)
            if deck!=pallet_model:
                send({pallet_model:(spot_xy[0],spot_xy[1],-5,0),deck:(spot_xy[0],spot_xy[1],z0,0.),
                      **{c:p for c,p in zip(cartons,stack)}},transmit=not args.fast)
                if CONTINUOUS_MODE and not is_partial:
                    FREE_EVEN_PALLETS.put_nowait(pallet_model)
                    await SLOT_COORD.notify()
            else:
                send({deck:(spot_xy[0],spot_xy[1],z0,0.),
                      **{c:p for c,p in zip(cartons,stack)}},transmit=not args.fast)
            loose_event('Z05_PALLET_UNPACK_START',job=job,floor=floor,zone=zone,spot=spot_i,cartons=take_n,partial=is_partial)
            all_items=list(zip(cartons,stack))
            unpack_items=all_items[:take_n]
            leftover_items=all_items[take_n:]
            batch={
                'job':job,
                'zone':zone,
                'spot_idx':spot_i,
                'spot_xy':spot_xy,
                'deck':deck,
                'hide_deck_on_picked':True,
                'is_partial':is_partial,
                'items':list(unpack_items),
                'total_items':take_n,
                'u2_tasks':[],
                'picked_event':asyncio.Event(),
                'done_event':asyncio.Event(),
            }
            fst['spots'][(zone,spot_i)]=batch
            for w_idx in range(len(LG.Z05_WORKERS)):
                wt=fst['worker_tasks'][w_idx]
                if wt is None or wt.done():
                    fst['worker_tasks'][w_idx]=asyncio.create_task(z05_worker_loop(floor,w_idx))
            await batch['picked_event'].wait()
            fst['spots'][(zone,spot_i)]=None
            if owns_zone_deck and not is_partial:
                fst['deck_in_use'][zone]=False
                owns_zone_deck=False
            if is_partial and leftover_items and not STOP_REQUESTED:
                loose_event('Z05_PALLET_PARTIAL_RETURN',job=job,floor=floor,zone=zone,unpacked=take_n,remaining=len(leftover_items))
                if owns_zone_deck:
                    fst['deck_in_use'][zone]=False
                    owns_zone_deck=False
                spot_released=True
                await _z05_return_partial_pallet(floor,zone,spot_xy,spot_idx,pallet_model,deck,leftover_items,job,level,sid,lane,
                                                 on_staged=_free_spot_lock)
                return
            send({deck:(spot_xy[0],spot_xy[1],-5,0),**{c:(spot_xy[0],spot_xy[1],-5,0) for c,_ in leftover_items}},transmit=not args.fast)
            for c,_ in leftover_items:
                FREE_Z05_CARTONS[floor].put_nowait(c)
            if (is_partial or deck==pallet_model) and CONTINUOUS_MODE:
                FREE_EVEN_PALLETS.put_nowait(pallet_model)
                await SLOT_COORD.notify()
            release_warehouse_cell(level,sid,pallet_model)
            loose_event('Z05_PALLET_EMPTY',job=job,floor=floor,zone=zone,spot=spot_i)
            _free_place()
            if spot_idx is not None and not spot_released:
                spot_released=True
                await _release_z05_spot(floor,zone,spot_idx)
            async def _wait_complete(done_ev=batch['done_event'],j_id=job,is_p=is_partial):
                global completed
                await done_ev.wait()
                if not is_p:
                    event(j_id,'COMPLETE');completed+=1
            ct=asyncio.create_task(_wait_complete())
            Z05_COMPLETE_TASKS.append(ct)
            background_tasks.append(ct)
        finally:
            _free_spot_lock()
    finally:
        if owns_zone_deck:
            fst['deck_in_use'][zone]=False
        if wait_slot is not None:
            Z05_WAITING_SLOTS[(floor,zone,spot_i)].discard(wait_slot)
        if spot_idx is not None and not spot_released:
            await _release_z05_spot(floor,zone,spot_idx)

# Unpack cycle phases (fraction of loose_unpack_s): turn, walk, face pallet, bend+reach, grab, rise, turn,
# walk back carrying, face belt, reach over the belt, release onto the belt, straighten.
OP_PHASES=(.05,.18,.04,.12,.05,.10,.04,.22,.04,.06,.04,.06)
CARRY=(.1,1.0);PLACE=(.3,1.0);STEP=.6   # (bend, arm raise) when carrying / placing; step length (m)

_OP_PACE_T={}
_OP_LAST_STATION={}

async def _operator_cycle(i,op,spot,carton,stack_pos,dy=0.,unpack_s=None):
    """One carton: the operator steps to the pallet at 0.6-0.8 m/s, bends, picks the carton, steps back
    at 0.6-0.8 m/s and places it on the nearest section of carton belt (*U758). Total cycle is 3-5 s/carton."""
    T=float(unpack_s) if unpack_s else sample_loose_unpack_s()
    _,sy,syaw=LG.station(op)
    px,py,pyaw=LG.pallet_side(op,spot);py+=dy
    bx=min(max(px,LG.U758[0]+0.28),LG.U758[2]-0.28)
    prev_sx,prev_sy=_OP_LAST_STATION.get(i,(op['x'],sy))
    _OP_LAST_STATION[i]=(bx,sy)
    v_walk=sample_worker_walk_speed()
    shift_d=math.hypot(bx-prev_sx,sy-prev_sy)
    t_shift=(shift_d/v_walk) if shift_d>0.25 else 0.0
    d_step=math.hypot(px-bx,py-sy)
    t_walk_out=max(0.18,d_step/v_walk)
    t_walk_back=max(0.18,d_step/v_walk)
    t_manip=max(1.05,T-t_walk_out-t_walk_back)
    manip_scale=t_manip/0.60
    d=[f*manip_scale for f in OP_PHASES]
    d[1]=t_walk_out;d[7]=t_walk_back
    head_out=math.atan2(py-sy,px-bx);head_back=math.atan2(sy-py,bx-px)
    belt=(bx,LG.Y758,LG.zc(1),syaw)
    if args.fast and getattr(args,'step_dt',None) and args.step_dt>=0.25:
        eff_T=t_shift+t_walk_out+t_walk_back+t_manip
        base_t=max(scheduler.time,_OP_PACE_T.get(i,scheduler.time))
        tgt_t=base_t+eff_T
        _OP_PACE_T[i]=tgt_t
        await engine.until(tgt_t)
        send({carton:belt},transmit=False)
        return
    reach=LG.reach_for(stack_pos[2])
    state={'x':prev_sx if t_shift>0 else bx,'y':prev_sy if t_shift>0 else sy,'yaw':syaw,'bend':0.,'arm':0.}
    async def phase(dur,x=None,y=None,yaw=None,bend=None,arm=None,carry=False,carton_to=None,walk=False):
        a=dict(state);b={'x':a['x'] if x is None else x,'y':a['y'] if y is None else y,
             'yaw':a['yaw'] if yaw is None else a['yaw']+math.atan2(math.sin(yaw-a['yaw']),math.cos(yaw-a['yaw'])),
             'bend':a['bend'] if bend is None else bend,'arm':a['arm'] if arm is None else arm}
        steps=max(1,round(math.hypot(b['x']-a['x'],b['y']-a['y'])/STEP)) if walk else 0
        upper_only=not walk
        c0=poses[carton]
        def at(q):
            k={key:a[key]+(b[key]-a[key])*q for key in a}
            out=LG.operator_pose(i,k['x'],k['y'],k['yaw'],k['bend'],k['arm'],.35*math.sin(math.pi*steps*q) if walk else 0.,upper_only=upper_only)
            if carry: out[carton]=LG.held_carton(k['x'],k['y'],k['yaw'],k['bend'],k['arm'])
            elif carton_to is not None: out[carton]=tuple(c0[j]+(carton_to[j]-c0[j])*q for j in range(4))
            return out
        end=at(1.)
        await engine.move(end,duration=max(.05,dur),transform=at,shape=(lambda t:t) if walk else blend,exact=True)
        state.update(b)
    if t_shift>0:
        await phase(t_shift,x=bx,y=sy,yaw=(0.0 if bx>=prev_sx else math.pi),walk=True)
    await phase(d[0],yaw=head_out)
    await phase(d[1],x=px,y=py,walk=True)
    await phase(d[2],yaw=pyaw)
    await phase(d[3],bend=reach[0],arm=reach[1])
    grab=LG.held_carton(px,py,pyaw,*reach)
    await phase(d[4],carton_to=grab)
    await phase(d[5],bend=CARRY[0],arm=CARRY[1],carry=True)
    await phase(d[6],yaw=head_back,carry=True)
    await phase(d[7],x=bx,y=sy,walk=True,carry=True)
    await phase(d[8],yaw=syaw,carry=True)
    await phase(d[9],bend=PLACE[0],arm=PLACE[1],carry=True)
    await phase(d[10],carton_to=belt)
    await phase(d[11],bend=0.15,arm=0.70)

async def operator_cycle(i,*args,**kwargs):
    return await _run_busy_worker(i,f'op_{i}',_operator_cycle(i,*args,**kwargs))

async def loose_goods():
    """Loose pallets arrive at the floor-1 spots; the operator next to each spot unpacks it carton by
    carton onto the carton belt; cartons go up to floors 1-4 in turn and to the sorting branches in turn."""
    # When barcode classification is integrated into arrivals(), the legacy
    # independent loose-pallet generator must stay off to avoid duplicate odd loads.
    if not LOOSE_PALLETS or C.get('inbound_classification')=='barcode':return
    ops=sorted((w for w in LG.L['workers'] if w['area']=='carton_inbound'),key=lambda w:w['x'])
    op_of=[min(ops,key=lambda w:abs(w['x']-s[0])) for s in LOOSE_SPOTS]
    free=[asyncio.Semaphore(1) for _ in LOOSE_SPOTS];counter={'carton':0,'branch':{}}
    async def unpack(k):
        s=k%len(LOOSE_SPOTS);await free[s].acquire();spot=LOOSE_SPOTS[s];deck=f'loose_pallet_{s}'
        stack=LG.stack_positions(spot,LOOSE_PER)
        async def receive(dock_i,cartons):
            names=[await FREE_CARTONS.get() for _ in range(LOOSE_PER)]
            send({n:poses[n][:2]+(-5,0) for n in cartons},transmit=not args.fast)
            send({n:p+(spot[2],) for n,p in zip(names,stack)},transmit=not args.fast)
            loose_event('LOOSE_PALLET_ON_SPOT',pallet=k,spot=s)
            op=op_of[s]
            for n,p in zip(names,stack):
                await operator_cycle(LG.OPERATORS.index(op),op,spot,n,p)
                i=counter['carton'];counter['carton']+=1;dest=LG.floors()[i%len(LG.floors())]
                br=counter['branch'].get(dest,0);counter['branch'][dest]=br+1;loose_stats['cartons_on_belt']+=1
                loose_event('CARTON_ON_BELT',carton=n,pallet=k,floor=dest)
                background_tasks.append(asyncio.create_task(carton_trip(n,dest,br)))
            loose_stats['pallets_unpacked']+=1
            loose_event('LOOSE_PALLET_EMPTY',pallet=k,spot=s)
        await dock_flow.prepare('odd',k,spot,list(range(LOOSE_PER)),receive)
        free[s].release()
    jobs=[]
    for k in range(LOOSE_PALLETS):
        await engine.until(k*C['loose_pallet_interval_s'])
        loose_event('LOOSE_PALLET_ARRIVAL',pallet=k);jobs.append(asyncio.create_task(unpack(k)))
    await asyncio.gather(*jobs)

REQ_IS_PARTIAL={}
# Cartons really on a pallet that went back to storage partly unpacked (pallet model -> cartons). Pallets not
# listed are full (z05_cartons_per_pallet).
PALLET_CARTONS={}
# A "xuất tạm" request that draws an already part-empty pallet is done as a full unpack, and the partial unpack
# is carried over to the next full pallet, so the 1-in-N ratio and the full-unpack target stay unchanged.
_PARTIAL_CARRY=[0]

def _outbound_kind(requested_partial,pallet_model):
    """Return True when this dispatch is a partial unpack (only possible on a full pallet)."""
    full=pallet_model not in PALLET_CARTONS
    if requested_partial and not full:
        _PARTIAL_CARRY[0]+=1
        return False
    if not requested_partial and full and _PARTIAL_CARRY[0]>0:
        _PARTIAL_CARRY[0]-=1
        return True
    return requested_partial

async def requests(total):
    request=0
    full_dispatched=0
    out_release_times=build_hourly_release_times(HOURLY_OUTBOUND_SCHEDULE) if (HOURLY_OUTBOUND_SCHEDULE and total is None) else None
    _out_days=max(1,int(round(CYCLE_DURATION_S/DAY_DURATION_S))) if CYCLE_DURATION_S>0 else 1
    req_limit=total if total is not None else (OUTBOUND_TARGET*_out_days if OUTBOUND_TARGET>0 else (len(out_release_times) if out_release_times is not None else None))
    z05_per=int(C.get('z05_cartons_per_pallet',LG.Z05_CARTONS_PER_PALLET))
    partial_enabled=(Z05_PARTIAL_EVERY>0 and 0<Z05_PARTIAL_CARTONS<z05_per)
    if str(C.get('outbound_schedule','')).lower()=='even' and total is None and OUTBOUND_TARGET>0:
        # Even outbound plan (as Module 2): warehouse_outbound_target full unpacks per shift plus 1 partial of every
        # z05_partial_return_every requests, spread evenly over each shift.
        every=Z05_PARTIAL_EVERY
        n=int(round(OUTBOUND_TARGET*every/(every-1))) if (partial_enabled and every>1) else OUTBOUND_TARGET
        shift_s=float(C.get('cycle_duration_s',DAY_DURATION_S) or DAY_DURATION_S)
        n_days=max(1,int(round(CYCLE_DURATION_S/shift_s))) if CYCLE_DURATION_S>0 else 1
        for d in range(n_days):
            for j in range(n):
                await engine.until(d*shift_s+j*(shift_s-float(C.get('last_order_before_end_s') or 0))/n)
                if STOP_REQUESTED:return
                is_partial_req=partial_enabled and request%every==(2%every)
                REQ_IS_PARTIAL[request]=is_partial_req
                event(request,'OUTBOUND_REQUEST_QUEUED')
                REQ_QUEUE_T[request]=scheduler.time
                await out_queue.put(request)
                request+=1
        return
    # Keep outbound pipeline fed up to outbound_prefill_limit without dumping 16 requests at t=0
    total_z05_spots=len(LG.floors())*sum(len(sp) for sp in UNPACK_SPOTS)
    prefill_lim=max(4,int(C.get('outbound_prefill_limit',6)))
    out_buf=0 if out_release_times is not None else (min(total_z05_spots,prefill_lim) if (CONTINUOUS_MODE and total is None) else 0)
    if req_limit is not None:
        out_buf=min(out_buf,req_limit)
    while not STOP_REQUESTED and (req_limit is None or (request<req_limit if total is not None else full_dispatched<req_limit)):
        if out_release_times is not None:
            t_target=out_release_times[min(full_dispatched,len(out_release_times)-1)]
            if t_target>scheduler.time:
                await engine.until(t_target)
        elif request<out_buf:
            await engine.until(request*1.0)
        elif CONTINUOUS_MODE and total is None:
            while not STOP_REQUESTED:
                has_free_spot=any(not busy for busy in Z05_SPOT_BUSY.values())
                if has_free_spot and out_queue.qsize()<2 and outbound_active<8 and not stored.empty():
                    break
                await engine.until(scheduler.time+1.0)
            if not STOP_REQUESTED:
                await engine.until(scheduler.time+1.0)
        else:
            await engine.until((request-out_buf+1)*C['outbound_interval_s'])
        if STOP_REQUESTED:break
        is_partial_req=partial_enabled and (request%Z05_PARTIAL_EVERY==(2%Z05_PARTIAL_EVERY))
        REQ_IS_PARTIAL[request]=is_partial_req
        if not is_partial_req:
            full_dispatched+=1
        event(request,'OUTBOUND_REQUEST_QUEUED')
        REQ_QUEUE_T[request]=scheduler.time
        await out_queue.put(request)
        request+=1
    if req_limit is not None:
        for _ in range(2):await out_queue.put(None)

async def outbound_worker(worker):
    inflight_sem=asyncio.Semaphore(8)
    # Insertion-ordered (dict), not a set: a set of tasks iterates in memory-address order, so the order in which they
    # were cancelled at the stop, and what they still recorded at the last instant, changed from run to run.
    active_tasks={}
    async def _run_outbound_request(request):
        global completed,outbound_active
        target_floor=None;claimed_spot_idx=None;spot_handed=False
        wait_slot=None
        wh_rec=None
        try:
            if CONTINUOUS_MODE:
                claimed=await _claim_z05_spot(worker)
                if claimed is None or STOP_REQUESTED:return
                target_floor,claimed_spot_idx=claimed
            if hasattr(stored,'get_balanced'):
                # FEFO with a tolerance window, balanced over the storage levels (modules/tong_hop/fefo_inventory.py)
                def _level_load(lvl,w=worker):
                    lk=out_buffers[(w,lvl)]
                    return (1 if lk.locked() else 0)+len(getattr(lk,'_waiters',None) or ())
                job,level,sid,lane,p=await stored.get_balanced(_level_load,float(C.get('fefo_window_days',3.0)))
            else:
                job,level,sid,lane,p=await stored.get()
            if STOP_REQUESTED:return
            if CONTINUOUS_MODE:await SLOT_COORD.notify()
            floor=(target_floor-1) if target_floor is not None else (job%4)
            is_partial_req=_outbound_kind(REQ_IS_PARTIAL.pop(request,False),p)
            out_dir='Xuất tạm hoàn Z05' if is_partial_req else 'Xuất kho'
            s=f'shuttle_{level}';z=C['storage_levels'][level]
            out=LAYOUT.data['ports']['out'][worker];ox,oy=out['lift'];ol=f'out_lift_{worker}'
            oz=C['output_levels'][floor]+.3
            outbound_active+=1
            main_priority_added=False
            try:
                if not is_partial_req:
                    OUT_MAIN_INFLIGHT[worker]+=1
                    main_priority_added=True
                buf_lock=out_buffers[(worker,level)]
                buf_released=False
                corner_lock=out_corner_locks[(worker,floor)]
                gate_lock=out_gate_locks[(worker,floor)]
                corner_held=False
                gate_held=False
                t_bw0=scheduler.time
                await buf_lock.acquire()
                t_bw1=scheduler.time
                if t_bw1>t_bw0:
                    tracker.record_shuttle_wait_span(s,t_bw0,t_bw1)
                try:
                    t_req_q=REQ_QUEUE_T.pop(request,None)
                    pre_lift_wait=max(0.0,t_bw1-t_req_q) if t_req_q is not None else 0.0
                    t_shw=scheduler.time
                    async with acquire_level_shuttle(level) as s:
                        t_sh1=scheduler.time
                        sh_wait=max(0.0,t_sh1-t_shw)
                        if t_sh1>t_shw:
                            tracker.record_shuttle_wait_span(s,t_shw,t_sh1)
                        tracker.record_stage_wait('out_port_to_shuttle',sh_wait)
                        slot_pt=LAYOUT.slot_point(sid)
                        bx,by=out['buffer']
                        wh_pick=f"Ô kệ {sid} ({slot_pt[0]:.2f}, {slot_pt[1]:.2f}, T{level+1})"
                        wh_drop=f"Bàn đệm Xuất {worker+1} ({bx:.2f}, {by:.2f}, T{level+1})"
                        wh_rec=tracker.start_shuttle_task(
                            s,out_dir,f'WH-OUT-{request+1:04d}',p,level,sid,scheduler.time,
                            job_id=job,request_id=request,pick_location=wh_pick,drop_location=wh_drop,
                            wait_s=sh_wait,lift_id=ol,lift_wait_s=pre_lift_wait,
                            process_start_s=(t_req_q if t_req_q is not None else scheduler.time),
                            keep_process_open=True,
                        )
                        event(job,'OUTBOUND_DISPATCH',request=request)
                        await shuttle_async(s,slot_pt,z)
                        await deck_async(s,p,.12)
                        await shuttle_async(s,out['buffer'],z,p)
                        if not is_partial_req:
                            release_warehouse_cell(level,sid,p)
                        await deck_async(s,p,-.06)
                        await shuttle_async(s,(bx,min(LAYOUT.data['road_y'],key=lambda yy:abs(yy-by))),z)
                        tracker.finish_shuttle_task(s,scheduler.time)
                    t_port_w0=scheduler.time
                    await out_ports[worker].acquire()
                    port_held=True
                    try:
                        t_ol0=scheduler.time
                        port_wait=max(0.0,t_ol0-t_port_w0)
                        if t_ol0>t_port_w0:
                            tracker.record_lift_wait_span(ol,t_port_w0,t_ol0)
                        total_lift_wait=pre_lift_wait+port_wait
                        tracker.record_lift_wait(ol,total_lift_wait)
                        tracker.record_stage_wait('out_req_to_lift',total_lift_wait)
                        tracker.start_lift_task(ol,out_dir,f'LF-OUT-{request+1:04d}',p)
                        z_ol0=(poses.get(ol) or (ox,oy,oz))[2]
                        await engine.move({ol:(ox,oy,z)},C['lift_speed'])
                        try:
                            await settled(job,ol,z)
                        except Exception as exc:
                            tracker.record_lift_fault(ol,str(exc))
                            tracker.finish_warehouse_process(wh_rec,scheduler.time,extra_lift_wait_s=port_wait,fault_count_add=1)
                            raise
                        tracker.pallet_lift_waits['xuat'].append(max(0.0,scheduler.time-t_port_w0))
                        event(job,'OUTPUT_CABIN_TRANSFER')
                        await engine.move({p:(ox,oy,z,0)},1)
                        # Pallet has cleared the tier buffer conveyor into the lift cabin.
                        buf_lock.release()
                        buf_released=True
                        event(job,'OUTPUT_LIFT_TO_FLOOR',floor=floor+1)
                        await engine.move({ol:(ox,oy,oz),p:(ox,oy,oz,0)},C['lift_speed'])
                        try:
                            await settled(job,ol,oz)
                        except Exception as exc:
                            tracker.record_lift_fault(ol,str(exc))
                            tracker.finish_warehouse_process(wh_rec,scheduler.time,extra_lift_wait_s=port_wait,fault_count_add=1)
                            raise
                        t_gw0=scheduler.time
                        await corner_lock.acquire()
                        t_gw1=scheduler.time
                        corner_held=True
                        if t_gw1>t_gw0:
                            tracker.record_lift_blocked_span(ol,t_gw0,t_gw1)
                        event(job,'OUTPUT_GATE_TRANSFER')
                        await engine.move({p:tuple(out['corner'])+(oz,0)},1)
                        t_ol1=scheduler.time
                        tracker.record_lift_leg(ol,abs(z-z_ol0)+abs(oz-z),max(0.0,(t_gw0-t_ol0)+(t_ol1-t_gw1)),t_start=t_ol0,t_end=t_gw0)
                        if t_ol1>t_gw1:
                            tracker.record_lift_leg(ol,0.0,0.0,t_start=t_gw1,t_end=t_ol1)
                        tracker.finish_lift_task(ol)
                        tracker.finish_warehouse_process(wh_rec,scheduler.time,extra_lift_wait_s=port_wait)
                    finally:
                        if main_priority_added:
                            OUT_MAIN_INFLIGHT[worker]=max(0,OUT_MAIN_INFLIGHT[worker]-1)
                            main_priority_added=False
                        if port_held:
                            out_ports[worker].release()
                finally:
                    if not buf_released:
                        buf_lock.release()
                try:
                    await gate_lock.acquire()
                    gate_held=True
                    await engine.move({p:tuple(out['gate'])+(oz,0)},1)
                    if corner_held:
                        corner_lock.release();corner_held=False
                    event(job,'PALLET_EXIT_GATE')
                    spots=UNPACK_SPOTS[worker]
                    if claimed_spot_idx is not None:
                        spot_idx=claimed_spot_idx
                        spot=spots[spot_idx]
                        unpack_occupant[(worker,floor,spot_idx)]=p
                    else:
                        k=unpack_count.get((worker,floor),0);unpack_count[(worker,floor)]=k+1
                        spot_idx=k%len(spots);spot=spots[spot_idx];prev=unpack_occupant.pop((worker,floor,spot_idx),None)
                        if prev and math.dist(poses.get(prev,(0,0,-5))[:3],(spot[0],spot[1],oz))<0.6:send({prev:(spot[0],spot[1],-5,0)},transmit=not args.fast)
                        unpack_occupant[(worker,floor,spot_idx)]=p
                    def _release_gate_once():
                        nonlocal gate_held
                        if gate_held:
                            gate_lock.release();gate_held=False
                    skey=(floor+1,worker,spot_idx)
                    # The pallet AGV sets the pallet on a free buffer place of the station; it is unpacked there.
                    used=Z05_WAITING_SLOTS[skey]
                    while len(used)>=Z05_SPOT_CAP and not STOP_REQUESTED:   # claims keep a place free; safety only
                        await engine.until(scheduler.time+1.0)
                    wait_slot=next((i for i in range(Z05_SPOT_CAP) if i not in used),0)
                    used.add(wait_slot)
                    place=LG.FF.unpack_position_xy(spot,wait_slot,Z05_SPOT_CAP)
                    queued=Z05_SPOT_LOCKS[skey].locked() or len(used)>1
                    await _z05_pull_from_gate(floor+1,worker,tuple(out['gate']),place,p,job,on_gate_cleared=_release_gate_once)
                    event(job,'UNPACK_SPOT',spot=spot_idx,slot=wait_slot,floor=floor+1,buffer=queued)   # pallet off the gate onto its buffer place
                    spot_handed=True
                    background_tasks.append(asyncio.create_task(z05_unpack_pallet(floor+1,worker,place,p,job,spot_idx=claimed_spot_idx,level=level,sid=sid,lane=lane,is_partial_override=is_partial_req,wait_slot=wait_slot)))
                finally:
                    if corner_held:
                        corner_lock.release()
                    if gate_held:
                        gate_lock.release()
            finally:
                if main_priority_added:
                    OUT_MAIN_INFLIGHT[worker]=max(0,OUT_MAIN_INFLIGHT[worker]-1)
                outbound_active-=1
        finally:
            if claimed_spot_idx is not None and target_floor is not None and not spot_handed:
                if wait_slot is not None:
                    Z05_WAITING_SLOTS[(target_floor,worker,claimed_spot_idx)].discard(wait_slot)
                await _release_z05_spot(target_floor,worker,claimed_spot_idx)
            inflight_sem.release()
    try:
        while not STOP_REQUESTED:
            await inflight_sem.acquire()
            if STOP_REQUESTED:
                inflight_sem.release()
                break
            request=await out_queue.get()
            if request is None:
                inflight_sem.release()
                break
            t=asyncio.create_task(_run_outbound_request(request))
            active_tasks[t]=None
            t.add_done_callback(lambda done,tasks=active_tasks:tasks.pop(done,None))
        if active_tasks:
            await asyncio.gather(*active_tasks,return_exceptions=True)
    except asyncio.CancelledError:
        for t in list(active_tasks):
            if not t.done():t.cancel()
        if active_tasks:
            await asyncio.gather(*active_tasks,return_exceptions=True)
        raise

async def main():
    global p1_running,STOP_REQUESTED,_SHUTTLE_STANDBY,_z05_pallet_seq
    STOP_REQUESTED=False
    _z05_pallet_seq=0
    _SHUTTLE_LEVEL_ACTIVE.update({lvl:f'shuttle_{lvl}' for lvl in range(9)})
    _SHUTTLE_STANDBY='shuttle_9'
    _SHUTTLE_LEVEL_OF.update({**{f'shuttle_{i}':i for i in range(9)},'shuttle_9':0})
    _SHUTTLE_DUTY_START.update({f'shuttle_{i}':0.0 for i in range(9)})
    _SHUTTLE_DUTY_START['shuttle_9']=None
    _SHUTTLE_CHARGE_UNTIL.clear()
    poses['shuttle_lift_cabin']=(SHUTTLE_LIFT_XY[0],SHUTTLE_LIFT_XY[1],C['storage_levels'][0])
    _AGV_DUTY_START.clear();_SHIFT_START[0]=0.0
    _AGV_CHARGE_UNTIL.clear()
    _AGV_CHARGE_HOURS.clear()
    _ACTIVE_FORKLIFT_JOBS.clear()
    OUT_MAIN_INFLIGHT[0]=0
    OUT_MAIN_INFLIGHT[1]=0
    Z05_COMPLETE_TASKS.clear()
    for _k in Z05_JACK_PENDING:
        Z05_JACK_PENDING[_k]=0
    for key in ['inbound_interval_s','outbound_interval_s']:
        if not isinstance(C[key],(int,float)) or isinstance(C[key],bool) or not math.isfinite(C[key]) or C[key]<=0:raise ValueError(f'{key} must be positive')
    for key in ['agv_following_gap_m','speed_multiplier','agv_speed','lift_speed','shuttle_speed','conveyor_speed','agv_acceleration','lift_acceleration','shuttle_acceleration','conveyor_acceleration','agv_jerk','lift_jerk','shuttle_jerk','conveyor_jerk','agv_angular_speed','agv_angular_acceleration','agv_angular_jerk','lift_settle_s','shuttle_positioning_s','shuttle_turn_s','shuttle_lift_s','shuttle_availability','shuttle_utilization','lift_availability','lift_utilization']:
        if not isinstance(C[key],(int,float)) or isinstance(C[key],bool) or not math.isfinite(C[key]) or C[key]<=0:raise ValueError(f'{key} must be positive')
    if C['agv_following_gap_m']<.25:raise ValueError('agv_following_gap_m must be at least 0.25m')
    if len(INBOUND_PICKUP_SLOTS)<4:raise ValueError('inbound_pickup_slots must contain at least 4 pickup positions')
    if not isinstance(CYCLE_DURATION_S,(int,float)) or isinstance(CYCLE_DURATION_S,bool) or not math.isfinite(CYCLE_DURATION_S) or CYCLE_DURATION_S<0:
        raise ValueError('cycle_duration_s must be non-negative')
    (ROOT/'events.jsonl').write_text('')
    for attempt in range(60):
        try:
            send({k:v for i in range(N_FORKLIFTS) for k,v in assembly(i,PARKS[i],.02).items()},transmit=not args.no_gz);break
        except RuntimeError:
            if attempt==59:raise
            await asyncio.sleep(1)
    for i in range(10):poses[f'shuttle_{i}']=LAYOUT.slot_point(LAYOUT.parking[i//9])+(C['storage_levels'][i%9],)
    p1_med_count=int(C.get('p1_med_boxes_per_carton',LG.U1_MED_PER_CARTON))
    p1_med_total=max(1,P1_PER_RACK)*p1_med_count
    for f,zf in enumerate(LG.LEVELS,1):
        for agv_k,home_br in enumerate(LG.U1_AGV_HOME_BRANCHES):
            bx,u1_y,z0,_=LG.u1_rack_pose(f,home_br)
            poses[f'u1_agv_{f}_{agv_k}']=(bx,u1_y,z0,math.pi/2)
        for b in range(len(LG.BRANCHES)):
            bx,u1_y,z0,_=LG.u1_rack_pose(f,b)
            poses[f'u1_rack_{f}_{b}_0']=(bx,u1_y,z0,0.)
            poses[f'u1_trolley_{f}_{b}']=LG.u1_trolley_pose(f,b)
            for r_idx in range(1,LG.U1_RACKS_PER_BRANCH):
                cell=LG.U1_BRANCH_CELLS[b][r_idx]
                poses[f'u1_rack_{f}_{b}_{r_idx}']=(cell['x'],cell['y'],z0,cell.get('yaw',0.))
        for z_idx in range(len(LG.Z05_WORKERS)):
            poses[f'z05_jack_{f}_{z_idx}']=LG.z05_jack_home(f,z_idx)
        for agv_k,home_u2 in enumerate(LG.U2_AGV_HOME_STATIONS):
            rx,ry,z0,_=LG.u2_rack_pose(f,home_u2)
            poses[f'u2_agv_{f}_{agv_k}']=(rx,ry,z0,0.)
        for u2_idx in range(len(LG.U2_WORKERS)):
            rx,ry,z0,ryaw=LG.u2_rack_pose(f,u2_idx)
            poses[f'u2_rack_{f}_{u2_idx}_0']=(rx,ry,z0,ryaw)
            poses[f'u2_trolley_{f}_{u2_idx}']=LG.u2_trolley_pose(f,u2_idx)
            for r_idx in range(1,LG.U2_RACKS_PER_STATION):
                cell=LG.U2_STATION_CELLS[u2_idx][r_idx]
                poses[f'u2_rack_{f}_{u2_idx}_{r_idx}']=(cell['x'],cell['y'],z0,cell.get('yaw',0.))
        for agv_k,home_st in enumerate(LG.P1_AGV_HOME_STATIONS):
            rx,ry,z0,_=LG.p1_rack_pose(f,home_st)
            agv_yaw=-math.pi/2 if LG.FF.p1_row(home_st)==0 else 0.
            poses[f'p1_agv_{f}_{agv_k}']=(rx,ry,z0,agv_yaw)
        for st_idx in range(len(LG.P1_STATIONS)):
            rx,ry,z0,ryaw=LG.p1_rack_pose(f,st_idx)
            poses[f'p1_rack_{f}_{st_idx}_0']=(rx,ry,z0,ryaw)
            t_pose=LG.p1_trolley_pose(f,st_idx)
            poses[f'p1_trolley_{f}_{st_idx}']=t_pose
            for c_idx in range(P1_CARTON_MODELS):
                poses[f'p1_carton_{f}_{st_idx}_{c_idx}']=LG.trolley_carton_pose(t_pose,c_idx)
            for m in range(p1_med_total):
                poses[f'p1_med_{f}_{st_idx}_{m}']=LG.u1_med_on_rack((rx,ry,z0,ryaw),1 if p1_med_count==1 else (m%p1_med_count),m//p1_med_count)
            for r_idx in range(1,LG.P1_RACKS_PER_STATION):
                cell=LG.P1_STATION_CELLS[st_idx][r_idx]
                c_pose=(cell['x'],cell['y'],z0,cell.get('yaw',0.))
                poses[f'p1_rack_{f}_{st_idx}_{r_idx}']=c_pose
            for r_idx in range(LG.P1_RACKS_PER_STATION,3):
                poses[f'p1_rack_{f}_{st_idx}_{r_idx}']=(rx,ry,-5.,ryaw)
        for k_idx,cell in enumerate(LG.FF.K04_MOVABLE_STOCK_CELLS):
            poses[f'k04_stock_{f}_{k_idx}']=(cell['x'],cell['y'],z0,cell.get('yaw',0.))
    _init_agv_positions()
    for i in range(2):
        for direction in ['in','out']:poses[f'{direction}_lift_{i}']=tuple(LAYOUT.data['ports'][direction][i]['lift'])+(.3,)
    use_barcode=C.get('inbound_classification')=='barcode' and bool(LOOSE_SPOTS)
    even_jobs=[j for j in range(C['jobs']) if not use_barcode or inbound_classification(j)=='even']
    for j in even_jobs:poses[f'pallet_{j}']=inbound_pickup_position(j)
    while not FREE_EVEN_PALLETS.empty():FREE_EVEN_PALLETS.get_nowait()
    for j in even_jobs:FREE_EVEN_PALLETS.put_nowait(f'pallet_{j}')
    extra_pallets=[f'pallet_pool_{i}' for i in range(max(0,int(C.get('continuous_extra_pallets',0))))]
    for i,p in enumerate(extra_pallets):
        poses[p]=inbound_pickup_position(i)
        if CONTINUOUS_MODE:FREE_EVEN_PALLETS.put_nowait(p)
    # Loads appear at configured arrival times, rather than all being present initially.
    hidden_even={f'pallet_{j}':(inbound_pickup_position(j)[0],-17,-5,0) for j in even_jobs}
    hidden_even.update({p:(inbound_pickup_position(i)[0],-17,-5,0) for i,p in enumerate(extra_pallets)})
    if hidden_even:
        poses.update(hidden_even)
        last_tx_poses.update(hidden_even)
    if LOOSE_PALLETS:   # loose-goods pallet decks and cartons start hidden below their spot
        while not FREE_CARTONS.empty():FREE_CARTONS.get_nowait()
        for i in range(LOOSE_CARTON_POOL):FREE_CARTONS.put_nowait(f'carton_{i}')
        while not FREE_RET_DECKS.empty():FREE_RET_DECKS.get_nowait()
        for r_idx in range(8):FREE_RET_DECKS.put_nowait(f'z05_ret_deck_{r_idx}')
        for f in LG.floors():
            while not FREE_Z05_CARTONS[f].empty():FREE_Z05_CARTONS[f].get_nowait()
            for c_idx in range(Z05_CARTON_POOL):FREE_Z05_CARTONS[f].put_nowait(f'z05_carton_{f}_{c_idx}')
        hidden={f'loose_pallet_{s}':(sp[0],sp[1],-5,sp[2]) for s,sp in enumerate(LOOSE_SPOTS)}
        hidden.update({f'z05_ret_deck_{r_idx}':(LOOSE_SPOTS[0][0],LOOSE_SPOTS[0][1],-5,0) for r_idx in range(8)})
        hidden.update({f'carton_{i}':(LOOSE_SPOTS[0][0],LOOSE_SPOTS[0][1],-5,0) for i in range(LOOSE_CARTON_POOL)})
        u1_med_total=max(1,U1_PER_RACK)*int(C.get('u1_med_boxes_per_carton',LG.U1_MED_PER_CARTON))
        u2_med_total=max(1,U2_PER_RACK)*int(C.get('u2_med_boxes_per_carton',LG.U1_MED_PER_CARTON))
        for f in LG.floors():
            for b in range(len(LG.BRANCHES)):
                bx,u1_y,_,_=LG.u1_rack_pose(f,b)
                for r_idx in range(LG.U1_RACKS_PER_BRANCH):
                    for m in range(u1_med_total):
                        hidden[f'u1_med_{f}_{b}_{r_idx}_{m}']=(bx,u1_y,-5,0)
            for z_idx in range(len(LG.Z05_WORKERS)):
                wx,wy,_,_=LG.z05_station(f,z_idx)
                hidden[f'z05_deck_{f}_{z_idx}']=(wx,wy,-5,0)
            w0x,w0y,_,_=LG.z05_station(f,0)
            for c_idx in range(Z05_CARTON_POOL):
                hidden[f'z05_carton_{f}_{c_idx}']=(w0x,w0y,-5,0)
            for u2_idx in range(len(LG.U2_WORKERS)):
                rx,ry,_,_=LG.u2_rack_pose(f,u2_idx)
                for r_idx in range(LG.U2_RACKS_PER_STATION):
                    for m in range(u2_med_total):
                        hidden[f'u2_med_{f}_{u2_idx}_{r_idx}_{m}']=(rx,ry,-5,0)
        poses.update(hidden)
        last_tx_poses.update(hidden)
        for i,op in enumerate(LG.OPERATORS):send(LG.operator_pose(i,*LG.station(op)),transmit=False)   # operators at the belt
        anim_ops={}
        for f in LG.floors():
            for b in range(len(LG.BRANCHES)):
                wx,wy,wyaw,wz=LG.u1_station(f,b)
                anim_ops.update(LG.operator_pose(LG.u1_worker_id(f,b),wx,wy,wyaw,z0=wz))
            for z_idx in range(len(LG.Z05_WORKERS)):
                wx,wy,wyaw,wz=LG.z05_station(f,z_idx)
                anim_ops.update(LG.operator_pose(LG.z05_worker_id(f,z_idx),wx,wy,wyaw,z0=wz))
            for u2_idx in range(len(LG.U2_WORKERS)):
                wx,wy,wyaw,wz=LG.u2_station(f,u2_idx)
                anim_ops.update(LG.operator_pose(LG.u2_worker_id(f,u2_idx),wx,wy,wyaw,z0=wz))
            for st_idx in range(len(LG.P1_STATIONS)):
                wx,wy,wyaw,wz=LG.p1_station(f,st_idx)
                anim_ops.update(LG.operator_pose(LG.p1_worker_id(f,st_idx),wx,wy,wyaw,z0=wz))
        send(anim_ops,transmit=False)
    for occupied in WAREHOUSE_CELLS:
        occupied.clear()
    for i in range(C.get('initial_outbound_pallets',0)):
        sid,level=initial_stock_cell(i);p=f'pallet_out_{i}'
        if LAYOUT.cad52:
            WAREHOUSE_CELLS[level][sid]=p
        poses[p]=LAYOUT.slot_point(sid)+(C['storage_levels'][level],0)
        await stored.put((C['jobs']+i,level,sid,i%2,p))
    dock_flow.initialize()
    p1_running=True
    p1_tasks=[asyncio.create_task(p1_station_loop(f,st_idx)) for f in LG.floors() for st_idx in range(len(LG.P1_STATIONS))]
    if globals().get('FINISHED_OUTBOUND') is not None:
        background_tasks.extend(FINISHED_OUTBOUND.start())
    if globals().get('MANUAL_SORTING') is not None and hasattr(MANUAL_SORTING,'start'):
        background_tasks.extend(MANUAL_SORTING.start())   # 3D view: trolleys to the upper-floor zones (display only)
    n_loose_ops=max(1,min(len(LG.OPERATORS),int(C.get('loose_operator_count') or len(LG.OPERATORS))))   # sorting operator_count
    if LOOSE_SPOTS:background_tasks.extend(asyncio.create_task(loose_worker(k)) for k in range(n_loose_ops))
    if not args.fast:
        background_tasks.append(asyncio.create_task(station_workers_ambient_loop()))
        background_tasks.append(asyncio.create_task(pallet_pick_supervisor_loop()))
    total=None if CONTINUOUS_MODE else (args.jobs if args.jobs is not None else C['jobs'])
    ticker=asyncio.create_task(engine.run())
    even_total=None if total is None else sum(1 for job in range(total) if inbound_classification(job)=='even')
    stop_event=asyncio.Event()
    stop_reason={'text':'Dừng mô phỏng liên tục' if total is None else f'Hoàn thành đủ {total} pallet cấu hình'}
    def _traffic_snapshot():
        return {
            'engine_ticks':engine.total_ticks,
            'dual_agv_motion_ticks':engine.dual_agv_ticks,
            'same_direction_following_ticks':engine.following_ticks,
            'multiple_shuttle_motion_ticks':engine.multi_shuttle_ticks,
            'inbound_outbound_overlap_ticks':engine.overlap_ticks,
            'route_checks':route_checks,
            'rail_contact_checks':rail_checks,
            'agv_traffic_stats':dict(agv_traffic_stats),
        }
    def request_stop(reason_text):
        global STOP_REQUESTED
        STOP_REQUESTED=True
        SLOT_COORD.wake_all()
        _wake_z05_spots()
        _wake_z05_jack()
        _wake_z05_u2()
        for pool in (*U1_AGV_POOLS.values(),*U2_AGV_POOLS.values(),*P1_AGV_POOLS.values()):
            pool.wake_all()
        engine.wake_waiters()
        if not stop_event.is_set():
            stop_reason['text']=reason_text
            stop_event.set()
    loop=asyncio.get_running_loop()
    sigs=[s for s in (signal.SIGINT,signal.SIGTERM,getattr(signal,'SIGHUP',None)) if s is not None]
    def _sig_handler(signum,_frame):
        global STOP_REQUESTED
        STOP_REQUESTED=True
        sname=signal.Signals(signum).name
        try:loop.call_soon_threadsafe(request_stop,f'Dừng mô phỏng theo tín hiệu {sname}')
        except RuntimeError:pass
    for sig in sigs:
        try:signal.signal(sig,_sig_handler)
        except (ValueError,OSError,RuntimeError):pass
    async def _shift_end_recharge():
        """At the end of every shift (each cycle_duration_s) all AGVs, unpack forklifts and shuttles charge overnight
        to 100% (one 8 h shift a day).
        The night is not simulated: the next shift starts at once with full batteries, while pallets, trucks
        and stock carry over (no reset of goods). Daytime charges still running are ended at that moment."""
        d=1
        while engine.running and not STOP_REQUESTED:
            t_end=d*DAY_DURATION_S
            if CYCLE_DURATION_S>0 and t_end>=CYCLE_DURATION_S-1e-6:return   # no shift after the last one
            await engine.until(t_end)
            if not engine.running or STOP_REQUESTED:return
            t=scheduler.time
            agv_untils=list(_AGV_CHARGE_UNTIL.values())
            _AGV_CHARGE_UNTIL.clear();_AGV_CHARGE_HOURS.clear()
            _SHIFT_START[0]=t
            for aid in list(_AGV_DUTY_START):_AGV_DUTY_START[aid]=t
            for sid in list(_SHUTTLE_CHARGE_UNTIL):
                _SHUTTLE_CHARGE_UNTIL.pop(sid,None)
            for lvl,sid in _SHUTTLE_LEVEL_ACTIVE.items():_SHUTTLE_DUTY_START[sid]=t
            tracker.shift_end_recharge(t)
            forklifts=globals().get('Z05_TRANSPORT')   # unpack forklifts of the integrated run (pallet_agv.py)
            if forklifts is not None:agv_untils+=forklifts.shift_end_recharge()
            if agv_untils:engine.release_waiters_at(agv_untils)
            for pool in (*U1_AGV_POOLS.values(),*U2_AGV_POOLS.values(),*P1_AGV_POOLS.values()):
                pool.wake_all()
            event(-1,'SHIFT_END_FULL_CHARGE',day=d,agvs=len(tracker.agvs),shuttles=len(tracker.shuttles))
            d+=1
    def _hms(sec):
        sec=int(max(0,sec));return f'{sec//3600:d}:{sec%3600//60:02d}:{sec%60:02d}'
    async def _day_progress():
        """Print one progress line to the console / controller.log at the end of every simulated day."""
        n_days=max(1,int(round(CYCLE_DURATION_S/DAY_DURATION_S)))
        for d in range(1,n_days+1):
            await engine.until(min(d*DAY_DURATION_S,CYCLE_DURATION_S))
            if not engine.running or STOP_REQUESTED:return
            wall=time.monotonic()-WALL_START
            left=wall/d*(n_days-d)
            print(f'[TIẾN ĐỘ] Đã xong ngày {d}/{n_days} | thời gian thực đã chạy {_hms(wall)} | còn khoảng {_hms(left)}',flush=True)
    async def _watch_duration():
        await engine.until(CYCLE_DURATION_S)
        # A stop requested earlier (signal, error) also wakes this waiter: only the real end of the run is "complete".
        if engine.running and not STOP_REQUESTED and scheduler.time>=CYCLE_DURATION_S-1e-6:
            n_days=CYCLE_DURATION_S/DAY_DURATION_S
            print(f'[HOÀN THÀNH] Đã chạy đủ {n_days:g} ngày ({_hms(CYCLE_DURATION_S)} giờ mô phỏng) '
                  f'trong {_hms(time.monotonic()-WALL_START)} thời gian thực. Đang lưu báo cáo Excel...',flush=True)
            request_stop(f'Kết thúc đúng thời lượng chu trình ({CYCLE_DURATION_S:.1f}s)')
    async def _auto_save_reports():
        # Each checkpoint deep-copies the whole tracker on the event loop and rebuilds the full workbook, and both
        # grow with simulated time. Every 10 s that stalled long (10-day) runs more and more, so the default is now
        # 120 s of wall time (config: autosave_interval_wall_s; 0 disables checkpoints, the final report is kept).
        interval=float(C.get('autosave_interval_wall_s',120.0) or 0.0)
        if interval<=0:return
        warned=False
        try:
            delay=min(30.0,interval)
            while engine.running and not stop_event.is_set():
                await asyncio.sleep(delay)
                delay=interval
                if not engine.running or stop_event.is_set():break
                try:
                    snap=tracker.snapshot(
                        scheduler.time,'Đang chạy mô phỏng (bản lưu tự động)',dock_flow.stats,loose_stats,
                        wall_duration_s=max(0.0,time.monotonic()-WALL_START),traffic_stats=_traffic_snapshot(),
                    )
                    await asyncio.to_thread(export_excel,snap,ROOT/'reports',{**loose_stats,'complete':completed,'inbound_stored':stored_count})
                except Exception as exc:
                    # e.g. the report is open in Excel (Windows locks it). Keep simulating and retry next time
                    # instead of silently ending all checkpoints.
                    if not warned:
                        print(f'[CẢNH BÁO] Không lưu tự động được báo cáo Excel: {exc}. Đóng file Excel đang mở; sẽ thử lại.',flush=True)
                        warned=True
        except asyncio.CancelledError:
            pass
    workers=asyncio.gather(arrivals(total),requests(even_total),*(agv_worker(i) for i in range(N_FORKLIFTS)),outbound_worker(0),outbound_worker(1),loose_goods())
    stop_wait=asyncio.create_task(stop_event.wait())
    duration_watch=asyncio.create_task(_watch_duration()) if CYCLE_DURATION_S>0 else None
    day_progress=asyncio.create_task(_day_progress()) if CYCLE_DURATION_S>0 else None
    shift_charge=asyncio.create_task(_shift_end_recharge()) if (CONTINUOUS_MODE and C.get('shift_end_full_charge',True)) else None
    checkpoint_task=asyncio.create_task(_auto_save_reports()) if not args.fast else None
    try:
        if CYCLE_DURATION_S>0:
            def _on_workers_done(t):
                if not t.cancelled():
                    exc=t.exception()
                    if exc is not None and not isinstance(exc,asyncio.CancelledError):
                        request_stop(f'Lỗi tiến trình: {exc}')
            workers.add_done_callback(_on_workers_done)
            done,_=await asyncio.wait([ticker,stop_wait],return_when=asyncio.FIRST_COMPLETED)
        else:
            done,_=await asyncio.wait([ticker,workers,stop_wait],return_when=asyncio.FIRST_COMPLETED)
        if ticker in done:
            await ticker
            if getattr(engine,'disconnect_reason',None) and not stop_event.is_set():
                request_stop(engine.disconnect_reason)
        if not stop_event.is_set() and workers in done and total is not None:
            await workers
            while not stop_event.is_set() and (inbound_active>0 or loose_stats['pallets_unpacked']<sum(1 for j in range(total) if inbound_classification(j)=='odd')):await asyncio.sleep(0 if args.fast else .01)
            while not stop_event.is_set() and loose_stats['cartons_delivered']<loose_stats['cartons_on_belt']:await asyncio.sleep(0 if args.fast else .01)
            if Z05_COMPLETE_TASKS and not stop_event.is_set():
                await asyncio.gather(*Z05_COMPLETE_TASKS,return_exceptions=True)
        else:
            was_cancelled_by_stop=stop_event.is_set()
            if not workers.done():workers.cancel()
            await asyncio.gather(workers,return_exceptions=True)
            if not workers.cancelled() and workers.done():
                exc=workers.exception()
                if exc is not None and not (was_cancelled_by_stop and isinstance(exc,asyncio.CancelledError)):
                    raise exc
    finally:
        STOP_REQUESTED=True
        p1_running=False
        engine.running=False
        engine.wake_waiters()
        for m_item in list({id(v):v for v in engine.motions.values()}.values()):
            fut=m_item.get('future')
            if fut is not None and not fut.done():fut.cancel()
        _wake_z05_spots()
        _wake_z05_jack()
        _wake_z05_u2()
        z05_wt=[t for fst in Z05_FLOOR_STATE.values() for t in fst['worker_tasks'].values() if t is not None]
        all_bg=[t for t in [duration_watch,day_progress,shift_charge,stop_wait,checkpoint_task,*background_tasks,*p1_tasks,*z05_wt] if t is not None]
        pending=[t for t in all_bg if not t.done()]
        for _ in range(4):
            if not pending:break
            for t in pending:
                if not t.done():t.cancel()
            # Let the cancelled tasks clean up for a fixed number of event-loop passes. A wall-clock timeout
            # (asyncio.wait(timeout=0.05)) made the work finished at the stop, and so the report, depend on the
            # speed of the computer.
            for _pass in range(200):
                if all(t.done() for t in pending):break
                await asyncio.sleep(0)
            pending=[t for t in pending if not t.done()]
        if all_bg:await asyncio.gather(*all_bg,return_exceptions=True)
        await asyncio.gather(ticker,return_exceptions=True)
        if args.fast and not args.no_gz:send(dict(poses))
        wall_elapsed=max(0.0,time.monotonic()-WALL_START)
        report_summary=tracker.finalize(scheduler.time,stop_reason['text'],dock_flow.stats,loose_stats,wall_duration_s=wall_elapsed,traffic_stats=_traffic_snapshot())
        excel_paths=export_excel(tracker,ROOT/'reports',report_summary={**loose_stats,'complete':completed,'inbound_stored':stored_count})
        report={'complete':completed,'inbound_stored':stored_count,'remaining_stored':stored.qsize(),'jobs_requested':('continuous' if total is None else total),'events':event_count,'swept_pose_checks':route_checks,'rail_contact_checks':rail_checks,
                'max_concurrent_motions':engine.max_active,'dual_agv_motion_ticks':engine.dual_agv_ticks,'same_direction_following_ticks':engine.following_ticks,'multiple_shuttle_motion_ticks':engine.multi_shuttle_ticks,'inbound_outbound_overlap_ticks':engine.overlap_ticks,
                'inbound_interval_s':C['inbound_interval_s'],'outbound_interval_s':C['outbound_interval_s'],'max_pending_inbound':max_pending,
                'loose_pallets_unpacked':loose_stats['pallets_unpacked'],'loose_cartons_delivered':loose_stats['cartons_delivered'],
                'loose_cartons_per_floor':{str(k):v for k,v in sorted(loose_stats['per_floor'].items())},
                'dock_flow':dock_flow.stats,
                'cycle_duration_limit_s':CYCLE_DURATION_S,'continuous_mode':CONTINUOUS_MODE,'stop_reason':stop_reason['text'],
                'excel_report':excel_paths,'report_summary':report_summary,
                'mode':'Concurrent CAD constrained kinematic','demo_duration_s':scheduler.time,'wall_duration_s':wall_elapsed}
        (ROOT/'validation.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf-8')
        (ROOT/'cad-route-log.json').write_text(json.dumps(list(shuttle_route_log)))
        if _EVENTS_FP is not None and not _EVENTS_FP.closed:
            _EVENTS_FP.flush()
            _EVENTS_FP.close()
        print(f"Excel report saved: {excel_paths['latest']} ({excel_paths['timestamped']})",flush=True)
        print(json.dumps(report,ensure_ascii=False),flush=True)

if __name__=='__main__':
    try:asyncio.run(main())
    except Exception as exc:event(-1,'ERROR',message=str(exc));raise
