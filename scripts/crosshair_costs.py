"""Optional D10 contracts for the production cost functions. See docs/verification.md."""

from twin.clusters import compute_clustered_cost, evaluate_cut_line


def shared_cost(first: int, second: int, setup: int, shared: bool) -> tuple[int, int]:
    """Charge one setup whether one or both jobs need it.

    pre: first >= 0 and second >= 0 and setup >= 0
    post: __return__[0] == first + second + setup
    post: __return__[1] == setup
    """
    jobs = [(first, "C1"), (second, "C1" if shared else None)]
    return compute_clustered_cost(jobs, {"C1": setup})


def cut_line(required: int, optional: int, budget: int) -> tuple[bool, int, int, bool, bool]:
    """Check a mandatory job and a discretionary job without shared costs.

    pre: 0 <= required <= 1000000
    pre: 0 <= optional <= 1000000
    pre: 0 <= budget <= 2000000
    post: __return__[0] == (required <= budget)
    post: __return__[1] == max(0, required - budget)
    post: __return__[2] == (required + optional if required + optional <= budget else required)
    post: __return__[3] and __return__[4] == (required + optional <= budget)
    """
    jobs = [
        dict(request_id="A", mandatory=True, status="candidate", estimate_cost_usd=required, estimate_hours=1),
        dict(request_id="B", mandatory=False, status="candidate", estimate_cost_usd=optional, estimate_hours=1),
    ]
    result = evaluate_cut_line(
        scope_items=jobs,
        budget_usd=budget,
        clusters_payload={"scaffold_clusters": [], "isolation_clusters": [], "access_clusters": []},
    )
    above = result["above_ids"]
    return result["feasible"], result["shortfall_usd"], result["above_cost_usd"], "A" in above, "B" in above
