def strategy(rs, length, my_id, my_decisions, opp_id, opp_decisions, repay,
             opp_history_decisions, opp_opp_history_decisions):
    return opp_decisions[-1] if opp_decisions else "c"
