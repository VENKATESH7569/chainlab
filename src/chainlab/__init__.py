"""chainlab: self-hosted multi-chain interaction and analysis.

Every chain connection in this package points at a node you run yourself.
There is no explorer client, no hosted RPC provider and no paid service in
the dependency tree, because there is no dependency tree: the package uses
the Python standard library only.
"""

__version__ = "0.2.0"

from chainlab.chains import CHAIN_SPECS, ChainSpec, get_chain_spec

__all__ = ["CHAIN_SPECS", "ChainSpec", "get_chain_spec", "__version__"]
