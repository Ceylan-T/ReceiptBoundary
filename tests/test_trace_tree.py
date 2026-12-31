"""Call forest coverage semantics: never infer CPU time or critical paths."""
import json
import unittest

from receiptboundary.otel import telemetry
from receiptboundary.trace_tree import trace_tree


def span(id, parent=None, start=0, end=10, trace="t", service="worker"):
    return dict(trace_id=trace, span_id=id, parent_span_id=parent,
                start_ns=str(start), end_ns=str(end), service=service)


class TreeTests(unittest.TestCase):
    def test_overlap_and_adjacency(self):
        spans = [span("b", "a", 2, 7), span("c", "a", 6, 8),
                 span("d", "a", 8, 9), span("a")]
        result = trace_tree(spans)
        nodes = result["nodes"]
        self.assertEqual([n["span_id"] for n in nodes], ["a", "b", "c", "d"])
        self.assertEqual(nodes[0]["coverage_ns"], "7")
        self.assertEqual(nodes[0]["uncovered_ns"], "3")
        self.assertEqual(nodes[1]["uncovered_ns"], "5")
        self.assertEqual(nodes[1]["depth"], 1)
        self.assertEqual(result["traces"][0]["longest_span_id"], "a")

    def test_forest_ambiguity(self):
        r = trace_tree([span("a", "missing"), span("b"), span("a", trace="other")])
        self.assertEqual([n["depth"] for n in r["nodes"]], [0, 0, 0])
        self.assertEqual(r["nodes"][0]["flags"], ["missing_parent"])
        self.assertEqual(r["traces"][0]["root_count"], 1)
        self.assertEqual(r["traces"][0]["orphan_count"], 1)
        self.assertEqual(r["traces"][1]["orphan_count"], 0)

    def test_parent_cycle(self):
        r = trace_tree([span("c", "b"), span("a", "b"), span("b", "a")])
        self.assertEqual([n["span_id"] for n in r["nodes"]], ["a", "b", "c"])
        self.assertEqual(r["traces"][0]["cycle_count"], 1)
        self.assertIsNone(r["nodes"][0]["effective_parent_span_id"])
        self.assertIsNone(r["nodes"][1]["uncovered_ns"])
        self.assertEqual(r["nodes"][2]["depth"], 1)

    def test_invalid_intervals(self):
        for child, flag in [
            (span("b", "a", 2, 11), "child_interval_not_contained"),
            (span("b", "a", 4, 3), "child_interval_not_contained"),
            (span("b", "a", service="elsewhere"), "child_clock_domain_unknown"),
            (span("b", "a", service=None), "child_clock_domain_unknown"),
        ]:
            with self.subTest(flag=flag):
                root = trace_tree([span("a"), child])["nodes"][0]
                self.assertIn(flag, root["flags"])
                self.assertIsNone(root["coverage_ns"])
                self.assertIsNone(root["uncovered_ns"])
        r = trace_tree([span("a", start=4, end=2)])
        self.assertEqual(r["nodes"][0]["flags"], ["inverted_interval"])
        self.assertIsNone(r["traces"][0]["longest_span_id"])
        self.assertIsNone(r["traces"][0]["observed_window_ns"])

    def test_deep_chain(self):
        r = trace_tree([span(str(i), str(i-1) if i else None)
                        for i in range(1500)])
        self.assertEqual(len(r["nodes"]), 1500)
        self.assertEqual(r["nodes"][-1]["depth"], 32)
        self.assertEqual(r["nodes"][-1]["flags"], ["depth_capped"])

    def test_empty(self):
        r = telemetry(b'{"resourceSpans":[]}', [])
        self.assertEqual(r["tree"], {"nodes": [], "traces": []})

    def test_adapter_integration(self):
        trace = "a" * 32
        parent = "b" * 16
        child = "c" * 16
        raw = dict(resourceSpans=[dict(
            resource=dict(attributes=[dict(key="service.name", value=dict(stringValue="service"))]),
            scopeSpans=[dict(spans=[
                dict(traceId=trace, spanId=child, parentSpanId=parent,
                     startTimeUnixNano="2", endTimeUnixNano="5"),
                dict(traceId=trace, spanId=parent,
                     startTimeUnixNano="0", endTimeUnixNano="10")])])])
        r = telemetry(json.dumps(raw).encode(), [])
        self.assertEqual(r["tree"]["nodes"][0]["uncovered_ns"], "7")
        self.assertEqual(r["tree"]["nodes"][1]["effective_parent_span_id"], parent)
        self.assertEqual(r["summary"]["unmapped"], 2)
