"""Local REST API and dashboard.

The API binds to 127.0.0.1 by default and serves a dashboard that talks to it.
Both are served from the standard library: no Node build step, no CDN, no
external font, so the page works on a machine with no internet at all.
"""

from chainlab.api.server import ApiApp, make_server, serve

__all__ = ["ApiApp", "make_server", "serve"]
