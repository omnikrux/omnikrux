"""`python -m omnikrux.hub`: the hub, on its public port and its internal port.
`python -m omnikrux.hub reset-break-glass`: a new password and key for the break-glass admin.
`python -m omnikrux.hub compliance-off`: turns compliance mode off when nobody can sign in."""

import os
import sys

from omnikrux.hub import INTERNAL_PORT, PUBLIC_PORT
from omnikrux.hub.main import create_app
from omnikrux.serve import serve

if __name__ == "__main__" and sys.argv[1:] == ["reset-break-glass"]:
    from omnikrux.hub.people.reset import main

    sys.exit(main())
elif __name__ == "__main__" and sys.argv[1:] == ["compliance-off"]:
    from omnikrux.hub.people.reset import compliance_off, main

    sys.exit(main(ask=input, command=compliance_off))
elif __name__ == "__main__":
    public = int(os.environ.get("OMNIKRUX_PORT", PUBLIC_PORT))
    internal = int(os.environ.get("OMNIKRUX_INTERNAL_PORT", INTERNAL_PORT))
    serve(create_app(internal_port=internal), [public, internal])
