"""Legacy WITSML client connection-test request contract.

The legacy client router depends on models absent from this deployment and is
not restored or registered here. This contract does not implement a server.
"""

from typing import Optional

from pydantic import BaseModel, Field


class WitsmlTestRequest(BaseModel):
    server_url: str
    username: Optional[str] = None
    password: Optional[str] = Field(default=None, repr=False)
    witsml_version: str = '1.4.1.1'
