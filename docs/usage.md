# Usage

## On one machine

`run_local.py` runs every node of a config as its own process on 127.0.0.1, with its own ports and the same links as in the CORE topology. It works on Linux, macOS and Windows.

```bash
python3 ott/tools/run_local.py               # the main topology
python3 ott/tools/run_local.py cenario1      # the smaller one
```

Commands go to a node by its id, and the launcher can crash and restart nodes:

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

The logs are in `ott-local` in the system's temp folder, and `OTT_TMP=<that folder> python3 ott/tools/collect_results.py` summarises them.

## In CORE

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

### Console commands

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

![Video player on a client playing S1/F1](player.png)

### Things to try

With C21 and C19 both playing S1/F1, `routes` on O7 shows `dests=C21,O3`: the flow arrives once and leaves twice. `video` on O2 shows nothing, since it is not on any active path. After `logs on`, `probe F1` on S1 makes C21 log `ARRIVED: S1>O10>O8>O7>C21`.

For failover, run `watch S1/F1` on C21 and `kill` on O8. O7 logs `route S1/F1: origin O8 -> O6` and the video carries on after at most a short pause. After `start` on O8, O7 moves back within about 10 s.

For the delay metric, restart with `run_node.sh all --metric delay` and slow the O8–O7 link:

```bash
S=$(ls -d /tmp/pycore.* | head -1)
sudo vcmd -c $S/n8 -- tc qdisc change dev eth1 root netem delay 80ms   # O7 moves to O6
sudo vcmd -c $S/n8 -- tc qdisc change dev eth1 root netem delay 5ms    # and back to O8
```

## Overlay config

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
