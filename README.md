# OTT overlay streaming

Over-the-top video delivery on an overlay network, emulated in [CORE](https://github.com/coreemu/core). Each overlay node is a Python process that connects to its neighbours over TCP. Servers flood route announcements through the overlay, clients activate only the paths they need, and the servers stream MJPEG video over UDP along those paths. A shared link carries each flow once, and nodes copy it where the paths split, so the active routes form a multicast tree.

Built for the Network Services Engineering course (MSc in Informatics Engineering, University of Minho, 2026/2027).

![Video player on a client playing S1/F1](docs/player.png)

## How it works

A node starts knowing only the bootstrapper, which reads the overlay config and replies with the node's neighbours. The node opens a TCP link to each of them and keeps it alive with heartbeats every 2 s, which also measure the RTT. A neighbour silent for 6 s is dropped, and links reconnect on their own.

Each server announces its flows every 5 s. Announcements are flooded through the overlay, and every hop adds one hop and half the link's RTT, so each node learns the best upstream neighbour for each flow by hop count or by delay (`--metric hops|delay`). Other neighbours that announced the same flow are kept as alternatives. Routes stay inactive until a client asks for the flow: its `ACTIVATE` travels hop by hop back to the server, and each node on the way adds the sender to the route's destinations. If the upstream neighbour leaves or stops announcing, the node switches to an alternative.

![One flow on part of the main topology: announcements flood out, activations come back, and the video follows the active routes](docs/routing.drawio.svg)

A route table entry looks like this:

```text
S1/F1  origin=O7  metric=4 hops/16.9ms  dests=C21,O3  state=active  alternatives=O6
```

Control messages are length-prefixed JSON over the TCP links:

| Message | Purpose |
| --- | --- |
| `REGISTER` / `NEIGHBORS` | Ask the bootstrapper for neighbours |
| `HELLO`, `LEAVE` | Open a link, leave cleanly |
| `HEARTBEAT` / `HEARTBEAT_ACK` | Keep the link alive and measure RTT |
| `ANNOUNCE` | Server's flow announcement, with hop count, delay and path |
| `ACTIVATE` / `DEACTIVATE` | Join or leave a flow, sent toward the server |
| `PING` | Path test that follows the active routes and records the path |

Video goes over UDP. Servers stream a flow only while it has destinations, at 20 frames per second, looping the file like a live channel. Each JPEG frame is split into packets of at most 1400 bytes, with a small header (flow, frame number, slice index, send timestamp, TTL), so nothing relies on IP fragmentation. Nodes forward each packet to the route's destinations, and clients rebuild the frames, drop incomplete or late ones, and log frame rate, losses and delay.

## Results

Measured in CORE on the main topology, in a run of about 4 minutes with three clients playing at 20 frames per second:

| Client | Flow | Path | Frames lost | Median delay |
| --- | --- | --- | --- | --- |
| C21 | S1/F1 | S1 > O10 > O8 > O7 > C21 | 0.1% | 36.6 ms |
| C19 | S1/F1 | S1 > O10 > O8 > O7 > O3 > O1 > C19 | 0.1% | 52.2 ms |
| C27 | S1/F2 | S1 > O10 > C27 | 0% | 19.1 ms |

- **Failover:** when O8 was killed during playback, O7 switched to O6 within the same second and C21 lost 3 frames. All the frames lost in the run came from O8 leaving and coming back.
- **One copy per link:** C21 and C19 play the same flow, and each link up to O7 carries it once. O7 makes the second copy, and nodes outside the active paths receive no video.
- **Delay metric:** with the O8–O7 link slowed from 5 to 80 ms, the hops metric stayed on it and C21's delay rose to about 112 ms. With the delay metric, O7 moved to O6 after 13 s and the delay settled at about 46 ms.

The same failover, recorded in CORE with `ott/tools/failover_gif.py`: C21 plays S1/F1, O8 is killed after 5 s, and O7 moves to O6 16 ms later. C21 lost 3 frames, and the longest gap in its video was 245 ms. This run used a sharper copy of the test video, made with `make_videos.py --scale 2 --quality 25`, which still fits in the 1 Mbit/s O10–O8 link when it is the only flow there.

![C21 keeps playing S1/F1 while O8 is killed and O7 switches to O6](docs/failover.gif)

The [report](docs/ESR-TP2-PL2-G26-Rel.pdf) (in Portuguese, [LaTeX source](docs/ESR-TP2-PL2-G26-Rel.tex)) describes the design and the tests in full.

## Topology

![CORE topology](docs/topologia.png)

`topologies/underlay_topology.xml` is the main topology, and `ott/config/underlay_topology_config.json` defines its overlay: two servers (S1 and S2, each with two flows), ten overlay nodes (O1–O10) and the clients. A smaller scenario is in `topologies/cenario1.xml` with `ott/config/cenario1.json`.

A config lists each overlay node's IP and neighbours, which node is the bootstrapper, the flows each server serves and the flows a client plays at startup:

```json
{
  "port": 5000,
  "bootstrapper": "S1",
  "nodes": {
    "S1": {"ip": "10.0.22.10", "serve": {"F1": "video_a.mjpeg", "F2": "video_b.mjpeg"}, "neighbors": ["O10"]},
    "C21": {"ip": "10.0.20.10", "play": ["S1/F1"], "neighbors": ["O7"]}
  }
}
```

Each CORE node finds out which overlay node it is by matching its own IPs against the config. The rate-limited links in the topology use a 100-packet queue, since CORE's default of 2 packets drops video and TCP traffic.

## Running it

### On one machine, without CORE

The nodes only need Python 3 (and Tk and Pillow for the video window), so the whole overlay also runs on one machine, on Linux, macOS or Windows:

```bash
cd ott/tools
python3 run_local.py                  # the main topology; or run_local.py cenario1
```

Every node of the config runs as its own process on 127.0.0.1, with its own ports, and the links are the same as in the CORE topology. Commands go to a node by its id, and the launcher can crash and restart nodes:

```text
O7 routes            route table on O7
C19 play S1/F1       start a second client on S1/F1
kill O8              crash O8 (O7 moves to O6); start O8 brings it back
delay O8 O7 80       add 80 ms each way to the O8–O7 link; 0 removes it
watch C21 S1/F1      open a window playing the flow on C21
logs on              show the PING and VIDEO lines
quit
```

The links have no delay of their own here, so `delay` adds it: each end holds back what it sends on the link, video and control messages alike, so the heartbeats measure the higher RTT. To see the delay metric, start with `run_local.py --metric delay` and run `delay O8 O7 80`. O7 moves to O6 after about 15 s and C21's delay drops from about 100 ms back to 15 ms. Removing the delay doesn't move it back, since both paths are then about as fast and the hysteresis keeps the route.

The logs are in `ott-local` in the system's temp folder, and `OTT_TMP=<that folder> python3 collect_results.py` summarises them.

### In CORE

It needs CORE on Ubuntu or WSL. Once per machine, install the rest (Python 3, Tk and Pillow for the video window) and check the environment:

```bash
cd ott
sudo bash setup.sh
```

Then open `topologies/underlay_topology.xml` in CORE, start the session, and from the host:

```bash
cd ott
sudo bash deploy.sh               # copy the code to /opt/ott and install the console commands
sudo /opt/ott/run_node.sh all     # start the bootstrapper, then every other node
```

`all` checks the underlay first (it turns off host firewall filtering between CORE nodes and restarts OSPF on routers where it failed to start), waits until every node reaches the bootstrapper, then starts the nodes. Open the node consoles after this; each one shows its node's live log, and all logs are in `/tmp/ott_<ID>.log`. For another topology, pass the config's name: `run_node.sh all cenario1`. Add `--metric delay` to route by delay instead of hops.

Useful console commands:

| Command | Effect |
| --- | --- |
| `routes` | Route table |
| `peers` | Neighbours and their RTT |
| `play S/F` · `stop S/F` | Join or leave a flow, e.g. `play S1/F1` |
| `watch S/F` | Open a window playing the flow (`--headless` prints the frame rate only) |
| `video` | Packets received and forwarded per flow |
| `probe F` | On a server, send a PING along the active routes |
| `logs on` · `logs off` | Show or hide the periodic PING and video statistics lines |
| `start` · `kill` · `kill clean` | Start the node, crash it, or leave cleanly |

#### Things to try

With C21 and C19 both playing S1/F1, `routes` on O7 shows `dests=C21,O3`: the flow arrives once and leaves twice. `video` on O2 shows nothing, since it is not on any active path. After `logs on`, `probe F1` on S1 makes C21 log `ARRIVED: S1>O10>O8>O7>C21`.

For failover, run `watch S1/F1` on C21 and `kill` on O8. O7 logs `route S1/F1: origin O8 -> O6` and the video carries on after at most a short pause. After `start` on O8, O7 moves back within about 10 s.

For the delay metric, restart with `run_node.sh all --metric delay` and slow the O8–O7 link:

```bash
S=$(ls -d /tmp/pycore.* | head -1)
sudo vcmd -c $S/n8 -- tc qdisc change dev eth1 root netem delay 80ms   # O7 moves to O6
sudo vcmd -c $S/n8 -- tc qdisc change dev eth1 root netem delay 5ms    # and back to O8
```

## Tests

```bash
pip install pytest
pytest
```

The routing code does no network I/O, so the tests drive it directly. `ott/tests/test_routing.py` checks one node: route choice by hops and by delay, hysteresis, stale and looping announcements, activation and failover. `ott/tests/test_overlay.py` connects one router per node of each config in memory and checks the whole overlay: every node gets a loop-free shortest path, an active flow crosses each link once, stopping a client prunes its branch, killing O8 moves C21 onto O6, and the delay metric leaves a slowed link. `ott/tests/test_node.py` checks, on localhost sockets, that a node keeps retrying a link that fails while it opens and that closing a viewer only stops the flow if nobody asked for it with `play`.

## Repository

```text
ott/src/ott.py           entry point: arguments and console commands
ott/src/node.py          TCP links, heartbeats, bootstrapper registration, video forwarding
ott/src/routing.py       announcements, activation, failover, PING
ott/src/video.py         MJPEG reading, splitting into UDP packets, frame rebuilding
ott/src/player.py        video viewer started by 'watch'
ott/src/bootstrap.py     reads the overlay config and answers REGISTER
ott/src/messages.py      wire format
ott/src/topo.py          maps a CORE node to its overlay id
ott/tests/               routing and node tests (pytest)
ott/config/              overlay configs
ott/media/               test videos (generated by ott/tools/make_videos.py)
ott/run_node.sh          node launcher and console commands
ott/tools/run_local.py   runs a whole overlay on one machine, without CORE
ott/tools/failover_gif.py  records a failover in CORE as a GIF
ott/setup.sh, deploy.sh  machine setup and deployment
topologies/              CORE topologies
docs/                    report (PDF and LaTeX source), routing diagram, failover GIF
```
