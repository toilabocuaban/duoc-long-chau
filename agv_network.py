"""AGV path network of the 4-floor building (CAD agv_paths) with per-floor traffic control.

* Graph: every CAD AGV path segment, split at junctions and every STEP metres. The only addition to the
  CAD lines is K06_LINK, the K06 corridor y=13.795 continued east into Khu 06 (its slots lie beyond the
  drawn line end x=-10.067).
* Off-graph targets (rack cells, station racks, trolley marks, Khu 06 slots) are reached by a short
  perpendicular hop from the nearest path point ("access node").
* Traffic: an AGV reserves every node of its route atomically before moving (requests are served first in
  first out among conflicting requests) and releases nodes progressively once it is CLEAR metres past them.
  Nodes closer than CLEAR conflict, so the paired CAD lanes 1.1 m apart are never used side by side by two
  loaded AGVs. Holding nothing while waiting makes the scheme deadlock-free.
* Spots: rack cells and Khu 06 slots are claimed before an AGV drops a load there, so a load is only ever
  placed into an empty position.
"""
import asyncio
import atexit
import hashlib
import heapq
import inspect
import math
import os
import pickle
import sys
import weakref
from pathlib import Path

import four_floor_scene as FF

STEP = 0.5          # node spacing along a path (m)
CLEAR = 1.35        # minimum centre distance between two AGVs (loaded footprint ~1.2 m)
TURN_COST = 3.0     # metres-equivalent penalty per 90 degree turn when planning
K06_LINK = (-10.067, 13.795, -2.0, 13.795)

def _key(x, y): return (round(x, 3), round(y, 3))

# Routes kept on disk between runs (File 29 / 31 call enable_route_cache). A network's file is named by a signature of
# its nodes, their adjacency in iteration order (it decides ties) and the source of the planner, so a changed layout or
# planner never reads routes of another network. Off by default (unit tests, tools).
_ROUTE_DIR = [None]
_NETWORKS = weakref.WeakSet()

def enable_route_cache(directory):
    if _ROUTE_DIR[0] is None:
        atexit.register(save_route_caches)
    _ROUTE_DIR[0] = Path(directory)

def save_route_caches():
    for net in list(_NETWORKS):
        net._save_routes()

class Network:
    def __init__(self, segments, targets=()):
        self.segments = [tuple(map(float, s)) for s in segments]
        cuts = {i: {0.0, 1.0} for i in range(len(self.segments))}
        # Junctions: any segment endpoint lying on another segment, and H/V crossings.
        for i, a in enumerate(self.segments):
            for j, b in enumerate(self.segments):
                if i == j: continue
                for px, py in ((b[0], b[1]), (b[2], b[3])):
                    t = self._param(a, px, py)
                    if t is not None: cuts[i].add(t)
                p = self._cross(a, b)
                if p is not None: cuts[i].add(self._param(a, *p))
        self.access_of = {}
        for tx, ty in targets:
            i, t, _ = self._project(tx, ty)
            cuts[i].add(t)
        self.pos = {}; self.adj = {}
        for i, s in enumerate(self.segments):
            length = math.dist(s[:2], s[2:])
            ts = sorted(cuts[i])
            dense = []
            for a, b in zip(ts, ts[1:]):
                n = max(1, math.ceil((b - a) * length / STEP))
                dense.extend(a + (b - a) * k / n for k in range(n))
            dense.append(ts[-1])
            keys = []
            for t in dense:
                x, y = s[0] + (s[2] - s[0]) * t, s[1] + (s[3] - s[1]) * t
                k = _key(x, y); self.pos[k] = (x, y); self.adj.setdefault(k, set()); keys.append(k)
            for a, b in zip(keys, keys[1:]):
                if a != b: self.adj[a].add(b); self.adj[b].add(a)
        for tx, ty in targets:
            self.access_of[_key(tx, ty)] = self.access(tx, ty)
        # Conflict sets via a coarse grid hash.
        grid = {}
        for k, (x, y) in self.pos.items():
            grid.setdefault((int(x // CLEAR), int(y // CLEAR)), []).append(k)
        self.conflict = {}
        for k, (x, y) in self.pos.items():
            gx, gy = int(x // CLEAR), int(y // CLEAR)
            self.conflict[k] = {m for dx in (-1, 0, 1) for dy in (-1, 0, 1) for m in grid.get((gx + dx, gy + dy), ())
                                if math.dist(self.pos[m], (x, y)) < CLEAR}
        self._cache = {}
        self._edges = {}
        self._disk = None          # path of this network's route file once loaded (enable_route_cache)
        self._new_routes = 0
        _NETWORKS.add(self)

    def _signature(self):
        # The platform is part of the key: Windows and Linux maths libraries may differ in the last bit of atan2,
        # which can pick another route of equal cost, so each platform keeps the routes it computes itself.
        h = hashlib.sha1(repr((STEP, CLEAR, TURN_COST, sys.platform, sys.implementation.name)).encode())
        for f in (Network.route, Network._edges_of, Network._trunk_penalty):
            h.update(inspect.getsource(f).encode())
        for k, p in self.pos.items():
            h.update(repr((k, p, tuple(self.adj[k]))).encode())
        return h.hexdigest()[:20]

    def _load_routes(self):
        self._disk = _ROUTE_DIR[0] / f'agv_routes_{self._signature()}.pkl'
        try:
            with open(self._disk, 'rb') as f:
                stored = pickle.load(f)
        except (OSError, EOFError, pickle.UnpicklingError, AttributeError, ValueError):
            return
        for key, path in stored.items():
            self._cache.setdefault(key, path)

    def _save_routes(self):
        if self._disk is None or not self._new_routes:
            return
        try:
            with open(self._disk, 'rb') as f:
                merged = pickle.load(f)         # another run may have added routes meanwhile
        except (OSError, EOFError, pickle.UnpicklingError, AttributeError, ValueError):
            merged = {}
        merged.update(self._cache)
        try:
            self._disk.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._disk.with_name(f'{self._disk.stem}.{os.getpid()}.tmp')
            with open(tmp, 'wb') as f:
                pickle.dump(merged, f, protocol=pickle.HIGHEST_PROTOCOL)
            os.replace(tmp, self._disk)
            self._new_routes = 0
        except OSError:
            pass

    def _edges_of(self, u):
        """Out-edges of node u, in the iteration order of self.adj[u]: (v, heading, length, trunk penalty).
        Computed once per node with the same expressions route() used per relaxation (identical floats and order,
        so identical routes); the network is not changed after __init__."""
        e = self._edges.get(u)
        if e is None:
            xu, yu = self.pos[u]
            e = []
            for v in self.adj[u]:
                xv, yv = self.pos[v]
                e.append((v, round(math.atan2(yv - yu, xv - xu), 2), math.dist((xu, yu), (xv, yv)),
                          self._trunk_penalty(xu, yu, xv, yv)))
            e = self._edges[u] = tuple(e)
        return e

    @staticmethod
    def _param(s, px, py, tol=2e-3):
        (x0, y0, x1, y1) = s; dx, dy = x1 - x0, y1 - y0; l2 = dx * dx + dy * dy
        t = ((px - x0) * dx + (py - y0) * dy) / l2
        if -1e-9 <= t <= 1 + 1e-9 and math.dist((x0 + dx * t, y0 + dy * t), (px, py)) < tol:
            return min(1.0, max(0.0, t))
        return None

    @staticmethod
    def _cross(a, b):
        ah, bh = abs(a[1] - a[3]) < 1e-6, abs(b[1] - b[3]) < 1e-6
        if ah == bh: return None
        h, v = (a, b) if ah else (b, a)
        x, y = v[0], h[1]
        if min(h[0], h[2]) - 1e-6 <= x <= max(h[0], h[2]) + 1e-6 and min(v[1], v[3]) - 1e-6 <= y <= max(v[1], v[3]) + 1e-6:
            return (x, y)
        return None

    def _project(self, px, py):
        """Nearest point on the network, preferring a perpendicular foot inside a segment (straight hop)."""
        best = None
        for i, (x0, y0, x1, y1) in enumerate(self.segments):
            dx, dy = x1 - x0, y1 - y0; l2 = dx * dx + dy * dy
            t_raw = ((px - x0) * dx + (py - y0) * dy) / l2
            t = min(1.0, max(0.0, t_raw))
            d = math.dist((x0 + dx * t, y0 + dy * t), (px, py))
            inside = -0.05 <= t_raw * math.sqrt(l2) <= math.sqrt(l2) + 0.05
            score = d + (0.0 if inside else 5.0)   # diagonal hops only as a last resort
            if best is None or score < best[0]: best = (score, i, t, d)
        return best[1], best[2], best[3]

    def access(self, px, py):
        i, t, _ = self._project(px, py)
        s = self.segments[i]
        x, y = s[0] + (s[2] - s[0]) * t, s[1] + (s[3] - s[1]) * t
        k = _key(x, y)
        if k not in self.pos:   # target not registered at build time: nearest existing node
            k = min(self.pos, key=lambda m: math.dist(self.pos[m], (x, y)))
        return k

    @staticmethod
    def _trunk_penalty(xu, yu, xv, yv):
        """Gentle right-hand bias on paired 1.52 m vertical trunks (> CLEAR) so North/South flows don't clash."""
        dy = yv - yu
        if abs(dx := abs(xv - xu)) > 0.02 or abs(dy) < 1e-4:
            return 0.0
        # East track of pair prefers Northbound (dy > 0); West track prefers Southbound (dy < 0)
        for xe, xw in ((-10.067, -11.585), (-26.627, -28.145), (-44.188, -45.706)):
            if abs(xu - xe) < 0.02 and dy < 0:
                return 1.2 * abs(dy)
            if abs(xu - xw) < 0.02 and dy > 0:
                return 1.2 * abs(dy)
        return 0.0

    def route(self, a, b):
        """Node keys from a to b, shortest length with a penalty per change of direction."""
        if (a, b) in self._cache: return self._cache[(a, b)]
        if self._disk is None and _ROUTE_DIR[0] is not None:
            self._load_routes()
            if (a, b) in self._cache: return self._cache[(a, b)]
        # Dijkstra over (node, heading) states. The edge terms come from _edges_of (cached); the sum keeps the
        # original left-to-right order d + length + trunk + turn, so costs, ties and the chosen route are unchanged.
        edges = self._edges_of; remainder = math.remainder; two_pi = 2 * math.pi
        heappop, heappush = heapq.heappop, heapq.heappush
        start = (a, None); dist = {start: 0.0}; prev = {}; pq = [(0.0, 0, start)]; n = 0; end = None
        get = dist.get
        while pq:
            d, _, state = heappop(pq)
            if d > get(state, 1e18): continue
            u, h = state
            if u == b: end = state; break
            for v, hv, length, trunk in edges(u):
                nd = d + length + trunk + (TURN_COST if h is not None and abs(remainder(hv - h, two_pi)) > .05 else 0.)
                ns = (v, hv)
                if nd < get(ns, 1e18):
                    dist[ns] = nd; prev[ns] = state; n += 1; heappush(pq, (nd, n, ns))
        if end is None: raise RuntimeError(f'No CAD AGV path between {self.pos[a]} and {self.pos[b]}')
        path = [end[0]]; s = end
        while s in prev: s = prev[s]; path.append(s[0])
        path.reverse(); self._cache[(a, b)] = path; self._new_routes += 1
        return path

    def plan(self, start_xy, end_xy):
        """(points, node_keys): start, hop to access node, CAD route, hop to the end target.
        node_keys[i] is the network node at points[i] (None for the off-graph start / end)."""
        a, b = self.access(*start_xy), self.access(*end_xy)
        nodes = self.route(a, b)
        def corner(target, node, nxt):
            """Axis-aligned hop between an off-graph target and its access node: if the hop is diagonal,
            first continue along the lane direction, then turn square into the target."""
            (tx, ty), (ax, ay) = target, self.pos[node]
            if abs(tx - ax) < .02 or abs(ty - ay) < .02: return []
            lane_horizontal = nxt is not None and abs(self.pos[nxt][1] - ay) < 1e-3
            return [(tx, ay)] if lane_horizontal else [(ax, ty)]
        nxt_a = nodes[1] if len(nodes) > 1 else None
        nxt_b = nodes[-2] if len(nodes) > 1 else None
        pts = ([tuple(start_xy)] + corner(start_xy, a, nxt_a) + [self.pos[k] for k in nodes]
               + corner(end_xy, b, nxt_b) + [tuple(end_xy)])
        keys = ([None] * (1 + len(corner(start_xy, a, nxt_a))) + list(nodes)
                + [None] * (1 + len(corner(end_xy, b, nxt_b))))
        out_p, out_k = [], []
        for p, k in zip(pts, keys):
            if out_p and math.dist(out_p[-1], p) < 1e-3:
                out_k[-1] = out_k[-1] or k; continue
            out_p.append(p); out_k.append(k)
        return out_p, out_k

class Traffic:
    """Atomic node reservation & time-space windowed scheduling; FIFO among conflicting requests."""
    def __init__(self, net):
        self.net = net; self.held = {}; self.waiting = []; self.cond = None
        self.timed = {}; self.timed_owners = {}; self._sched_lock = None
        self.max_wait = 0.0; self.grants = 0

    def _blocked(self, nodes, owner):
        for n in nodes:
            for m in self.net.conflict[n]:
                o = self.held.get(m)
                if o is not None and o != owner: return True
        return False

    def _grantable(self, ticket):
        idx = self.waiting.index(ticket)
        _, owner, nodes, zone = ticket
        if self._blocked(nodes, owner): return False
        for _, o2, _, zone2 in self.waiting[:idx]:     # an earlier conflicting request goes first
            if o2 != owner and zone & zone2: return False
        return True

    async def acquire(self, owner, nodes):
        if self.cond is None: self.cond = asyncio.Condition()
        nodes = [n for n in dict.fromkeys(nodes) if n is not None]
        zone = set().union(*(self.net.conflict[n] for n in nodes)) if nodes else set()
        ticket = (object(), owner, nodes, zone)
        async with self.cond:
            self.waiting.append(ticket)
            try:
                await self.cond.wait_for(lambda: self._grantable(ticket))
            finally:
                self.waiting.remove(ticket)
            for n in nodes: self.held[n] = owner
            self.grants += 1
            self.cond.notify_all()

    def release(self, owner, nodes):
        changed = False
        for n in nodes:
            if n is not None and self.held.get(n) == owner:
                del self.held[n]; changed = True
        if changed and self.cond is not None:
            asyncio.get_running_loop().create_task(self._notify())

    def release_timed(self, owner):
        nodes = self.timed_owners.pop(owner, None)
        if not nodes:
            return
        for n in nodes:
            entries = self.timed.get(n)
            if not entries:
                continue
            kept = [item for item in entries if item[0] != owner]
            if kept:
                self.timed[n] = kept
            else:
                del self.timed[n]

    async def acquire_timed(self, owner, windows, clock_fn, wait_until_fn, stop_fn=None):
        """Schedule & reserve non-overlapping (node, [t_dep+rs, t_dep+re]) windows for `owner`."""
        valid = [(n, max(0.0, float(rs)), max(float(rs), float(re))) for n, rs, re in windows if n is not None]
        if not valid:
            return clock_fn()
        if self._sched_lock is None:
            self._sched_lock = asyncio.Lock()
        async with self._sched_lock:
            now = float(clock_fn())
            # Prune stale intervals on touched conflict neighbourhoods
            cutoff = now - 0.1
            touched = set()
            for n, _, _ in valid:
                touched.update(self.net.conflict[n])
            for m in touched:
                entries = self.timed.get(m)
                if entries:
                    kept = [it for it in entries if it[2] > cutoff and it[0] != owner]
                    if kept:
                        self.timed[m] = kept
                    else:
                        del self.timed[m]
            self.release_timed(owner)
            t_dep = now
            for _ in range(1000):
                next_t = None
                for n, rs, re in valid:
                    s_req = t_dep + rs
                    e_req = t_dep + re
                    for m in self.net.conflict[n]:
                        for other, os_t, oe_t in self.timed.get(m, ()):
                            if other != owner and s_req < oe_t and os_t < e_req:
                                cand = oe_t - rs + 0.01
                                if next_t is None or cand > next_t:
                                    next_t = cand
                if next_t is None:
                    break
                t_dep = next_t
            booked = set()
            for n, rs, re in valid:
                self.timed.setdefault(n, []).append((owner, t_dep + rs, t_dep + re))
                booked.add(n)
            self.timed_owners[owner] = booked
            self.grants += 1
        if t_dep > now:
            await wait_until_fn(t_dep)
            if stop_fn is not None and stop_fn():
                self.release_timed(owner)
                return float(clock_fn())
        return float(clock_fn())

    async def _notify(self):
        async with self.cond: self.cond.notify_all()

class Spots:
    """Exclusive occupancy of drop positions (rack cells, Khu 06 slots) on one floor."""
    def __init__(self):
        self.owner = {}; self.cond = None

    def occupy(self, key, owner):
        if self.owner.get(key) not in (None, owner):
            raise RuntimeError(f'Position {key} already holds {self.owner[key]}')
        self.owner[key] = owner

    async def claim(self, keys, owner):
        """Wait until one of keys (in preference order) is empty, then occupy it and return it."""
        if self.cond is None: self.cond = asyncio.Condition()
        async with self.cond:
            await self.cond.wait_for(lambda: any(self.owner.get(k) is None for k in keys))
            key = next(k for k in keys if self.owner.get(k) is None)
            self.owner[key] = owner
            return key

    def free(self, key):
        self.owner.pop(key, None)
        if self.cond is not None:
            asyncio.get_running_loop().create_task(self._notify())

    async def _notify(self):
        async with self.cond: self.cond.notify_all()

def segments(floor=None):
    return [tuple(s) for s in FF.floor_agv_paths(floor)] + [K06_LINK]
