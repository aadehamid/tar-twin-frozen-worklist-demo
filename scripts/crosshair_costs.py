"""Optional D10 contracts for the production cost functions. See docs/verification.md."""

from twin.clusters import evaluate_cut_line


def shared_cost(first: int, second: int, setup: int, uses_a: bool, uses_b: bool) -> tuple[int, int]:
    """Pay for setup once if either selected job uses it, otherwise not at all.

    pre: 0 <= first <= 1000000 and 0 <= second <= 1000000 and 0 <= setup <= 1000000
    post: __return__[0] == first + second + (setup if uses_a or uses_b else 0)
    post: __return__[1] == (setup if uses_a or uses_b else 0)
    """
    jobs = [
        dict(request_id="A", mandatory=True, status="candidate", estimate_cost_usd=first, estimate_hours=1, ript_score=2),
        dict(request_id="B", mandatory=True, status="candidate", estimate_cost_usd=second, estimate_hours=1, ript_score=1),
    ]
    members = (["A"] if uses_a else []) + (["B"] if uses_b else [])
    cluster = dict(id="C1", type="scaffold", request_ids=members, shared_cost_usd=setup, shared_hours=1)
    result = evaluate_cut_line(
        scope_items=jobs,
        budget_usd=first + second + setup,
        clusters_payload={"scaffold_clusters": [cluster], "isolation_clusters": [], "access_clusters": []},
    )
    return result["above_cost_usd"], result["shared_setup_cost_clustered_usd"]


def cut_line(required: int, optional: int, budget: int) -> tuple[bool, int, int, list[str], list[str]]:
    """Check a mandatory job and a discretionary job without shared costs.

    pre: 0 <= required <= 1000000
    pre: 0 <= optional <= 1000000
    pre: 0 <= budget <= 2000000
    post: __return__[0] == (required <= budget)
    post: __return__[1] == max(0, required - budget)
    post: __return__[2] == (required + optional if required + optional <= budget else required)
    post: __return__[3:] == ((["A", "B"], []) if required + optional <= budget else (["B"], ["A"]))
    """
    jobs = [
        dict(request_id="A", mandatory=False, status="candidate", estimate_cost_usd=optional, estimate_hours=1),
        dict(request_id="B", mandatory=True, status="candidate", estimate_cost_usd=required, estimate_hours=1),
    ]
    result = evaluate_cut_line(
        scope_items=jobs,
        budget_usd=budget,
        clusters_payload={"scaffold_clusters": [], "isolation_clusters": [], "access_clusters": []},
    )
    return (result["feasible"], result["shortfall_usd"], result["above_cost_usd"],
            sorted(result["above_ids"]), sorted(result["below_ids"]))
