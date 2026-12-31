"""Observed OTLP forest and direct-child interval coverage.

Neither uncovered wall-clock time nor longest span denotes CPU time or a
critical path. Sampling and unknown clock synchronization limit inference.
"""
from collections import defaultdict


def trace_tree(spans):
    """Group sanitized OTLP spans into a depth-first, cycle-safe forest."""
    groups = defaultdict(dict)
    for s in spans:
        groups[s["trace_id"]][s["span_id"]] = s

    nodes = []
    traces = []
    for trace_id, items in groups.items():
        flags = {sid: [] for sid in items}
        parents = {}
        roots = 0
        orphans = 0
        for sid, s in items.items():
            parent = s["parent_span_id"]
            if parent is None:
                roots += 1
            elif parent not in items:
                flags[sid].append("missing_parent")
                orphans += 1
                parent = None
            parents[sid] = parent
            if int(s["end_ns"]) < int(s["start_ns"]):
                flags[sid].append("inverted_interval")

        # Iterative path walks: each edge visited at most once. Detach every
        # link participating in a cycle, preserving all non-cycle descendants.
        visited = set()
        cycle_count = 0
        for sid in items:
            path = []
            position = {}
            current = sid
            while current is not None and current not in visited:
                if current in position:
                    cycle_count += 1
                    for member in path[position[current]:]:
                        parents[member] = None
                        flags[member].append("parent_cycle")
                    break
                position[current] = len(path)
                path.append(current)
                current = parents[current]
            visited.update(path)

        children = defaultdict(list)
        for sid, parent in parents.items():
            children[parent].append(sid)
        stack = [(sid, 0) for sid in reversed(children[None])]
        while stack:
            sid, depth = stack.pop()
            s = items[sid]
            local = flags[sid]
            start, end = int(s["start_ns"]), int(s["end_ns"])
            coverage = uncovered = None
            intervals = []
            for child in children[sid]:
                c = items[child]
                begin, finish = int(c["start_ns"]), int(c["end_ns"])
                if s["service"] is None or c["service"] is None or s["service"] != c["service"]:
                    local.append("child_clock_domain_unknown")
                if finish < begin or begin < start or finish > end:
                    local.append("child_interval_not_contained")
                intervals.append((begin, finish))
            if not set(local).intersection({"inverted_interval", "parent_cycle",
                                            "child_clock_domain_unknown",
                                            "child_interval_not_contained"}):
                total = 0
                cursor = start
                for begin, finish in sorted(intervals):
                    if finish > cursor:
                        total += finish - max(begin, cursor)
                        cursor = finish
                coverage = str(total)
                uncovered = str(end - start - total)

            nodes.append(dict(trace_id=trace_id, span_id=sid,
                              parent_span_id=s["parent_span_id"],
                              effective_parent_span_id=parents[sid],
                              depth=min(depth, 32),
                              coverage_ns=coverage, uncovered_ns=uncovered,
                              flags=list(dict.fromkeys(local + (
                                  ["depth_capped"] if depth > 32 else [])))))
            stack.extend((child, depth + 1) for child in reversed(children[sid]))

        valid = [s for s in items.values() if int(s["end_ns"]) >= int(s["start_ns"])]
        longest = max(valid, key=lambda s: int(s["end_ns"]) - int(s["start_ns"]),
                      default=None)
        window = (str(max(int(s["end_ns"]) for s in valid) -
                      min(int(s["start_ns"]) for s in valid))
                  if valid and len(valid) == len(items) else None)
        traces.append(dict(trace_id=trace_id, root_count=roots, orphan_count=orphans,
                           cycle_count=cycle_count, span_count=len(items),
                           longest_span_id=longest["span_id"] if longest else None,
                           observed_window_ns=window))
    return {"nodes": nodes, "traces": traces}
