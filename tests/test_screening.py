import json
from types import SimpleNamespace

from landpromo import economics as econ
from landpromo import screening as scr
from landpromo.constraints import ConstraintHit


def _inp(hits, ev_scenario=None):
    e = econ.evaluate(*econ.load_scenario(ev_scenario)) if ev_scenario else None
    return scr.ScreeningInput("Test", "residential", 3, 50.9, -1.5, hits, e,
                              sources_checked=["planning.data.gov.uk", "nutrient_catchments"])


def test_rules():
    fatal = ConstraintHit("x", "SSSI", "fatal")
    major = ConstraintHit("x", "Green Belt", "major")
    nearby_fatal = ConstraintHit("x", "SSSI", "moderate", within_buffer_only=True)
    assert scr.rules_rating(_inp([], "scenarios/residential-3ac.toml")).rating == "GREEN"
    assert scr.rules_rating(_inp([])).rating == "AMBER"  # no economics
    assert scr.rules_rating(_inp([nearby_fatal], "scenarios/residential-3ac.toml")).rating == "GREEN"
    assert scr.rules_rating(_inp([major])).rating == "AMBER"
    assert scr.rules_rating(_inp([fatal, major])).rating == "RED"
    # Plan v2 floor: positive but below the £50k target -> AMBER
    assert scr.rules_rating(_inp([], "scenarios/plan-v2-floor.toml")).rating == "AMBER"


def test_strict_schema_requires_all_fields():
    schema = scr._strict_schema(scr.Narrative)
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(scr.Narrative.model_fields)


def test_draft_narrative_parses_structured_output():
    payload = {
        "summary": ["a", "b", "c"], "key_risks": ["r"], "checks_before_outreach": ["c"],
        "questions_for_planning_consultant": ["q"], "suggested_next_action": "n",
        "agrees_with_rules_rating": True, "disagreement_reason": "",
    }
    captured = {}

    def create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(stop_reason="end_turn",
                               content=[SimpleNamespace(type="text", text=json.dumps(payload))])

    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    inp = _inp([], "scenarios/residential-3ac.toml")
    n = scr.draft_narrative(inp, scr.rules_rating(inp), client=client)
    assert n.summary == ["a", "b", "c"]
    assert captured["model"] == "claude-opus-5-5"
    md = scr.render_markdown(inp, scr.rules_rating(inp), n)
    assert "Desktop appraisal: Test" in md and "Expected (risk-weighted) profit" in md
    assert "Not checked by the screen" in md and "ransom strips" in md


def test_unchecked_sources_cap_at_amber():
    e = econ.evaluate(*econ.load_scenario("scenarios/residential-3ac.toml"))
    inp = scr.ScreeningInput("T", "residential", 3, 50.9, -1.5, [], e, sources_checked=[])
    r = scr.rules_rating(inp)
    assert r.rating == "AMBER" and "nutrient catchment" in r.reasons[-1]


def test_constraint_lines_group_repeats():
    hits = [ConstraintHit("listed-building", "Listed building", "moderate", f"No {i}") for i in range(5)]
    hits.append(ConstraintHit("x", "SSSI", "moderate", "Marsh", within_buffer_only=True))
    lines = scr._constraint_lines(hits)
    assert lines[0].startswith("- [moderate] Listed building × 5, e.g. No 0; No 1; No 2")
    assert lines[1] == "- [moderate] SSSI: Marsh (nearby, not on site)"


def test_nearby_and_unpriced_reasons():
    e = econ.evaluate(*econ.load_scenario("scenarios/residential-3ac.toml"))  # nutrient/BNG unpriced
    hits = [ConstraintHit("nutrient_catchments", "Nutrient", "major", "River Avon SAC"),
            ConstraintHit("site-of-special-scientific-interest", "SSSI", "moderate", "Marsh",
                          within_buffer_only=True)]
    inp = scr.ScreeningInput("T", "residential", 3, 50.9, -1.5, hits, e,
                             sources_checked=["planning.data.gov.uk", "nutrient_catchments"])
    r = scr.rules_rating(inp)
    text = " ".join(r.reasons)
    assert r.rating == "AMBER"
    assert "Near the site (not on it): SSSI" in text
    assert "Nutrient mitigation not priced (River Avon SAC)" in text
    assert "biodiversity net gain cost not included" in text
