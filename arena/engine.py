"""Deterministic league over an injected, isolated strategy backend."""
import hashlib
import random
import re
from collections import deque
from itertools import combinations, islice

from .course_config import DEFAULT_CONFIG as COURSE_GAME, build_payoff_table

PAYOUT = build_payoff_table()
MASK = (COURSE_GAME.missing,) * COURSE_GAME.turns_per_match

def derive(*parts):
    return int.from_bytes(hashlib.sha256(repr(parts).encode()).digest()[:8], 'big')

def rank(scores):
    out, last, position = [], None, 0
    for i, (group, score) in enumerate(sorted(scores.items(), key=lambda x: (-x[1], x[0])), 1):
        if score != last:
            position, last = i, score
        out.append(dict(group=group, score=score, rank=position))
    return out

def _histories(roster, saved):
    history = {i:deque(maxlen=20) for i in roster}
    for k, entries in saved.items():
        # V1 stored each move in a JSON list. V2 uses strings to avoid
        # rewriting ~4 bytes per move at every intra-round checkpoint.
        history[int(k)].extend((tuple(a), tuple(b)) for a,b in entries)
    return history

def _compact(history):
    return {k:[(''.join(a), ''.join(b)) for a,b in v] for k,v in history.items()}

def _visible(rows, key, prob):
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


def _course_mask(rng):
    size = COURSE_GAME.history_length
    center = (size - 1) / 2
    denominator = max(1.0, size * 0.4)
    # The course engine draws for every row, including rows padded with 'm'.
    return tuple((index, tuple(rng.randrange(2) == 0 for _ in MASK))
                 for index in range(size)
                 if rng.randrange(100) / 10.0 < abs(index - center) / denominator)


def _course_visible(rows, mask):
    padded = [(MASK, MASK)] * (COURSE_GAME.history_length - len(rows)) + list(rows)
    for index, flags in mask:
        left, right = padded[index]
        if left is not MASK:
            padded[index] = tuple(tuple('m' if hidden else move for hidden, move in zip(flags, row))
                                  for row in (left, right))
    return tuple(zip(*padded))


def _rounds(roster, seed, config):
    pairs = list(combinations(roster, 2))
    course_rng = random.Random(seed) if config.get('course') else None
    for rnd in range(config['rounds']):
        order = pairs.copy()
        if course_rng is not None:
            course_rng.shuffle(order)
            # Shuffle and both histories use one stream in the supplied engine.
            # Mask draws depend on position only, so resume can replay this plan
            # without making discarded decisions again.
            masks = {pair: (_course_mask(course_rng), _course_mask(course_rng)) for pair in order}
        else:
            if config['schedule'] == 'shuffle':
                random.Random(derive(seed, 'schedule', rnd)).shuffle(order)
            masks = None
        yield rnd, order, masks


def _reference_order(students, seed, rnd, schedule):
    order = list(students)
    if schedule == 'shuffle':
        random.Random(derive(seed, 'ref_schedule', rnd)).shuffle(order)
    return order

def run(players, call, seed, config, start=None, checkpoint=None, checkpoint_matches=16, *, ref_id=None, record_snapshots=False, on_match=None):
    """One seed. A checkpoint always describes a boundary between complete matches.

    V1 snapshots with only next_round are still readable by this engine.
    Deployments must still honor the evaluator revision pinned by the run.
    When ref_id is provided, it plays one isolated exhibition match per student
    at the end of each round without touching main-league scores, errors,
    histories, or RNG streams.
    """
    if type(checkpoint_matches) is not int or not 1 <= checkpoint_matches <= 128:
        raise ValueError('checkpoint match batch must be 1..128')
    roster = sorted(p for p in players if p != ref_id)
    students = [p for p in roster if p < 10000]
    scores = dict.fromkeys(roster, 0) if start is None else {int(k):v for k,v in start['scores'].items()}
    errors = {k:{} for k in roster} if start is None else {int(k):v for k,v in start['errors'].items()}
    hist = _histories(roster, start['history'] if start else {})
    calls = start['calls'] if start else 0
    count = start['matches'] if start else 0
    first_round = start['next_round'] if start else 0
    first_match = start.get('next_match',0) if start else 0
    first_ref_match = start.get('next_ref_match') if start else None
    matches_per_round = len(roster)*(len(roster)-1)//2
    if first_ref_match is None:
        valid_match = (0 <= first_match < max(1,matches_per_round) and
                       (first_round < config['rounds'] or first_match == 0))
    else:
        valid_match = (ref_id is not None and first_round < config['rounds'] and
                       first_match == matches_per_round and 0 <= first_ref_match < len(students))
    if not (0 <= first_round <= config['rounds'] and
            valid_match and
            count == first_round*matches_per_round + first_match and
            set(scores) == set(errors) == set(hist)):
        raise ValueError('checkpoint does not match this league')
    prob, mode, timing = config['mask'], config['sampling'], config['history']

    if ref_id is not None:
        ref_scores = dict.fromkeys(students, 0) if not start or 'ref_scores' not in start else {int(k):v for k,v in start['ref_scores'].items()}
        ref_opp_scores = dict.fromkeys(students, 0) if not start or 'ref_opp_scores' not in start else {int(k):v for k,v in start['ref_opp_scores'].items()}
        ref_errors = {k:{} for k in (*students, ref_id)} if not start or 'ref_errors' not in start else {int(k):v for k,v in start['ref_errors'].items()}
        ref_hist = deque(maxlen=20)
        if start and 'ref_history' in start:
            ref_hist.extend((tuple(a), tuple(b)) for a, b in start['ref_history'])
    else:
        ref_scores = ref_opp_scores = ref_errors = ref_hist = None

    if record_snapshots:
        hist_opps = {i: deque(maxlen=20) for i in roster}
        if start and 'history_opps' in start:
            for k, entries in start['history_opps'].items():
                hist_opps[int(k)].extend(entries)
        round_snapshots = dict(start['round_snapshots']) if start and 'round_snapshots' in start else {}
        ref_snapshots = dict(start['ref_snapshots']) if start and 'ref_snapshots' in start else {}
        match_error_counts = dict(start.get('match_error_counts', {})) if start else {}
    else:
        hist_opps = round_snapshots = ref_snapshots = None

    def record_errors(rnd, a, b, before, after):
        counts = [sum(after[p].values()) - sum(before[p].values()) for p in (a, b)]
        if any(counts):
            match_error_counts[f'{rnd}:{a}:{b}'] = counts

    def save(rnd, match, round_history=None, *, ref_match=None, ref_round_history=None):
        frame = dict(next_round=rnd, next_match=match, scores=dict(scores),
                     errors={k:dict(v) for k,v in errors.items()},
                     history=_compact(hist), calls=calls, matches=count)
        if round_history is not None:
            frame['round_history'] = round_history
        if ref_id is not None:
            frame['ref_scores'] = dict(ref_scores)
            frame['ref_opp_scores'] = dict(ref_opp_scores)
            frame['ref_errors'] = {k:dict(v) for k,v in ref_errors.items()}
            frame['ref_history'] = [(''.join(a), ''.join(b)) for a, b in ref_hist]
            if ref_match is not None:
                frame['next_ref_match'] = ref_match
                frame['ref_round_history'] = ref_round_history
        if record_snapshots:
            frame['history_opps'] = {k: list(v) for k, v in hist_opps.items()}
            frame['round_snapshots'] = round_snapshots
            frame['match_error_counts'] = match_error_counts
            if ref_id is not None:
                frame['ref_snapshots'] = ref_snapshots
        checkpoint(frame)
    def visible(rows, key):
        if config.get('course'):
            return _course_visible(rows, _course_mask(random.Random(key)))
        return _visible(rows, key, prob)
    weights={i:w for i,w in enumerate((config['baselines'][n] for n in sorted(config['baselines'])),10000)}
    for rnd, pairs, course_masks in islice(_rounds(roster, seed, config), first_round, None):
        offset = first_match if rnd == first_round else 0
        resuming_reference = rnd == first_round and first_ref_match is not None
        if record_snapshots and offset == 0 and not resuming_reference:
            round_snapshots[str(rnd)] = {
                str(p): [[opp, ''.join(a), ''.join(b)] for opp, (a, b) in zip(hist_opps[p], hist[p])]
                for p in roster
            }
        if timing == 'round' and not resuming_reference:
            base = _histories(roster, start['round_history']) if offset else hist
            frozen = {i:tuple(h) for i,h in base.items()}
            frozen_compact = _compact(frozen) if checkpoint else None
        else:
            frozen, frozen_compact = hist, None
        committed = offset
        for idx, (a,b) in enumerate(pairs[offset:], offset):
            # Stage all effects locally. If a call fails (e.g. deadline),
            # exactly the previous completed match can still be committed.
            moves = {a:(),b:()}
            match_errors = {a:dict(errors[a]),b:dict(errors[b])}
            score_a, score_b, match_calls = 0, 0, 0
            views = {}
            try:
                if course_masks is not None:
                    mask_a, mask_b = course_masks[a, b]
                    views = {a: _course_visible(frozen[b], mask_b), b: _course_visible(frozen[a], mask_a)}
                elif mode=='match':
                    for p,q in [(a,b),(b,a)]:
                        views[p] = visible(frozen[q], derive(seed,'mask',rnd,p,q))
                for step,(t,s,r,pun) in enumerate(PAYOUT):
                    next_moves = {}
                    for p,q in [(a,b),(b,a)]:
                        if sum(match_errors[p].values()) >= 3:
                            next_moves[p]='c'
                            continue
                        v = views[p] if mode=='match' else visible(frozen[q],derive(seed,'mask',rnd,p,q,step))
                        args = (rnd,step,p,moves[p],q,moves[q],PAYOUT,*v)
                        val, error = call(p,args,derive(seed,'decision',rnd,p,q,step))
                        match_calls += 1
                        if not error and (type(val) is not str or val not in ('c','b')):
                            error = 'invalid'
                        if error:
                            match_errors[p][error] = match_errors[p].get(error,0)+1
                            val='c'
                        next_moves[p]=val
                    x,y=next_moves[a],next_moves[b]
                    moves[a]+=(x,)
                    moves[b]+=(y,)
                    pa,pb = (r,r) if x==y=='c' else (pun,pun) if x==y else (t,s) if x=='b' else (s,t)
                    score_a+=pa*weights.get(b,1)
                    score_b+=pb*weights.get(a,1)
            except Exception:
                if checkpoint and idx > committed:
                    save(rnd, idx, frozen_compact)
                raise
            scores[a]+=score_a
            scores[b]+=score_b
            if record_snapshots:
                record_errors(rnd, a, b, errors, match_errors)
            errors.update(match_errors)
            calls+=match_calls
            hist[a].append((moves[a], moves[b]))
            hist[b].append((moves[b], moves[a]))
            if record_snapshots:
                hist_opps[a].append(b)
                hist_opps[b].append(a)
            count += 1
            if on_match is not None:
                on_match(a,b)
            completed = idx + 1
            if checkpoint and completed < matches_per_round and completed-committed >= checkpoint_matches:
                save(rnd, completed, frozen_compact)
                committed = completed
        if ref_id is not None:
            # Isolated exhibition matches against the non-scoring strong reference.
            # Main-league scores, errors, histories, and RNG streams remain untouched.
            # Snapshot ref_hist once per round so every student faces the exact same
            # reference history within the round (no intra-round order advantage), and
            # shuffle match order per round under schedule='shuffle' so the rolling
            # 20-match ref_hist window is an unbiased sample across group numbers.
            ref_order = _reference_order(students, seed, rnd, config['schedule'])
            ref_offset = first_ref_match if resuming_reference else 0
            # A resumed exhibition must use the view from before the first bout.
            if resuming_reference:
                ref_round_history = start['ref_round_history']
                ref_view_hist = tuple((tuple(a), tuple(b)) for a, b in ref_round_history)
            else:
                ref_view_hist = tuple(ref_hist)
                ref_round_history = [(''.join(a), ''.join(b)) for a, b in ref_view_hist]
            if record_snapshots:
                ref_snapshots[str(rnd)] = ref_round_history
            if checkpoint and ref_order and not resuming_reference:
                save(rnd, matches_per_round, ref_match=0, ref_round_history=ref_round_history)
            ref_committed = ref_offset
            for idx, p in enumerate(ref_order[ref_offset:], ref_offset):
                moves = {p: (), ref_id: ()}
                match_errors = {p: dict(ref_errors[p]), ref_id: dict(ref_errors[ref_id])}
                score_p = score_ref = 0
                views = {}
                if mode == 'match':
                    views[p] = visible(ref_view_hist, derive(seed, 'ref_mask', rnd, p, ref_id))
                    views[ref_id] = visible(hist[p], derive(seed, 'ref_mask', rnd, ref_id, p))
                try:
                    for step, (t, s, r, pun) in enumerate(PAYOUT):
                        next_moves = {}
                        for actor, opp, opp_h in ((p, ref_id, ref_view_hist), (ref_id, p, hist[p])):
                            if sum(match_errors[actor].values()) >= 3:
                                next_moves[actor] = 'c'
                                continue
                            v = views[actor] if mode == 'match' else visible(opp_h, derive(seed, 'ref_mask', rnd, actor, opp, step))
                            args = (rnd, step, actor, moves[actor], opp, moves[opp], PAYOUT, *v)
                            val, error = call(actor, args, derive(seed, 'ref_decision', rnd, actor, opp, step))
                            if not error and (type(val) is not str or val not in ('c', 'b')):
                                error = 'invalid'
                            if error:
                                match_errors[actor][error] = match_errors[actor].get(error, 0) + 1
                                val = 'c'
                            next_moves[actor] = val
                        x, y = next_moves[p], next_moves[ref_id]
                        moves[p] += (x,)
                        moves[ref_id] += (y,)
                        pa, pb = (r, r) if x == y == 'c' else (pun, pun) if x == y else (t, s) if x == 'b' else (s, t)
                        score_p += pa
                        score_ref += pb
                except Exception:
                    if checkpoint and idx > ref_committed:
                        save(rnd, matches_per_round, ref_match=idx, ref_round_history=ref_round_history)
                    raise
                ref_scores[p] += score_p
                ref_opp_scores[p] += score_ref
                if record_snapshots:
                    record_errors(rnd, p, ref_id, ref_errors, match_errors)
                ref_errors.update(match_errors)
                ref_hist.append((moves[ref_id], moves[p]))
                if on_match is not None:
                    on_match(p,ref_id)
                completed = idx + 1
                if checkpoint and completed < len(ref_order) and completed-ref_committed >= checkpoint_matches:
                    save(rnd, matches_per_round, ref_match=completed, ref_round_history=ref_round_history)
                    ref_committed = completed
        if checkpoint:
            save(rnd+1, 0)
    out = dict(scores=scores, errors=errors, calls=calls, matches=count)
    if ref_id is not None:
        out['ref_scores'] = ref_scores
        out['ref_opp_scores'] = ref_opp_scores
        out['ref_errors'] = ref_errors
    if record_snapshots:
        out['round_snapshots'] = round_snapshots
        out['match_error_counts'] = match_error_counts
        if ref_id is not None:
            out['ref_snapshots'] = ref_snapshots
    return out


def estimate_seed(target, players, call, seed, config, round_snapshots, *, ref_id=None, ref_snapshots=None,
                  match_error_counts=None):
    """Mean-field incremental single-seed estimate for one target team against a frozen roster.

    - Keeps target's own 20-match rolling history live and dynamically evolving across rounds
      so opponents observe target's real reputation trajectory.
    - Replays observed error counts from background matches in schedule order, while
      recomputing decisions and errors when the target is playing.
    """
    roster = sorted({*(p for p in players if p != ref_id), target})
    opponents = [p for p in roster if p != target]
    prob, mode, timing = config['mask'], config['sampling'], config['history']
    weights = {i: w for i, w in enumerate((config['baselines'][n] for n in sorted(config['baselines'])), 10000)}

    target_score = 0
    target_errors = {}
    opp_errors = {p: {} for p in opponents}
    match_error_counts = match_error_counts or {}
    target_hist = deque(maxlen=20)
    history_vs_target = {p: [] for p in opponents}
    calls = 0
    matches = 0

    ref_score = 0 if ref_id is not None else None
    ref_opp_score = 0 if ref_id is not None else None
    ref_target_errors = {} if ref_id is not None else None
    ref_self_errors = {} if ref_id is not None else None

    for rnd, pairs, course_masks in _rounds(roster, seed, config):
        snap = round_snapshots.get(str(rnd), {}) if round_snapshots else {}
        frozen_target_hist = tuple(target_hist) if timing == 'round' else target_hist

        for a, b in pairs:
            if target not in (a, b):
                counts = match_error_counts.get(f'{rnd}:{a}:{b}')
                if counts:
                    for p, count in zip((a, b), counts):
                        opp_errors[p]['background'] = opp_errors[p].get('background', 0) + count
                continue
            opp = b if a == target else a
            raw_opp_hist = snap.get(str(opp), [])
            opp_rows = []
            past = history_vs_target[opp]
            match_slots = sum(1 for entry in raw_opp_hist if entry[0] == target)
            if match_slots and len(past) >= match_slots:
                repls = iter(past[-match_slots:])
                for entry in raw_opp_hist:
                    e_opp, e_my, e_vs = entry
                    if e_opp == target:
                        opp_rows.append(next(repls))
                    else:
                        opp_rows.append((tuple(e_my), tuple(e_vs)))
            else:
                for _, e_my, e_vs in raw_opp_hist:
                    opp_rows.append((tuple(e_my), tuple(e_vs)))
                if past and str(target) not in snap:
                    opp_rows.append(past[-1])
                    if len(opp_rows) > 20:
                        opp_rows = opp_rows[-20:]
            opp_view = tuple(opp_rows)

            moves = {a: (), b: ()}
            match_errors = {target: dict(target_errors), opp: dict(opp_errors[opp])}
            score_target = 0
            views = {}
            if course_masks is not None:
                mask_a, mask_b = course_masks[a, b]
                opp_mask, target_mask = (mask_b, mask_a) if a == target else (mask_a, mask_b)
                views[target] = _course_visible(opp_view, opp_mask)
                views[opp] = _course_visible(frozen_target_hist, target_mask)
            elif mode == 'match':
                views[target] = _visible(opp_view, derive(seed, 'mask', rnd, target, opp), prob)
                views[opp] = _visible(frozen_target_hist, derive(seed, 'mask', rnd, opp, target), prob)
            for step, (t, s, r, pun) in enumerate(PAYOUT):
                next_moves = {}
                for p, q, q_hist in ((a, b, opp_view if b == opp else frozen_target_hist),
                                     (b, a, opp_view if a == opp else frozen_target_hist)):
                    if sum(match_errors[p].values()) >= 3:
                        next_moves[p] = 'c'
                        continue
                    v = views[p] if mode == 'match' else _visible(q_hist, derive(seed, 'mask', rnd, p, q, step), prob)
                    args = (rnd, step, p, moves[p], q, moves[q], PAYOUT, *v)
                    val, error = call(p, args, derive(seed, 'decision', rnd, p, q, step))
                    calls += 1
                    if not error and (type(val) is not str or val not in ('c', 'b')):
                        error = 'invalid'
                    if error:
                        match_errors[p][error] = match_errors[p].get(error, 0) + 1
                        val = 'c'
                    next_moves[p] = val
                x, y = next_moves[a], next_moves[b]
                moves[a] += (x,)
                moves[b] += (y,)
                pa, pb = (r, r) if x == y == 'c' else (pun, pun) if x == y else (t, s) if x == 'b' else (s, t)
                if a == target:
                    score_target += pa * weights.get(opp, 1)
                else:
                    score_target += pb * weights.get(opp, 1)
            target_score += score_target
            target_errors = match_errors[target]
            opp_errors[opp] = match_errors[opp]
            target_hist.append((moves[target], moves[opp]))
            history_vs_target[opp].append((moves[opp], moves[target]))
            matches += 1

        if ref_id is not None:
            ref_order = _reference_order((p for p in roster if p < 10000), seed, rnd, config['schedule'])
            target_index = ref_order.index(target)
            before = sum(match_error_counts.get(f'{rnd}:{p}:{ref_id}', (0, 0))[1] for p in ref_order[:target_index])
            after = sum(match_error_counts.get(f'{rnd}:{p}:{ref_id}', (0, 0))[1] for p in ref_order[target_index + 1:])
            ref_self_errors['background'] = ref_self_errors.get('background', 0) + before
            raw_ref = (ref_snapshots or {}).get(str(rnd), [])
            ref_view_hist = tuple((tuple(x), tuple(y)) for x, y in raw_ref)
            moves = {target: (), ref_id: ()}
            match_errors = {target: dict(ref_target_errors), ref_id: dict(ref_self_errors)}
            score_p = score_ref = 0
            views = {}
            if course_masks is not None:
                views[target] = _course_visible(ref_view_hist, _course_mask(random.Random(derive(seed, 'ref_mask', rnd, target, ref_id))))
                views[ref_id] = _course_visible(target_hist, _course_mask(random.Random(derive(seed, 'ref_mask', rnd, ref_id, target))))
            elif mode == 'match':
                views[target] = _visible(ref_view_hist, derive(seed, 'ref_mask', rnd, target, ref_id), prob)
                views[ref_id] = _visible(target_hist, derive(seed, 'ref_mask', rnd, ref_id, target), prob)
            for step, (t, s, r, pun) in enumerate(PAYOUT):
                next_moves = {}
                for actor, opp_p, opp_h in ((target, ref_id, ref_view_hist), (ref_id, target, target_hist)):
                    if sum(match_errors[actor].values()) >= 3:
                        next_moves[actor] = 'c'
                        continue
                    v = views[actor] if mode == 'match' else _visible(opp_h, derive(seed, 'ref_mask', rnd, actor, opp_p, step), prob)
                    args = (rnd, step, actor, moves[actor], opp_p, moves[opp_p], PAYOUT, *v)
                    val, error = call(actor, args, derive(seed, 'ref_decision', rnd, actor, opp_p, step))
                    if not error and (type(val) is not str or val not in ('c', 'b')):
                        error = 'invalid'
                    if error:
                        match_errors[actor][error] = match_errors[actor].get(error, 0) + 1
                        val = 'c'
                    next_moves[actor] = val
                x, y = next_moves[target], next_moves[ref_id]
                moves[target] += (x,)
                moves[ref_id] += (y,)
                pa, pb = (r, r) if x == y == 'c' else (pun, pun) if x == y else (t, s) if x == 'b' else (s, t)
                score_p += pa
                score_ref += pb
            ref_score += score_p
            ref_opp_score += score_ref
            ref_target_errors = match_errors[target]
            ref_self_errors = match_errors[ref_id]
            ref_self_errors['background'] += after

    out = dict(score=target_score, errors=target_errors, calls=calls, matches=matches)
    if ref_id is not None:
        out['ref_score'] = ref_score
        out['ref_opp_score'] = ref_opp_score
        out['ref_errors'] = ref_target_errors
    return out

DEFAULT = dict(rounds=8, mask=.2, sampling='match', history='immediate', schedule='shuffle', seed_count=5,
               fixed_seeds=None, aggregation='sum', baselines={}, reference=None)

COURSE_RULES_VERSION = 'arena-rules-4'


def course_league(settings):
    configurable = {key: settings[key] for key in ('seed_count', 'fixed_seeds', 'aggregation', 'reference')}
    return DEFAULT | configurable | {'course': True, 'rounds': COURSE_GAME.rounds, 'mask': 0.0335}

BASELINE_POLICIES = frozenset({'allc', 'alld', 'tft', 'grim', 'random', 'bayes_lite'})
REF_NAME_RE = re.compile(r'^[a-z0-9_-]{1,32}$')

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
    if not isinstance(b,dict) or len(b)>len(BASELINE_POLICIES) or any(k not in BASELINE_POLICIES or type(w) is not int or not 1<=w<=100 for k,w in b.items()):
        raise ValueError('invalid baselines')
    ref=c['reference']
    if ref is not None:
        if (not isinstance(ref,dict) or not set(ref).issubset({'name','path'}) or 'name' not in ref
            or not isinstance(ref['name'],str) or not REF_NAME_RE.fullmatch(ref['name'])):
            raise ValueError('invalid reference')
        if 'path' in ref and ref['path'] is not None:
            if not isinstance(ref['path'],str) or not ref['path'].strip():
                raise ValueError('invalid reference path')
            c['reference']={'name':ref['name'],'path':ref['path']}
        else:
            if ref['name'] not in BASELINE_POLICIES:
                raise ValueError('unknown built-in reference')
            c['reference']={'name':ref['name']}
    return c
