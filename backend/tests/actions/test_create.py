"""New from YAML: the review makes one plan per object that can be created, and nothing else."""

import pytest
from fastapi import HTTPException

from omnikrux.actions import authz
from omnikrux.actions.create import _documents
from tests.actions.clusters import apply, plan, records

WEB = """
apiVersion: apps/v1
kind: Deployment
metadata: {name: shop}
spec: {replicas: 1}
---
apiVersion: v1
kind: Service
metadata: {name: shop}
spec: {ports: [{port: 80}]}
"""


async def review(env, text: str, namespace: str | None = "demo", cluster: str = "dev-a"):
    body = {"cluster_id": env.ids[cluster], "namespace": namespace, "yaml": text}
    return await env.client.post("/api/actions/create-review", json=body)


async def rows(env, text: str, **kwargs) -> list[dict]:
    response = await review(env, text, **kwargs)
    assert response.status_code == 200, response.text
    return response.json()["rows"]


async def test_two_documents_are_reviewed_then_created_and_audited(env):
    fake = env.fakes["dev-a"]
    found = await rows(env, WEB)
    assert [(r["kind"], r["name"], r["namespace"], r["state"]) for r in found] == [
        ("Deployment", "shop", "demo", "ready"),
        ("Service", "shop", "demo", "ready"),
    ]
    assert fake.created_objects == []  # a review is a dry run
    assert await records(env) == []

    for row in found:
        done = await apply(env, row["plan_id"])
        assert done.status_code == 200, done.text
    assert [o["metadata"]["name"] for o in fake.created_objects] == ["shop", "shop"]
    assert [(r.action, r.outcome) for r in await records(env)] == [("create", "succeeded")] * 2


async def test_an_existing_object_is_refused_and_not_changed(env):
    [row] = await rows(
        env, "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: web}\nspec: {replicas: 9}"
    )
    assert (row["state"], row["plan_id"], row["kind_key"]) == ("exists", None, "deployments.apps")
    assert "already exists" in row["message"]
    assert env.fakes["dev-a"].objects["deployments.apps"][("demo", "web")]["spec"] == {
        "replicas": 2
    }


async def test_a_dry_run_refusal_shows_on_its_row_only(env):
    env.fakes["dev-a"].create_refusals["bad"] = (422, "spec.ports[0].port: Invalid value: 0")
    text = "apiVersion: v1\nkind: Service\nmetadata: {name: bad}\n---\n" + WEB
    found = await rows(env, text)
    assert [r["state"] for r in found] == ["problem", "ready", "ready"]
    assert "spec.ports[0].port: Invalid value: 0" in found[0]["message"]


async def test_without_the_permission_nothing_can_be_created(env, monkeypatch):
    async def deny(identity, registry, action, *args):
        assert action == "create"
        raise authz.NotAllowed("You have read access only.")

    monkeypatch.setattr(authz, "authorize", deny)
    found = await rows(env, WEB)
    assert [(r["state"], r["plan_id"], r["message"]) for r in found] == [
        ("problem", None, "You have read access only.")
    ] * 2
    assert env.fakes["dev-a"].writes == []


async def test_namespaces_go_first_and_what_needs_one_is_ready_unchecked(env):
    env.fakes["dev-a"].create_refusals["cfg"] = (404, 'namespaces "new" not found')
    text = """
apiVersion: v1
kind: List
items:
  - {apiVersion: v1, kind: ConfigMap, metadata: {name: cfg, namespace: new}}
  - {apiVersion: v1, kind: Namespace, metadata: {name: new, namespace: ignored}}
"""
    found = await rows(env, text)
    assert [(r["kind"], r["namespace"], r["state"]) for r in found] == [
        ("Namespace", None, "ready"),
        ("ConfigMap", "new", "ready"),
    ]
    assert "after namespace new" in found[1]["message"]


async def test_what_cannot_be_read_says_why_per_row(env):
    text = """
apiVersion: example.com/v1
kind: Widget
metadata: {name: a}
---
apiVersion: v1
kind: ConfigMap
metadata: {generateName: x-}
---
apiVersion: v1
kind: ConfigMap
metadata: {name: ../secrets}
---
just text
---
apiVersion: v1
kind: ConfigMap
metadata: {name: twice}
---
apiVersion: v1
kind: ConfigMap
metadata: {name: twice}
---
apiVersion: v1
kind: Secret
metadata: {name: s}
stringData: hunter2
"""
    found = await rows(env, text)
    assert [r["state"] for r in found] == ["problem"] * 4 + ["ready"] + ["problem"] * 2


async def test_the_whole_paste_is_refused_with_a_code(env):
    broken = await review(env, "kind: Service\n  bad: [")
    assert broken.status_code == 422
    assert broken.json()["detail"]["code"] == "yaml"
    assert "line 2" in broken.json()["detail"]["message"]
    many = "---\n".join(["kind: ConfigMap\n"] * 21)
    assert (await review(env, many)).json()["detail"]["code"] == "too_many"
    assert (await review(env, "# nothing")).json()["detail"]["code"] == "empty"


async def test_rows_carry_their_document_number_and_text_with_a_secret_masked(env):
    text = "apiVersion: v1\nkind: ConfigMap\nmetadata: {name: c}\n---\napiVersion: v1\nkind: Secret\nmetadata: {name: s}\nstringData: {password: hunter2}"
    found = await rows(env, text)
    assert [r["number"] for r in found] == [1, 2]
    assert "name: c" in found[0]["document"]
    assert "hunter2" not in found[1]["document"]
    odd = await rows(
        env, "apiVersion: v2\nkind: Secret\nmetadata: {name: s}\nstringData: {password: hunter2}"
    )
    assert "hunter2" not in (odd[0]["document"] or "")


async def test_a_secret_is_created_without_its_value_reaching_the_audit(env):
    text = "apiVersion: v1\nkind: Secret\nmetadata: {name: s}\nstringData: {password: hunter2}"
    response = await review(env, text)
    assert "hunter2" not in response.text
    [row] = response.json()["rows"]
    assert (await apply(env, row["plan_id"])).status_code == 200
    [record] = await records(env)
    assert "password" in record.diff and "hunter2" not in record.diff


async def test_a_name_taken_after_the_review_is_not_overwritten(env):
    first, _ = await rows(env, WEB)
    fake = env.fakes["dev-a"]
    fake.objects["deployments.apps"][("demo", "shop")] = {"metadata": {"name": "shop"}}
    done = await apply(env, first["plan_id"])
    assert done.status_code == 409
    assert "already exists" in done.json()["detail"]
    assert fake.created_objects == []


async def test_the_browser_cannot_ask_for_a_create_through_the_plan_route(env):
    assert (await plan(env, "create")).status_code == 422


async def test_nested_aliases_are_refused_before_they_grow(env):
    bomb = "a: &a [x, x, x, x, x, x, x, x, x]\nb: &b [*a, *a, *a, *a, *a, *a, *a, *a, *a]\n"
    response = await review(env, bomb)
    assert response.status_code == 422
    assert "aliases" in response.json()["detail"]["message"]


async def test_a_refused_secret_never_puts_the_clusters_words_in_the_audit(env):
    [row] = await rows(env, "apiVersion: v1\nkind: Secret\nmetadata: {name: s}\n")
    env.fakes["dev-a"].create_refusals["s"] = (403, "policy denied value hunter2")
    done = await apply(env, row["plan_id"])
    assert done.status_code != 200 and "hunter2" not in done.text
    [record] = await records(env)
    assert "hunter2" not in str(record.message)


async def test_a_review_that_cannot_keep_every_plan_keeps_none(env, monkeypatch):
    plans = env.app.state.plans
    put, kept = plans.put, []

    def second_is_full(*args, **kwargs):
        if kept:
            return None
        kept.append(put(*args, **kwargs))
        return kept[0]

    monkeypatch.setattr(plans, "put", second_is_full)
    assert (await review(env, WEB)).status_code == 429
    assert (await apply(env, kept[0])).status_code != 200
    assert env.fakes["dev-a"].created_objects == []


def test_create_refuses_a_paste_over_2_mb():
    with pytest.raises(HTTPException) as refused:
        _documents("x" * (2 * 1024 * 1024 + 1))

    assert (refused.value.status_code, refused.value.detail["code"]) == (413, "too_large")


async def test_a_secret_in_a_list_inside_a_list_is_masked_too(env):
    text = (
        "apiVersion: v1\nkind: List\nitems:\n"
        "  - {apiVersion: v1, kind: List, items: [{apiVersion: v1, kind: Secret,"
        " metadata: {name: s}, stringData: {password: hunter2}}]}\n"
    )
    response = await review(env, text)
    assert "hunter2" not in response.text
    assert [r["kind"] for r in response.json()["rows"]] == ["Secret"]


async def test_a_list_in_a_shape_that_is_not_expanded_shows_no_document(env):
    text = (
        "apiVersion: v1\nkind: List\nitems: {apiVersion: v1, kind: Secret,"
        " metadata: {name: s}, stringData: {password: hunter2}}\n"
    )
    response = await review(env, text)
    assert "hunter2" not in response.text


async def test_the_text_is_read_off_the_main_thread(env, monkeypatch):
    import threading

    from omnikrux.actions import create as module
    from tests.actions.clusters import target

    seen = []
    real = module._documents
    monkeypatch.setattr(
        module, "_documents", lambda t: seen.append(threading.current_thread()) or real(t)
    )
    text = "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: shop}\nspec: {replicas: 1}\n"
    body = {
        "action": "create",
        "target": target(env, kind_key="deployments.apps", name="shop", namespace="demo"),
        "params": {"yaml": text},
    }
    r = await env.client.post("/api/actions/plan", json=body)
    assert r.status_code == 200, r.text
    assert seen and all(t is not threading.main_thread() for t in seen)
