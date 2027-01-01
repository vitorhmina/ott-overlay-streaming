# OTT overlay streaming

[![tests](https://github.com/vitorhmina/ott-overlay-streaming/actions/workflows/tests.yml/badge.svg)](https://github.com/vitorhmina/ott-overlay-streaming/actions/workflows/tests.yml)

Live video delivery over an overlay network, written in Python and tested in the [CORE](https://github.com/coreemu/core) network emulator. Nodes find their own routes, send each stream only once per link, and switch to another path when a node goes down.

![A client keeps playing while a node on its path is killed and the video moves to another path](docs/failover.gif)

*Node O8 is killed during playback. O7 switches to O6 and the client loses 3 frames.*

## Features

- **Multicast over unicast links:** a flow crosses each link once and is copied only where the paths split.
- **Automatic failover:** nodes keep alternative routes and switch when a neighbour goes silent or leaves.
- **Two route metrics:** hop count or measured delay.
- **On-demand paths:** video only flows towards clients that asked for it.
- **Runs without CORE:** one command starts the whole overlay on one machine.

## Quick start

It needs Python 3, plus Tk and Pillow for the video window.

```bash
git clone https://github.com/vitorhmina/ott-overlay-streaming.git
cd ott-overlay-streaming
python3 ott/tools/run_local.py
```

This starts the main topology on localhost. Then type:

```text
watch C21 S1/F1      open a window playing the flow on client C21
kill O8              crash a node on its path
O7 routes            see the new route on O7
quit
```

See [usage](docs/usage.md) for all the commands, the overlay config and how to run it in CORE.

## How it works

![Announcements flood out, activations come back, and the video follows the active routes](docs/routing.drawio.svg)

1. Each node asks a bootstrapper for its neighbours and opens TCP links to them.
2. Servers flood announcements of their flows, and every node learns its best upstream neighbour for each one.
3. A client's request travels back to the server and activates the route on each node along the way.
4. The server sends the video over UDP along the active routes.

The messages and the packet format are in [protocol](docs/protocol.md).

## Results

Measured in CORE over about 4 minutes, with three clients playing at 20 frames per second while O8 was killed and restarted:

| Client | Path | Frames lost | Median delay |
| --- | --- | --- | --- |
| C21 | S1 > O10 > O8 > O7 > C21 | 0.1% | 36.6 ms |
| C19 | S1 > O10 > O8 > O7 > O3 > O1 > C19 | 0.1% | 52.2 ms |
| C27 | S1 > O10 > C27 | 0% | 19.1 ms |

When the O8–O7 link was slowed from 5 to 80 ms, the delay metric moved the video to another path after 13 s and C21's delay settled at about 46 ms. With hop count it stayed at about 112 ms.

<details>
<summary>Main topology: two servers, ten overlay nodes and the clients</summary>

![CORE topology](docs/topologia.png)

</details>

## Project structure

```text
ott/src/       the node, routing, video and player
ott/config/    overlay configs
ott/tools/     one-machine launcher, test videos, GIF recorder
ott/tests/     tests (pip install pytest, then pytest)
topologies/    CORE topologies
docs/          usage, protocol and report
```

## About

Built for the Network Services Engineering course of the MSc in Informatics Engineering at the University of Minho. The full report is available in [English](docs/ESR-TP2-PL2-G26-Rel-EN.pdf) and [Portuguese](docs/ESR-TP2-PL2-G26-Rel.pdf).
