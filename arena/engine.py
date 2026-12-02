"""Deterministic league over an injected, isolated strategy backend."""
import hashlib
import random
from collections import deque
from itertools import combinations

PAYOUT = ((4, -6, 2, -1),)*10 + ((5, -7, 3, -2),)*10 + ((6, -8, 4, -3),)*5
MASK = ('m',)*25

def derive(*parts):
    return int.from_bytes(hashlib.sha256(repr(parts).encode()).digest()[:8], 'big')

def rank(scores):
    out, last, position = [], None, 0
    for i, (group, score) in enumerate(sorted(scores.items(), key=lambda x: (-x[1], x[0])), 1):
        if score != last:
            position, last = i, score
        out.append(dict(group=group, score=score, rank=position))
    return out

def run(players, call, seed, config, start=None, checkpoint=None):
    """One seed. Backend call(group, args, rng_seed) returns (move, error)."""
    roster = sorted(players)
    scores = dict.fromkeys(roster, 0) if start is None else {int(k):v for k,v in start['scores'].items()}
    errors = {k:{} for k in roster} if start is None else {int(k):v for k,v in start['errors'].items()}
    hist = {i:deque(maxlen=20) for i in roster}
    if start:
        for k, entries in start['history'].items():
            hist[int(k)].extend((tuple(a), tuple(b)) for a,b in entries)
    calls = start['calls'] if start else 0
    count = start['matches'] if start else 0
    prob, mode, timing = config['mask'], config['sampling'], config['history']
    def visible(rows, key):
        padded = [(MASK, MASK)]*(20-len(rows))+list(rows)
        if not prob:
            return tuple(zip(*padded))
        rng = random.Random(key)
        hidden = []
        for a,b in padded:
            if a is MASK:
                hidden.append((a,b))
            else:
                flags = [rng.random()<prob for _ in range(25)]
                hidden.append((tuple('m' if f else x for f,x in zip(flags,a)),
                               tuple('m' if f else x for f,x in zip(flags,b))))
        return tuple(zip(*hidden))
    weights={i:w for i,w in enumerate((config['baselines'][n] for n in sorted(config['baselines'])),10000)}
    for rnd in range(start['next_round'] if start else 0, config['rounds']):
        pairs = list(combinations(roster, 2))
        if config['schedule']=='shuffle':
            random.Random(derive(seed,'schedule',rnd)).shuffle(pairs)
        frozen = {i:tuple(h) for i,h in hist.items()} if timing=='round' else hist
        for a,b in pairs:
            moves = {a:(),b:()}
            views = {}
            if mode=='match':
                for p,q in [(a,b),(b,a)]:
                    views[p] = visible(frozen[q], derive(seed,'mask',rnd,p,q))
            for step,(t,s,r,pun) in enumerate(PAYOUT):
                next_moves = {}
                for p,q in [(a,b),(b,a)]:
                    if sum(errors[p].values()) >= 3:
                        next_moves[p]='c'
                        continue
                    v = views[p] if mode=='match' else visible(frozen[q],derive(seed,'mask',rnd,p,q,step))
                    args = (rnd,step,p,moves[p],q,moves[q],PAYOUT,*v)
                    val, error = call(p,args,derive(seed,'decision',rnd,p,q,step))
                    calls += 1
                    if not error and (type(val) is not str or val not in ('c','b')):
                        error = 'invalid'
                    if error:
                        errors[p][error] = errors[p].get(error,0)+1
                        val='c'
                    next_moves[p]=val
                x,y=next_moves[a],next_moves[b]
                moves[a]+=(x,)
                moves[b]+=(y,)
                pa,pb = (r,r) if x==y=='c' else (pun,pun) if x==y else (t,s) if x=='b' else (s,t)
                scores[a]+=pa*weights.get(b,1)
                scores[b]+=pb*weights.get(a,1)
            hist[a].append((moves[a], moves[b]))
            hist[b].append((moves[b], moves[a]))
            count += 1
        if checkpoint:
            checkpoint(dict(next_round=rnd+1,scores=scores,errors=errors,history={k:list(v) for k,v in hist.items()},calls=calls,matches=count))
    return dict(scores=scores, errors=errors, calls=calls, matches=count)

DEFAULT = dict(rounds=8, mask=.2, sampling='match', history='immediate', schedule='shuffle', seed_count=5,
               fixed_seeds=None, aggregation='sum', baselines={})

def config_of(values):
    if set(values)-DEFAULT.keys():
        raise ValueError('unknown config keys')
    c = DEFAULT | values
    if (type(c['rounds']) is not int or not 1<=c['rounds']<=8 or type(c['mask']) not in (float,int)
        or not 0<=c['mask']<=1 or c['sampling'] not in ('match','call') or c['history'] not in ('immediate','round')
        or c['schedule'] not in ('shuffle','sorted') or type(c['seed_count']) is not int or not 1<=c['seed_count']<=5
        or c['aggregation'] not in ('sum','best')):
        raise ValueError('invalid league configuration')
    f=c['fixed_seeds']
    if f is not None and (not isinstance(f,list) or len(f)!=c['seed_count'] or any(type(n) is not int or not 0<=n<2**53 for n in f) or len(set(f))!=len(f)):
        raise ValueError('invalid seeds')
    b=c['baselines']
    if not isinstance(b,dict) or len(b)>5 or any(k not in ('allc','alld','tft','grim','random') or type(w) is not int or not 1<=w<=100 for k,w in b.items()):
        raise ValueError('invalid baselines')
    return c
