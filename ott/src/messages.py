"""Control messages: JSON preceded by a 4-byte length.

TCP is a byte stream, so the length tells the receiver where each message ends.
"""
import json
import struct

HEADER = struct.Struct("!I")


def send_msg(sock, msg):
    data = json.dumps(msg).encode()
    sock.sendall(HEADER.pack(len(data)) + data)


def recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None  # the other side closed
        buf += chunk
    return buf


def recv_msg(sock):
    """Return a dict, or None if the connection was closed."""
    head = recv_exact(sock, HEADER.size)
    if head is None:
        return None
    (size,) = HEADER.unpack(head)
    data = recv_exact(sock, size)
    return None if data is None else json.loads(data.decode())
