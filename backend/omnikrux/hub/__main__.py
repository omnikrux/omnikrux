"""`python -m omnikrux.hub`: the hub, on its public port and its internal port."""

import os

from omnikrux.hub import INTERNAL_PORT, PUBLIC_PORT
from omnikrux.hub.main import create_app
from omnikrux.serve import serve

if __name__ == "__main__":
    public = int(os.environ.get("OMNIKRUX_PORT", PUBLIC_PORT))
    internal = int(os.environ.get("OMNIKRUX_INTERNAL_PORT", INTERNAL_PORT))
    serve(create_app(internal_port=internal), [public, internal])
