"""95% task-cluster bootstrap, with paired trials kept together."""
import math
import random
from collections import defaultdict
from functools import lru_cache
from statistics import fmean

SEED = 20261217
DRAWS = 2000
LEVEL = .95


@lru_cache(maxsize=256)
def estimate(values, bounds):
    """Values are task means, or task means of paired differences."""
    n = len(values)
    point = fmean(values) if n else None
    if n < 2:
        return dict(point=point, low=None, high=None, method='insufficient')
    if min(values) != max(values):
        rng = random.Random(SEED)
        means = sorted(fmean(rng.choices(values, k=n)) for _ in range(DRAWS))
        low, high = means[49], means[1949]
        if high > low:
            return dict(point=point, low=low, high=high, method='cluster_bootstrap')
    # No observed variation: do not report a false zero-width interval.
    if bounds is None:
        return dict(point=point, low=None, high=None, method='constant')
    lo, hi = bounds
    radius = (hi-lo) * math.sqrt(math.log(2/(1-LEVEL))/(2*n))
    return dict(point=point, low=max(lo,point-radius), high=min(hi,point+radius), method='hoeffding')


def intervals(left, trials, right=None):
    """All planned repeats must be valid on every included side of each task."""
    blocks = defaultdict(list)
    for key in sorted(set(left) | (set(right) if right is not None else set())):
        task, sep, trial = key.rpartition(':')
        a = left.get(key)
        b = right.get(key) if right is not None else a
        group = blocks[task if sep else key]
        if not a or not b or not all(isinstance(r.get('passed'),bool) for r in (a,b)):
            continue
        if sep and (not trial.isdigit() or int(trial) >= trials):
            continue
        group.append((a,b))
    complete = [g for g in blocks.values() if len(g)==trials]
    metrics = {}
    for key in (('passed','score','tokens','cost') if right is not None else ('passed',)):
        if any(a.get(key) is None or b.get(key) is None for group in complete for a,b in group):
            metrics[key] = dict(point=None,low=None,high=None,method='missing')
            continue
        values = tuple(fmean((b[key]-a[key] if right is not None else a[key]) for a,b in group)
                       for group in complete)
        bounds = ((-1,1) if right is not None else (0,1)) if key in ('passed','score') else None
        metrics[key] = estimate(values,bounds)
    return dict(level=LEVEL, draws=DRAWS, seed=SEED, unit='task', paired=right is not None,
                planned=len(blocks), complete=len(complete), trials=trials, metrics=metrics)

