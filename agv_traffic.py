"""Time-space reservations allow same-direction following without changing motion profiles."""
from dataclasses import dataclass
import math
from motion_profile import blend,bounds,bounds_cs,intersects
from agv_motion import rect,rigid,overlaps,overlaps_cs

@dataclass
class Plan:
    start:tuple
    end:tuple
    began:float
    duration:float
    loaded:bool=False
    shape:object=None  # normalised motion law of the leg (S-curve from the controller)
    def at(self,time):
        q=(self.shape or blend)((time-self.began)/self.duration)
        s,e=self.start,self.end
        if len(s)==4 and len(e)==4:   # (x, y, z, yaw): same expression per component, without the generator
            return (s[0]+(e[0]-s[0])*q,s[1]+(e[1]-s[1])*q,s[2]+(e[2]-s[2])*q,s[3]+(e[3]-s[3])*q)
        return tuple(a+(b-a)*q for a,b in zip(s,e))

def _vmax(plan):
    """Upper bound of the plan's planar speed (m/s): leg length x steepest slope of its motion law, +50 % margin."""
    v=getattr(plan,'_vmax_cache',None)
    if v is None:
        dist=math.hypot(plan.end[0]-plan.start[0],plan.end[1]-plan.start[1])
        shape=plan.shape or blend
        # slope of the motion law: smooth (S-curve / blend), so 32 chords + a 50 % margin bound its peak safely
        n=32;slope=max(abs(shape((i+1)/n)-shape(i/n))*n for i in range(n))
        v=1.5*dist*slope/max(plan.duration,1e-9)
        plan._vmax_cache=v
    return v

def compatible(candidate,peer,now,following_gap=1.0):
    # Broad phase rejects separated aisles quickly; narrow phase compares occupancy
    # at the SAME time, including a stopped vehicle after its planned leg ends.
    a=bounds([candidate.at(now+k*candidate.duration/40) for k in range(41)])
    remaining=max(0,peer.began+peer.duration-now)
    b=bounds([peer.at(now+k*remaining/40) for k in range(41)])
    if not intersects(a,b,max(.25,following_gap)):return True
    horizon=max(candidate.began+candidate.duration,peer.began+peer.duration)-now
    steps=max(1,math.ceil(horizon/.02))
    dt=horizon/steps
    # Skip ahead while the two vehicles are far apart: their centre distance shrinks by at most v_sum*dt per sample,
    # so every skipped sample is still beyond the 6 m + gap radius the check below would 'continue' on anyway.
    lim=6+max(following_gap,.34)
    v_sum=_vmax(candidate)+_vmax(peer)
    k=0
    while k<=steps:
        t=now+horizon*k/steps;x=candidate.at(t);y=peer.at(t)
        d=math.hypot(x[0]-y[0],x[1]-y[1])
        if d>lim:
            k+=max(1,int((d-lim)/(v_sum*dt)-1e-9)) if v_sum>0 else steps+1
            continue
        k+=1
        same_heading=abs(math.atan2(math.sin(x[3]-y[3]),math.cos(x[3]-y[3])))<.02
        cx,sx=math.cos(x[3]),math.sin(x[3])
        lateral=abs((y[0]-x[0])*sx-(y[1]-x[1])*cx)
        gap=following_gap if same_heading and lateral<.3 else .34
        if (x[0]-y[0])**2+(x[1]-y[1])**2>(6+gap)**2:continue
        cy,sy=math.cos(y[3]),math.sin(y[3])
        if not intersects(bounds_cs(x[0],x[1],cx,sx),bounds_cs(y[0],y[1],cy,sy),gap):continue
        for a in _parts(x,candidate.loaded,cx,sx):
            for b in _parts(y,peer.loaded,cy,sy):
                if overlaps_cs(a,cx,sx,b,cy,sy,gap):return False
    return True

def _parts(base,loaded,c,s):
    """Chassis, forks (and load) rectangles of a vehicle at base, c / s = cos / sin of its yaw: the numbers of
    rect(base,.83,.65), rect(rigid(base,1.55),.85,.4), rect(rigid(base,1.8),.6,.6) (agv_motion), which all keep
    the vehicle's yaw."""
    x,y,yaw=base[0],base[1],base[3]
    result=[(x,y,.83,.65,yaw),(x+1.55*c-0*s,y+1.55*s+0*c,.85,.4,yaw)]
    if loaded:result.append((x+1.8*c-0*s,y+1.8*s+0*c,.6,.6,yaw))
    return result
