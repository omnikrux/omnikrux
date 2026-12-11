"""Write the code for Cloudflare end to end: the real scan of the fake API, then OpenTofu
scripted from the hand-made recording in `tests/infra/codify_cloudflare/`
(cloudflare/cloudflare 5.29.0). It proves the shaping of the code, the import ids, the provider
block and that the token never reaches code or disk; no real account answered it."""

import asyncio
import json
import re
from contextlib import asynccontextmanager
from pathlib import Path

from omnikrux.infra.codegen.imported import parse
from omnikrux.infra.engine.runs import CF_WRITE, _token_refusal
from omnikrux.infra.engine.tofu import TofuFailed
from tests.fakecloud import CF_ACCOUNT, CF_TOKEN
from tests.infra.cloudflare_estate import BLOG, CERT, ZONE, estate
from tests.infra.test_cloudflare_scan import cloudflare_app
from tests.infra.test_codify import FakeTofu, call, code_of, codify, stored, written

HERE = Path(__file__).parent / "codify_cloudflare"
RECORDING = {
    f"{tf}.{name}": body
    for tf, name, body in re.findall(
        r'(?ms)^resource "(\w+)" "(\w+)" \{\n(.*?)^\}\n', (HERE / "generated.tf").read_text()
    )
}
SCHEMA = json.loads((HERE / "schema.json").read_text())
CLOUD = {  # import id to what the provider reads for it
    ZONE: "cloudflare_zone.shop_example",
    BLOG: "cloudflare_zone.blog_example",
    f"{ZONE}/r1": "cloudflare_dns_record.a_www_shop_example",
    f"{ZONE}/r2": "cloudflare_dns_record.mx_shop_example",
    f"{ZONE}/r3": "cloudflare_dns_record.txt_shop_example",
    f"{BLOG}/r4": "cloudflare_dns_record.cname_www_blog_example",
    f"{ZONE}/{CERT}": "cloudflare_certificate_pack.pay_shop_example",
    f"{CF_ACCOUNT}/assets/default": "cloudflare_r2_bucket.assets",
    f"{CF_ACCOUNT}/private-logs/default": "cloudflare_r2_bucket.private_logs",
}


@asynccontextmanager
async def written_cloudflare(tmp_path, fake_cloud):
    """The scanned account, split, accepted and written as code."""
    estate(fake_cloud)
    async with cloudflare_app(tmp_path, fake_cloud) as it:
        tofu = FakeTofu(CLOUD, RECORDING, SCHEMA)
        it.app.state.codify.make_run = tofu
        await call(it, "POST", "/split", status=202)
        await asyncio.wait_for(it.app.state.splitter.task, 20)
        split = await call(it, "POST", "/split/accept", {"all": True})
        run = await codify(it, split["states"])
        assert run["status"] == "done", run
        await written(it)
        yield it, tofu, run


async def test_cloudflare_code_imports_and_plans_nothing(tmp_path, fake_cloud):
    async with written_cloudflare(tmp_path, fake_cloud) as (it, tofu, run):
        code = await code_of(it)
        assert 'provider "cloudflare"' in code and '"cloudflare/cloudflare"' in code
        for tf in {a.split(".")[0] for a in CLOUD.values()}:
            assert f'resource "{tf}"' in code, tf
        imports = dict(re.findall(r'to = (\S+)\n  id = "([^"]+)"', "\n".join(tofu.applied)))
        assert {ZONE, f"{ZONE}/r1", f"{ZONE}/{CERT}", f"{CF_ACCOUNT}/assets/default"} <= set(
            imports.values()
        )
        assert parse(code)

        # the run got the token as the provider's variable, and it reached nothing else
        assert tofu.envs and all(env["CLOUDFLARE_API_TOKEN"] == CF_TOKEN for env in tofu.envs)
        questions = await call(it, "GET", "/questions")
        answers = json.dumps([run, questions, await call(it, "GET", "/overview")])
        assert CF_TOKEN not in code and CF_TOKEN not in answers
        assert CF_TOKEN.encode() not in stored(tmp_path)


def test_a_read_only_token_refused_at_apply_says_what_changes_need():
    refused = _token_refusal(TofuFailed("403 Authentication error", "dns", "tofu"), CF_WRITE)
    assert "Edit permissions" in refused.message and refused.key == "dns"
    other = TofuFailed("zone not found")
    assert _token_refusal(other, CF_WRITE) is other
