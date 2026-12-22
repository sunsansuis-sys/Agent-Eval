from agent_eval.graders.reservations import ReservationGrader


class OrderGrader(ReservationGrader):
    """Rules are shared across the three fault conditions."""

