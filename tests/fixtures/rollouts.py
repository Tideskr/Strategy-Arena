"""Public synthetic high-compute policy: paired stochastic lookahead."""
import random


def strategy(rs, n, me, own, opp, other, pay, past, past_against):
    obs = tuple(x for row in past[-5:] for x in row if x != 'm')
    prob = (2 + obs.count('c') + 3 * other.count('c')) / (4 + len(obs) + 3*n)
    games = pay[n:n+6]
    cooperate = defect = 0
    for rollout in range(320):
        model = (prob + random.random()) / 2
        for first, values in enumerate(games):
            t, s, r, p = values
            draw = random.random()
            if first == 0:
                cooperate += r if draw < model else s
                defect += t if draw < model else p
            else:
                # Roll out two possible retaliation rates with shared draws.
                cooperate += r if draw < model else p
                defect += r if draw < model * .55 else p
    return 'c' if cooperate >= defect else 'b'
