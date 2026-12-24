"""The omnikrux provider (`provider/`, built by `make -C provider build`) driven by a real
OpenTofu against the Cloud app on moto, never a real cloud. A small shim stands in for the hub:
it turns the provider's `Authorization: Bearer` into the identity the hub would send."""

import asyncio
import json
import os
import shutil
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from omnikrux.security.identity import HEADER, Grant, Identity
from tests.hub.split import KEY
from tests.infra.test_moto import aws_app, fake_aws, moto_urls  # noqa: F401 (fixtures)

pytestmark = pytest.mark.moto

BIN = Path(__file__).parents[3] / "provider" / "bin"
EXE = BIN / (
    "terraform-provider-omnikrux.exe" if os.name == "nt" else "terraform-provider-omnikrux"
)
TOFU = os.environ.get("OMNIKRUX_TOFU") or shutil.which("tofu")
TOKEN = "okx_acceptance"

CONFIG = """
terraform {
  required_providers {
    omnikrux = { source = "omnikrux/omnikrux" }
  }
}
provider "omnikrux" {}
resource "omnikrux_environment" "shop" {
  service    = "shop"
  name       = "try"
  account_id = "aws1"
  region     = "us-east-1"
  definition {
    key        = "net"
    type       = "network"
    provider   = "aws"
    account_id = "aws1"
    region     = "us-east-1"
    core       = jsonencode({ cidr = "10.20.0.0/16", subnets = SUBNETS })
  }
}
"""


def shim(base: str, join_key: str) -> ThreadingHTTPServer:
    held = (Grant("operator", "infra"),)
    who = Identity("token", "t1", "ci", "token ci", "token", held).encode()

    class Handler(BaseHTTPRequestHandler):
        def handle_any(self):
            if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                self.send_response(401)
                self.end_headers()
                return
            size = int(self.headers.get("Content-Length") or 0)
            request = urllib.request.Request(
                base + self.path,
                self.rfile.read(size) if size else None,
                {"Content-Type": "application/json", HEADER: who, "X-OmniKrux-Join-Key": join_key},
                method=self.command,
            )
            try:
                answer = urllib.request.urlopen(request, timeout=60)
            except urllib.error.HTTPError as caught:
                answer = caught
            body = answer.read()
            self.send_response(answer.status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = handle_any

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


async def tofu_run(work: Path, env: dict, *args: str) -> str:
    process = await asyncio.create_subprocess_exec(
        TOFU, *args, "-no-color", cwd=work, env=env,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
    )  # fmt: skip
    out = (await process.communicate())[0].decode()
    assert process.returncode == 0, out
    return out


@pytest.mark.skipif(not (EXE.exists() and TOFU), reason="build the provider and set OMNIKRUX_TOFU")
async def test_tofu_creates_updates_and_destroys_an_environment(tmp_path, fake_aws):  # noqa: F811
    async with aws_app(tmp_path, fake_aws) as cloud:
        cloud.app.state.runs.tofu = TOFU
        await cloud.synced(seconds=120)
        proxy = shim(cloud.base, KEY)
        work = tmp_path / "work"
        work.mkdir()
        (work / "cli.tfrc").write_text(
            f'provider_installation {{\n  dev_overrides {{ "registry.opentofu.org/omnikrux/omnikrux" = "{BIN.as_posix()}" }}\n'
            "  direct {}\n}\n"
        )
        env = os.environ | {
            "TF_CLI_CONFIG_FILE": str(work / "cli.tfrc"),
            "OMNIKRUX_ENDPOINT": f"http://127.0.0.1:{proxy.server_port}",
            "OMNIKRUX_TOKEN": TOKEN,
        }

        async def config(
            count: int,
        ) -> None:  # a disk would keep a final snapshot and refuse delete
            subnets = [{"name": n, "cidr": f"10.20.{i}.0/24"} for i, n in enumerate("ab"[:count])]
            (work / "main.tf").write_text(CONFIG.replace("SUBNETS", json.dumps(subnets)))

        try:
            await config(1)
            assert "1 added" in await tofu_run(work, env, "apply", "-auto-approve")
            again = await tofu_run(work, env, "apply", "-auto-approve")
            assert "No changes" in again, again
            await config(2)
            assert "1 changed" in await tofu_run(work, env, "apply", "-auto-approve")
            assert "1 destroyed" in await tofu_run(work, env, "destroy", "-auto-approve")
            listed = await cloud.client.get("/api/infra/v1/environments")
            assert listed.json() == []
            # a production name is protected by the server without `protected` being written
            await config(1)
            written = (work / "main.tf").read_text().replace('"try"', '"prod"')
            (work / "main.tf").write_text(written)
            await tofu_run(work, env, "apply", "-auto-approve")
            again = await tofu_run(work, env, "apply", "-auto-approve")
            assert "No changes" in again, again
            listed = await cloud.client.get("/api/infra/v1/environments")
            assert [e["protected"] for e in listed.json()] == [True]
            await tofu_run(work, env, "destroy", "-auto-approve")
        finally:
            proxy.shutdown()
