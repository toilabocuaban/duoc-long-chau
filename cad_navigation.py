"""CAD-derived constrained lane graph; no free-grid cross-rack shortcuts."""
import json,math,heapq,os
from pathlib import Path

def hit(a,b):return a[0]<b[2] and a[2]>b[0] and a[1]<b[3] and a[3]>b[1]
def key(p):return (round(p[0],5),round(p[1],5))

CAD52_ENV = 'MO_PHONG_CAD52_WAREHOUSE'


def cad52_data(legacy):
    """Register rack cells and inbound equipment to the CAD 5.2 model-space datum."""
    from cad52_station_points import INBOUND_LIFTS, local_xy

    footprint = json.loads(Path(__file__).with_name('cad52_rack_footprint.json').read_text())
    slots = [{'id': f'CAD52-{i+1:04d}', 'rect': rect,
              'x': round((rect[0]+rect[2])/2, 5), 'y': round((rect[1]+rect[3])/2, 5)}
             for i, rect in enumerate(footprint['slots_m'])]
    lane_x = sorted({s['x'] for s in slots})
    ports = {'in': [], 'out': []}
    for template, center in zip(legacy['ports']['in'], INBOUND_LIFTS, strict=True):
        x, y = key(local_xy(*center))
        port = dict(template, lift=(x, y))
        for name in ('infeed', 'drop', 'buffer'):
            port[name] = key((x, y + template[name][1] - template['lift'][1]))
        ports['in'].append(port)
    for template in legacy['ports']['out']:
        x = template['buffer'][0]
        dx = min(lane_x, key=lambda px: abs(px - x)) - x
        ports['out'].append(dict(template, **{
            name: key((template[name][0] + dx, template[name][1]))
            for name in ('lift', 'buffer', 'corner', 'gate')
        }))

    road_y = [10.25, 13.85, 21.85, 28.75, 36.75, 44.75]
    x0, y0, xmax, ymax = footprint['envelope_m']
    # The two breaks in the racks carry the inbound rails. The east service
    # aisle connects the shuttle transfer lift and chargers to the cross aisles.
    service_x = xmax + 1.4
    return dict(legacy, source=footprint['source'], size=[xmax, ymax], slots=slots, ports=ports,
                rack_dimensions_m=[round(ymax-y0, 3), round(xmax-x0, 3)],
                lane_x=lane_x, road_y=road_y,
                trunk_x=[p['lift'][0] for p in ports['in']] + [service_x],
                rack_barriers=[], columns=[],
                walkways=[[0, y-.55, xmax, y+.55] for y in road_y],
                shuttle_service_x=service_x)


class DesignLayout:
    HX=.66
    HY=.56
    MARGIN=.01
    def __init__(self, cad52=False):
        legacy=json.loads((Path(__file__).parent/'design_layout.json').read_text())
        self.cad52=cad52
        self.data=cad52_data(legacy) if cad52 else legacy
        service_x=self.data.get('shuttle_service_x',51.80108)
        self.shuttle_lift=(service_x,44.75)
        self.shuttle_charge_bays=((service_x,36.75),(service_x,28.75))
        drops=[p['drop'] for p in self.data['ports']['in']]
        self.inbound_sign=(sum(p[0] for p in drops)/len(drops), min(p[1] for p in drops)-.7)
        self.slots={s['id']:s for s in self.data['slots']}
        self.barriers=self.data['rack_barriers']
        self.columns=[c['rect'] for c in self.data['columns']]
        self.graph={};self.edges=[]
        xs=sorted(set(self.data['lane_x']+self.data['trunk_x']+[p['buffer'][0] for p in self.data['ports']['out']]))
        ys=self.data['road_y']
        for y in ys:
            for x in xs:self.graph.setdefault(key((x,y)),{})
            for a,b in zip(xs,xs[1:]):self.add((a,y),(b,y),'shared_grating')
        for x in self.data['trunk_x']:
            for a,b in zip(ys,ys[1:]):self.add((x,a),(x,b),'main_lane')
        self.front_slots=[]
        for s in self.slots.values():
            road=min(ys,key=lambda y:abs(y-s['y']))
            # Access the first pallet from each aisle without crossing the next pallet.
            reach=1.3 if cad52 else 1.65
            if abs(road-s['y'])<=reach and self.add((s['x'],road),(s['x'],s['y']),'slot_entry'):
                self.front_slots.append(s['id'])
        for kind in ['in','out']:
            for p in self.data['ports'][kind]:
                x,y=p['buffer'];road=min(ys,key=lambda yy:abs(yy-y))
                if not self.add((x,road),(x,y),'port_buffer'):
                    raise ValueError(f'CAD buffer is not reachable: {kind} {p}')
                if kind=='in' and not self.add(p['buffer'],p['lift'],'lift_entry'):
                    raise ValueError('Input lift entry crosses a CAD barrier')
        preferred=sorted(self.front_slots,key=lambda sid:abs(self.slots[sid]['y']-ys[0])+abs(self.slots[sid]['x']-5))
        self.parking=preferred[:2]
        available=[sid for sid in sorted(self.front_slots,key=lambda sid:(self.slots[sid]['y'],self.slots[sid]['x'])) if sid not in self.parking]
        self.job_slots=[available[(j*37)%len(available)] for j in range(18)]
        self.reserved=set(self.job_slots+self.parking)

    def clear(self,a,b):
        if abs(a[0]-b[0])>1e-4 and abs(a[1]-b[1])>1e-4:return False
        r=[min(a[0],b[0])-self.HX-self.MARGIN,min(a[1],b[1])-self.HY-self.MARGIN,
           max(a[0],b[0])+self.HX+self.MARGIN,max(a[1],b[1])+self.HY+self.MARGIN]
        return not any(hit(r,ob) for ob in self.barriers+self.columns)

    def add(self,a,b,kind):
        a,b=key(a),key(b)
        if a==b:return True
        if not self.clear(a,b):return False
        length=math.dist(a,b)
        self.graph.setdefault(a,{})[b]=length;self.graph.setdefault(b,{})[a]=length
        self.edges.append((a,b,kind))
        return True

    def slot_point(self,sid):
        s=self.slots[sid];return key((s['x'],s['y']))

    def _snap(self,pt):
        pt=key(pt)
        if pt in self.graph:return pt
        near=min(self.graph,key=lambda n:math.dist(pt,n))
        return near if math.dist(pt,near)<=0.02 else pt

    def path(self,start,end):
        start,end=self._snap(start),self._snap(end)
        if start not in self.graph or end not in self.graph:raise ValueError(f'Point outside CAD graph: {start} -> {end}')
        queue=[(0,start)];cost={start:0};previous={}
        while queue:
            d,u=heapq.heappop(queue)
            if u==end:break
            if d!=cost[u]:continue
            for v,w in self.graph[u].items():
                nd=d+w
                if nd<cost.get(v,math.inf):cost[v]=nd;previous[v]=u;heapq.heappush(queue,(nd,v))
        if end not in cost:raise ValueError(f'No CAD-permitted route: {start} -> {end}')
        out=[end]
        while out[-1]!=start:out.append(previous[out[-1]])
        out.reverse()
        # Keep turns, combine collinear edges only after graph validation.
        simple=[]
        for p in out:
            if len(simple)>=2 and ((abs(simple[-2][0]-simple[-1][0])<1e-5 and abs(p[0]-simple[-1][0])<1e-5) or
                                   (abs(simple[-2][1]-simple[-1][1])<1e-5 and abs(p[1]-simple[-1][1])<1e-5)):
                simple[-1]=p
            else:simple.append(p)
        return simple

    def supported(self,x,y,axis):
        # Is the point on a rail of the travel axis? Rails are indexed by their fixed coordinate in 1 mm buckets; the
        # 3 buckets around the point hold every rail within the 0.1 mm tolerance, and each candidate is tested with the
        # full condition of the former scan over all edges, so the answer is unchanged.
        if axis!='x' and axis!='y':return False
        idx=getattr(self,'_rail_index',None)
        if idx is None or idx[0]!=len(self.edges):
            hx={};vy={}
            for a,b,_ in self.edges:
                if abs(a[1]-b[1])<1e-5:hx.setdefault(math.floor(a[1]*1000.),[]).append((a,b))
                if abs(a[0]-b[0])<1e-5:vy.setdefault(math.floor(a[0]*1000.),[]).append((a,b))
            idx=self._rail_index=(len(self.edges),hx,vy)
        fixed=y if axis=='x' else x
        if not math.isfinite(fixed):return False
        k=math.floor(fixed*1000.)
        table=idx[1] if axis=='x' else idx[2]
        for kk in (k-1,k,k+1):
            for a,b in table.get(kk,()):
                if axis=='x':
                    if abs(y-a[1])<1e-4 and min(a[0],b[0])-1e-4<=x<=max(a[0],b[0])+1e-4:return True
                elif abs(x-a[0])<1e-4 and min(a[1],b[1])-1e-4<=y<=max(a[1],b[1])+1e-4:return True
        return False

LAYOUT=DesignLayout(cad52=os.environ.get(CAD52_ENV)=='1')

# Initial stock cells: the 18 job slots first (as before), then every other shuttle-reachable (front-access)
# slot. 9 levels per slot, one pallet per (slot, level), so up to (front slots - 2 parking) x 9 pallets.
INITIAL_STOCK_SLOTS=LAYOUT.job_slots+[s for s in LAYOUT.front_slots if s not in LAYOUT.reserved]

def initial_stock_cell(i):
    """(slot_id, level 0..8) of initial pallet i."""
    if i>=len(INITIAL_STOCK_SLOTS)*9:
        raise ValueError(f'initial_outbound_pallets exceeds the {len(INITIAL_STOCK_SLOTS)*9} reachable cells')
    return INITIAL_STOCK_SLOTS[i//9],(i+4)%9

if __name__=='__main__':
    print('Slots:',len(LAYOUT.slots),'Front-access slots:',len(LAYOUT.front_slots),'Graph nodes:',len(LAYOUT.graph),'Edges:',len(LAYOUT.edges))
    for j,sid in enumerate(LAYOUT.job_slots):
        p=LAYOUT.data['ports']['in'][j%2];out=LAYOUT.data['ports']['out'][j%2]
        route=LAYOUT.path(p['buffer'],LAYOUT.slot_point(sid))+LAYOUT.path(LAYOUT.slot_point(sid),out['buffer'])
        print(j,sid,len(route),LAYOUT.slot_point(sid))
