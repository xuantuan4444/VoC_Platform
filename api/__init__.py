"""VoC Platform API package.

Exports the FastAPI application with all enterprise endpoints.
"""

from api.dashboard_api import app

__all__ = ["app"]
