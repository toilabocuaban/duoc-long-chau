"""FEFO pallet queue with persistent synthetic lots and expiry dates.

Time is expressed in operating days: one 8-hour shift per simulated calendar day.
Synthetic input is explicitly reported, and returned pallets retain lot and receipt data.
"""
import asyncio
import heapq
import itertools


class FEFOInventory(asyncio.PriorityQueue):
    def __init__(self, clock, shift_s, initial_age_days=5):
        super().__init__()
        self.clock=clock
        self.shift_s=shift_s
        self.initial_age_days=initial_age_days
        self.metadata={}
        self.lot_history={}
        self.selections=[]
        self.sequence=itertools.count()
        self.lot_sequence=itertools.count()

    def _put(self,item):
        pallet=item[-1]
        if pallet not in self.metadata or self.metadata[pallet].get('job',item[0])!=item[0]:
            index=next(self.lot_sequence)
            initial=pallet.startswith('pallet_out_')
            age=(index%(int(self.initial_age_days)+1)) if initial else 0
            received=self.clock()/self.shift_s-age
            self.metadata[pallet]={'lot':f'SIM-LOT-{index:05d}', 'source':'synthetic',
                'receipt_day':received,'expiry_day':received+30+(index*17)%90,'job':item[0]}
            self.lot_history[self.metadata[pallet]['lot']]=dict(self.metadata[pallet],pallet=pallet)
        data=self.metadata[pallet]
        super()._put((data['expiry_day'],data['receipt_day'],next(self.sequence),item))

    def _get(self):
        expiry,receipt,_,item=super()._get()
        self.selections.append({'pallet':item[-1], 'lot':self.metadata[item[-1]]['lot'],
                                'time_s':self.clock(),'expiry_day':expiry,
                                'residence_days':self.clock()/self.shift_s-receipt})
        return item

    async def get_balanced(self, load, window_days=3.0):
        """FEFO with a tolerance window: among the pallets whose expiry is within `window_days` of the earliest one,
        take the one whose storage level is least loaded (load(level) = output buffer busy + tasks waiting for it),
        then the earliest expiry. Strict FEFO concentrates the orders on a few levels and starves the outbound."""
        self.window_days = window_days
        if self.empty():
            return await self.get()
        first = self._queue[0][0]
        pool = [e for e in self._queue if e[0] <= first + window_days]
        pick = min(pool, key=lambda e: (load(e[3][1]), e[0], e[1], e[2]))
        self._queue.remove(pick)
        heapq.heapify(self._queue)
        expiry, receipt, _, item = pick
        self.selections.append({'pallet': item[-1], 'lot': self.metadata[item[-1]]['lot'], 'time_s': self.clock(),
                                'expiry_day': expiry, 'residence_days': self.clock() / self.shift_s - receipt,
                                'days_after_earliest': expiry - first})
        return item

    def summarize(self,period):
        selected=[x for x in self.selections if x['time_s']<period]
        ages=[x['residence_days'] for x in selected]
        late=[x.get('days_after_earliest',0) for x in selected]
        window=getattr(self,'window_days',None)
        rule='FEFO' if window is not None and window<1e6 else 'Lấy pallet sẵn có ở tầng rảnh nhất (không theo FEFO)'
        return {'rule':rule,'source':'synthetic','lots':self.lot_history,'selections':selected,
                'window_days':window,'not_earliest':sum(1 for d in late if d>0),
                'max_days_after_earliest':max(late) if late else 0,
                'residence_days_mean':sum(ages)/len(ages) if ages else None,
                'target_residence_days':5,'residence_scope':'pallets selected for outbound',
                'initial_age_range_days':[0,5], 'shelf_life_range_days':[30,119]}
