# Bitcoin Core, built from the official release tarball with a checksum check.
# No third-party image is trusted for the node binary: the tarball comes from
# bitcoincore.org and its SHA-256 is pinned below.
FROM debian:bookworm-slim

ARG BITCOIN_VERSION=28.1
ARG BITCOIN_SHA256=07f77afd326639145b9ba9562912b2ad2ccec47b8a305bd075b4f4cb127b7ed7

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl \
 && rm -rf /var/lib/apt/lists/*

RUN curl -fsSLO "https://bitcoincore.org/bin/bitcoin-core-${BITCOIN_VERSION}/bitcoin-${BITCOIN_VERSION}-x86_64-linux-gnu.tar.gz" \
 && echo "${BITCOIN_SHA256}  bitcoin-${BITCOIN_VERSION}-x86_64-linux-gnu.tar.gz" | sha256sum -c - \
 && tar -xzf "bitcoin-${BITCOIN_VERSION}-x86_64-linux-gnu.tar.gz" \
 && install -m 0755 "bitcoin-${BITCOIN_VERSION}/bin/bitcoind" /usr/local/bin/bitcoind \
 && install -m 0755 "bitcoin-${BITCOIN_VERSION}/bin/bitcoin-cli" /usr/local/bin/bitcoin-cli \
 && rm -rf bitcoin-*

# regtest by default: a development chain with no real value on it.
COPY docker/bitcoin.conf /etc/bitcoin/bitcoin.conf

EXPOSE 18443 18444
VOLUME ["/data"]
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=10 \
  CMD bitcoin-cli -datadir=/data -conf=/etc/bitcoin/bitcoin.conf -rpcwait getblockcount >/dev/null || exit 1

ENTRYPOINT ["bitcoind", "-datadir=/data", "-conf=/etc/bitcoin/bitcoin.conf", "-printtoconsole"]
