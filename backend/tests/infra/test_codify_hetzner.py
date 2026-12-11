"""Write the code for Hetzner end to end: the real scan of the fake Cloud API, then OpenTofu
scripted from the hand-made recording in `tests/infra/codify_hetzner/` (hetznercloud/hcloud
1.70.2). It proves the shaping of the code, the import ids, the provider block and that the
token never reaches code or disk; no real Hetzner project answered it."""

import asyncio
import json
import re
from contextlib import asynccontextmanager
from pathlib import Path

from omnikrux.infra.codegen.check import _cloud
from omnikrux.infra.codegen.imported import Piece, parse
from omnikrux.infra.engine.runs import HETZNER_WRITE, _token_refusal
from omnikrux.infra.engine.tofu import TofuFailed
from tests.fakecloud import HETZNER_TOKEN
from tests.infra.hetzner_estate import SECRET, estate
from tests.infra.test_codify import RECORDED, FakeTofu, call, code_of, codify, stored, written
from tests.infra.test_hetzner_scan import hetzner_app

HERE = Path(__file__).parent / "codify_hetzner"
HETZNER = {
    f"{tf}.{name}": body
    for tf, name, body in re.findall(
        r'(?ms)^resource "(\w+)" "(\w+)" \{\n(.*?)^\}\n', (HERE / "generated.tf").read_text()
    )
}
SCHEMA = json.loads((HERE / "schema.json").read_text())
CLOUD = {  # import id to what the provider reads for it
    "11": "hcloud_server.web_1",
    "21": "hcloud_volume.web_data",
    "22": "hcloud_volume.leftover",
    "31": "hcloud_network.shop_net",
    "31-10.0.1.0/24": "hcloud_network_subnet.shop_subnet",
    "41": "hcloud_firewall.web_fw",
    "51": "hcloud_load_balancer.shop_lb",
    "51__80": "hcloud_load_balancer_service.shop_service",
    "51__server__11": "hcloud_load_balancer_target.shop_target",
    "61": "hcloud_managed_certificate.shop_cert",
    "71": "hcloud_ssh_key.deploy",
}


@asynccontextmanager
async def written_hetzner(tmp_path, fake_cloud):
    """The scanned project, split, accepted and written as code."""
    estate(fake_cloud)
    async with hetzner_app(tmp_path, fake_cloud) as it:
        tofu = FakeTofu(CLOUD, HETZNER, SCHEMA)
        it.app.state.codify.make_run = tofu
        tofu.until["hcloud_firewall"] = {"rule"}  # least code leaves blocks out until a plan asks
        await call(it, "POST", "/split", status=202)
        await asyncio.wait_for(it.app.state.splitter.task, 20)
        split = await call(it, "POST", "/split/accept", {"all": True})
        run = await codify(it, split["states"])
        assert run["status"] == "done", run
        await written(it)
        yield it, tofu, run


async def test_hetzner_code_imports_and_plans_nothing(tmp_path, fake_cloud):
    assert not set(HETZNER) & set(RECORDED)
    async with written_hetzner(tmp_path, fake_cloud) as (it, tofu, run):
        code = await code_of(it)
        assert 'provider "hcloud"' in code and '"hetznercloud/hcloud"' in code
        for tf in {a.split(".")[0] for a in CLOUD.values()} - {"hcloud_server"}:
            assert f'resource "{tf}"' in code, tf
        imports = dict(re.findall(r'to = (\S+)\n  id = "([^"]+)"', "\n".join(tofu.applied)))
        assert {"31-10.0.1.0/24", "51__80", "51__server__11"} <= set(imports.values())
        assert not any("@" in i for i in imports.values())
        assert re.search(r"(?m)^  rule \{", code)

        # the run got the token as the provider's variable, and it reached nothing else
        assert all(env["HCLOUD_TOKEN"] == HETZNER_TOKEN for env in tofu.envs) and tofu.envs
        questions = await call(it, "GET", "/questions")
        answers = json.dumps([run, questions, await call(it, "GET", "/overview")])
        for secret in (HETZNER_TOKEN, SECRET):
            assert secret not in code and secret not in answers
            assert secret.encode() not in stored(tmp_path)


def test_a_read_only_token_refused_at_apply_says_which_token_changes_need():
    refused = _token_refusal(
        TofuFailed("insufficient permissions (forbidden)", "web", "tofu"), HETZNER_WRITE
    )
    assert "Read & Write" in refused.message and (refused.key, refused.code) == ("web", "tofu")
    other = TofuFailed("server type not available")
    assert _token_refusal(other, HETZNER_WRITE) is other


def test_a_hetzner_subnet_zone_is_checked():
    bad = {"cidr": "10.0.0.0/16", "subnets": [{"name": "a", "cidr": "10.0.1.0/24", "zone": "fsn1"}]}
    problems: list = []
    _cloud("hetzner", "network", bad, problems)
    assert [field for field, _ in problems] == ["core.subnets"]


def test_putting_a_repeated_block_back_takes_every_one_of_them():
    rule = 'resource "hcloud_firewall" "a" {{\n  rule {{\n    port = "{0}"\n  }}\n'
    text = rule.format(22) + '  rule {\n    port = "443"\n  }\n}\n'
    generated = parse(text)["hcloud_firewall.a"]
    piece = Piece("1", "hcloud:firewall", "hcloud_firewall", "a", "41", "")
    piece.generated = generated
    assert piece.put_back({"rule"}, {}) == set()
    assert '"22"' in piece.text() and '"443"' in piece.text()
