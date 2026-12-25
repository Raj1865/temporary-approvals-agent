"""Draw LangGraph workflows with Graphviz."""

INK, QUIET, LINE, WASH, LATE = "#16233f", "#55627a", "#a9b4c6", "#eef2f8", "#c0272d"


def draw(graph, notes=None, people=()):
    """Return the workflow as a Graphviz graph. "notes" are step descriptions, "people" are manual steps."""
    notes, shown = notes or {}, graph.get_graph()
    lines = ["digraph {", 'rankdir=LR; bgcolor="transparent"; nodesep=0.25; ranksep=0.3; pad=0.05;',
             f'node [shape=box, style="rounded,filled", fillcolor="{WASH}", color="{LINE}", fontcolor="{INK}", fontname="sans-serif", '
             'fontsize=11, margin="0.12,0.08"];',
             f'edge [color="{LINE}", fontcolor="{QUIET}", fontname="sans-serif", fontsize=10, arrowsize=0.6];']
    order = [name for name in shown.nodes if name not in ("__start__", "__end__")]
    for name in order:
        label = name + (f"\\n{notes[name]}" if name in notes else "")
        look = f', color="{LATE}", penwidth=2, fillcolor="white"' if name in people else ""
        lines.append(f'"{name}" [label="{label}"{look}];')
    edges = [edge for edge in shown.edges if edge.source in order and edge.target in order]
    for edge in sorted(edges, key=lambda edge: (order.index(edge.source), order.index(edge.target))):
        says = f'label=" {edge.data} "' if edge.data else ""
        lines.append(f'"{edge.source}" -> "{edge.target}" [{says}];')
    return "\n".join([*lines, "}"])
