"""Write the code for Proxmox end to end: the real scan of the fake server, then OpenTofu
scripted from the hand-made recording in `tests/infra/codify_proxmox/` (bpg/proxmox 0.124.0).
It proves the shaping of the code, the import ids, the provider block and that the token never
reaches code or disk; no real Proxmox answered it."""

import asyncio
import json
import re
from contextlib import asynccontextmanager
from pathlib import Path

from tests.infra.pve_estate import SECRET, TOKEN, TOKEN_SECRET, serve
from tests.infra.test_codify import FakeTofu, call, code_of, codify, stored, written
from tests.infra.test_proxmox_scan import pve_app

HERE = Path(__file__).parent / "codify_proxmox"
PROXMOX = {
    f"{tf}.{name}": body
    for tf, name, body in re.findall(
        r'(?ms)^resource "(\w+)" "(\w+)" \{\n(.*?)^\}\n', (HERE / "generated.tf").read_text()
    )
}
SCHEMA = json.loads((HERE / "schema.json").read_text())
CLOUD = {  # import id to what the provider reads for it
    "pve1/100": "proxmox_virtual_environment_vm.web",
    "pve1/101": "proxmox_virtual_environment_container.cache",
    "shopnet": "proxmox_sdn_vnet.shop_net",
    "shopnet/shop-10.0.0.0-24": "proxmox_sdn_subnet.shop_subnet",
    "pve1:vmbr0": "proxmox_network_linux_bridge.vmbr0",
    "web": "proxmox_virtual_environment_cluster_firewall_security_group.web",
    "vm/pve1/100": "proxmox_virtual_environment_firewall_rules.web_firewall",
    "cluster": "proxmox_virtual_environment_firewall_rules.cluster",
}


@asynccontextmanager
async def written_proxmox(tmp_path):
    """The scanned server, split, accepted and written as code."""
    async with serve(tmp_path) as pve, pve_app(tmp_path, pve) as it:
        tofu = FakeTofu(CLOUD, PROXMOX, SCHEMA)
        it.app.state.codify.make_run = tofu
        # least code leaves blocks out until a plan asks
        tofu.until["proxmox_virtual_environment_vm"] = {"cpu", "memory", "disk", "initialization"}
        tofu.until["proxmox_virtual_environment_cluster_firewall_security_group"] = {"rule"}
        await call(it, "POST", "/split", status=202)
        await asyncio.wait_for(it.app.state.splitter.task, 20)
        split = await call(it, "POST", "/split/accept", {"all": True})
        run = await codify(it, split["states"])
        (asked,) = await call(it, "GET", "/questions")
        assert (asked["name"], asked["label"]) == ("web", "initialization.user_account.password")
        await call(it, "POST", f"/questions/{asked['id']}", {"choice": "keep"})
        await written(it)
        yield it, tofu, await call(it, "GET", f"/codify/{run['id']}")


async def test_proxmox_code_imports_and_plans_nothing(tmp_path):
    async with written_proxmox(tmp_path) as (it, tofu, run):
        code = await code_of(it)
        questions = await call(it, "GET", "/questions")
        answers = json.dumps([run, questions, await call(it, "GET", "/overview")])
    imports = dict(re.findall(r'to = (\S+)\n  id = "([^"]+)"', "\n".join(tofu.applied)))
    assert set(imports.values()) == set(CLOUD), run
    assert 'provider "proxmox"' in code and '"bpg/proxmox"' in code
    for tf in {a.split(".")[0] for a in CLOUD.values()}:
        assert f'resource "{tf}"' in code, tf
    # the run got the token as the provider's variable, and it reached nothing else
    assert tofu.envs and all(env["PROXMOX_VE_API_TOKEN"] == TOKEN for env in tofu.envs)
    for secret in (TOKEN_SECRET, SECRET):
        assert secret not in code and secret not in answers
        assert secret.encode() not in stored(tmp_path / "app")
