"""Tests for one Router on its own: route choice, hysteresis, activation and failover.

The Router does no I/O, so each test feeds it messages and checks the actions it returns.
"""
import pytest

import routing
from routing import ROUTE_TIMEOUT, Router


def ann(seq, hops, delay, path, server="S1", flow="F1"):
    return {"type": "ANNOUNCE", "from": path[-1], "server": server, "flow": flow,
            "seq": seq, "metric": hops, "delay": delay, "path": path}


def router(node="O7", metric="hops"):
    logs = []
    r = Router(node, logs.append, metric)
    r.logs = logs
    return r


def sent(acts, kind):
    """Targets of the actions of one message type."""
    return [t for t, m, _ in acts if m["type"] == kind]


def route(r, server="S1", flow="F1"):
    return r.routes[(server, flow)]


# O7's two ways to S1 on the main topology: through O8 (3 hops) or through O6 (4 hops)
VIA_O8 = ["S1", "O10", "O8"]
VIA_O6 = ["S1", "O10", "O9", "O6"]


def test_hops_metric_picks_the_shortest_path():
    r = router()
    r.on_announce("O6", ann(1, 3, 15.0, VIA_O6), 5.0)
    r.on_announce("O8", ann(1, 2, 80.0, VIA_O8), 5.0)
    assert route(r).origin == "O8"


def test_delay_metric_picks_the_fastest_path():
    r = router(metric="delay")
    r.on_announce("O8", ann(1, 2, 80.0, VIA_O8), 5.0)
    r.on_announce("O6", ann(1, 3, 15.0, VIA_O6), 5.0)
    assert route(r).origin == "O6"


def test_other_offers_are_kept_as_alternatives():
    r = router()
    r.on_announce("O8", ann(1, 2, 10.0, VIA_O8), 5.0)
    r.on_announce("O6", ann(1, 3, 15.0, VIA_O6), 5.0)
    assert set(route(r).cands) == {"O8", "O6"}
    assert "alternatives=O6" in r.table()[0]


@pytest.mark.parametrize("metric", ["hops", "delay"])
def test_a_slightly_faster_path_does_not_move_the_route(metric):
    r = router(metric=metric)
    r.on_announce("O8", ann(1, 2, 15.0, VIA_O8), 5.0)           # 20 ms
    r.on_announce("O6", ann(1, 2, 12.0, ["S1", "O10", "O6"]), 5.0)   # 17 ms, not 20% better
    assert route(r).origin == "O8"


@pytest.mark.parametrize("metric", ["hops", "delay"])
def test_a_much_faster_path_moves_the_route(metric):
    r = router(metric=metric)
    r.on_announce("O8", ann(1, 2, 15.0, VIA_O8), 5.0)           # 20 ms
    r.on_announce("O6", ann(1, 2, 5.0, ["S1", "O10", "O6"]), 5.0)    # 10 ms
    assert route(r).origin == "O6"


def test_a_long_path_arriving_first_in_a_round_does_not_move_the_route():
    r = router()
    r.on_announce("O8", ann(1, 2, 10.0, VIA_O8), 5.0)
    r.on_announce("O6", ann(1, 3, 15.0, VIA_O6), 5.0)
    # next round, O8's first message comes over a longer path
    r.on_announce("O8", ann(2, 5, 30.0, ["S1", "O10", "O9", "O6", "O4", "O8"]), 5.0)
    assert route(r).origin == "O8"
    assert route(r).cands["O8"].hops == 3


def test_the_best_message_of_a_round_is_kept():
    r = router()
    r.on_announce("O8", ann(1, 2, 10.0, VIA_O8), 5.0)
    r.on_announce("O8", ann(1, 4, 20.0, ["S1", "O10", "O9", "O6", "O8"]), 5.0)
    assert route(r).cands["O8"].hops == 3


def test_older_announcements_are_ignored():
    r = router()
    r.on_announce("O8", ann(2, 2, 10.0, VIA_O8), 5.0)
    assert r.on_announce("O8", ann(1, 1, 1.0, ["S1", "O8"]), 5.0) == []
    assert route(r).cands["O8"].seq == 2


def test_announcements_that_went_through_this_node_are_dropped():
    r = router()
    assert r.on_announce("O8", ann(1, 3, 10.0, ["S1", "O10", "O7", "O8"]), 5.0) == []
    assert r.routes == {}


def test_a_server_ignores_announcements_of_its_own_flows():
    r = router("S1")
    r.add_source("F1")
    assert r.on_announce("O10", ann(1, 1, 5.0, ["S1", "O10"]), 5.0) == []
    assert route(r).cands == {}


def test_only_the_origins_path_is_passed_on_once_per_round():
    r = router()
    acts = r.on_announce("O8", ann(1, 2, 10.0, VIA_O8), 5.0)
    assert acts == [("*", {"type": "ANNOUNCE", "from": "O7", "server": "S1", "flow": "F1",
                           "seq": 1, "metric": 3, "delay": 15.0,
                           "path": VIA_O8 + ["O7"]}, "O8")]
    # a worse offer is kept but not passed on, and the same round is not passed on twice
    assert r.on_announce("O6", ann(1, 3, 15.0, VIA_O6), 5.0) == []
    assert r.on_announce("O8", ann(1, 2, 10.0, VIA_O8), 5.0) == []
    assert sent(r.on_announce("O8", ann(2, 2, 10.0, VIA_O8), 5.0), "ANNOUNCE") == ["*"]


def test_server_announces_each_flow_with_a_new_seq():
    r = router("S1")
    r.add_source("F1")
    r.add_source("F2")
    first = r.announce_sources()
    second = r.announce_sources()
    assert sorted(m["flow"] for _, m, _ in first) == ["F1", "F2"]
    assert all(m["metric"] == 0 and m["path"] == ["S1"] for _, m, _ in first)
    assert second[0][1]["seq"] == first[0][1]["seq"] + 1


def test_first_destination_activates_upstream_and_last_one_deactivates():
    r = router()
    r.on_announce("O8", ann(1, 2, 10.0, VIA_O8), 5.0)
    assert sent(r.on_activate("C21", "S1", "F1"), "ACTIVATE") == ["O8"]
    assert r.on_activate("O3", "S1", "F1") == []
    assert r.destinations("S1", "F1") == {"C21", "O3"}
    assert r.on_deactivate("C21", "S1", "F1") == []
    assert sent(r.on_deactivate("O3", "S1", "F1"), "DEACTIVATE") == ["O8"]
    assert r.destinations("S1", "F1") == set()


def test_activate_for_an_unknown_flow_is_ignored():
    r = router()
    assert r.on_activate("C21", "S1", "F1") == []
    assert "unknown flow" in r.logs[-1]


def test_the_server_is_the_end_of_the_activation():
    r = router("S1")
    r.add_source("F1")
    assert r.on_activate("O10", "S1", "F1") == []
    assert r.destinations("S1", "F1") == {"O10"}


def test_play_before_the_route_exists_activates_when_it_is_announced():
    r = router("C21")
    assert r.play("S1", "F1") == []
    acts = r.on_announce("O7", ann(1, 3, 15.0, VIA_O8 + ["O7"]), 5.0)
    assert sent(acts, "ACTIVATE") == ["O7"]
    assert r.playing("S1", "F1")
    assert sent(r.stop("S1", "F1"), "DEACTIVATE") == ["O7"]
    assert not r.playing("S1", "F1")


def test_losing_the_origin_moves_the_activation_to_the_alternative():
    r = router()
    r.on_announce("O8", ann(1, 2, 10.0, VIA_O8), 5.0)
    r.on_announce("O6", ann(1, 3, 15.0, VIA_O6), 5.0)
    r.on_activate("C21", "S1", "F1")
    acts = r.on_peer_lost("O8")
    assert route(r).origin == "O6"
    assert sent(acts, "ACTIVATE") == ["O6"]
    assert "origin O8 -> O6" in " ".join(r.logs)


def test_losing_the_only_origin_leaves_no_path():
    r = router()
    r.on_announce("O8", ann(1, 2, 10.0, VIA_O8), 5.0)
    r.on_activate("C21", "S1", "F1")
    assert sent(r.on_peer_lost("O8"), "ACTIVATE") == []
    assert route(r).origin is None
    assert "lost origin O8" in r.logs[-1]


def test_losing_the_last_destination_deactivates_upstream():
    r = router()
    r.on_announce("O8", ann(1, 2, 10.0, VIA_O8), 5.0)
    r.on_activate("C21", "S1", "F1")
    assert sent(r.on_peer_lost("C21"), "DEACTIVATE") == ["O8"]


def test_silent_candidates_expire(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(routing.time, "monotonic", lambda: clock[0])
    r = router()
    r.on_announce("O8", ann(1, 2, 10.0, VIA_O8), 5.0)
    r.on_announce("O6", ann(1, 3, 15.0, VIA_O6), 5.0)
    r.on_activate("C21", "S1", "F1")
    clock[0] += ROUTE_TIMEOUT - 5
    r.on_announce("O6", ann(2, 3, 15.0, VIA_O6), 5.0)     # O8 stopped announcing
    assert r.tick() == []
    clock[0] += 6
    assert sent(r.tick(), "ACTIVATE") == ["O6"]
    assert set(route(r).cands) == {"O6"}


def test_an_inactive_route_with_no_candidates_is_deleted(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(routing.time, "monotonic", lambda: clock[0])
    r = router()
    r.on_announce("O8", ann(1, 2, 10.0, VIA_O8), 5.0)
    clock[0] += ROUTE_TIMEOUT + 1
    r.tick()
    assert r.routes == {}


def test_refresh_resends_activate_for_active_routes_only():
    r = router()
    r.on_announce("O8", ann(1, 2, 10.0, VIA_O8), 5.0)
    r.on_announce("O8", ann(1, 2, 10.0, VIA_O8, flow="F2"), 5.0)
    r.on_activate("C21", "S1", "F1")
    acts = r.refresh_activations()
    assert [(t, m["flow"]) for t, m, _ in acts] == [("O8", "F1")]


def test_ping_follows_the_destinations_and_drops_duplicates_and_loops():
    r = router()
    r.on_announce("O8", ann(1, 2, 10.0, VIA_O8), 5.0)
    r.on_activate("C21", "S1", "F1")
    r.on_activate("O3", "S1", "F1")
    ping = {"type": "PING", "from": "O8", "server": "S1", "flow": "F1", "seq": 5,
            "ts": 0.0, "path": VIA_O8, "delay": 10.0}
    acts = r.on_ping("O8", ping, 5.0)
    assert [t for t, _, _ in acts] == ["C21", "O3"]
    assert acts[0][1]["path"] == VIA_O8 + ["O7"] and acts[0][1]["delay"] == 15.0
    assert r.on_ping("O8", ping, 5.0) == []
    assert r.on_ping("O8", dict(ping, seq=6, path=["S1", "O7", "O8"]), 5.0) == []


def test_server_pings_only_flows_with_destinations():
    r = router("S1")
    r.add_source("F1")
    r.add_source("F2")
    assert r.new_pings() == []
    r.on_activate("O10", "S1", "F1")
    acts = r.new_pings()
    assert [(t, m["flow"]) for t, m, _ in acts] == [("O10", "F1")]


def test_resolve_reads_server_and_flow():
    r = router()
    assert r.resolve("S2/F1") == ("S2", "F1")
    assert r.resolve(None) is None
    r.on_announce("O8", ann(1, 2, 10.0, VIA_O8), 5.0)
    assert r.resolve(None) == ("S1", "F1")
