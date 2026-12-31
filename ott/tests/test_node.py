"""Tests for the node's links and local viewers, on localhost sockets."""
import socket
import threading
import time

import pytest

from messages import send_msg
from node import Node, Peer

KEY = ("S1", "F1")


def test_a_failed_hello_is_an_error_to_retry(monkeypatch):
    def broken(peer, msg):
        raise ConnectionResetError("reset by the neighbor")

    monkeypatch.setattr(Peer, "send", broken)
    node = Node("O2", 0)
    with socket.create_server(("127.0.0.1", 0)) as srv:
        assert node._try_connect(srv.getsockname()) == "reset by the neighbor"
    assert node.peers == []


@pytest.fixture
def viewer():
    """A node with one viewer open on S1/F1."""
    node = Node("C1", 0)
    ours, theirs = socket.socketpair()
    thread = threading.Thread(target=node._viewer, args=(theirs,), daemon=True)
    thread.start()
    send_msg(ours, {"type": "WATCH", "flow": "S1/F1"})
    deadline = time.monotonic() + 5
    while KEY not in node.router.want and time.monotonic() < deadline:
        time.sleep(0.01)
    assert KEY in node.router.want

    def close():
        ours.close()
        thread.join(5)
        assert not thread.is_alive()

    return node, close


def test_closing_the_viewer_stops_its_flow(viewer):
    node, close = viewer
    close()
    assert KEY not in node.router.want


def test_closing_the_viewer_keeps_a_flow_started_with_play(viewer):
    node, close = viewer
    node.play(*KEY)
    close()
    assert KEY in node.router.want
