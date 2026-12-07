"""azure debug reads (L2). Placeholder until its reader lands."""

from omnikrux.infra.providers.base import Unsupported


async def _none(*_args):
    raise Unsupported("Not read for this cloud yet.")


endpoint = history = health = access = canvas = _none
