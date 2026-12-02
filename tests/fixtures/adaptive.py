"""Public synthetic policy: infer response probabilities then plan four turns."""


def strategy(rs, n, me, own, opp, other, pay, past, past_against):
    # Bayesian smoothing with two conditional cooperation probabilities.
    count = [2, 2]
    cooperates = [1, 1]
    for row, against in zip(past, past_against):
        for last, reply in zip(against, row[1:]):
            if last != 'm' and reply != 'm':
                index = int(last == 'b')
                count[index] += 1
                cooperates[index] += reply == 'c'
    for last, reply in zip(own, other[1:]):
        index = int(last == 'b')
        count[index] += 3
        cooperates[index] += 3 * (reply == 'c')
    probability = [cooperates[i] / count[i] for i in range(2)]
    c, d = 0.0, 0.0
    for temptation, sucker, reward, punishment in reversed(pay[len(own):len(own)+4]):
        p, q = probability
        c, d = (max(z * reward + (1-z) * sucker + c,
                    z * temptation + (1-z) * punishment + d) for z in (p, q))
    p = probability[int(bool(own) and own[-1] == 'b')]
    t, s, r, p0 = pay[len(own)]
    return 'c' if p*r + (1-p)*s + c >= p*t + (1-p)*p0 + d else 'b'
