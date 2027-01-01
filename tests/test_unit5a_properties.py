"""Cross-check the Twin against independent calendar, gap and cents calculations."""

from decimal import Decimal, ROUND_HALF_UP

from hypothesis import given, settings, strategies as st

from world_bundle_example import DATES, OT, ROOT, example_world, unit5a
from twin.telemetry_iow import OtHistorianClient
from twin.world_bundle import duration_example


@settings(max_examples=72, deadline=None)
@given(index=st.integers(0, 12), published=st.integers(0, 12), ceiling=st.integers(0, 12),
       allow_model=st.booleans(), authorized=st.booleans(), missing=st.booleans())
def test_life_needs_scope_and_both_issues_at_the_chosen_date(index, published, ceiling, allow_model, authorized, missing):
    files = unit5a()
    catalyst = files[OT]["catalyst"]
    if not allow_model:
        catalyst["allowed_roles"] = ["Operator"]
    catalyst["points"][index]["published_at_utc"] = DATES[published]
    if missing:
        files[OT]["asset_streams"][0]["points"].pop(index)
    # Reorder both arrays. An index or "last row" join would select a different estimate.
    catalyst["points"].reverse()
    files[OT]["asset_streams"][0]["points"].reverse()
    world = example_world(files, observable_cutoff=DATES[ceiling].replace("Z", ".000000Z"),
                          principal_scope={"tar_p6": ["Test engineer"] if authorized else []})
    historian = OtHistorianClient(data_dir=ROOT / "data", world=world, world_mode="pinned")
    value = historian.process_basis(f"T-{12-index}")
    age = value["catalyst_aging"]
    observed = authorized and not missing and index <= ceiling
    issued = observed and allow_model and published <= index
    assert age["current_wabt_c"] == (301.25 + index if observed else None)
    assert age["remaining_run_hours"] == (900 - 60 * index if issued else None)
    assert age["published_at_utc"] == (DATES[published] if issued else None)


@settings(max_examples=52, deadline=None)
@given(hours=st.lists(st.integers(0, 600), min_size=13, max_size=13),
       gap=st.one_of(st.none(), st.integers(0, 12)), chosen=st.integers(0, 12))
def test_elapsed_hours_stop_at_the_first_gap(hours, gap, chosen):
    files = unit5a()
    points = files[OT]["asset_streams"][0]["points"]
    for point, amount in zip(points, hours, strict=True):
        point["monthly_excursion_hours"] = amount
        point.pop("cumulative_excursion_hours")
    if gap is not None:
        points.pop(gap)
    historian = OtHistorianClient(data_dir=ROOT / "data", world=example_world(files), world_mode="pinned")
    report = historian.get_iow_drift(as_of_month=f"T-{12-chosen}", equipment_tag="R-5102")
    row, = report["streams"]
    expected = sum(hours[:chosen+1]) if gap is None or gap > chosen else None
    assert row["cumulative_excursion_hours_as_of"] == expected
    assert row["publication_evidence_complete"] == (expected is not None)
    assert [p["timestamp_utc"] for p in row["points"]] == [DATES[i] for i in range(chosen+1) if i != gap]


@given(daily_cents=st.integers(0, 10**11))
def test_duration_example_has_one_rounding_step(daily_cents):
    expected = (Decimal(daily_cents) * Decimal("0.003")).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    assert Decimal(str(duration_example(daily_cents))) == expected
    assert duration_example(None) is None
