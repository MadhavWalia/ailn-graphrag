"""The web console (C06, LDR-0047): server-rendered pages over the same facade as ``/api/v1``.

Pages read ``app.state.rag`` in-process; actions are htmx requests carrying the CSRF token; live
work arrives as SSE fragments. Styles follow the DLS v7.23 at full size (DESIGN.md, LDR-0047).
"""

from .web import install

__all__ = ["install"]
