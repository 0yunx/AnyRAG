"""LangGraph adapter: wires the pure compression core into a session graph.

The graph owns sequencing only; every decision delegates to the deterministic
core (ledger / controller / compact / breaker). Networked collaborators sit
behind protocols so default tests stay network-free:

- TurnRetriever     retrieval whose results enter as tail-appended tool msgs
- AgentInvoker      the actual LLM call
- ContextCompressor LLM-driven L3 full compression (L3 port, this task)
- ArchiveStore      append-only archive persistence (Postgres in production)
- ArchiveSummarizer per-turn summary draft (LLM in production; heuristic here)
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Protocol, Sequence, TypedDict

from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    HumanMessage,
    RemoveMessage,
    SystemMessage,
    ToolMessage,
)
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from backend.agents.context.archive import build_entry
from backend.agents.context.breaker import BreakerConfig, CircuitBreaker
from backend.agents.context.compact import (
    CompactConfig,
    plan_degraded_truncation,
    plan_epoch_rollover,
    plan_l2a_trims,
    sufficient_gain,
)
from backend.agents.context.controller import route_after_budget
from backend.agents.context.ledger import TokenCounter, TokenLedger, count_tokens
from backend.agents.context.models import (
    ArchiveEntry,
    BreakerState,
    ChunkRef,
    CompactMarker,
    EvidenceItem,
    StateSnapshot,
    TranscriptBlock,
)

# ---------------------------------------------------------------------------
# Ports
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RetrievalOutcome:
    text: str
    evidence: tuple[EvidenceItem, ...]


class TurnRetriever(Protocol):
    async def retrieve(self, question: str) -> RetrievalOutcome: ...


class AgentInvoker(Protocol):
    async def invoke(self, messages: list[BaseMessage]) -> str: ...


class ContextCompressor(Protocol):
    async def compress_full(self, *, messages: list[BaseMessage], hint: str) -> str: ...


class ArchiveStore(Protocol):
    def latest(self, session_id: str) -> ArchiveEntry | None: ...

    def append(self, entry: ArchiveEntry) -> None: ...


@dataclass(frozen=True)
class ArchiveDraft:
    goal_delta: str | None = None
    completed: tuple[str, ...] = ()
    decisions: tuple[str, ...] = ()
    facts: tuple[str, ...] = ()
    open_questions: tuple[str, ...] = ()
    references: tuple[ChunkRef, ...] = ()


class ArchiveSummarizer(Protocol):
    async def summarize_turn(self, *, question: str, answer: str) -> ArchiveDraft: ...


class HeuristicArchiveSummarizer:
    """Network-free default: records the turn, semantic fields stay empty."""

    async def summarize_turn(self, *, question: str, answer: str) -> ArchiveDraft:
        return ArchiveDraft(completed=(f"answered: {question[:80]}",))


# ---------------------------------------------------------------------------
# Graph state
# ---------------------------------------------------------------------------


class ContextGraphState(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]
    session_id: str
    turn_index: int
    goal: str
    static_prefix: str
    snapshot: StateSnapshot
    evidence: list[EvidenceItem]
    blocks: list[TranscriptBlock]
    markers: list[CompactMarker]
    breaker: BreakerState
    retrieved_this_turn: bool
    failed_routes: list[str]
    route: str
    safe_state_notice: bool
    last_answer: str


@dataclass(frozen=True)
class GraphConfig:
    compact: CompactConfig
    breaker: BreakerConfig
    now: Callable[[], datetime]  # injected clock for deterministic tests


def _build_ledger(state: ContextGraphState, config: GraphConfig) -> TokenLedger:
    ledger = TokenLedger(config.compact.budget_tokens)
    ledger.record("static-prefix", bucket="static_prefix", content=state["static_prefix"])
    snapshot: StateSnapshot = state["snapshot"]
    ledger.record("snapshot", bucket="snapshot", content=snapshot.text, tokens=snapshot.token_count)
    for block in state["blocks"]:
        ledger.record(
            block.block_id, bucket="transcript", content=block.block_id, tokens=block.token_count
        )
    for item in state["evidence"]:
        ledger.record(
            item.evidence_id,
            bucket="evidence",
            content=item.evidence_id,
            tokens=item.token_count,
        )
    return ledger


def _rebuild_usage(state: ContextGraphState, config: GraphConfig) -> int:
    return _build_ledger(state, config).total()


def _message_text(message: BaseMessage) -> str:
    content = message.content
    return content if isinstance(content, str) else str(content)


def _last_question(messages: Sequence[BaseMessage]) -> str:
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            return _message_text(message)
    return ""


# ---------------------------------------------------------------------------
# Node factories
# ---------------------------------------------------------------------------


def _make_budget_check(config: GraphConfig):
    async def budget_check(state: ContextGraphState) -> dict:
        usage = _build_ledger(state, config).report()

        breaker = CircuitBreaker(config.breaker, state["breaker"])
        allowed = breaker.allow_compaction(config.now())
        decision = route_after_budget(
            usage=usage,
            breaker=breaker.state,
            compaction_allowed=allowed,
            attempted_routes=tuple(state["failed_routes"]),
        )
        if decision.route in ("ok", "advisory"):
            next_node = "agent" if state["retrieved_this_turn"] else "retrieve"
        else:
            next_node = {
                "l2a": "compact_l2a",
                "epoch_rollover": "epoch_rollover",
                "l3": "l3_compress",
                "degraded": "degraded",
            }[decision.route]
        return {"route": next_node, "breaker": breaker.state}

    return budget_check


def _make_retrieve(config: GraphConfig, retriever: TurnRetriever, counter: TokenCounter):
    async def retrieve(state: ContextGraphState) -> dict:
        question = _last_question(state["messages"])
        outcome = await retriever.retrieve(question)
        sid = state["session_id"]
        turn = state["turn_index"]
        call_id = f"{sid}-t{turn}-search"
        tool_call = {"name": "search_knowledge", "args": {"query": question}, "id": call_id}
        call_msg = AIMessage(content="", tool_calls=[tool_call], id=f"{sid}-t{turn}-toolcall")
        result_msg = ToolMessage(
            content=outcome.text, tool_call_id=call_id, id=f"{sid}-t{turn}-evidence"
        )
        return {
            "messages": [call_msg, result_msg],
            "evidence": list(state["evidence"]) + list(outcome.evidence),
            "retrieved_this_turn": True,
        }

    return retrieve


def _make_compact_l2a(config: GraphConfig):
    async def compact_l2a(state: ContextGraphState) -> dict:
        plan = plan_l2a_trims(evidence=state["evidence"], config=config.compact)
        breaker = CircuitBreaker(config.breaker, state["breaker"])
        now = config.now()
        failed = list(state["failed_routes"])
        failed.append("l2a")
        if plan.freed_tokens <= 0:
            breaker.record_failure("no_gain", now=now, turn=state["turn_index"], detail="l2a")
            return {"breaker": breaker.state, "failed_routes": failed}
        breaker.record_success()
        removed = set(plan.removed_evidence_ids)
        marker = CompactMarker(
            marker_id=f"{state['session_id']}-t{state['turn_index']}-l2a",
            layer="l2a",
            freed_tokens=plan.freed_tokens,
            removed_item_ids=plan.removed_evidence_ids,
            created_at=now,
        )
        return {
            "evidence": [e for e in state["evidence"] if e.evidence_id not in removed],
            "markers": list(state["markers"]) + [marker],
            "breaker": breaker.state,
            "failed_routes": failed,
        }

    return compact_l2a


def _make_epoch_rollover(config: GraphConfig, counter: TokenCounter):
    async def epoch_rollover(state: ContextGraphState) -> dict:
        now = config.now()
        current_total = _rebuild_usage(state, config)
        plan = plan_epoch_rollover(
            blocks=state["blocks"],
            evidence=state["evidence"],
            memories=(),
            current_total=current_total,
            config=config.compact,
            now=now,
        )
        removed_blocks = set(plan.removed_block_ids)
        removed_msg_ids = {
            mid
            for block in state["blocks"]
            if block.block_id in removed_blocks
            for mid in block.message_ids
        }
        turn = state["turn_index"]
        checkpoint_text = (
            f"[CONTEXT CHECKPOINT] turns up to {turn} archived; "
            "details available via search_archive."
        )
        checkpoint_tokens = counter(checkpoint_text)
        after = current_total - plan.freed_tokens + checkpoint_tokens

        breaker = CircuitBreaker(config.breaker, state["breaker"])
        failed = list(state["failed_routes"])
        failed.append("epoch_rollover")
        if not sufficient_gain(before=current_total, after=after, config=config.compact):
            breaker.record_failure("no_gain", now=now, turn=turn, detail="epoch_rollover")
            return {"breaker": breaker.state, "failed_routes": failed}
        breaker.record_success()
        checkpoint = SystemMessage(
            content=checkpoint_text, id=f"{state['session_id']}-t{turn}-checkpoint"
        )
        marker = CompactMarker(
            marker_id=f"{state['session_id']}-t{turn}-l2b",
            layer="l2b",
            freed_tokens=plan.freed_tokens,
            removed_item_ids=plan.removed_block_ids + plan.removed_evidence_ids,
            created_at=now,
        )
        removed_evidence = set(plan.removed_evidence_ids)
        return {
            "messages": [RemoveMessage(id=mid) for mid in sorted(removed_msg_ids)] + [checkpoint],
            "blocks": [b for b in state["blocks"] if b.block_id not in removed_blocks],
            "evidence": [
                e for e in state["evidence"] if e.evidence_id not in removed_evidence
            ],
            "markers": list(state["markers"]) + [marker],
            "breaker": breaker.state,
            "failed_routes": failed,
        }

    return epoch_rollover


def _make_l3_compress(config: GraphConfig, compressor: ContextCompressor, counter: TokenCounter):
    async def l3_compress(state: ContextGraphState) -> dict:
        now = config.now()
        turn = state["turn_index"]
        breaker = CircuitBreaker(config.breaker, state["breaker"])
        failed = list(state["failed_routes"])
        failed.append("l3")
        current_total = _rebuild_usage(state, config)
        hint = state["snapshot"].timeline_pointer
        try:
            summary = await compressor.compress_full(messages=list(state["messages"]), hint=hint)
        except Exception:
            breaker.record_failure("llm_error", now=now, turn=turn, detail="l3_compress")
            return {"breaker": breaker.state, "failed_routes": failed}
        if not summary.strip():
            breaker.record_failure("invalid_output", now=now, turn=turn, detail="empty summary")
            return {"breaker": breaker.state, "failed_routes": failed}

        ordered = sorted(state["blocks"], key=lambda block: block.turn_index)
        keep = ordered[-config.compact.degraded_recent_turns :]
        keep_ids = {block.block_id for block in keep}
        removed_msg_ids = {
            mid
            for block in state["blocks"]
            if block.block_id not in keep_ids
            for mid in block.message_ids
        }
        summary_tokens = counter(summary)
        after = (
            sum(b.token_count for b in keep)
            + summary_tokens
            + counter(state["static_prefix"])
            + state["snapshot"].token_count
        )
        if after > current_total * 0.5:
            breaker.record_failure("no_gain", now=now, turn=turn, detail="l3 below 50% cut")
            return {"breaker": breaker.state, "failed_routes": failed}
        breaker.record_success()
        checkpoint = SystemMessage(
            content=summary, id=f"{state['session_id']}-t{turn}-l3"
        )
        marker = CompactMarker(
            marker_id=f"{state['session_id']}-t{turn}-l3f",
            layer="l3_full",
            freed_tokens=current_total - after,
            removed_item_ids=tuple(sorted(removed_msg_ids)),
            created_at=now,
        )
        return {
            "messages": [RemoveMessage(id=mid) for mid in sorted(removed_msg_ids)] + [checkpoint],
            "blocks": [b for b in state["blocks"] if b.block_id in keep_ids],
            "evidence": [],
            "markers": list(state["markers"]) + [marker],
            "breaker": breaker.state,
            "failed_routes": failed,
        }

    return l3_compress


def _make_degraded(config: GraphConfig):
    async def degraded(state: ContextGraphState) -> dict:
        current_total = _rebuild_usage(state, config)
        plan = plan_degraded_truncation(
            blocks=state["blocks"],
            evidence=state["evidence"],
            current_total=current_total,
            config=config.compact,
        )
        removed_msg_ids = {
            mid
            for block in state["blocks"]
            if block.block_id in plan.removed_block_ids
            for mid in block.message_ids
        }
        messages: list[BaseMessage] = [RemoveMessage(id=mid) for mid in sorted(removed_msg_ids)]
        if plan.safe_state_notice:
            messages.append(
                SystemMessage(
                    content=(
                        "[SAFE STATE] context budget still exceeded after truncation; "
                        "answer briefly and suggest starting a new session."
                    ),
                    id=f"{state['session_id']}-t{state['turn_index']}-safestate",
                )
            )
        removed_evidence = set(plan.removed_evidence_ids)
        return {
            "messages": messages,
            "blocks": [b for b in state["blocks"] if b.block_id not in plan.removed_block_ids],
            "evidence": [
                e for e in state["evidence"] if e.evidence_id not in removed_evidence
            ],
            "safe_state_notice": plan.safe_state_notice,
        }

    return degraded


def _make_agent(config: GraphConfig, invoker: AgentInvoker, counter: TokenCounter):
    async def agent(state: ContextGraphState) -> dict:
        answer = await invoker.invoke(list(state["messages"]))
        sid = state["session_id"]
        turn = state["turn_index"]
        assistant_id = f"{sid}-t{turn}-assistant"
        assistant = AIMessage(content=answer, id=assistant_id)
        # The current question comes from the caller and may not follow the
        # graph's -t{turn}- id convention, so match it by identity.
        question = next(
            (m for m in reversed(state["messages"]) if isinstance(m, HumanMessage)),
            None,
        )
        turn_msg_ids: list[str] = []
        turn_texts: list[str] = []
        for message in state["messages"]:
            message_id = message.id
            if not (
                message is question
                or (message_id is not None and f"-t{turn}-" in message_id)
            ):
                continue
            if message_id is not None:
                turn_msg_ids.append(message_id)
            # ToolMessage payloads are accounted per item in the evidence
            # bucket; counting them here too would double the usage.
            if not isinstance(message, ToolMessage):
                turn_texts.append(_message_text(message))
        turn_ids = (*turn_msg_ids, assistant_id)
        block = TranscriptBlock(
            block_id=f"{sid}-t{turn}",
            turn_index=turn,
            token_count=counter("\n".join(turn_texts)) + counter(answer),
            message_ids=turn_ids,
            covered_by_archive=False,
            cited=False,
        )
        return {
            "messages": [assistant],
            "blocks": list(state["blocks"]) + [block],
            "last_answer": answer,
        }

    return agent


def _make_archive_writer(
    config: GraphConfig,
    store: ArchiveStore,
    summarizer: ArchiveSummarizer,
    counter: TokenCounter,
):
    async def archive_writer(state: ContextGraphState) -> dict:
        turn = state["turn_index"]
        question = _last_question(state["messages"])
        draft = await summarizer.summarize_turn(question=question, answer=state["last_answer"])
        prev = store.latest(state["session_id"])
        semantic_text = "\n".join(
            [*draft.completed, *draft.decisions, *draft.facts, *draft.open_questions]
        )
        entry = build_entry(
            session_id=state["session_id"],
            turn_start=turn,
            turn_end=turn,
            goal_delta=draft.goal_delta,
            completed=draft.completed,
            decisions=draft.decisions,
            facts=draft.facts,
            open_questions=draft.open_questions,
            references=draft.references,
            token_count=counter(semantic_text),
            prev=prev,
            now=config.now(),
        )
        store.append(entry)
        sid = state["session_id"]
        blocks = [
            TranscriptBlock(
                block_id=b.block_id,
                turn_index=b.turn_index,
                token_count=b.token_count,
                message_ids=b.message_ids,
                covered_by_archive=True if b.block_id == f"{sid}-t{turn}" else b.covered_by_archive,
                cited=b.cited,
                kind=b.kind,
            )
            for b in state["blocks"]
        ]
        return {
            "blocks": blocks,
            "turn_index": turn + 1,
            "retrieved_this_turn": False,
            "failed_routes": [],
        }

    return archive_writer


# ---------------------------------------------------------------------------
# Graph builder
# ---------------------------------------------------------------------------


def build_context_graph(
    *,
    retriever: TurnRetriever,
    invoker: AgentInvoker,
    compressor: ContextCompressor,
    archive_store: ArchiveStore,
    summarizer: ArchiveSummarizer | None = None,
    compact: CompactConfig | None = None,
    breaker: BreakerConfig | None = None,
    now: Callable[[], datetime] | None = None,
    counter: TokenCounter = count_tokens,
):
    """Compile the session graph. Routing: budget_check gates every turn."""
    config = GraphConfig(
        compact=compact or CompactConfig(),
        breaker=breaker or BreakerConfig(),
        now=now or datetime.now,
    )
    graph = StateGraph(ContextGraphState)
    graph.add_node("budget_check", _make_budget_check(config))
    graph.add_node("retrieve", _make_retrieve(config, retriever, counter))
    graph.add_node("compact_l2a", _make_compact_l2a(config))
    graph.add_node("epoch_rollover", _make_epoch_rollover(config, counter))
    graph.add_node("l3_compress", _make_l3_compress(config, compressor, counter))
    graph.add_node("degraded", _make_degraded(config))
    graph.add_node("agent", _make_agent(config, invoker, counter))
    graph.add_node("archive_writer", _make_archive_writer(
        config, archive_store, summarizer or HeuristicArchiveSummarizer(), counter
    ))

    graph.add_edge(START, "budget_check")
    graph.add_conditional_edges(
        "budget_check",
        lambda state: state["route"],
        {
            "retrieve": "retrieve",
            "agent": "agent",
            "compact_l2a": "compact_l2a",
            "epoch_rollover": "epoch_rollover",
            "l3_compress": "l3_compress",
            "degraded": "degraded",
        },
    )
    graph.add_edge("retrieve", "budget_check")
    graph.add_edge("compact_l2a", "budget_check")
    graph.add_edge("epoch_rollover", "budget_check")
    graph.add_edge("l3_compress", "budget_check")
    graph.add_edge("degraded", "agent")
    graph.add_edge("agent", "archive_writer")
    graph.add_edge("archive_writer", END)
    return graph.compile()
