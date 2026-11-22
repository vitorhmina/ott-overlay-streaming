"""Stage 4: video data plane (MJPEG over UDP along the overlay routes).

Each JPEG frame is split into UDP packets of at most MAX_PACKET bytes, so no packet
relies on IP fragmentation. Packet = HEADER + a slice of the frame:

  flow   16 bytes  "SERVER/FLOW", zero padded
  frame  uint32    frame number (counts up while the server streams)
  part   uint16    index of this slice
  parts  uint16    number of slices of the frame
  ts     double    server send time (s); all CORE nodes share the host clock
  ttl    uint8     decremented at each hop, dropped at 0 (guards against loops)

Intermediate nodes only forward packets; nodes that play the flow reassemble frames.
"""
import struct
import time

HEADER = struct.Struct("!16sIHHdB")
MAX_PACKET = 1400
MAX_SLICE = MAX_PACKET - HEADER.size
TTL = 32
FPS = 20                       # frame rate of every stream (as in the course's example code)
SOI, EOI = b"\xff\xd8", b"\xff\xd9"


def read_mjpeg(path):
    """Return the JPEG frames of an MJPEG file.

    Accepts raw concatenated JPEGs and the course's movie.Mjpeg format
    (each frame preceded by its length in 5 ASCII digits).
    """
    data = open(path, "rb").read()
    frames = []
    if data[:2] == SOI:
        pos = 0
        while (start := data.find(SOI, pos)) >= 0:
            end = data.find(EOI, start + 2)
            if end < 0:
                break
            frames.append(data[start:end + 2])
            pos = end + 2
    else:
        pos = 0
        while pos + 5 <= len(data):
            size = int(data[pos:pos + 5])
            frames.append(data[pos + 5:pos + 5 + size])
            pos += 5 + size
    if not frames:
        raise ValueError(f"no JPEG frames in {path}")
    return frames


def packets(name, frame_no, jpeg, ts=None):
    """Split one frame into data packets."""
    ts = time.time() if ts is None else ts
    parts = (len(jpeg) + MAX_SLICE - 1) // MAX_SLICE
    key = name.encode()[:16]
    for i in range(parts):
        yield HEADER.pack(key, frame_no, i, parts, ts, TTL) + jpeg[i * MAX_SLICE:(i + 1) * MAX_SLICE]


def parse(pkt):
    """Return (name, frame_no, part, parts, ts, ttl, payload); ValueError if malformed."""
    if len(pkt) <= HEADER.size:
        raise ValueError("packet too short")
    key, frame_no, part, parts, ts, ttl = HEADER.unpack_from(pkt)
    if not part < parts:
        raise ValueError("bad slice index")
    return key.rstrip(b"\0").decode(), frame_no, part, parts, ts, ttl, pkt[HEADER.size:]


def with_ttl(pkt, ttl):
    """Same packet with a new TTL (the header's last byte)."""
    return pkt[:HEADER.size - 1] + bytes([ttl]) + pkt[HEADER.size:]


class Reassembler:
    """Rebuilds frames from slices; drops incomplete and out-of-date frames."""

    def __init__(self, keep=8):
        self.keep = keep
        self.pending = {}          # frame_no -> {part: bytes}
        self.last = -1             # last frame delivered

    def add(self, frame_no, part, parts, payload):
        if frame_no + 1000 < self.last:          # numbering went far back: start over
            self.pending.clear()
            self.last = -1
        if frame_no <= self.last:
            return None
        slices = self.pending.setdefault(frame_no, {})
        slices[part] = payload
        if len(slices) < parts:
            if len(self.pending) > self.keep:
                del self.pending[min(self.pending)]
            return None
        jpeg = b"".join(slices[i] for i in range(parts))
        for n in [n for n in self.pending if n <= frame_no]:
            del self.pending[n]
        self.last = frame_no
        return jpeg
