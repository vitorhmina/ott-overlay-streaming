# ESR - OTT overlay

Overlay network of nodes (servers `S*`, overlay nodes `O*`, clients `C*`) running on a CORE topology.
Stage 2: route building (ANNOUNCE / ACTIVATE / DEACTIVATE), metrics and failover.

## Requirements

- CORE (network emulator) with the topology loaded
- Python 3 on the machine running CORE
- `sudo` (the deploy writes to `/opt/ott` and `/usr/local/bin`)

## Layout

| File | Purpose |
|---|---|
| `src/ott.py` | Entry point: arguments and command prompt |
| `src/node.py` | TCP links, HELLO, heartbeat, bootstrap registration |
| `src/routing.py` | Route announcements, activation, failover |
| `src/bootstrap.py` | Reads the topology JSON and answers REGISTER |
| `src/messages.py` | Wire format (JSON with a 4-byte length prefix) |
| `config/underlay_topology_config.json` | Overlay topology (node IPs and neighbours) |
| `run_node.sh` | Launcher (see modes below) |
| `deploy.sh` | Copies the code to `/opt/ott` and installs the console commands |

## How to run

### 1. Start the topology in CORE

Open the topology and press **Start session**. Wait until all nodes are up.

### 2. Deploy

From the `ott` folder:

```bash
sudo bash deploy.sh
```

This checks the syntax, copies the code and `config/` to `/opt/ott`, and creates the
commands `routes`, `peers`, `nodes`, `hello`, `play`, `stop` in `/usr/local/bin`.
Run it again every time you change the code.
The printed `code version` must be the same on every node (`/opt/ott/run_node.sh --version`).

### 3. Run the nodes

`run_node.sh` has three modes.

**a) Manual (foreground, one node per console)**

```bash
# bootstrapper (reads the topology, serves the flows)
/opt/ott/run_node.sh --id S16 --config /opt/ott/config/underlay_topology_config.json --serve F1 --serve F2

# any other node
/opt/ott/run_node.sh --id O10 --bootstrap 10.0.22.10

# a client that asks for a flow as soon as the route is announced
/opt/ott/run_node.sh --id C21 --bootstrap 10.0.22.10 --play S16/F1
```

The node stays in that console and you type commands directly (`routes`, `peers`, ...).
Start S16 (the bootstrapper) first. The other nodes retry every 3 s.

**b) `auto` (background, inside a node console)**

```bash
/opt/ott/run_node.sh auto
```

Works out the node id from the hostname (`n10` -> `O10`, `n16` -> `S16`, `n21` -> `C21`)
and starts the node in the background. Log: `/tmp/ott_<ID>.log`.
Then use the console commands:

```bash
routes
peers
play S16/F1
stop S16/F1
nodes          # on S16 only
```

**c) `all` (experimental, from WSL/host)**

```bash
sudo /opt/ott/run_node.sh all [SESSION_DIR]    # default session: /tmp/pycore.1
```

Tries to run `auto` in every node through `vcmd`. Do not run it twice in the same session.
Known issue: on some setups the processes do not survive, so check with
`ls /tmp/ott_*.log` and `pgrep -af ott.py` inside a node. If it fails, use mode (b).

### Stopping

```bash
sudo pkill -f ott.py       # or stop the CORE session
```

## Options (`ott.py`)

| Option | Meaning |
|---|---|
| `--id ID` | Node name (`S16`, `O1`, `C21`, ...). Required |
| `--config FILE` | This node is the bootstrapper and reads the topology from FILE |
| `--bootstrap IP[:PORT]` | Bootstrapper address, to get the neighbours |
| `--connect IP[:PORT]` | Manual mode: neighbour to connect to (repeatable) |
| `--serve FLOW` | This node serves FLOW (repeatable) |
| `--play SERVER/FLOW` | Client: activate the flow when its route is announced (repeatable) |
| `--metric hops\|delay` | Route metric (default `hops`). Use the same on all nodes |
| `--port N` | TCP port (default 5000) |
| `--version` | Print the code version and exit |

## Commands

| Command | Effect |
|---|---|
| `routes` | Route table (origin, metric, destinations, state, alternatives) |
| `peers` | Connected neighbours, RTT, missing ones |
| `nodes` | Registered nodes (bootstrapper only) |
| `play S/F` | Activate a flow (e.g. `play S16/F1`) |
| `stop S/F` | Deactivate a flow |
| `hello` | Send HELLO to all neighbours |
| `quit` | Leave cleanly (foreground mode only) |

## Testing

1. **Route building:** start S16 and the overlay nodes; after ~10 s `routes` on a far node
   shows `S16/F1 origem=... estado=inativa` (announced, nobody asked for it yet).
2. **Activation:** on a client, `play S16/F1`. Every node on the path to S16 becomes `ativa`
   with `destinos=` pointing downstream.
3. **Failover:** with a flow active, quit a node on the path (or take a link down in CORE).
   The node downstream switches to an alternative (`origem X -> Y`) and the chain re-activates.
   Example: O7 reaches S16 via O8 or via O6 (O6 needs O9 if O8 is gone).
4. **Metric:** restart all nodes with `--metric delay` and set a delay on a link in CORE.
5. **Server down:** stop S16; routes expire after ~15 s.

## Notes and known issues

- Files must use LF line endings (`.gitattributes` enforces it). Otherwise: `bad interpreter: /bin/bash^M`.
  Fix with `sed -i 's/\r$//' run_node.sh deploy.sh src/*.py config/*.json`.
- The bootstrapper IP (`BOOT=10.0.22.10`) is hardcoded in `run_node.sh`.
- `auto` and `all` derive node ids from the CORE hostname numbering (`n16` = S16, `n26` = S26,
  `n1`..`n10` = O1..O10, others = clients). They assume this topology.
- The IP of each node in the JSON must be reachable from its neighbours. C27 (`10.0.24.2`) and
  C31 (`10.0.28.2`) are currently unreachable, and some nodes register from a different interface
  (warning `aviso do bootstrapper`).
- Only one flow route is used at a time per node (the best candidate); the others are kept as alternatives.
- Stages 3 and 4 (actual data transport) are not implemented yet.