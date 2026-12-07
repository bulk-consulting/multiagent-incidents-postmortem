"""NEGATIVE CONTROLS of the lab's tests: observers that deliberately break what the real ones must preserve. The equivalence
tests must fail with each of them; if one passed, the tests could not tell a harmful wrapper from a harmless one.

    alter_arg        the Triage agent receives its message with one extra word
    alter_return     the Triage result comes back with an extra symptom
    swallow_exc      a Research failure is swallowed and an empty result returned
    wrong_exc_type   a Research failure is raised again as another exception
    extra_call       the Diagnosis agent is called twice (the second result is the one returned)
    capture_raise    NOT a divergence: every capture step raises; the agents must not notice (the tests must still pass)
    swap_evidence    NOT a divergence either, the opposite problem: the agents are untouched but the OBSERVATIONS are wrong. The
                     retrieved evidence of two Research executions and the base context of two Diagnosis executions are swapped
                     in the export. The runner's rows stay identical; only the check that associates each record with what the
                     fake server really received can see it, and it must.
    swap_passages    the same kind: the contents of two passages of the SAME finding id are swapped in the export (ids intact)
    drop_context     the same kind: the base context of one Reporting execution is dropped from the export
"""
import functools

import e7_observe

DIVERGENCES = ("alter_arg", "alter_return", "swallow_exc", "wrong_exc_type", "extra_call")


def _replace(owner, name, make):
    original = getattr(owner, name)
    setattr(owner, name, functools.wraps(original)(make(original)))


def install(recorder, fault):
    import agents.diagnosis.agent as diagnosis_agent
    import agents.orchestration.graph as graph
    import agents.reporting.node as reporting_node
    import agents.triage.node as triage_node

    if fault == "capture_raise":
        e7_observe.install_observers(recorder)

        def boom(*args, **kwargs):
            raise RuntimeError("injected capture failure")

        for agent in list(e7_observe.PROJECTORS):
            e7_observe.PROJECTORS[agent] = boom
        recorder.begin_invoke = boom
        recorder.end_error = boom
        return
    if fault in ("swap_passages", "drop_context"):
        e7_observe.install_observers(recorder)
        real = recorder.to_json

        def corrupted(extra=None, **kwargs):
            data = real(extra, **kwargs)
            executions = [x for e in data["episodes"] for x in e["executions"]]
            if fault == "drop_context":
                next(x for x in executions if x["agent"] == "reporting" and x.get("base_context"))["base_context"] = None
                return data
            by_id = {}
            for x in executions:
                for f in x.get("retrieved") or []:
                    by_id.setdefault(f["id"], []).extend(f["passages"])
            pair = next(([a, b] for ps in by_id.values() for a in ps for b in ps if a["content"] != b["content"]), None)
            if pair is None:
                raise RuntimeError("swap_passages: no finding id with two different passages to swap")
            pair[0]["content"], pair[1]["content"] = pair[1]["content"], pair[0]["content"]
            return data

        recorder.to_json = corrupted
        return
    if fault == "swap_evidence":
        e7_observe.install_observers(recorder)
        real_to_json = recorder.to_json

        def swapped(extra=None, **kwargs):
            data = real_to_json(extra, **kwargs)
            for agent, key in (("research", "retrieved"), ("diagnosis", "base_context")):
                found = [x for e in data["episodes"] for x in e["executions"] if x["agent"] == agent and x.get(key)]
                if len(found) >= 2:
                    found[0][key], found[1][key] = found[1][key], found[0][key]
            return data

        recorder.to_json = swapped
        return
    if fault not in DIVERGENCES:
        raise ValueError(f"unknown fault {fault!r}")
    sites = {"triage": (triage_node, "run_agent"), "research": (graph, "run_research"),
             "diagnosis": (diagnosis_agent, "run_agent"), "reporting": (reporting_node, "run_reporting_agent")}
    broken = {"alter_arg": "triage", "alter_return": "triage", "swallow_exc": "research", "wrong_exc_type": "research",
              "extra_call": "diagnosis"}[fault]
    for agent, (owner, name) in sites.items():
        if agent != broken:
            e7_observe.observe(owner, name, agent, recorder)
    owner, name = sites[broken]

    def alter_arg(original):
        return lambda message, *a, **k: original(message + " (observed)", *a, **k)

    def alter_return(original):
        def call(*a, **k):
            result = original(*a, **k)
            return result.model_copy(update={"symptoms": list(result.symptoms) + ["injected"]})
        return call

    def swallow_exc(original):
        def call(*a, **k):
            try:
                return original(*a, **k)
            except Exception:  # noqa: BLE001
                return {"findings": [], "seen_ids": []}
        return call

    def wrong_exc_type(original):
        def call(*a, **k):
            try:
                return original(*a, **k)
            except Exception:  # noqa: BLE001
                raise RuntimeError("wrapped") from None
        return call

    def extra_call(original):
        def call(*a, **k):
            original(*a, **k)
            return original(*a, **k)
        return call

    _replace(owner, name, {"alter_arg": alter_arg, "alter_return": alter_return, "swallow_exc": swallow_exc,
                           "wrong_exc_type": wrong_exc_type, "extra_call": extra_call}[fault])
    build_graph = graph.build_graph
    graph.build_graph = lambda *a, **k: e7_observe.RecordingGraph(build_graph(*a, **k), recorder)
