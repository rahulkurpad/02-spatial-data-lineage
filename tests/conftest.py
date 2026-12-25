import random

import pytest

from spatial_lineage.generator import WorkflowConfig, generate_workflow, make_stream
from spatial_lineage.graph_store import GraphStore
from spatial_lineage.model import Principal
from spatial_lineage.sql_store import SqlStore

PRINCIPALS = [
    Principal.root(),
    Principal(0, frozenset()),
    Principal(1, frozenset({0})),
    Principal(2, frozenset({0, 1})),
    Principal(3, frozenset({2})),
]


def small_cfg(**kw):
    base = dict(n_versions=600, depth=8, fan_in=3, versions_per_asset=3, p_restricted=0.15, seed=3)
    base.update(kw)
    return WorkflowConfig(**base)


@pytest.fixture(scope="module")
def wf():
    return generate_workflow(small_cfg())


@pytest.fixture(scope="module")
def stores(wf):
    g, s = GraphStore(), SqlStore()
    g.ingest_many(wf.events)
    s.ingest_many(wf.events)
    return g, s


def sample_versions(store, k=25, seed=0):
    ids = sorted(store.version_ids())
    return random.Random(seed).sample(ids, min(k, len(ids)))


__all__ = ["PRINCIPALS", "small_cfg", "make_stream"]
