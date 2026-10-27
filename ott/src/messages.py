"""Mensagens de controlo: JSON com prefixo de 4 bytes (tamanho)."""
import json
import struct

HEADER = struct.Struct("!I")


def send_msg(sock, msg):
    data = json.dumps(msg).encode()
    sock.sendall(HEADER.pack(len(data)) + data)


def _recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            return None  # o outro lado fechou
        buf += chunk
    return buf


def recv_msg(sock):
    """Devolve um dict, ou None se a ligação foi fechada."""
    head = _recv_exact(sock, HEADER.size)
    if head is None:
        return None
    (size,) = HEADER.unpack(head)
    data = _recv_exact(sock, size)
    return None if data is None else json.loads(data.decode())
