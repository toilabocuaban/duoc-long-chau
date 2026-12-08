"""Actual conveyor occupancy: union of time intervals with at least one carton present."""
import math
from collections import defaultdict


def edge(a,b):
    return tuple(round(x,6) for x in (*a[:3],*b[:3]))


def occupied_seconds(intervals, period):
    end=total=0.
    for a,b in sorted((max(0,a),min(period,b)) for a,b in intervals if b>0 and a<period):
        if b<=a: continue
        total+=max(0,b-max(a,end))
        end=max(end,b)
    return total


class ConveyorUsage:
    def __init__(self, goods):
        self.goods=goods
        self.intervals=defaultdict(list)
        self._segments={}   # (a, b) -> (conveyor key, length): pure functions of the two points, kept per segment
        self.spirals={}
        for f,sp in goods.SPIRAL_FROM.items():
            points=goods._spiral(sp)
            for a,b in zip(points,points[1:]): self.spirals[edge(a,b)]=f'spiral_{f}'

    def record(self,points,speed,start):
        current=None
        begin=t=start
        segments=self._segments
        for a,b in zip(points,points[1:]):
            seg=(tuple(a[:3]),tuple(b[:3]))
            info=segments.get(seg)
            if info is None:
                key=self.spirals.get(edge(a,b))
                if key is None:
                    floor=min(self.goods.floors(),key=lambda f:abs(a[2]-self.goods.zc(f)))
                    key=f'sorting_{floor}'
                info=segments[seg]=(key,math.dist(a[:3],b[:3]))
            key,length=info
            if current is not None and key!=current:
                self.intervals[current].append((begin,t+self.goods.CARTON[0]/speed))
                begin=t
            current=key
            t+=length/speed
        if current is not None:self.intervals[current].append((begin,t+self.goods.CARTON[0]/speed))

    def summarize(self,period):
        keys=[f'spiral_{f}' for f in self.goods.SPIRAL_FROM]+[f'sorting_{f}' for f in self.goods.floors()]
        return {k:{'occupied_s':occupied_seconds(self.intervals[k],period),
                   'occupancy_pct':100*occupied_seconds(self.intervals[k],period)/period} for k in keys}
