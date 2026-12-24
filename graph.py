
from langgraph.graph import StateGraph
from state import PipelineState
from nodes.fetcher import fetch_node
from nodes.filter import filter_node
from nodes.dedup import dedup_node
from nodes.summarizer import summarize_node
from nodes.scorer import score_node
from nodes.reader import read_node
from nodes.grouper import group_node
from nodes.aggregator import aggregate_node


def _has_articles(state: PipelineState) -> str:
    """Nodo condicional: si no quedan artículos nuevos, termina el grafo."""
    if not state.get("filtered_articles"):
        return "end"
    return "summarize"


def build_graph() -> StateGraph:
    builder = StateGraph(PipelineState)

    builder.add_node("fetch", fetch_node)
    builder.add_node("filter", filter_node)
    builder.add_node("dedup", dedup_node)
    builder.add_node("summarize", summarize_node)
    builder.add_node("score", score_node)
    builder.add_node("read", read_node)
    builder.add_node("group", group_node)
    builder.add_node("aggregate", aggregate_node)

    builder.set_entry_point("fetch")
    builder.add_edge("fetch", "filter")
    builder.add_edge("filter", "dedup")

    builder.add_conditional_edges(
        "dedup",
        _has_articles,
        {
            "summarize": "summarize",
            "end": "__end__",
        },
    )

    builder.add_edge("summarize", "score")
    builder.add_edge("score", "read")
    builder.add_edge("read", "group")
    builder.add_edge("group", "aggregate")
    builder.add_edge("aggregate", "__end__")

    return builder.compile()
