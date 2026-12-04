"""Public normal baseline: lightweight 7-model Bayesian best-response strategy.

Standalone, pure Python, no imports or cross-call state. Intended as an open,
auditable mid-high baseline (stronger than classic TFT/Grim, below Guard8+).
"""

MODELS = (
    (('m1', 1., 1., 1., 1., 1.), 1.),   # AllC
    (('m1', 0., 0., 0., 0., 0.), 1.),   # AllD
    (('m1', .5, .5, .5, .5, .5), .6),   # Random50
    (('m1', 1., 1., 0., 1., 0.), 2.),   # TFT
    (('grim',), 1.),
    (('threshold', 2), 1.),             # TF2T
    (('end', 1, 1), 1.),                # EndTFT1
)


def _coop_prob(model, t, state, horizon):
    kind = model[0]
    if kind == 'm1':
        return model[state + 1]
    if kind == 'grim':
        return float(state == 0)
    if kind == 'threshold':
        return float(state < model[1])
    if kind == 'end':
        return float(t < horizon - model[1] and (not model[2] or state == 0))
    return .5


def _next_state(model, state, own, other):
    kind = model[0]
    if kind == 'm1':
        return 1 + 2 * (own == 'b') + (other == 'b')
    if kind == 'grim':
        return int(state != 0 or other == 'b')
    if kind == 'threshold':
        return min(state + 1, model[1]) if other == 'b' else 0
    if kind == 'end':
        return int(other == 'b') if model[2] else 0
    return 0


def _replay(model, own, other):
    state = 0
    for a, b in zip(own, other):
        state = _next_state(model, state, a, b)
    return state


def _payoff(row, own, other):
    t, s, r, p = row
    if own == 'c':
        return r if other == 'c' else s
    return t if other == 'c' else p


def _best_response(model, t, state, repay):
    horizon = len(repay)
    if t >= horizon:
        return 0., 0.
    layers = []
    frontier = (state,)
    for k in range(t, horizon):
        nxt = {}
        layer = []
        for s in frontier:
            p = _coop_prob(model, k, s, horizon)
            branches = []
            for a in ('c', 'b'):
                outs = []
                for b, prob in (('c', p), ('b', 1 - p)):
                    if prob:
                        ns = _next_state(model, s, b, a)
                        outs.append((b, prob, ns))
                        nxt[ns] = None
                branches.append(outs)
            layer.append((s, branches))
        layers.append(layer)
        frontier = tuple(nxt)
    future = None
    for k in range(horizon - 1, t - 1, -1):
        row = repay[k]
        values = {}
        for s, branches in layers[k - t]:
            qs = []
            for a, outs in zip(('c', 'b'), branches):
                total = 0.
                for b, prob, ns in outs:
                    total += prob * (_payoff(row, a, b) + (future[ns] if future is not None else 0.))
                qs.append(total)
            if k == t:
                return qs[0], qs[1]
            values[s] = max(qs[0], qs[1])
        future = values
    return 0., 0.


def _likelihood(model, own, other, horizon, noise=.08):
    if not own or own.count('m') == len(own):
        return 1.
    kind = model[0]
    hi, lo = 1 - noise, .5 * noise
    if kind == 'm1':
        q = [x * hi + lo for x in model[1:6]]
        after_c = .5 * (q[1] + q[2])
        after_b = .5 * (q[3] + q[4])
        s, m, lik = 0, 0., 1.
        for a, b in zip(own, other):
            pc = q[s] if s >= 0 else m * after_c + (1 - m) * after_b
            if a == 'm' or b == 'm':
                s, m = -1, pc
                continue
            z = pc if a == 'c' else 1 - pc
            if not z:
                return 0.
            lik *= z
            s = 1 + 2 * (a == 'b') + (b == 'b')
        return lik
    if kind == 'grim':
        qc, w0, lik = hi + lo, 1., 1.
        for a, b in zip(own, other):
            if a == 'm' or b == 'm':
                w0 *= .5
                continue
            c0 = w0 * (qc if a == 'c' else 1 - qc)
            z = c0 + (1 - w0) * (lo if a == 'c' else 1 - lo)
            if not z:
                return 0.
            lik *= z
            w0 = 0. if b == 'b' else c0 / z
        return lik
    if kind == 'threshold':
        k = model[1]
        pc_on, w, lik = hi + lo, [1.] + [0.] * k, 1.
        for a, b in zip(own, other):
            hidden = a == 'm' or b == 'm'
            n = [0.] * (k + 1)
            if hidden:
                for s, ws in enumerate(w):
                    if ws:
                        n[0] += .5 * ws
                        n[s + 1 if s < k else k] += .5 * ws
            else:
                for s, ws in enumerate(w):
                    if ws:
                        p = pc_on if s < k else lo
                        n[(s + 1 if s < k else k) if b == 'b' else 0] += ws * (p if a == 'c' else 1 - p)
            z = sum(n)
            if not z:
                return 0.
            if not hidden:
                lik *= z
            w = [x / z for x in n]
        return lik
    # 'end'
    k, tft = model[1], model[2]
    on, w0, lik = hi + lo, 1., 1.
    for t, (a, b) in enumerate(zip(own, other)):
        p0 = on if t < horizon - k else lo
        if a == 'm' or b == 'm':
            if tft:
                w0 = .5
            continue
        if tft:
            z = w0 * (p0 if a == 'c' else 1 - p0) + (1 - w0) * (lo if a == 'c' else 1 - lo)
            w0 = 0. if b == 'b' else 1.
        else:
            z = p0 if a == 'c' else 1 - p0
        if not z:
            return 0.
        lik *= z
    return lik


def strategy(rs, length, my_id, my_decisions, opp_id, opp_decisions, repay,
             opp_history_decisions, opp_opp_history_decisions):
    horizon = len(repay)
    weights = []
    for model, prior in MODELS:
        w = prior
        for a, b in zip(opp_history_decisions, opp_opp_history_decisions):
            w *= _likelihood(model, a, b, horizon) ** .1
        w *= _likelihood(model, opp_decisions, my_decisions, horizon)
        weights.append(w)
    total = sum(weights) or 1.
    gap = downside = 0.
    for (model, _), w in zip(MODELS, weights):
        w /= total
        if w < 1e-9:
            continue
        c, b = _best_response(model, length, _replay(model, opp_decisions, my_decisions), repay)
        gap += w * (b - c)
        downside += w * max(0., c - b)
    cost = .8 if not opp_decisions or opp_decisions[-1] == 'c' else 0.
    return 'b' if gap > .2 * downside + cost else 'c'
