"""Pearland Refinery A Unit 5A (510-series) canonical equipment master, plot plan, isolation envelopes, and scenario config."""

from __future__ import annotations

import json
from pathlib import Path

from scenario.schemas import (
    ApNetworksBenchmarks,
    BatteryLimits,
    EquipmentMaster,
    InactiveTagRecord,
    InstrumentRecord,
    IsolationEnvelopeRecord,
    IsolationEnvelopesDoc,
    MajorEquipment,
    PipingSegmentRecord,
    PlotArea,
    PlotEquipmentPosition,
    PlotPlan,
    PsvRecord,
    ScenarioConfig,
    ValveRecord,
)

SHACL_CLASS_MAP: dict[str, str] = {
    "filter": "Filter",
    "vessel": "Vessel",
    "pump": "RotatingEquipment",
    "reactor": "Reactor",
    "exchanger": "Exchanger",
    "heater": "FiredHeater",
    "air_cooler": "AirCooler",
    "column": "Column",
    "compressor": "RotatingEquipment",
    "turbine": "RotatingEquipment",
}

# (tag, description, equipment_class, area, sheet, p_op, p_des, t_op, t_des, suct_bv, disch_bv)
# Uses 510-series tags so Unit 5A has zero collision with PPC Unit 4B (K-201) or LINE-VGO-HCU (P-201A/B).
MAJOR_SPECS: list[tuple[str, str, str, str, str, float, float, float, float, str | None, str | None]] = [
    ("FL-5101A", "Feed filter A", "filter", "510-A", "510-PID-001", 5.5, 10.0, 60.0, 120.0, None, None),
    ("FL-5101B", "Feed filter B", "filter", "510-A", "510-PID-001", 5.5, 10.0, 60.0, 120.0, None, None),
    ("D-5101", "Feed surge drum", "vessel", "510-A", "510-PID-001", 4.5, 9.0, 62.0, 120.0, None, None),
    ("P-5101A", "Charge pump A (north)", "pump", "510-A", "510-PID-001", 98.5, 120.0, 62.0, 130.0, "HV-5117", "HV-5121"),
    ("P-5101B", "Charge pump B (south)", "pump", "510-A", "510-PID-001", 98.5, 120.0, 62.0, 130.0, "HV-5118", "HV-5122"),
    ("R-5101", "Guard reactor", "reactor", "510-B", "510-PID-002", 92.0, 118.0, 346.0, 440.0, None, None),
    ("R-5102", "Main reactor, two beds with quench", "reactor", "510-B", "510-PID-002", 89.0, 118.0, 374.0, 440.0, None, None),
    ("E-5101A", "Feed/effluent exchanger shell 1 of 3", "exchanger", "510-C", "510-PID-002", 95.0, 120.0, 237.0, 430.0, None, None),
    ("E-5101B", "Feed/effluent exchanger shell 2 of 3", "exchanger", "510-C", "510-PID-002", 94.0, 120.0, 306.0, 430.0, None, None),
    ("E-5101C", "Feed/effluent exchanger shell 3 of 3", "exchanger", "510-C", "510-PID-002", 93.0, 120.0, 374.0, 430.0, None, None),
    ("E-5102", "Effluent trim cooler", "exchanger", "510-C", "510-PID-003", 82.0, 105.0, 110.0, 180.0, None, None),
    ("E-5104", "Product cooler", "exchanger", "510-C", "510-PID-005", 12.0, 20.0, 185.0, 240.0, None, None),
    ("H-5101", "Charge heater, two passes", "heater", "510-D", "510-PID-002", 94.0, 125.0, 332.0, 450.0, None, None),
    ("A-5101", "Effluent air cooler, 4 bays", "air_cooler", "510-E", "510-PID-003", 84.0, 108.0, 169.0, 230.0, None, None),
    ("D-5102", "Cold high-pressure separator", "vessel", "510-E", "510-PID-003", 80.0, 102.0, 50.0, 110.0, None, None),
    ("D-5103", "Low-pressure separator", "vessel", "510-E", "510-PID-003", 14.0, 22.0, 52.0, 110.0, None, None),
    ("P-5104A", "Wash water pump A", "pump", "510-E", "510-PID-003", 86.0, 108.0, 45.0, 100.0, "HV-5183", "HV-5184"),
    ("P-5104B", "Wash water pump B", "pump", "510-E", "510-PID-003", 86.0, 108.0, 45.0, 100.0, "HV-5185", "HV-5186"),
    ("D-5104", "Recycle gas knockout drum", "vessel", "510-F", "510-PID-004", 75.0, 96.0, 48.0, 100.0, None, None),
    ("C-5102", "Recycle gas amine scrubber", "column", "510-F", "510-PID-004", 76.0, 98.0, 50.0, 110.0, None, None),
    ("K-5101", "Recycle gas compressor, centrifugal", "compressor", "510-F", "510-PID-004", 96.0, 118.0, 72.0, 130.0, "HV-5155", "HV-5156"),
    ("KT-5101", "Steam turbine driver for K-5101", "turbine", "510-F", "510-PID-004", 42.0, 52.0, 385.0, 440.0, None, None),
    ("D-5106", "Makeup gas knockout drum", "vessel", "510-F", "510-PID-004", 22.0, 32.0, 40.0, 100.0, None, None),
    ("K-5102A", "Makeup hydrogen compressor A, reciprocating", "compressor", "510-F", "510-PID-004", 96.0, 118.0, 95.0, 160.0, "HV-5173", "HV-5174"),
    ("K-5102B", "Makeup hydrogen compressor B, reciprocating", "compressor", "510-F", "510-PID-004", 96.0, 118.0, 95.0, 160.0, "HV-5175", "HV-5176"),
    ("C-5101", "Product stripper, 30 trays", "column", "510-G", "510-PID-005", 8.5, 15.0, 235.0, 290.0, None, None),
    ("E-5103", "Stripper overhead condenser", "exchanger", "510-G", "510-PID-005", 8.0, 15.0, 145.0, 200.0, None, None),
    ("D-5105", "Stripper overhead drum", "vessel", "510-G", "510-PID-005", 7.5, 15.0, 48.0, 110.0, None, None),
    ("P-5102A", "Stripper reflux pump A", "pump", "510-G", "510-PID-005", 14.0, 22.0, 48.0, 110.0, "HV-5195", "HV-5196"),
    ("P-5102B", "Stripper reflux pump B", "pump", "510-G", "510-PID-005", 14.0, 22.0, 48.0, 110.0, "HV-5197", "HV-5198"),
    ("P-5103A", "Stripper bottoms pump A", "pump", "510-G", "510-PID-005", 16.0, 24.0, 230.0, 285.0, "HV-5199", "HV-5200"),
    ("P-5103B", "Stripper bottoms pump B", "pump", "510-G", "510-PID-005", 16.0, 24.0, 230.0, 285.0, "HV-5201", "HV-5202"),
]


def _ppc_economics() -> dict:
    """Return PPC's planning economics from the frozen copy. This package authors no figure of its own for them."""
    path = Path(__file__).resolve().parents[2] / "data" / "upstream" / "unit5a-v1" / "plant" / "process-basis.json"
    return json.loads(path.read_text(encoding="utf-8"))["lpo_economics"]


def build_scenario_config() -> ScenarioConfig:
    return ScenarioConfig(
        enterprise="Pearland Petroleum Corporation",
        facility_id="SITE-REF-A",
        site="Pearland Refinery A (SITE-REF-A, synthetic)",
        unit_id="5A",
        unit_code="510",
        unit="Unit 5A Diesel Hydrotreater",
        event_id="TAR-5A-2028",
        prior_event_id="TAR-5A-2025",
        event_name="Unit 5A Diesel Hydrotreater Turnaround 2028",
        functional_location_prefix="REFA-U5A",
        work_request_prefix="WR-5A",
        change_request_prefix="CR-5A",
        envelope_prefix="ENV-510",
        sheet_prefix="510-PID",
        ot_h2_tag="REFA.DHT.FI_5101.PV",
        planned_duration_days=28,
        budget_target_usd=22_000_000,
        ppc_lp_lpo_usd_per_day=_ppc_economics()["ppc_lp_lpo_usd_per_day"],
        workshop_default_lpo_usd_per_day=2_000_000,
        workshop_default_lpo_provenance="SCENARIO_ASSUMPTION",
        ap_networks_benchmarks=ApNetworksBenchmarks(
            industry_avg_scope_growth_pct=19.0,
            top_quartile_scope_growth_pct=7.0,
            source_note="AP-Networks refining turnaround benchmark bands for post-freeze scope growth.",
        ),
        battery_limits=BatteryLimits(
            upstream_srgo="Unit 1A/1B Crude Distillation Units (SRGO)",
            upstream_lco="Unit 4A FCC Unit (LCO, <= 20 wt%)",
            hydrogen_supply="Unit 6 SMR & H2 Header (REFA.DHT.FI_5101.PV, 0-80 t/day)",
            sour_gas_sink="Unit 9 Sulfur Recovery Unit (SRU, 250 t/day cap)",
            product_sink="SITE-REF-A ULSD Tankage (< 15 ppmw S)",
        ),
        sheets=[f"510-PID-00{i}" for i in range(1, 6)],
        areas=[f"510-{c}" for c in ("A", "B", "C", "D", "E", "F", "G")],
        data_generation_split={
            "structured_deterministic": (
                "PPC owns the plant, its readings, schedule, orders and economics (data/upstream/). "
                "Python (jobs/scenario/) packages the workshop: plot plan, 6 isolation envelopes (112 boundary valves), 200 work requests, 29 late changes, "
                "fixtures, and SHA-256 manifest.json."
            ),
            "unstructured_and_visual": (
                "AI-assisted authoring: 5 interactive ISA 5.1 / ISO 10628-2 P&ID SVGs "
                "(510-PID-001.svg..005.svg) preserving exact <g id> highlight wrappers, 4 Outlook .eml emails, "
                "and 5 engineering/inspection/lookback PDFs grounded in the deterministic JSON facts."
            ),
        },
    )


def build_equipment_master_and_envelopes() -> tuple[EquipmentMaster, IsolationEnvelopesDoc]:
    major_equipment = [
        MajorEquipment(
            tag=tag,
            description=desc,
            equipment_class=cls,  # type: ignore[arg-type]
            shacl_class=SHACL_CLASS_MAP[cls],
            area=area,
            sheet=sheet,
            functional_location=f"REFA-U5A-{area}-{tag}",
            operating_pressure_barg=p_op,
            design_pressure_barg=p_des,
            operating_temp_c=t_op,
            design_temp_c=t_des,
            suction_block_valve=sbv,
            discharge_block_valve=dbv,
        )
        for tag, desc, cls, area, sheet, p_op, p_des, t_op, t_des, sbv, dbv in MAJOR_SPECS
    ]
    major_by_tag = {e.tag: e for e in major_equipment}

    # 30 PSVs (PSV-5101..PSV-5130); protects every vessel, column, reactor, exchanger plus key rotating/heater items
    psv_targets: list[tuple[str, str, str, str]] = [
        ("PSV-5101", "D-5101", "F", "Feed surge drum primary relief"),
        ("PSV-5102", "R-5101", "H", "Guard reactor inlet relief"),
        ("PSV-5103", "R-5102", "J", "Main reactor primary relief"),
        ("PSV-5104", "D-5102", "H", "HP separator relief valve A side (south) on nozzle N7"),
        ("PSV-5105", "D-5102", "H", "HP separator relief valve B side (north) on nozzle N8"),
        ("PSV-5106", "E-5101A", "F", "E-5101A shell-side thermal/blocked outlet relief"),
        ("PSV-5107", "E-5101B", "F", "E-5101B shell-side thermal/blocked outlet relief"),
        ("PSV-5108", "E-5101C", "F", "E-5101C shell-side thermal/blocked outlet relief"),
        ("PSV-5109", "E-5102", "E", "Effluent trim cooler shell relief"),
        ("PSV-5110", "E-5104", "E", "Product cooler shell relief"),
        ("PSV-5111", "D-5103", "G", "LP separator primary relief"),
        ("PSV-5112", "D-5104", "H", "Recycle gas KO drum primary relief"),
        ("PSV-5113", "C-5102", "J", "Amine scrubber overhead relief"),
        ("PSV-5114", "D-5106", "G", "Makeup gas KO drum relief"),
        ("PSV-5115", "C-5101", "K", "Product stripper overhead primary relief A"),
        ("PSV-5116", "C-5101", "K", "Product stripper overhead spare relief B"),
        ("PSV-5117", "E-5103", "F", "Stripper overhead condenser shell relief"),
        ("PSV-5118", "D-5105", "G", "Stripper overhead drum primary relief"),
        ("PSV-5119", "H-5101", "F", "Charge heater pass 1 thermal relief"),
        ("PSV-5120", "H-5101", "F", "Charge heater pass 2 thermal relief"),
        ("PSV-5121", "A-5101", "G", "Effluent air cooler inlet header relief"),
        ("PSV-5122", "K-5101", "H", "Recycle gas compressor discharge relief"),
        ("PSV-5123", "K-5102A", "F", "Makeup compressor A 2nd stage discharge relief"),
        ("PSV-5124", "K-5102B", "F", "Makeup compressor B 2nd stage discharge relief"),
        ("PSV-5125", "FL-5101A", "D", "Feed filter A thermal relief"),
        ("PSV-5126", "FL-5101B", "D", "Feed filter B thermal relief"),
        ("PSV-5127", "P-5101A", "D", "Charge pump A discharge thermal relief"),
        ("PSV-5128", "P-5101B", "D", "Charge pump B discharge thermal relief"),
        ("PSV-5129", "R-5102", "J", "Main reactor spare relief B"),
        ("PSV-5130", "E-5101C", "E", "E-5101C tube-side blocked-in relief"),
    ]
    psvs: list[PsvRecord] = []
    for ptag, eq_tag, orifice, note in psv_targets:
        eq = major_by_tag[eq_tag]
        p_set = round(min(eq.design_pressure_barg, max(eq.operating_pressure_barg * 1.06, eq.design_pressure_barg * 0.96)), 1)
        psvs.append(
            PsvRecord(
                tag=ptag,
                description=note,
                protects_tag=eq_tag,
                area=eq.area,
                sheet=eq.sheet,
                functional_location=f"REFA-U5A-{eq.area}-{ptag}",
                set_pressure_barg=p_set,
                orifice_letter=orifice,
                side_note=note,
            )
        )

    # 112 block valves partitioned across the 6 envelopes (exact counts 14, 38, 16, 12, 10, 22) + 8 control valves = 120
    env_specs: list[tuple[str, str, list[str], dict[str, str], list[tuple[str, str, str]]]] = [
        (
            "ENV-510-01",
            "Feed",
            ["FL-5101A", "FL-5101B", "D-5101", "P-5101A", "P-5101B"],
            {"FL-5101A": "full", "FL-5101B": "full", "D-5101": "full", "P-5101A": "suction", "P-5101B": "suction"},
            [
                ("HV-5111", "FL-5101A", "Feed battery-limit inlet block valve"),
                ("HV-5112", "FL-5101A", "Filter FL-5101A inlet block valve"),
                ("HV-5113", "FL-5101A", "Filter FL-5101A outlet block valve"),
                ("HV-5114", "FL-5101B", "Filter FL-5101B inlet block valve"),
                ("HV-5116", "FL-5101B", "Filter FL-5101B outlet block valve"),
                ("HV-5117", "P-5101A", "Charge pump P-5101A suction block valve"),
                ("HV-5118", "P-5101B", "Charge pump P-5101B suction block valve"),
                ("HV-5119", "D-5101", "Feed surge drum D-5101 drain block valve"),
                ("HV-5120", "D-5101", "Feed surge drum D-5101 N2 blanket block valve"),
                ("HV-5110", "D-5101", "Feed surge drum D-5101 vent block valve"),
                ("XV-5111", "D-5101", "Feed battery-limit emergency shutdown valve"),
                ("XV-5112", "D-5101", "Feed surge drum outlet ESD valve"),
                ("XV-5113", "P-5101A", "Charge pump A suction remote isolation valve"),
                ("XV-5114", "P-5101B", "Charge pump B suction remote isolation valve"),
            ],
        ),
        (
            "ENV-510-02",
            "HP reaction loop",
            ["P-5101A", "P-5101B", "E-5101A", "E-5101B", "E-5101C", "H-5101", "R-5101", "R-5102", "A-5101", "E-5102", "D-5102"],
            {
                "P-5101A": "discharge",
                "P-5101B": "discharge",
                "E-5101A": "full",
                "E-5101B": "full",
                "E-5101C": "full",
                "H-5101": "full",
                "R-5101": "full",
                "R-5102": "full",
                "A-5101": "full",
                "E-5102": "full",
                "D-5102": "full",
            },
            [
                ("HV-5101", "E-5101A", "Combined feed inlet block valve"),
                ("HV-5102", "E-5101A", "Reactor effluent outlet block valve to A-5101"),
                ("HV-5103", "E-5101A", "Recycle gas to combined feed block valve"),
                ("HV-5115", "R-5102", "Interbed quench gas block valve"),
                ("XV-5210", "R-5101", "Reactor inlet emergency isolation valve"),
                ("HV-5121", "P-5101A", "Charge pump P-5101A discharge block valve"),
                ("HV-5122", "P-5101B", "Charge pump P-5101B discharge block valve"),
                ("HV-5123", "E-5101A", "E-5101A tube drain block valve"),
                ("HV-5124", "E-5101A", "E-5101A shell vent block valve"),
                ("HV-5125", "E-5101B", "E-5101B tube drain block valve"),
                ("HV-5126", "E-5101B", "E-5101B shell vent block valve"),
                ("HV-5127", "E-5101C", "E-5101C tube drain block valve"),
                ("HV-5128", "E-5101C", "E-5101C shell vent block valve"),
                ("HV-5129", "H-5101", "Charge heater pass 1 inlet block valve"),
                ("HV-5130", "H-5101", "Charge heater pass 2 inlet block valve"),
                ("HV-5131", "H-5101", "Charge heater pass 1 outlet block valve"),
                ("HV-5132", "H-5101", "Charge heater pass 2 outlet block valve"),
                ("HV-5133", "H-5101", "Charge heater steam decoke tie-in block valve"),
                ("HV-5134", "R-5101", "Guard reactor N2 purge inlet block valve"),
                ("HV-5135", "R-5101", "Guard reactor catalyst dump isolation valve"),
                ("HV-5136", "R-5102", "Main reactor N2 purge inlet block valve"),
                ("HV-5137", "R-5102", "Main reactor flare depressuring block valve"),
                ("HV-5138", "A-5101", "Wash water injection check/block valve at A-5101"),
                ("HV-5139", "A-5101", "Air cooler bay 1-2 header isolation valve"),
                ("HV-5140", "A-5101", "Air cooler bay 3-4 header isolation valve"),
                ("HV-5141", "E-5102", "Trim cooler process inlet block valve"),
                ("HV-5142", "E-5102", "Trim cooler process outlet block valve"),
                ("HV-5143", "D-5102", "HP separator overhead gas outlet block valve"),
                ("HV-5144", "D-5102", "HP separator hydrocarbon liquid outlet block valve"),
                ("XV-5201", "D-5102", "HP separator sour water boot ESD valve"),
                ("XV-5202", "D-5102", "HP separator depressuring blowdown valve"),
                ("XV-5203", "R-5102", "HP loop emergency depressuring valve A"),
                ("XV-5204", "R-5102", "HP loop emergency depressuring valve B"),
                ("XV-5205", "H-5101", "Charge heater fuel gas trip isolation valve"),
                ("XV-5206", "E-5101C", "Reactor effluent high-pressure isolation valve"),
                ("XV-5207", "A-5101", "Wash water injection shutdown block valve"),
                ("XV-5208", "D-5102", "HP separator liquid letdown ESD valve"),
                ("XV-5209", "D-5102", "HP separator vapor outlet ESD valve"),
            ],
        ),
        (
            "ENV-510-03",
            "Recycle gas",
            ["D-5104", "C-5102", "K-5101"],
            {"D-5104": "full", "C-5102": "full", "K-5101": "full"},
            [
                ("HV-5151", "C-5102", "Amine scrubber sour gas inlet block valve"),
                ("HV-5152", "C-5102", "Lean amine inlet block valve"),
                ("HV-5153", "C-5102", "Rich amine outlet block valve"),
                ("HV-5154", "D-5104", "Recycle gas KO drum inlet block valve"),
                ("HV-5155", "K-5101", "Recycle gas compressor K-5101 suction block valve"),
                ("HV-5156", "K-5101", "Recycle gas compressor K-5101 discharge block valve"),
                ("HV-5157", "K-5101", "K-5101 spillback bypass block valve"),
                ("HV-5158", "K-5101", "K-5101 dry gas seal N2 supply block valve"),
                ("HV-5159", "D-5104", "Recycle gas KO drum liquid drain block valve"),
                ("HV-5160", "C-5102", "Amine scrubber water wash inlet block valve"),
                ("HV-5161", "C-5102", "Amine scrubber flare vent block valve"),
                ("HV-5162", "K-5101", "K-5101 casing vent to flare block valve"),
                ("XV-5221", "C-5102", "Amine scrubber overhead ESD valve"),
                ("XV-5222", "K-5101", "K-5101 suction emergency shutdown valve"),
                ("XV-5223", "K-5101", "K-5101 discharge emergency shutdown valve"),
                ("XV-5224", "K-5101", "K-5101 blowdown to flare ESD valve"),
            ],
        ),
        (
            "ENV-510-04",
            "Makeup gas",
            ["D-5106", "K-5102A", "K-5102B"],
            {"D-5106": "full", "K-5102A": "full", "K-5102B": "full"},
            [
                ("HV-5171", "D-5106", "Makeup H2 battery-limit inlet block valve"),
                ("HV-5172", "D-5106", "Makeup gas KO drum drain block valve"),
                ("HV-5173", "K-5102A", "Makeup compressor K-5102A suction block valve"),
                ("HV-5174", "K-5102A", "Makeup compressor K-5102A discharge block valve"),
                ("HV-5175", "K-5102B", "Makeup compressor K-5102B suction block valve"),
                ("HV-5176", "K-5102B", "Makeup compressor K-5102B discharge block valve"),
                ("HV-5177", "K-5102A", "K-5102A interstage cooler vent block valve"),
                ("HV-5178", "K-5102B", "K-5102B interstage cooler vent block valve"),
                ("XV-5231", "D-5106", "Makeup H2 header ESD isolation valve"),
                ("XV-5232", "K-5102A", "K-5102A discharge check/ESD block valve"),
                ("XV-5233", "K-5102B", "K-5102B discharge check/ESD block valve"),
                ("XV-5234", "D-5106", "Makeup gas loop flare blowdown valve"),
            ],
        ),
        (
            "ENV-510-05",
            "LP separation",
            ["D-5103", "P-5104A", "P-5104B"],
            {"D-5103": "full", "P-5104A": "full", "P-5104B": "full"},
            [
                ("HV-5181", "D-5103", "LP separator feed inlet block valve"),
                ("HV-5182", "D-5103", "LP separator offgas outlet block valve"),
                ("HV-5183", "P-5104A", "Wash water pump P-5104A suction block valve"),
                ("HV-5184", "P-5104A", "Wash water pump P-5104A discharge block valve"),
                ("HV-5185", "P-5104B", "Wash water pump P-5104B suction block valve"),
                ("HV-5186", "P-5104B", "Wash water pump P-5104B discharge block valve"),
                ("HV-5187", "D-5103", "LP separator hydrocarbon outlet block valve"),
                ("HV-5188", "D-5103", "LP separator sour water drain block valve"),
                ("XV-5241", "D-5103", "LP separator offgas to fuel gas ESD valve"),
                ("XV-5242", "D-5103", "LP separator liquid to stripper ESD valve"),
            ],
        ),
        (
            "ENV-510-06",
            "Stripper",
            ["C-5101", "E-5103", "D-5105", "P-5102A", "P-5102B", "P-5103A", "P-5103B", "E-5104"],
            {
                "C-5101": "full",
                "E-5103": "full",
                "D-5105": "full",
                "P-5102A": "full",
                "P-5102B": "full",
                "P-5103A": "full",
                "P-5103B": "full",
                "E-5104": "full",
            },
            [
                ("HV-5191", "C-5101", "Stripper C-5101 feed inlet block valve"),
                ("HV-5192", "C-5101", "Stripper C-5101 stripping steam block valve"),
                ("HV-5193", "E-5103", "Overhead condenser process inlet block valve"),
                ("HV-5194", "D-5105", "Overhead drum offgas outlet block valve"),
                ("HV-5195", "P-5102A", "Reflux pump P-5102A suction block valve"),
                ("HV-5196", "P-5102A", "Reflux pump P-5102A discharge block valve"),
                ("HV-5197", "P-5102B", "Reflux pump P-5102B suction block valve"),
                ("HV-5198", "P-5102B", "Reflux pump P-5102B discharge block valve"),
                ("HV-5199", "P-5103A", "Bottoms pump P-5103A suction block valve"),
                ("HV-5200", "P-5103A", "Bottoms pump P-5103A discharge block valve"),
                ("HV-5201", "P-5103B", "Bottoms pump P-5103B suction block valve"),
                ("HV-5202", "P-5103B", "Bottoms pump P-5103B discharge block valve"),
                ("HV-5203", "E-5104", "Product cooler ULSD inlet block valve"),
                ("HV-5204", "E-5104", "Product cooler ULSD battery-limit outlet block valve"),
                ("HV-5205", "D-5105", "Wild naphtha product outlet block valve"),
                ("HV-5206", "D-5105", "Overhead drum sour water boot block valve"),
                ("XV-5251", "C-5101", "Stripper feed ESD isolation valve"),
                ("XV-5252", "C-5101", "Stripper steam inlet ESD valve"),
                ("XV-5253", "D-5105", "Stripper overhead flare vent ESD valve"),
                ("XV-5254", "P-5103A", "Bottoms pump A suction remote isolation valve"),
                ("XV-5255", "P-5103B", "Bottoms pump B suction remote isolation valve"),
                ("XV-5256", "E-5104", "ULSD product battery-limit ESD valve"),
            ],
        ),
    ]

    valves: list[ValveRecord] = []
    envelopes: list[IsolationEnvelopeRecord] = []
    for env_id, env_name, eq_tags, sides, bv_list in env_specs:
        bv_tags: list[str] = []
        for vtag, parent_tag, desc in bv_list:
            eq = major_by_tag[parent_tag]
            valves.append(
                ValveRecord(
                    tag=vtag,
                    description=desc,
                    valve_type="gate" if vtag.startswith("HV-") else "ball",
                    role="block",
                    area=eq.area,
                    sheet=eq.sheet,
                    parent_equipment=parent_tag,
                    functional_location=f"REFA-U5A-{eq.area}-{vtag}",
                )
            )
            bv_tags.append(vtag)
        envelopes.append(
            IsolationEnvelopeRecord(
                id=env_id,
                name=env_name,
                equipment_tags=eq_tags,
                boundary_sides=sides,
                boundary_valves=bv_tags,
                blind_estimate=len(bv_tags) + max(2, len(eq_tags) // 2),
                closed=True,
            )
        )

    control_valves: list[tuple[str, str, str]] = [
        ("FV-5111", "H-5101", "Charge heater pass 1 flow control valve"),
        ("FV-5112", "H-5101", "Charge heater pass 2 flow control valve"),
        ("FV-5115", "R-5102", "Main reactor interbed quench flow control valve"),
        ("LV-5121", "D-5101", "Feed surge drum level control valve"),
        ("LV-5131", "D-5102", "HP separator liquid letdown level control valve"),
        ("PV-5121", "D-5102", "HP loop pressure control valve to flare"),
        ("PV-5141", "D-5103", "LP separator offgas pressure control valve"),
        ("FV-5151", "C-5101", "Product stripper reflux flow control valve"),
    ]
    for vtag, parent_tag, desc in control_valves:
        eq = major_by_tag[parent_tag]
        valves.append(
            ValveRecord(
                tag=vtag,
                description=desc,
                valve_type="globe",
                role="control",
                area=eq.area,
                sheet=eq.sheet,
                parent_equipment=parent_tag,
                functional_location=f"REFA-U5A-{eq.area}-{vtag}",
            )
        )

    # 140 instruments (PT, TT, FT, LT, AT), including LT-5302 on D-5102
    instruments: list[InstrumentRecord] = [
        InstrumentRecord(
            tag="LT-5302",
            description="HP separator D-5102 hydrocarbon/water interface level transmitter",
            instrument_type="LT",
            measures_tag="D-5102",
            area="510-E",
            sheet="510-PID-003",
            functional_location="REFA-U5A-510-E-LT-5302",
        )
    ]
    inst_types: list[tuple[str, str]] = [
        ("PT", "pressure transmitter"),
        ("TT", "temperature transmitter"),
        ("FT", "flow transmitter"),
        ("LT", "level transmitter"),
        ("AT", "process analyzer"),
    ]
    seq_by_type = {"PT": 5101, "TT": 5201, "FT": 5401, "LT": 5303, "AT": 5501}
    idx = 0
    while len(instruments) < 140:
        eq = major_equipment[idx % len(major_equipment)]
        itype, iname = inst_types[idx % len(inst_types)]
        num = seq_by_type[itype]
        seq_by_type[itype] += 1
        tag = f"{itype}-{num}"
        instruments.append(
            InstrumentRecord(
                tag=tag,
                description=f"{eq.tag} {iname}",
                instrument_type=itype,  # type: ignore[arg-type]
                measures_tag=eq.tag,
                area=eq.area,
                sheet=eq.sheet,
                functional_location=f"REFA-U5A-{eq.area}-{tag}",
            )
        )
        idx += 1

    # 64 piping segments (includes 510-P-0412 near E-5101C and all 14 lines from 510-PID-002)
    piping_segments: list[PipingSegmentRecord] = [
        PipingSegmentRecord(
            line_number="510-P-0412",
            description="Reactor effluent high-temperature transfer line near E-5101C",
            fluid_code="HC",
            piping_class="15A1",
            size_in=10,
            area="510-C",
            sheet="510-PID-002",
            parent_equipment="E-5101C",
        )
    ]
    pid002_lines = [
        ('8"-P-5101-15A1', "HC", 8, "E-5101A", "Combined feed inlet to E-5101A"),
        ('6"-G-5102-15A1', "H2", 6, "E-5101A", "Recycle gas to combined feed"),
        ('8"-P-5103-15A1', "HC", 8, "E-5101B", "Feed train E-5101A to E-5101B"),
        ('8"-P-5104-15A1', "HC", 8, "E-5101C", "Feed train E-5101B to E-5101C"),
        ('8"-P-5105-15A1', "HC", 8, "H-5101", "Feed from E-5101C to H-5101 pass 1"),
        ('6"-P-5106-15A1', "HC", 6, "H-5101", "Feed branch to H-5101 pass 2"),
        ('8"-P-5107-15A1', "HC", 8, "R-5101", "Heater outlet to guard reactor R-5101"),
        ('6"-P-5108-15A1', "HC", 6, "H-5101", "Heater pass 2 outlet to transfer header"),
        ('10"-P-5109-15A1', "HC", 10, "R-5102", "Guard reactor R-5101 to main reactor R-5102"),
        ('3"-G-5110-15A1', "H2", 3, "R-5102", "Interbed quench gas to R-5102 nozzle N2"),
        ('10"-P-5111-15A1', "HC", 10, "E-5101C", "Main reactor R-5102 effluent to E-5101C shell"),
        ('10"-P-5112-15A1', "HC", 10, "E-5101B", "Effluent E-5101C shell to E-5101B shell"),
        ('10"-P-5113-15A1', "HC", 10, "E-5101A", "Effluent E-5101B shell to E-5101A shell"),
        ('10"-P-5114-15A1', "HC", 10, "E-5101A", "Effluent from E-5101A shell to A-5101"),
    ]
    for lno, fluid, sz, parent, desc in pid002_lines:
        eq = major_by_tag[parent]
        piping_segments.append(
            PipingSegmentRecord(
                line_number=lno,
                description=desc,
                fluid_code=fluid,
                piping_class="15A1",
                size_in=sz,
                area=eq.area,
                sheet=eq.sheet,
                parent_equipment=parent,
            )
        )
    line_num = 401
    p_idx = 0
    while len(piping_segments) < 64:
        if line_num == 412:
            line_num += 1
        eq = major_equipment[p_idx % len(major_equipment)]
        piping_segments.append(
            PipingSegmentRecord(
                line_number=f"510-P-{line_num:04d}",
                description=f"Process piping segment associated with {eq.tag}",
                fluid_code="H2" if eq.area == "510-F" else "HC",
                piping_class="15A1" if eq.design_pressure_barg >= 90 else "3A1",
                size_in=8 if eq.design_pressure_barg >= 90 else 6,
                area=eq.area,
                sheet=eq.sheet,
                parent_equipment=eq.tag,
            )
        )
        line_num += 1
        p_idx += 1

    # Real neighboring Pearland Refinery A units (4A FCC, 4B HCU K-201, 5C Reformer) + retired Unit 5A tags
    inactive = [
        InactiveTagRecord(
            tag="E-4101B",
            unit="4A",
            status="other_unit",
            description="Unit 4A FCC slurry feed/effluent exchanger B (neighboring Pearland Refinery A unit)",
            intended_unit5a_tag="E-5101B",
        ),
        InactiveTagRecord(
            tag="K-201",
            unit="4B",
            status="other_unit",
            description="Unit 4B Hydrocracker recycle gas compressor (neighboring Pearland Refinery A unit)",
            intended_unit5a_tag="K-5101",
        ),
        InactiveTagRecord(
            tag="P-5301A",
            unit="5C",
            status="other_unit",
            description="Unit 5C Catalytic Reformer charge pump A (neighboring Pearland Refinery A unit)",
            intended_unit5a_tag="P-5101A",
        ),
        InactiveTagRecord(
            tag="PSV-5099",
            unit="5A",
            status="retired",
            description="Retired legacy relief valve on D-5102 (replaced by PSV-5104)",
            intended_unit5a_tag="PSV-5104",
        ),
        InactiveTagRecord(
            tag="E-5099",
            unit="5A",
            status="retired",
            description="Retired legacy product cooler (replaced by E-5104)",
            intended_unit5a_tag="E-5104",
        ),
    ]

    master = EquipmentMaster(
        unit="Unit 5A Diesel Hydrotreater",
        unit_id="5A",
        facility_id="SITE-REF-A",
        site="Pearland Refinery A (SITE-REF-A, synthetic)",
        major_equipment=major_equipment,
        psvs=psvs,
        valves=valves,
        instruments=instruments,
        piping_segments=piping_segments,
        inactive_or_external_tags=inactive,
    )
    envelopes_doc = IsolationEnvelopesDoc(
        unit="Unit 5A Diesel Hydrotreater",
        envelopes=envelopes,
    )
    return master, envelopes_doc


def build_plot_plan() -> PlotPlan:
    areas = [
        PlotArea(code="510-A", name="Feed", x_min_m=2.0, x_max_m=34.0, y_min_m=4.0, y_max_m=34.0),
        PlotArea(code="510-B", name="Reactor structure", x_min_m=36.0, x_max_m=62.0, y_min_m=4.0, y_max_m=34.0),
        PlotArea(code="510-C", name="Exchanger bay", x_min_m=26.0, x_max_m=62.0, y_min_m=46.0, y_max_m=76.0),
        PlotArea(code="510-D", name="Heater", x_min_m=2.0, x_max_m=22.0, y_min_m=46.0, y_max_m=76.0),
        PlotArea(code="510-E", name="Separation", x_min_m=64.0, x_max_m=92.0, y_min_m=46.0, y_max_m=76.0),
        PlotArea(code="510-F", name="Gas compression", x_min_m=94.0, x_max_m=118.0, y_min_m=4.0, y_max_m=76.0),
        PlotArea(code="510-G", name="Stripping", x_min_m=64.0, x_max_m=92.0, y_min_m=4.0, y_max_m=34.0),
    ]

    equipment = [
        # 510-A Feed
        PlotEquipmentPosition(tag="FL-5101A", area="510-A", x_m=8.0, y_m=12.0, elevation_m=0.0, width_m=3.0, depth_m=3.0),
        PlotEquipmentPosition(tag="FL-5101B", area="510-A", x_m=8.0, y_m=24.0, elevation_m=0.0, width_m=3.0, depth_m=3.0),
        PlotEquipmentPosition(tag="D-5101", area="510-A", x_m=18.0, y_m=18.0, elevation_m=3.0, width_m=5.0, depth_m=10.0),
        PlotEquipmentPosition(tag="P-5101A", area="510-A", x_m=28.0, y_m=12.0, elevation_m=0.0, width_m=3.0, depth_m=3.0),
        PlotEquipmentPosition(tag="P-5101B", area="510-A", x_m=28.0, y_m=24.0, elevation_m=0.0, width_m=3.0, depth_m=3.0),
        # 510-B Reactor structure (grade, 12m, 24m platforms)
        PlotEquipmentPosition(tag="R-5101", area="510-B", x_m=44.0, y_m=18.0, elevation_m=0.0, width_m=5.0, depth_m=5.0),
        PlotEquipmentPosition(tag="R-5102", area="510-B", x_m=55.0, y_m=18.0, elevation_m=0.0, width_m=6.0, depth_m=6.0),
        # 510-C Exchanger bay (north bundle-pull area and crane pad)
        PlotEquipmentPosition(tag="E-5101A", area="510-C", x_m=32.0, y_m=54.0, elevation_m=1.5, width_m=6.0, depth_m=3.0),
        PlotEquipmentPosition(tag="E-5101B", area="510-C", x_m=44.0, y_m=54.0, elevation_m=1.5, width_m=6.0, depth_m=3.0),
        PlotEquipmentPosition(tag="E-5101C", area="510-C", x_m=56.0, y_m=54.0, elevation_m=1.5, width_m=6.0, depth_m=3.0),
        PlotEquipmentPosition(tag="E-5102", area="510-C", x_m=36.0, y_m=68.0, elevation_m=1.5, width_m=6.0, depth_m=3.0),
        PlotEquipmentPosition(tag="E-5104", area="510-C", x_m=52.0, y_m=68.0, elevation_m=1.5, width_m=6.0, depth_m=3.0),
        # 510-D Heater (west end, >= 15m from all hydrocarbon drums/pumps)
        PlotEquipmentPosition(tag="H-5101", area="510-D", x_m=12.0, y_m=60.0, elevation_m=0.0, width_m=10.0, depth_m=12.0),
        # 510-E Separation
        PlotEquipmentPosition(tag="A-5101", area="510-E", x_m=78.0, y_m=69.0, elevation_m=6.0, width_m=14.0, depth_m=8.0),
        PlotEquipmentPosition(tag="D-5102", area="510-E", x_m=71.0, y_m=54.0, elevation_m=2.0, width_m=5.0, depth_m=6.0),
        PlotEquipmentPosition(tag="D-5103", area="510-E", x_m=85.0, y_m=54.0, elevation_m=2.0, width_m=5.0, depth_m=6.0),
        PlotEquipmentPosition(tag="P-5104A", area="510-E", x_m=68.0, y_m=68.0, elevation_m=0.0, width_m=3.0, depth_m=3.0),
        PlotEquipmentPosition(tag="P-5104B", area="510-E", x_m=88.0, y_m=68.0, elevation_m=0.0, width_m=3.0, depth_m=3.0),
        # 510-F Gas compression (east side compressor shelter)
        PlotEquipmentPosition(tag="D-5104", area="510-F", x_m=100.0, y_m=14.0, elevation_m=1.0, width_m=4.0, depth_m=4.0),
        PlotEquipmentPosition(tag="C-5102", area="510-F", x_m=111.0, y_m=14.0, elevation_m=0.0, width_m=4.5, depth_m=4.5),
        PlotEquipmentPosition(tag="K-5101", area="510-F", x_m=101.0, y_m=28.0, elevation_m=1.5, width_m=5.0, depth_m=4.0),
        PlotEquipmentPosition(tag="KT-5101", area="510-F", x_m=111.0, y_m=28.0, elevation_m=1.5, width_m=5.0, depth_m=4.0),
        PlotEquipmentPosition(tag="D-5106", area="510-F", x_m=100.0, y_m=54.0, elevation_m=1.0, width_m=4.0, depth_m=4.0),
        PlotEquipmentPosition(tag="K-5102A", area="510-F", x_m=111.0, y_m=54.0, elevation_m=1.5, width_m=6.0, depth_m=4.0),
        PlotEquipmentPosition(tag="K-5102B", area="510-F", x_m=111.0, y_m=67.0, elevation_m=1.5, width_m=6.0, depth_m=4.0),
        # 510-G Stripping
        PlotEquipmentPosition(tag="C-5101", area="510-G", x_m=70.0, y_m=12.0, elevation_m=0.0, width_m=5.0, depth_m=5.0),
        PlotEquipmentPosition(tag="E-5103", area="510-G", x_m=79.0, y_m=12.0, elevation_m=3.0, width_m=5.0, depth_m=3.0),
        PlotEquipmentPosition(tag="D-5105", area="510-G", x_m=87.0, y_m=12.0, elevation_m=3.0, width_m=4.0, depth_m=6.0),
        PlotEquipmentPosition(tag="P-5102A", area="510-G", x_m=68.0, y_m=26.0, elevation_m=0.0, width_m=3.0, depth_m=3.0),
        PlotEquipmentPosition(tag="P-5102B", area="510-G", x_m=75.0, y_m=26.0, elevation_m=0.0, width_m=3.0, depth_m=3.0),
        PlotEquipmentPosition(tag="P-5103A", area="510-G", x_m=82.0, y_m=26.0, elevation_m=0.0, width_m=3.0, depth_m=3.0),
        PlotEquipmentPosition(tag="P-5103B", area="510-G", x_m=88.0, y_m=26.0, elevation_m=0.0, width_m=3.0, depth_m=3.0),
    ]

    return PlotPlan(
        unit="Unit 5A Diesel Hydrotreater",
        width_m=120.0,
        height_m=80.0,
        pipe_rack_y_range_m=[36.0, 44.0],
        reactor_structure_elevations_m=[0.0, 12.0, 24.0],
        areas=areas,
        equipment=equipment,
    )
