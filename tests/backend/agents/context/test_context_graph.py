"""Compiled graph turns: routing, compaction paths, archive chain. Network-free."""

import asyncio
from datetime import datetime

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from backend.agents.context.archive import verify_chain
from backend.agents.context.assembly import build_snapshot
from backend.agents.context.breaker import BreakerConfig
from backend.agents.context.compact import CompactConfig
from backend.agents.context.graph import (
    ArchiveDraft,
    RetrievalOutcome,
    build_context_graph,
)
from backend.agents.context.ledger import count_tokens
from backend.agents.context.models import (
    ArchiveEntry,
    BreakerState,
    EvidenceItem,
    TranscriptBlock,
)

NOW = datetime(2026, 8, 8, 12, 0, 0)


class FakeRetriever:
    def __init__(self, outcome: RetrievalOutcome) -> None:
        self._outcome = outcome
        self.calls = 0

    async def retrieve(self, question: str) -> RetrievalOutcome:
        self.calls += 1
        return self._outcome


class FakeInvoker:
    def __init__(self) -> None:
        self.calls = 0

    async def invoke(self, messages: list[BaseMessage]) -> str:
        self.calls += 1
        return "fake answer"


class FakeCompressor:
    def __init__(self, summary: str = "compact summary") -> None:
        self._summary = summary
        self.calls = 0

    async def compress_full(self, *, messages: list[BaseMessage], hint: str) -> str:
        self.calls += 1
        return self._summary


class MemoryArchiveStore:
    def __init__(self) -> None:
        self.entries: list[ArchiveEntry] = []

    def latest(self, session_id: str) -> ArchiveEntry | None:
        return self.entries[-1] if self.entries else None

    def append(self, entry: ArchiveEntry) -> None:
        self.entries.append(entry)


class FakeSummarizer:
    async def summarize_turn(self, *, question: str, answer: str) -> ArchiveDraft:
        return ArchiveDraft(completed=(f"q: {question[:20]}",))


def _block(turn: int, tokens: int, covered: bool = False) -> TranscriptBlock:
    return TranscriptBlock(
        block_id=f"s-t{turn}",
        turn_index=turn,
        token_count=tokens,
        message_ids=(f"m{turn}",),
        covered_by_archive=covered,
        cited=False,
    )


def _state(**overrides) -> dict:
    base = {
        "messages": [HumanMessage(content="what is rag?", id="s-t0-user")],
        "session_id": "s",
        "turn_index": 0,
        "goal": "learn rag",
        "static_prefix": "SYS",
        "snapshot": build_snapshot(goal="learn rag"),
        "evidence": [],
        "blocks": [],
        "markers": [],
        "breaker": BreakerState("closed", 0, None, 1800.0, None),
        "retrieved_this_turn": False,
        "failed_routes": [],
        "route": "",
        "safe_state_notice": False,
        "last_answer": "",
    }
    base.update(overrides)
    return base


def _graph(compact: CompactConfig, store: MemoryArchiveStore, **fakes):
    return build_context_graph(
        retriever=fakes.get("retriever") or FakeRetriever(RetrievalOutcome("evidence text", ())),
        invoker=fakes.get("invoker") or FakeInvoker(),
        compressor=fakes.get("compressor") or FakeCompressor(),
        archive_store=store,
        summarizer=FakeSummarizer(),
        compact=compact,
        breaker=BreakerConfig(),
        now=lambda: NOW,
    )


def test_happy_turn_appends_only_and_archives() -> None:
    store = MemoryArchiveStore()
    graph = _graph(CompactConfig(), store)
    final = asyncio.run(graph.ainvoke(_state()))
    assert final["last_answer"] == "fake answer"
    assert final["turn_index"] == 1
    assert len(final["blocks"]) == 1
    assert final["blocks"][0].covered_by_archive  # archive writer closed the loop
    assert len(store.entries) == 1 and store.entries[0].seq == 0
    # Retrieval rode the append-only stream as a tool message pair.
    assert any(isinstance(message, ToolMessage) for message in final["messages"])
    assert final["failed_routes"] == []


def test_l2a_trims_evidence_without_touching_transcript() -> None:
    store = MemoryArchiveStore()
    evidence = [
        EvidenceItem("e1", "c1", "doc", 30, 0.9, False, 0),
        EvidenceItem("e2", "c1", "doc", 30, 0.7, False, 1),  # duplicate chunk
        EvidenceItem("e3", "c2", "doc", 10, 0.1, False, 0),  # low value
    ]
    graph = _graph(CompactConfig(budget_tokens=100), store)
    final = asyncio.run(graph.ainvoke(_state(evidence=evidence)))
    assert [item.evidence_id for item in final["evidence"]] == ["e1"]
    assert any(marker.layer == "l2a" for marker in final["markers"])
    assert final["last_answer"] == "fake answer"


def test_open_breaker_degrades_but_still_answers() -> None:
    store = MemoryArchiveStore()
    evidence = [EvidenceItem("e1", "c1", "doc", 90, 0.95, True, 0)]
    open_breaker = BreakerState("open", 3, NOW, 3600.0, None)
    graph = _graph(CompactConfig(budget_tokens=100), store)
    final = asyncio.run(graph.ainvoke(_state(evidence=evidence, breaker=open_breaker)))
    assert final["last_answer"] == "fake answer"
    assert final["safe_state_notice"]  # still over budget after truncation
    assert not any(marker.layer == "l2a" for marker in final["markers"])


def test_failed_compactions_escalate_to_l3_and_reset_on_success() -> None:
    store = MemoryArchiveStore()
    # All four blocks sit inside the recent window, so nothing is removable
    # and both l2a and epoch_rollover record no_gain, escalating to l3.
    blocks = [
        _block(0, 150),
        _block(1, 150),
        _block(2, 50),
        _block(3, 50),
    ]
    messages = [
        HumanMessage(content="old q0", id="m0"),
        AIMessage(content="old a0", id="m1"),
        HumanMessage(content="old q1", id="m2"),
        AIMessage(content="old a1", id="m3"),
        HumanMessage(content="new question", id="s-t4-user"),
    ]
    compressor = FakeCompressor()
    config = CompactConfig(budget_tokens=460, recent_turns=4, degraded_recent_turns=2)
    graph = _graph(config, store, compressor=compressor)
    final = asyncio.run(
        graph.ainvoke(_state(messages=messages, blocks=blocks, turn_index=4))
    )
    assert compressor.calls == 1
    assert any(marker.layer == "l3_full" for marker in final["markers"])
    assert [block.block_id for block in final["blocks"]] == ["s-t2", "s-t3", "s-t4"]
    assert final["breaker"].status == "closed"
    assert final["breaker"].consecutive_failures == 0  # l3 success reset the counter
    assert not any(message.id in ("m0", "m1") for message in final["messages"])
    assert final["last_answer"] == "fake answer"


def test_two_turns_form_a_verifiable_archive_chain() -> None:
    store = MemoryArchiveStore()
    graph = _graph(CompactConfig(), store)
    first = asyncio.run(graph.ainvoke(_state()))
    second_input = {
        **first,
        "messages": [
            *first["messages"],
            HumanMessage(content="follow up?", id="s-t1-user"),
        ],
    }
    second = asyncio.run(graph.ainvoke(second_input))
    assert second["turn_index"] == 2
    assert [entry.seq for entry in store.entries] == [0, 1]
    assert verify_chain(store.entries)
def test_block_counts_evidence_once_and_captures_caller_question_id() -> None:
    store = MemoryArchiveStore()
    payload = "x" * 400  # 115 tokens by the fallback counter
    outcome = RetrievalOutcome(payload, (EvidenceItem("e1", "c1", "doc", 115, 0.9, False, 0),))
    graph = _graph(CompactConfig(), store, retriever=FakeRetriever(outcome))
    # The caller-supplied id does NOT follow the graph's -t{turn}- convention.
    final = asyncio.run(
        graph.ainvoke(_state(messages=[HumanMessage(content="q?", id="caller-1")]))
    )
    block = final["blocks"][0]
    assert "caller-1" in block.message_ids
    # The tool pair still rides along so rollover removes it atomically.
    assert "s-t0-evidence" in block.message_ids
    # The retrieval payload is accounted once, in the evidence bucket only.
    assert block.token_count < count_tokens(payload)
