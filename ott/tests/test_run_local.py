"""Tests for the one-machine launcher's config rewrite."""
import json
import pathlib

from run_local import linked, localise, node_args

MAIN = pathlib.Path(__file__).resolve().parent.parent / "config" / "underlay_topology_config.json"


def test_every_node_gets_its_own_ports_on_localhost():
    cfg = localise(json.loads(MAIN.read_text()), 6000)
    nodes = cfg["nodes"].values()
    assert {n["ip"] for n in nodes} == {"127.0.0.1"}
    used = [n["port"] + k for n in nodes for k in range(3)]     # control, video, viewers
    assert len(used) == len(set(used))


def test_nodes_find_the_bootstrapper_on_localhost():
    cfg = localise(json.loads(MAIN.read_text()), 6000)
    assert node_args(cfg, "overlay.json", "S1", "hops")[-6:-4] == ["--config", "overlay.json"]
    args = node_args(cfg, "overlay.json", "C21", "delay")
    assert args[:6] == ["--id", "C21", "--port", str(cfg["nodes"]["C21"]["port"]),
                        "--metric", "delay"]
    assert args[args.index("--bootstrap") + 1] == "127.0.0.1:6000"
    assert args[-2:] == ["--play", "S1/F1"]


def test_links_are_found_from_either_end():
    cfg = json.loads(MAIN.read_text())
    assert linked(cfg, "O8", "O7") and linked(cfg, "O7", "O8")
    assert not linked(cfg, "O8", "C21") and not linked(cfg, "O8", "X1")
