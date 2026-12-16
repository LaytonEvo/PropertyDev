"""Site economics for a promotion agreement, including refusal and appeal risk.

All money values are GBP. Default values are unverified assumptions unless a
scenario file says otherwise: confirm them with a local agent before relying on
any output. A cost left as None is "not priced": it counts as zero in the sums
but is listed in `unpriced`, so an unknown is never mistaken for a nil cost.
"""

from __future__ import annotations

import math
import tomllib
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Literal

ACRE_TO_HA = 0.404686

LandUse = Literal["residential", "industrial"]
SplitBasis = Literal["net_proceeds", "uplift"]


@dataclass
class Site:
    gross_acres: float
    land_use: LandUse = "residential"
    net_developable_ratio: float = 0.65
    existing_use_value_per_acre: float = 12_000  # PLACEHOLDER (agricultural)
    # Residential
    density_dph: float = 30.0  # dwellings per net developable hectare
    affordable_pct: float = 0.35
    value_per_market_plot: float = 75_000  # UNVERIFIED: land value per market plot with outline consent
    value_per_affordable_plot: float = 15_000  # UNVERIFIED: can be nil, site by site
    s106_per_dwelling: float = 10_000  # UNVERIFIED: Section 106 per home (all homes)
    cil_per_market_dwelling: float = 0.0  # CIL per market home (affordable homes get relief)
    nutrient_cost_per_dwelling: float | None = None  # None = not priced (needs site calculation)
    bng_offsite_units: float | None = None  # None = not priced (needs metric + quote)
    bng_unit_cost: float = 28_000  # midpoint of AC's £23.5-33.4k southern-England proxy
    # Industrial
    value_per_net_acre: float = 400_000  # PLACEHOLDER: consented employment land

    @property
    def net_acres(self) -> float:
        return self.gross_acres * self.net_developable_ratio

    @property
    def dwellings(self) -> int:
        if self.land_use != "residential":
            return 0
        return int(self.net_acres * ACRE_TO_HA * self.density_dph)

    def gross_land_value(self) -> float:
        """Price a buyer would pay for the site with consent, before sale costs."""
        if self.land_use == "industrial":
            value = self.net_acres * self.value_per_net_acre
        else:
            n = self.dwellings
            affordable = round(n * self.affordable_pct)
            market = n - affordable
            value = (
                market * self.value_per_market_plot
                + affordable * self.value_per_affordable_plot
                - n * (self.s106_per_dwelling + (self.nutrient_cost_per_dwelling or 0))
                - market * self.cil_per_market_dwelling
            )
        bng = (self.bng_offsite_units or 0) * self.bng_unit_cost
        return max(0.0, value - bng)

    def unpriced(self) -> list[str]:
        """Costs that are unknown rather than zero."""
        out = []
        if self.land_use == "residential" and self.nutrient_cost_per_dwelling is None:
            out.append("nutrient mitigation")
        if self.bng_offsite_units is None:
            out.append("off-site biodiversity units")
        return out

    def existing_use_value(self) -> float:
        return self.gross_acres * self.existing_use_value_per_acre


@dataclass
class DealTerms:
    promoter_share: float = 0.20  # published guidance: 15-25% of net proceeds, 20% midpoint
    split_basis: SplitBasis = "net_proceeds"
    sale_cost_pct: float = 0.02  # UNVERIFIED: agent and legal fees on disposal
    landowner_legal_fees: float = 7_500  # UNQUOTED allowance; usually paid by promoter, recoverable
    priority_return_pct: float = 0.0  # one-off return on recovered at-risk costs, before the split
    landowner_minimum: float = 0.0  # floor on the landowner's net receipt


@dataclass
class PlanningScenario:
    application_cost: float = 50_000  # all promotion spend to a first decision
    p_consent_first: float = 0.55
    appeal_on_refusal: bool = True
    appeal_cost: float = 40_000  # hearing/written reps; an inquiry can cost far more
    p_appeal_success: float = 0.45
    years_to_sale: float = 4.0
    extra_years_if_appeal: float = 1.5


@dataclass
class Outcome:
    name: str
    probability: float
    promoter_costs: float
    promoter_receipt: float
    years: float

    @property
    def profit(self) -> float:
        return self.promoter_receipt - self.promoter_costs


@dataclass
class EconomicsResult:
    dwellings: int
    gross_land_value: float
    existing_use_value: float
    outcomes: list[Outcome] = field(default_factory=list)
    unpriced: list[str] = field(default_factory=list)

    @property
    def expected_profit(self) -> float:
        return sum(o.probability * o.profit for o in self.outcomes)

    @property
    def expected_costs(self) -> float:
        return sum(o.probability * o.promoter_costs for o in self.outcomes)

    @property
    def peak_exposure(self) -> float:
        return max(o.promoter_costs for o in self.outcomes)

    @property
    def expected_years(self) -> float:
        return sum(o.probability * o.years for o in self.outcomes)

    @property
    def annualised_return(self) -> float:
        """Rough annual return on expected spend (not a true IRR: spend is staged)."""
        if self.expected_costs <= 0:
            return 0.0
        multiple = 1 + self.expected_profit / self.expected_costs
        if multiple <= 0:
            return -1.0
        return multiple ** (1 / max(self.expected_years, 0.1)) - 1

    def to_dict(self) -> dict:
        return {
            "dwellings": self.dwellings,
            "gross_land_value": round(self.gross_land_value),
            "existing_use_value": round(self.existing_use_value),
            "expected_profit": round(self.expected_profit),
            "expected_costs": round(self.expected_costs),
            "peak_exposure": round(self.peak_exposure),
            "expected_years": round(self.expected_years, 1),
            "annualised_return": round(self.annualised_return, 3),
            "outcomes": [asdict(o) | {"profit": round(o.profit)} for o in self.outcomes],
            "unpriced_costs": self.unpriced,
        }


def sale_waterfall(site: Site, terms: DealTerms, costs: float) -> dict[str, float]:
    """How sale proceeds are shared if the site sells with consent.

    Order (an assumption until the solicitor settles it, see expert-input list s5):
    1. sale costs come off the price;
    2. the promoter recovers its at-risk costs;
    3. the promoter takes any priority return on those costs;
    4. on an "uplift" basis the landowner keeps existing use value first;
    5. the rest is split;
    6. if the landowner would get less than their minimum, the promoter's
       split share gives way first, then the priority return. Cost recovery
       is never reduced.
    """
    proceeds = site.gross_land_value() * (1 - terms.sale_cost_pct)
    recovered = min(costs, proceeds)
    remaining = proceeds - recovered
    priority = min(remaining, terms.priority_return_pct * recovered)
    remaining -= priority
    if terms.split_basis == "uplift":
        remaining = max(0.0, remaining - site.existing_use_value())
    split = terms.promoter_share * remaining
    landowner = proceeds - recovered - priority - split
    shortfall = max(0.0, terms.landowner_minimum - landowner)
    if shortfall:
        cut = min(shortfall, split)
        split -= cut
        shortfall -= cut
        cut = min(shortfall, priority)
        priority -= cut
        landowner = proceeds - recovered - priority - split
    return {"proceeds": proceeds, "cost_recovery": recovered, "priority_return": priority,
            "promoter_split": split, "landowner": landowner,
            "promoter_total": recovered + priority + split}


def promoter_receipt_on_sale(site: Site, terms: DealTerms, costs: float) -> float:
    """What the promoter receives in total if the site sells with consent."""
    return sale_waterfall(site, terms, costs)["promoter_total"]


def evaluate(site: Site, terms: DealTerms, plan: PlanningScenario) -> EconomicsResult:
    base_costs = plan.application_cost + terms.landowner_legal_fees
    p1 = plan.p_consent_first
    outcomes = [
        Outcome(
            "consent first time",
            p1,
            base_costs,
            promoter_receipt_on_sale(site, terms, base_costs),
            plan.years_to_sale,
        )
    ]
    if plan.appeal_on_refusal:
        appeal_costs = base_costs + plan.appeal_cost
        years = plan.years_to_sale + plan.extra_years_if_appeal
        pa = plan.p_appeal_success
        outcomes += [
            Outcome(
                "refused, appeal allowed",
                (1 - p1) * pa,
                appeal_costs,
                promoter_receipt_on_sale(site, terms, appeal_costs),
                years,
            ),
            Outcome("refused, appeal dismissed", (1 - p1) * (1 - pa), appeal_costs, 0.0, years),
        ]
    else:
        outcomes.append(Outcome("refused, no appeal", 1 - p1, base_costs, 0.0, plan.years_to_sale))
    return EconomicsResult(
        dwellings=site.dwellings,
        gross_land_value=site.gross_land_value(),
        existing_use_value=site.existing_use_value(),
        outcomes=outcomes,
        unpriced=site.unpriced(),
    )


def min_viable_acres(
    site: Site,
    terms: DealTerms,
    plan: PlanningScenario,
    target_expected_profit: float,
    lo: float = 0.25,
    hi: float = 50.0,
) -> float | None:
    """Smallest gross acreage whose expected profit meets the target (bisection)."""

    def ev(acres: float) -> float:
        return evaluate(replace(site, gross_acres=acres), terms, plan).expected_profit

    if ev(hi) < target_expected_profit:
        return None
    if ev(lo) >= target_expected_profit:
        return lo
    for _ in range(60):
        mid = (lo + hi) / 2
        if ev(mid) >= target_expected_profit:
            hi = mid
        else:
            lo = mid
    return math.ceil(hi * 100) / 100  # round up so the result still meets the target


def load_scenario(path: str | Path) -> tuple[Site, DealTerms, PlanningScenario]:
    data = tomllib.loads(Path(path).read_text())
    site = data["site"]
    if "s106_cil_per_dwelling" in site:  # older scenario files combined the two
        site["s106_per_dwelling"] = site.pop("s106_cil_per_dwelling")
    return (
        Site(**data["site"]),
        DealTerms(**data.get("terms", {})),
        PlanningScenario(**data.get("planning", {})),
    )
