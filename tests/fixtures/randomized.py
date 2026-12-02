"""Public synthetic policy: smoothed observation with a seeded exploration draw."""
import random


def strategy(rs, n, me, own, opp, other, pay, past, past_against):
    observations = tuple(x for row in past[-4:] for x in row[-5:] if x != 'm')
    rate = (2 + observations.count('c') + 2 * other.count('c')) / (4 + len(observations) + 2*n)
    return 'c' if random.random() < min(.92, max(.08, rate)) else 'b'
