"""What an outcome costs the people who work the case, in the units MEI already uses. Assumed by the team, not measured.

A refused proposal costs the whole search as well, because the accountant still has to do it. Counting only the penalty would make a
guess cheaper than leaving the money open.
"""
APPROVE, HANDOFF, REFUSED, TEACH = 3, 15, 10, 5
COST = {'right': APPROVE, 'open': HANDOFF, 'wrong': HANDOFF + REFUSED}


def saved(with_lesson: str, without: str) -> int:
    """Units one lesson saved on one case. Negative when it cost work."""
    return COST[without] - COST[with_lesson]
