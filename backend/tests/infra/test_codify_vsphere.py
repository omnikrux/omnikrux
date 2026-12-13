"""Write the code for VMware end to end: the real scan of the fake vCenter, then OpenTofu
scripted from the hand-made recording in `tests/infra/codify_vsphere/` (hashicorp/vsphere 2.18.0).
It proves the shaping of the code, the import ids, the provider block and that the password never
reaches code or disk; no real vCenter answered it."""

import asyncio
import json
import re
from contextlib import asynccontextmanager
from pathlib import Path

from tests.infra.test_codify import FakeTofu, call, code_of, codify, stored, written
from tests.infra.test_vsphere_scan import vc_app
from tests.infra.vc_estate import PASSWORD, USER, serve

HERE = Path(__file__).parent / "codify_vsphere"
VSPHERE = {
    f"{tf}.{name}": body
    for tf, name, body in re.findall(
        r'(?ms)^resource "(\w+)" "(\w+)" \{\n(.*?)^\}\n', (HERE / "generated.tf").read_text()
    )
}
SCHEMA = json.loads((HERE / "schema.json").read_text())
CLOUD = {  # import id (the inventory path) to what the provider reads for it
    "/Lab/vm/shop/web": "vsphere_virtual_machine.web",
    "/Lab/vm/shop/db": "vsphere_virtual_machine.db",
    "/Lab/network/shop-net": "vsphere_distributed_port_group.shop_net",
}
GUEST = "hunter2-guest-secret"


@asynccontextmanager
async def written_vsphere(tmp_path):
    """The scanned vCenter, split, accepted and written as code."""
    async with serve(tmp_path) as vc, vc_app(tmp_path, vc) as it:
        tofu = FakeTofu(CLOUD, VSPHERE, SCHEMA)
        it.app.state.codify.make_run = tofu
        # least code leaves blocks out until a plan asks
        tofu.until["vsphere_virtual_machine"] = {"disk", "network_interface"}
        await call(it, "POST", "/split", status=202)
        await asyncio.wait_for(it.app.state.splitter.task, 20)
        split = await call(it, "POST", "/split/accept", {"all": True})
        run = await codify(it, split["states"])
        for asked in await call(it, "GET", "/questions"):
            await call(it, "POST", f"/questions/{asked['id']}", {"choice": "keep"})
        await written(it)
        yield it, tofu, await call(it, "GET", f"/codify/{run['id']}")


async def test_vsphere_code_imports_and_plans_nothing(tmp_path):
    async with written_vsphere(tmp_path) as (it, tofu, run):
        code = await code_of(it)
        answers = json.dumps([run, await call(it, "GET", "/overview")])
    imports = dict(re.findall(r'to = (\S+)\n  id = "([^"]+)"', "\n".join(tofu.applied)))
    assert set(imports.values()) == set(CLOUD), run
    assert 'provider "vsphere" {\n}' in code and '"hashicorp/vsphere"' in code
    for tf in {a.split(".")[0] for a in CLOUD.values()}:
        assert f'resource "{tf}"' in code, tf
    # the run got the login as the provider's variables, and it reached nothing else
    assert tofu.envs
    for env in tofu.envs:
        assert env["VSPHERE_USER"] == USER and env["VSPHERE_PASSWORD"] == PASSWORD
        assert env["VSPHERE_SERVER"].startswith("127.0.0.1:")
    for secret in (PASSWORD, GUEST):
        assert secret not in code and secret not in answers
        assert secret.encode() not in stored(tmp_path / "app")
