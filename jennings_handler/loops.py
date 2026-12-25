"""Natural loops of a flow graph rooted at node -1."""

import networkx as nx


def back_edges(graph):
    """An edge to an ancestor in the dominator tree closes a natural loop."""
    parents = nx.immediate_dominators(graph, -1)
    tree = nx.DiGraph()
    tree.add_node(-1)
    tree.add_edges_from((p, n) for n, p in parents.items() if n != p)
    path = set()
    for _, node, label in nx.dfs_labeled_edges(tree, -1):
        if label == "forward":
            path.add(node)
            for head in graph[node]:
                if head in path:
                    yield node, head
        elif label == "reverse":
            path.remove(node)


def loop_body(flow, tail, head):
    """Follow predecessors of a back edge up to its dominating header."""
    body, todo = {head}, [tail]
    while todo:
        pc = todo.pop()
        if pc not in body:
            body.add(pc)
            todo.extend(flow.pred[pc])
    return body
