"""Write the code for DigitalOcean end to end: the real scan of the fake API, then OpenTofu
scripted from the hand-made recording in `tests/infra/codify_digitalocean/`
(digitalocean/digitalocean 2.109.0). It proves the shaping of the code, the import ids, the
provider block and that the token never reaches code or disk; no real account answered it."""

import asyncio
import json
import re
from contextlib import asynccontextmanager
from pathlib import Path

from omnikrux.infra.codegen.imported import parse
from omnikrux.infra.engine.runs import DO_WRITE, _token_refusal
from omnikrux.infra.engine.tofu import TofuFailed
from tests.fakecloud import DO_TOKEN
from tests.infra.digitalocean_estate import CERT, DB, FW, K8S, LB, SECRET, VPC, estate
from tests.infra.test_codify import FakeTofu, call, code_of, codify, stored, written
from tests.infra.test_digitalocean_scan import digitalocean_app

HERE = Path(__file__).parent / "codify_digitalocean"
RECORDING = {
    f"{tf}.{name}": body
    for tf, name, body in re.findall(
        r'(?ms)^resource "(\w+)" "(\w+)" \{\n(.*?)^\}\n', (HERE / "generated.tf").read_text()
    )
}
SCHEMA = json.loads((HERE / "schema.json").read_text())
CLOUD = {  # import id to what the provider reads for it
    "11": "digitalocean_droplet.web_1",
    "vol-21": "digitalocean_volume.web_data",
    "vol-22": "digitalocean_volume.leftover",
    VPC: "digitalocean_vpc.shop_net",
    FW: "digitalocean_firewall.web_fw",
    DB: "digitalocean_database_cluster.shop_db",
    "shop.example": "digitalocean_domain.shop_example",
    "shop.example,2": "digitalocean_record.a_www",
    LB: "digitalocean_loadbalancer.shop_lb",
    "shop-cert": "digitalocean_certificate.shop_cert",
    K8S: "digitalocean_kubernetes_cluster.shop_k8s",
    "71": "digitalocean_ssh_key.deploy",
}
assert CERT not in CLOUD  # the provider imports a certificate by its name
# the unattached reserved IP belongs to no state until someone places it


@asynccontextmanager
async def written_digitalocean(tmp_path, fake_cloud):
    """The scanned team, split, accepted and written as code."""
    estate(fake_cloud)
    async with digitalocean_app(tmp_path, fake_cloud) as it:
        tofu = FakeTofu(CLOUD, RECORDING, SCHEMA)
        it.app.state.codify.make_run = tofu
        # least code leaves blocks out until a plan asks
        tofu.until["digitalocean_firewall"] = {"inbound_rule", "outbound_rule"}
        tofu.until["digitalocean_loadbalancer"] = {"forwarding_rule"}
        tofu.until["digitalocean_kubernetes_cluster"] = {"node_pool"}
        await call(it, "POST", "/split", status=202)
        await asyncio.wait_for(it.app.state.splitter.task, 20)
        split = await call(it, "POST", "/split/accept", {"all": True})
        run = await codify(it, split["states"])
        assert run["status"] == "done", run
        await written(it)
        yield it, tofu, run


async def test_digitalocean_code_imports_and_plans_nothing(tmp_path, fake_cloud):
    async with written_digitalocean(tmp_path, fake_cloud) as (it, tofu, run):
        code = await code_of(it)
        assert 'provider "digitalocean"' in code and '"digitalocean/digitalocean"' in code
        for tf in {a.split(".")[0] for a in CLOUD.values()} - {"digitalocean_droplet"}:
            assert f'resource "{tf}"' in code, tf
        imports = dict(re.findall(r'to = (\S+)\n  id = "([^"]+)"', "\n".join(tofu.applied)))
        assert {"shop.example,2", "shop-cert", "11"} <= set(imports.values())
        assert not any("@" in i for i in imports.values())
        assert parse(code)

        # the run got the token as the provider's variable, and it reached nothing else
        assert tofu.envs and all(env["DIGITALOCEAN_TOKEN"] == DO_TOKEN for env in tofu.envs)
        questions = await call(it, "GET", "/questions")
        answers = json.dumps([run, questions, await call(it, "GET", "/overview")])
        for secret in (DO_TOKEN, SECRET):
            assert secret not in code and secret not in answers
            assert secret.encode() not in stored(tmp_path)


def test_a_read_only_token_refused_at_apply_says_what_changes_need():
    refused = _token_refusal(
        TofuFailed("403 You are not authorized to perform this operation", "web", "tofu"), DO_WRITE
    )
    assert "create, update and delete" in refused.message and refused.key == "web"
    other = TofuFailed("size not available")
    assert _token_refusal(other, DO_WRITE) is other
