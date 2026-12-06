def strategy(rs, length, my_id, my_decisions, opp_id, opp_decisions, repay,
             opp_history_decisions, opp_opp_history_decisions):
    return "b" if "b" in opp_decisions else "c"
