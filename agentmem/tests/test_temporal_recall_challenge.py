"""
Community challenge regression tests for temporal recall (issue #60).

These probes attempt to break the three claims in the benchmark: present-time
recall excludes stale revisions, supersession survives adversarial wording, and
point-in-time reconstruction returns what was known before a correction.

The alias-identifier case was a real reproducible failure: a correction tagged
with ``isin``/``field`` instead of ``ticker``/``metric`` left the stale revision
live. The deterministic keyed supersession path now collapses adapter key
aliases before comparing facts.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from src.lians.memory_service import add_memory, get_knowledge_snapshot, recall_memories
from src.lians.schemas import MemoryAdd, RecallRequest

NS = "challenge-ns"
QUERY = "AAPL Apple revenue guidance"

T0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
T1 = datetime(2026, 4, 1, tzinfo=timezone.utc)
T2 = datetime(2026, 7, 1, tzinfo=timezone.utc)

META_TICKER = {"ticker": "AAPL", "metric": "revenue"}
META_ALIAS = {"isin": "US0378331005", "field": "revenue"}


async def _recall(db, agent, *, as_of=None, query=QUERY, k=10):
    return await recall_memories(
        db, NS, RecallRequest(agent_id=agent, query=query, k=k, as_of=as_of)
    )


def _ids(result):
    return {m.id for m in result.memories}


@pytest.mark.asyncio
async def test_present_recall_excludes_stale_after_correction(db):
    agent = "challenge-present"
    old = await add_memory(db, NS, MemoryAdd(
        agent_id=agent,
        content="AAPL Q1 revenue $90B",
        event_time=T0,
        metadata=META_TICKER,
    ))
    current = await add_memory(db, NS, MemoryAdd(
        agent_id=agent,
        content="AAPL Q2 revenue $95B",
        event_time=T1,
        metadata=META_TICKER,
    ))

    live = _ids(await _recall(db, agent))
    assert current.id in live
    assert old.id not in live


@pytest.mark.asyncio
async def test_alias_identifier_paraphrase_excludes_stale_from_present_recall(db):
    agent = "challenge-alias"
    old = await add_memory(db, NS, MemoryAdd(
        agent_id=agent,
        content="AAPL Q1 revenue $90B",
        event_time=T0,
        metadata=META_TICKER,
    ))
    current = await add_memory(db, NS, MemoryAdd(
        agent_id=agent,
        content="Apple's top line reached ninety-five billion dollars",
        event_time=T1,
        metadata=META_ALIAS,
    ))

    live = _ids(await _recall(db, agent))
    assert current.id in live
    assert old.id not in live, "stale revision survived a same-entity/same-metric correction"

    historical = _ids(await _recall(db, agent, as_of=T0 + timedelta(days=1)))
    assert old.id in historical
    assert current.id not in historical


@pytest.mark.asyncio
async def test_reworded_correction_same_entity_and_metric_supersedes(db):
    agent = "challenge-wording"
    old = await add_memory(db, NS, MemoryAdd(
        agent_id=agent,
        content="NVIDIA Q3 guidance stands at thirty-six billion",
        event_time=T0,
        metadata={"entity": "NVIDIA", "field": "guidance"},
    ))
    current = await add_memory(db, NS, MemoryAdd(
        agent_id=agent,
        content="Chipmaker lifts its Q3 outlook: revenue now seen near forty billion",
        event_time=T1,
        metadata={"ticker": "NVDA", "metric": "guidance"},
    ))

    live = _ids(await _recall(db, agent, query="NVDA guidance outlook"))
    assert current.id in live
    assert old.id not in live


@pytest.mark.asyncio
async def test_distinct_metric_is_not_superseded_by_alias_paraphrase(db):
    agent = "challenge-cross-metric"
    revenue = await add_memory(db, NS, MemoryAdd(
        agent_id=agent,
        content="AAPL Q1 revenue $90B",
        event_time=T0,
        metadata=META_TICKER,
    ))
    guidance = await add_memory(db, NS, MemoryAdd(
        agent_id=agent,
        content="Apple's outlook for the next quarter was raised",
        event_time=T1,
        metadata=META_ALIAS | {"field": "guidance"},
    ))

    live = _ids(await _recall(db, agent))
    assert revenue.id in live
    assert guidance.id in live


@pytest.mark.asyncio
async def test_point_in_time_reconstruction_via_recall_and_snapshot(db):
    agent = "challenge-pit"
    revisions = []
    for content, event_time in [
        ("AAPL Q1 revenue $90B", T0),
        ("AAPL Q2 revenue $95B", T1),
        ("AAPL Q3 revenue $100B", T2),
    ]:
        revisions.append(await add_memory(db, NS, MemoryAdd(
            agent_id=agent,
            content=content,
            event_time=event_time,
            metadata=META_TICKER,
        )))

    expected = [
        (T0 + timedelta(days=1), revisions[0].id),
        (T1 + timedelta(days=1), revisions[1].id),
        (T2 + timedelta(days=1), revisions[2].id),
    ]
    for as_of, expected_id in expected:
        recalled = _ids(await _recall(db, agent, as_of=as_of))
        snap = await get_knowledge_snapshot(db, NS, agent, as_of)
        snap_ids = {m.id for m in snap}
        assert recalled == {expected_id}
        assert snap_ids == {expected_id}

    present = _ids(await _recall(db, agent))
    assert present == {revisions[-1].id}


@pytest.mark.asyncio
async def test_out_of_order_alias_correction_keeps_history_reconstructable(db):
    agent = "challenge-late"
    newer = await add_memory(db, NS, MemoryAdd(
        agent_id=agent,
        content="AAPL Q2 revenue $95B",
        event_time=T1,
        metadata=META_ALIAS,
    ))
    older = await add_memory(db, NS, MemoryAdd(
        agent_id=agent,
        content="AAPL Q1 revenue $90B revised down",
        event_time=T0,
        metadata=META_TICKER,
    ))

    live = _ids(await _recall(db, agent))
    assert newer.id in live
    assert older.id not in live

    past = _ids(await _recall(db, agent, as_of=T0 + timedelta(days=1)))
    assert older.id in past
    assert newer.id not in past
