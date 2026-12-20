#!/bin/bash
# Start or stop the two devnets the live checks need.
#
#   scripts/devnets.sh start     # anvil on :8545, bitcoind regtest on :18443
#   scripts/devnets.sh stop
#   scripts/devnets.sh status
#
# This is the integration harness: the same script a person runs locally and the
# same one CI runs, so "it passed on my machine" and "it passed in CI" mean the
# same steps. Binaries are taken from PATH or from $CHAINLAB_BIN.
#
# Measured on the machine this was built on: anvil 33 MB, bitcoind 16 MB, both
# resident sets under 200 MB, regtest sync of 102 blocks in about 0.1 s. A
# GitHub-hosted ubuntu runner (2 cores, 7 GB) carries both comfortably. No
# Solana validator here: it needs a few GB and a large account index, so
# localnet stays a documented local target rather than a CI job.
set -u

BIN="${CHAINLAB_BIN:-}"
ANVIL="${BIN:+$BIN/}anvil"
BITCOIND="${BIN:+$BIN/}bitcoind"
BITCOIN_CLI="${BIN:+$BIN/}bitcoin-cli"
DATADIR="${CHAINLAB_BTCDIR:-/tmp/chainlab-regtest}"
RUNDIR="${CHAINLAB_RUNDIR:-/tmp/chainlab-devnet}"
RPC_USER="${CHAINLAB_BTC_USER:-dev}"
RPC_PASSWORD="${CHAINLAB_BTC_PASSWORD:-dev}"
mkdir -p "$RUNDIR" "$DATADIR"

start() {
  command -v "$ANVIL" >/dev/null 2>&1 || { echo "anvil not found (install Foundry or set CHAINLAB_BIN)"; return 1; }
  command -v "$BITCOIND" >/dev/null 2>&1 || { echo "bitcoind not found (set CHAINLAB_BIN)"; return 1; }
  if [ ! -f "$RUNDIR/anvil.pid" ] || ! kill -0 "$(cat "$RUNDIR/anvil.pid")" 2>/dev/null; then
    nohup "$ANVIL" --port 8545 --chain-id 31337 --silent > "$RUNDIR/anvil.log" 2>&1 &
    echo $! > "$RUNDIR/anvil.pid"
  fi
  if [ ! -f "$RUNDIR/bitcoind.pid" ] || ! kill -0 "$(cat "$RUNDIR/bitcoind.pid")" 2>/dev/null; then
    "$BITCOIND" -regtest -datadir="$DATADIR" -rpcuser="$RPC_USER" -rpcpassword="$RPC_PASSWORD" \
      -rpcport=18443 -txindex=1 -fallbackfee=0.0002 -daemon -listen=0 > "$RUNDIR/bitcoind.log" 2>&1
    sleep 1
  fi
  for _ in $(seq 1 40); do
    curl -s -m 1 -X POST -H 'Content-Type: application/json' \
      --data '{"jsonrpc":"2.0","id":1,"method":"eth_blockNumber","params":[]}' \
      http://127.0.0.1:8545 >/dev/null 2>&1 && break
    sleep 0.25
  done
  for _ in $(seq 1 40); do
    "$BITCOIN_CLI" -regtest -datadir="$DATADIR" -rpcuser="$RPC_USER" -rpcpassword="$RPC_PASSWORD" \
      -rpcport=18443 getblockcount >/dev/null 2>&1 && break
    sleep 0.25
  done
  status
}

stop() {
  if [ -f "$RUNDIR/anvil.pid" ]; then kill "$(cat "$RUNDIR/anvil.pid")" 2>/dev/null; rm -f "$RUNDIR/anvil.pid"; fi
  "$BITCOIN_CLI" -regtest -datadir="$DATADIR" -rpcuser="$RPC_USER" -rpcpassword="$RPC_PASSWORD" \
    -rpcport=18443 stop >/dev/null 2>&1 || true
  echo "stopped"
}

status() {
  echo "anvil:    $("$ANVIL" --version 2>/dev/null | head -1 || echo 'not installed')"
  echo "bitcoind: $("$BITCOIND" --version 2>/dev/null | head -1 || echo 'not installed')"
  curl -s -m 1 -X POST -H 'Content-Type: application/json' \
    --data '{"jsonrpc":"2.0","id":1,"method":"eth_blockNumber","params":[]}' \
    http://127.0.0.1:8545 2>/dev/null | head -c 120 || true
  echo
  "$BITCOIN_CLI" -regtest -datadir="$DATADIR" -rpcuser="$RPC_USER" -rpcpassword="$RPC_PASSWORD" \
    -rpcport=18443 getblockcount 2>/dev/null || echo "bitcoind: not answering"
}

case "${1:-start}" in
  start) start ;;
  stop) stop ;;
  status) status ;;
  *) echo "usage: $0 start|stop|status"; exit 2 ;;
esac
