"""The versioned Cloud API through the hub with a real service token: the hub signs the token
in, drops the browser's Origin for it, and the app audits its name."""

from omnikrux.infra.models import Account
from tests.hub.split import split
from tests.hub.test_split import call


async def make_token(s, *grants: dict) -> dict:
    status, body = await call(
        "POST",
        f"{s.public}/api/hub/tokens",
        json={"name": "ci", "expires_in_days": 30, "grants": list(grants)},
    )
    assert status == 201, body
    return {"Authorization": f"Bearer {body['token']}"}


async def test_a_token_reaches_v1_through_the_hub(tmp_path):
    async with split(tmp_path, apps=("infra",)) as s:
        v1 = f"{s.public}/api/infra/v1"
        status, body = await call(
            "GET", f"{v1}/environments", headers={"Authorization": "Bearer x"}
        )
        assert status == 401 and body["detail"]["code"] == "signed_out"

        operator = await make_token(s, {"role": "operator", "app": "infra"})
        viewer = await make_token(s, {"role": "viewer", "app": "infra"})
        assert await call("GET", f"{v1}/environments", headers=viewer) == (200, [])

        app = s.servers["infra"].config.app
        async with app.state.sessionmaker() as session:
            session.add(Account(id="az1", provider="azure", name="Main", regions=[]))
            await session.commit()
        new = {"service": "shop", "name": "dev", "account_id": "az1"}
        status, _ = await call("POST", f"{v1}/environments", json=new, headers=viewer)
        assert status == 403
        # a script sends no Origin; a bearer call is no cross-site form, so the hub drops it
        evil = {"Origin": "https://evil.example"} | operator
        status, made = await call("POST", f"{v1}/environments", json=new, headers=evil)
        assert status == 201, made

        status, audit = await call("GET", f"{s.public}/api/audit")  # the admin's browser
        assert status == 200, audit
        added = [r for r in audit["records"] if r["action"] == "infra_environment_add"]
        assert [(r["actor"], r["outcome"]) for r in added] == [("token ci", "succeeded")]

        status, schema = await call("GET", f"{v1}/openapi.json", headers=viewer)
        assert status == 200, schema
        assert schema["paths"] and all(p.startswith("/api/infra/v1/") for p in schema["paths"])
