"""Public stress fixture: bounded two-action Monte Carlo continuation."""
import random


def strategy(rs, n, me, own, opp, other, pay, past, past_against):
    current = (2.0 + other.count('c')) / (4.0 + n)
    history = tuple(move for row in past[-5:] for move in row if move != 'm')
    older = (2.0 + history.count('c')) / (4.0 + len(history))
    games = pay[n:n+6]
    estimate_c = estimate_b = 0
    for trial in range(9000):
        prior = .4 * older + .4 * current + .2 * random.random()
        cooperation = defection = prior
        score_c = score_b = 0
        for t, s, r, p in games:
            u = random.random()
            replied_to_c = u < cooperation
            replied_to_b = u < defection
            score_c += r if replied_to_c else s
            score_b += t if replied_to_b else p
            # A synthetic reactive opponent adjusts its policy after each path.
            cooperation = .75 * cooperation + .25 * (1 if replied_to_c else prior)
            defection = .75 * defection + .25 * (prior if replied_to_b else 0)
        estimate_c += score_c
        estimate_b += score_b
    return 'c' if estimate_c >= estimate_b else 'b'
