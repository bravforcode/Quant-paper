"""Exploratory: the certified subset against naive selection rules of the same size.

Not declared in the addendum. The size-matched nulls of :mod:`frontier` ask
whether certification beats a *random* subset. A reviewer can fairly ask the
stronger question: does it beat a *simple* rule an analyst would use anyway,
picking the same number of pairs?

For each draw, with k the certified count at the primary tolerance, three rules
pick the k best-ranked pairs of the same scored universe. No rule sees the truth.

* ``narrowest_interval`` - smallest endpoint-interval width (high minus low).
* ``quote_uncertainty`` - smallest first-order quote uncertainty of Section 2.1,
  100 * (h_C / v_C + h_P / v_P), with each vega at the leg's midpoint IV.
* ``atm_long_dated`` - nearest the money, then longest maturity.

Ties are broken by pair identifier, so every rule is deterministic.

Run: python -m research.cpiv.measurement.naive_baseline
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from research.cpiv.measurement.dgp import GeneratorConfig, generate_market
from research.cpiv.measurement.inversion import invert_leg
from research.cpiv.measurement.quotes import QuotePair
from research.cpiv.measurement.study import (
    StudyRow,
    StudySettings,
    method_values,
    run_protocol,
    truth_values,
)
from research.cpiv.measurement.sweep import BASE_SEED, DECLARED_SEEDS

HERE = Path(__file__).resolve().parent
DEFAULT_OUTPUT = HERE / "outputs" / "naive_baseline" / "naive_baseline.json"
RULES = ("narrowest_interval", "quote_uncertainty", "atm_long_dated")


def _quote_uncertainty_pp(pair: QuotePair) -> float:
    """First-order CPIV uncertainty from the two half-spreads, in pp."""
    total = 0.0
    for option_type, bid, ask, strike in (
        ("call", pair.call_bid, pair.call_ask, pair.strike),
        ("put", pair.put_bid, pair.put_ask, pair.put_strike),
    ):
        leg = invert_leg(
            option_type, (bid + ask) / 2, pair.spot, strike, pair.days,
            pair.rate, pair.dividend_yield,
        )
        if not leg.ok or not leg.vega:
            return math.inf
        total += ((ask - bid) / 2) / leg.vega
    return 100.0 * total


def _scores(
    rows: Sequence[StudyRow], pairs: Mapping[str, QuotePair]
) -> dict[str, Callable[[StudyRow], tuple[float, ...]]]:
    def interval(row: StudyRow) -> tuple[float, ...]:
        if row.interval_low_pp is None or row.interval_high_pp is None:
            return (math.inf,)
        return (row.interval_high_pp - row.interval_low_pp,)

    uncertainty = {row.pair_id: _quote_uncertainty_pp(pairs[row.pair_id]) for row in rows}
    return {
        "narrowest_interval": interval,
        "quote_uncertainty": lambda row: (uncertainty[row.pair_id],),
        "atm_long_dated": lambda row: (abs(row.log_moneyness), -float(row.days)),
    }


def _mae(keys: Sequence[str], values: Mapping[str, float], truth: Mapping[str, float]) -> float:
    return statistics.fmean(abs(values[key] - truth[key]) for key in keys)


def draw_record(seed: int, settings: StudySettings) -> dict[str, object]:
    pairs, _counts = generate_market(GeneratorConfig(seed=seed))
    rows = run_protocol(pairs, settings)
    values = method_values(rows, "raw_midpoint")
    truth = truth_values(rows)
    universe = [row for row in rows if row.pair_id in values and row.pair_id in truth]
    tolerance = settings.primary_tolerance_pp
    certified = sorted(
        row.pair_id
        for row in universe
        if row.displacement_pp is not None and row.displacement_pp <= tolerance
    )
    size = len(certified)
    record: dict[str, object] = {
        "seed": seed,
        "scored": len(universe),
        "certified": size,
        "mae_certified_pp": _mae(certified, values, truth) if size else None,
    }
    by_id = {pair.pair_id: pair for pair in pairs}
    certified_set = set(certified)
    for rule, score in _scores(universe, by_id).items():
        ranked = sorted(universe, key=lambda row: (*score(row), row.pair_id))
        picked = [row.pair_id for row in ranked[:size]]
        record[f"mae_{rule}_pp"] = _mae(picked, values, truth) if size else None
        record[f"overlap_{rule}"] = len(certified_set & set(picked)) / size if size else None
    return record


def summarise(records: Sequence[dict[str, object]]) -> dict[str, object]:
    replication = [
        r for r in records if r["seed"] != BASE_SEED and r["mae_certified_pp"] is not None
    ]
    summary: dict[str, object] = {"draws": len(replication)}
    for rule in RULES:
        maes = [(float(r["mae_certified_pp"]), float(r[f"mae_{rule}_pp"])) for r in replication]
        summary[rule] = {
            "certified_below_rule": sum(1 for c, n in maes if c < n),
            "certified_equal_rule": sum(1 for c, n in maes if c == n),
            "median_mae_rule_pp": statistics.median(n for _c, n in maes),
            "median_mae_certified_pp": statistics.median(c for c, _n in maes),
            "median_overlap": statistics.median(float(r[f"overlap_{rule}"]) for r in replication),
        }
    return summary


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)
    settings = StudySettings()
    records = [draw_record(seed, settings) for seed in DECLARED_SEEDS]
    report = {
        "status": "exploratory_not_in_addendum",
        "primary_tolerance_pp": settings.primary_tolerance_pp,
        "development_draw": records[0],
        "replication_draws": records[1:],
        "summary": summarise(records),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"development_draw": records[0], "summary": report["summary"]}, indent=2))


if __name__ == "__main__":
    main()
