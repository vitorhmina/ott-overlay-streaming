"""Wire format: 4-byte big-endian length prefix + UTF-8 JSON body.

TCP is a byte stream, so every message is framed with its length.
Every message is a dict with at least a "type" field.
"""
import json
import struct

HEADER = struct.Struct("!I")
MAX_MSG = 1 << 20  # 1 MiB sanity limit


def recv_exact(sock, n):
    """Read exactly n bytes or raise ConnectionError if the peer closes."""
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("peer closed connection")
        buf.extend(chunk)
    return bytes(buf)


def send_msg(sock, msg):
    data = json.dumps(msg).encode("utf-8")
    sock.sendall(HEADER.pack(len(data)) + data)


def recv_msg(sock):
    (length,) = HEADER.unpack(recv_exact(sock, HEADER.size))
    if length > MAX_MSG:
        raise ValueError(f"message too large: {length}")
    return json.loads(recv_exact(sock, length).decode("utf-8"))
