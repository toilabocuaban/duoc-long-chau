"""Rigid-body AGV motion and sampled swept-envelope checks (metres/radians).

Inbound pallets are picked from the 4 pallet spots of the full-case palletising area on floor 1 of
the 4-floor building (CAD: 4 x 0.99 x 1.21 m spots side by side, 1.2 m side north-south). The F4
enters from the south with the forks along the 1.2 m side. Lanes run inside floor 1 and continue
straight into the 4-way store (floor 1 of both buildings is open, no wall):
  RETURN_Y  -6.4  empty AGVs westbound to the spots / parking
  LOAD_Y    -8.4  loaded AGVs eastbound to the inbound chain conveyors (clear of the SE columns at y ~ -9.7)
"""
import json
import math
from pathlib import Path

OFFSET = 1.8
from cad_navigation import LAYOUT
_C = json.loads((Path(__file__).resolve().parent / 'config.json').read_text())
# Facing north (forks away from the lanes). An AGV waiting at its park column on the return lane must stay
# clear of a loaded AGV turning east under the easternmost spot (load sweep up to x ~ -27.65): forks reach px - 2.4.
PARKS = [(12.8, -4.5, 0, math.pi / 2), (17.3, -4.5, 0, math.pi / 2)]
LOAD_Y = -8.8
RETURN_Y = -6.4
TRANSIT_Y = LOAD_Y
PALLET_CLEARANCE = .03   # CAD spot pitch 1.045 m for 1.0 m pallets: 22 mm per side; chassis keeps 120 mm

def pickup_position(job):
    slots = _C.get('inbound_pickup_slots')
    if slots: return tuple(slots[job % len(slots)])
    return (-36 + job * 4, -17, 0, -math.pi)

def wrap(a): return math.atan2(math.sin(a), math.cos(a))

def rigid(base, forward, lateral=0, z=0):
    x,y,_,yaw=base
    return (x+forward*math.cos(yaw)-lateral*math.sin(yaw),
            y+forward*math.sin(yaw)+lateral*math.cos(yaw),z,yaw)

def assembly(i,base,fork_height,payload=None):
    result={f'agv_{i}':base, f'fork_{i}':rigid(base,.8,z=fork_height)}
    if payload is not None:
        # Forks run along the pallet's 1.2 m side (F4-1000, 1200 mm forks): pallet yaw = AGV yaw.
        result[payload]=rigid(base,OFFSET,z=fork_height+.1)
    return result

def samples(start,end,speed=1,angular_speed=.55):
    length=math.dist(start[:3],end[:3]); angle=wrap(end[3]-start[3])
    duration=max(length/max(.1,speed),abs(angle)/angular_speed,.1)
    # Spatial/angular limits are used even during accelerated verification.
    count=max(1,math.ceil(length/.075),math.ceil(abs(angle)/.025))
    for k in range(1,count+1):
        t=k/count
        yield (tuple(start[j]+(end[j]-start[j])*t for j in range(3))+(start[3]+angle*t,),duration/count)

def rect(p,hx,hy): return (p[0],p[1],hx,hy,p[3] if len(p)>3 else 0)

def overlaps(a,b,clearance=.12):
    # Separating axis theorem for oriented rectangles, including safety clearance. The projections are written out
    # (axes (c, s) and (-s, c) of each rectangle) with the same products and sums as the former generator form.
    return overlaps_cs(a,math.cos(a[4]),math.sin(a[4]),b,math.cos(b[4]),math.sin(b[4]),clearance)

def overlaps_cs(a,ca,sa,b,cb,sb,clearance=.12):
    """overlaps() with cos / sin of each rectangle's yaw already known (rectangles of one vehicle share its yaw)."""
    h=clearance/2
    ha0,ha1,hb0,hb1=a[2]+h,a[3]+h,b[2]+h,b[3]+h
    dx,dy=b[0]-a[0],b[1]-a[1]
    for ux,uy in ((ca,sa),(-sa,ca),(cb,sb),(-sb,cb)):
        ra=ha0*abs(ux*ca+uy*sa)+ha1*abs(ux*-sa+uy*ca)
        rb=hb0*abs(ux*cb+uy*sb)+hb1*abs(ux*-sb+uy*cb)
        if abs(dx*ux+dy*uy)>=ra+rb: return False
    return True

def check_pose(i,base,poses,payload=None,pickup=None,pallet_names=None):
    # pallet_names: optional precomputed pallet keys of `poses`, so the hot loop skips scanning every model.
    body=rect(base,.83,.65)
    moving=[body]
    if payload: moving.append(rect(assembly(i,base,.2,payload)[payload],.6,.5))
    for peer in range(len(PARKS)):
        if peer==i: continue
        if f'agv_{peer}' in poses:
            other=poses[f'agv_{peer}']
            peer_parts=[rect(other,.83,.65),rect(rigid(other,1.55),.85,.4)]
            for a in moving:
                if any(overlaps(a,b,.25) for b in peer_parts):
                    raise RuntimeError(f'Unsafe route: AGV {i+1} intersects parked AGV {peer+1}')
    if pallet_names is None:pallet_names=[n for n in poses if n.startswith('pallet_')]
    for name in pallet_names:
        p=poses[name]
        # Only floor-level pallets are obstacles: skip racked (z>1) and hidden, not-yet-arrived loads (z<-1).
        if name==payload or abs(p[2])>1.0: continue
        # Forks and load reach under 3 m from the AGV centre: skip far pallets (thousands of floor-level stock).
        if abs(p[0]-base[0])>6.0 or abs(p[1]-base[1])>6.0: continue
        obstacle=rect(p,.6,.5)
        # The chassis is never permitted to enter even the intended pickup load.
        if overlaps(body,obstacle): raise RuntimeError(f'AGV {i+1} chassis intersects {name}')
        if name!=pickup:
            # Fork clearance from neighbouring goods, and payload clearance.
            for part in moving[1:]+[rect(rigid(base,1.6),.8,.38)]:
                if overlaps(part,obstacle,PALLET_CLEARANCE): raise RuntimeError(f'AGV {i+1} load/forks intersect {name}')
    # Conveyor rails begin at y=-3.5. Only forks/load may enter the transfer area.
    for port in LAYOUT.data['ports']['in']:
        x,y=port['infeed']
        if overlaps(body,(x,y,.65,port['infeed_length']/2,0),.05):
            raise RuntimeError('AGV chassis entered inbound conveyor envelope')

PICKUP_LEGS_FROM_LANE = 2   # route_to_pickup()[2:] starts on the return lane (used for redispatch)

def route_to_pickup(i,job,position=None):
    x,y,_,_=position if position is not None else pickup_position(job)
    px=PARKS[i][0]
    yaw_travel = 0.0 if x >= px else math.pi
    return [
        ((px,RETURN_Y,0,math.pi/2),'ALIGN_DEPARTURE'),        # reverse out of the parking box onto the lane
        ((px,RETURN_Y,0,yaw_travel),'TURN_IN_PICKUP_AISLE'),
        ((x,RETURN_Y,0,yaw_travel),'TRAVEL_TO_PICKUP'),
        ((x,RETURN_Y,0,math.pi/2),'ALIGN_WITH_PALLET'),
        ((x,y-OFFSET,0,math.pi/2),'INSERT_FORKS')]              # spot entered from the south

def route_to_gate(i,x,port_idx=None,from_x=None):
    in_ports = LAYOUT.data['ports']['in']
    p_idx = (i % len(in_ports)) if port_idx is None else (port_idx % len(in_ports))
    drop=in_ports[p_idx]['drop'][1]
    ref_x = PARKS[i][0] if from_x is None else from_x
    yaw_gate = 0.0 if x >= ref_x else math.pi
    return [((None,LOAD_Y,0,math.pi/2),'REVERSE_WITH_LOAD'),
            ((None,LOAD_Y,0,yaw_gate),'TURN_WITH_LOAD'),
            ((x,LOAD_Y,0,yaw_gate),'TRAVEL_WITH_LOAD'),
            ((x,LOAD_Y,0,math.pi/2),'ALIGN_WITH_CONVEYOR'),
            ((x,drop-OFFSET,0,math.pi/2),'APPROACH_INBOUND')]

def route_home(i,x):
    px=PARKS[i][0]
    yaw_ret = 0.0 if px >= x else math.pi
    return [((x,RETURN_Y,0,math.pi/2),'REVERSE_CLEAR_OF_CONVEYOR'),
            ((x,RETURN_Y,0,yaw_ret),'TURN_TO_RETURN'),
            ((px,RETURN_Y,0,yaw_ret),'RETURN_ALONG_AISLE'),
            ((px,RETURN_Y,0,math.pi/2),'ALIGN_WITH_PARKING'),
            ((px,PARKS[i][1],0,math.pi/2),'PARK'),
            (PARKS[i],'PARK_ALIGNED')]
