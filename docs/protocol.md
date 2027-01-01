# Protocol

## Control messages

Length-prefixed JSON over the TCP links between neighbours:

| Message | Purpose |
| --- | --- |
| `REGISTER` / `NEIGHBORS` | Ask the bootstrapper for neighbours |
| `HELLO`, `LEAVE` | Open a link, leave cleanly |
| `HEARTBEAT` / `HEARTBEAT_ACK` | Keep the link alive and measure RTT |
| `ANNOUNCE` | Server's flow announcement, with hop count, delay and path |
| `ACTIVATE` / `DEACTIVATE` | Join or leave a flow, sent toward the server |
| `PING` | Path test that follows the active routes and records the path |

A neighbour sends a heartbeat every 2 s and is dropped after 6 s of silence. Servers announce their flows every 5 s.

## Routes

Every hop adds one hop and half the link's RTT to an announcement, and each node picks the best upstream neighbour for each flow by hop count or by delay. Other neighbours that announced the same flow are kept as alternatives. A route table entry looks like this:

```text
S1/F1  origin=O7  metric=4 hops/16.9ms  dests=C21,O3  state=active  alternatives=O6
```

Routes stay inactive until a client asks for the flow. Its `ACTIVATE` travels hop by hop back to the server, and each node on the way adds the sender to the route's destinations.

## Video packets

Servers stream a flow only while it has destinations, at 20 frames per second, looping the file like a live channel. Each JPEG frame is split into UDP packets of at most 1400 bytes, so nothing relies on IP fragmentation. A small header carries the flow, frame number, slice index, send timestamp and TTL. Clients rebuild the frames, drop incomplete or late ones, and log frame rate, losses and delay.
