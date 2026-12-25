import json

from conftest import small_cfg

from spatial_lineage.generator import generate_workflow, make_stream, workflow_characteristics


def test_deterministic():
    a = generate_workflow(small_cfg(seed=5))
    b = generate_workflow(small_cfg(seed=5))
    assert json.dumps(a.events) == json.dumps(b.events)
    c = generate_workflow(small_cfg(seed=6))
    assert json.dumps(a.events) != json.dumps(c.events)


def test_size_and_depth_controls():
    small = generate_workflow(small_cfg(n_versions=300))
    big = generate_workflow(small_cfg(n_versions=1200))
    assert 0.8 * 300 <= len(small.events) <= 1.2 * 300
    assert 0.8 * 1200 <= len(big.events) <= 1.2 * 1200
    for d in (4, 8, 16):
        ch = workflow_characteristics(generate_workflow(small_cfg(n_versions=1500, depth=d)))
        assert ch["max_derivation_depth"] <= d - 1
        assert ch["max_derivation_depth"] >= d - 3


def test_branching_control():
    c1 = workflow_characteristics(generate_workflow(small_cfg(fan_in=1)))
    c4 = workflow_characteristics(generate_workflow(small_cfg(fan_in=6)))
    assert c1["mean_fan_in"] == 1.0
    assert c4["mean_fan_in"] > 2.5


def test_versions_control():
    one = generate_workflow(small_cfg(versions_per_asset=1))
    many = generate_workflow(small_cfg(versions_per_asset=6))
    assert one.stats["versions"] / one.stats["assets"] < 1.3
    assert many.stats["versions"] / many.stats["assets"] > 4


def test_overlap_control():
    lo = workflow_characteristics(generate_workflow(small_cfg(overlap=0.0)))
    hi = workflow_characteristics(generate_workflow(small_cfg(overlap=0.5)))
    assert hi["source_overlap_neighbors"] > lo["source_overlap_neighbors"]


def test_inputs_precede_outputs():
    wf = generate_workflow(small_cfg())
    seen = set()
    for e in wf.events:
        for v, *_ in e["in"]:
            assert v in seen
        seen.add(e["out"]["id"])


def test_fault_rates_and_json_serialisable():
    wf = generate_workflow(small_cfg(n_versions=2000))
    clean = make_stream(wf)
    assert len(clean) == len(wf.events)
    assert [a for a, _ in clean] == sorted(a for a, _ in clean)
    wf2 = generate_workflow(small_cfg(n_versions=2000, p_miss=0.2, p_dup=0.3, p_delay=0.5, p_partial=0.2))
    st = make_stream(wf2)
    delivered = {e["eid"] for _, e in st}
    assert 0.7 < len(delivered) / len(wf2.events) < 0.9
    assert len(st) > len(delivered) * 1.2
    assert any(arr > e["ts"] + 1 for arr, e in st)
    json.dumps([e for _, e in st[:50]])
