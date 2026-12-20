"""Exception types used across chainlab."""

from __future__ import annotations


class ChainlabError(Exception):
    """Base class for every error chainlab raises on purpose."""


class ConfigError(ChainlabError):
    """The configuration file or environment is unusable."""


class PolicyError(ChainlabError):
    """A request would break the self-hosted-only rule.

    Raised for hosted RPC providers, explorers and non-local endpoints that
    were not explicitly allowed. This is a refusal, not a transport failure.
    """


class TransportError(ChainlabError):
    """The node could not be reached, or answered with something unparseable."""


class RpcError(ChainlabError):
    """The node answered with a JSON-RPC error object."""

    def __init__(self, method: str, code: int | None, message: str, data: object = None):
        self.method = method
        self.code = code
        self.message = message
        self.data = data
        super().__init__(f"{method}: {message} (code {code})" if code is not None else f"{method}: {message}")


class ValidationError(ChainlabError):
    """An address, transaction or script failed validation."""


class SigningError(ChainlabError):
    """Signing was refused or impossible."""


class CapabilityError(ChainlabError):
    """The chain cannot do this, and the message says why."""
