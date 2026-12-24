"""Editing an object's YAML through the action pipeline, against fake Kubernetes APIs: the plan
diffs the API server's dry run, and the apply is a PUT carrying the resourceVersion the user
opened, so a change since then answers with the conflict copy."""

import time
from dataclasses import replace

import pytest
import yaml

from omnikrux.actions.edit import _parse
from omnikrux.actions.pipeline import ActionError
from tests.actions.clusters import apply, deployment, plan, records

CONFLICT = "Deployment web changed since you reviewed this change. Review it again."
IDENTITY = (
    "An edit can't change the kind, name or namespace. Create a new object with kubectl instead."
)
NOTHING = (
    "Nothing changes: the edited YAML matches the cluster."
    " A field you removed is kept or restored by the cluster, so it is not a change."
)
SECRET = (
    "Secrets can't be edited in OmniKrux: their values never reach the browser. "
    "Use kubectl to change them."
)
PATH = "/apis/apps/v1/namespaces/demo/deployments/web"


async def opened(env, cluster: str = "dev-a") -> dict:
    """The deployment as the YAML tab shows it."""
    url = f"/api/clusters/{env.ids[cluster]}/resources/deployments.apps/web/yaml"
    r = await env.client.get(url, params={"namespace": "demo"})
    assert r.status_code == 200, r.text
    return yaml.safe_load(r.json()["yaml"])


def edited(obj: dict, **spec) -> str:
    obj = obj | {"spec": obj["spec"] | spec}
    return yaml.safe_dump(obj, sort_keys=False)


async def plan_edit(env, text: str, **kwargs):
    return await plan(env, "edit", params={"yaml": text}, **kwargs)


def puts(env, cluster: str = "dev-a") -> list[dict]:
    return [w for w in env.fakes[cluster].writes if w["method"] == "PUT"]


def live(env) -> dict:
    return env.fakes["dev-a"].objects["deployments.apps"][("demo", "web")]


async def test_edit_plan_diffs_dry_run_result(env):
    obj = await opened(env)

    r = await plan_edit(env, edited(obj, replicas=4))

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["title"] == "Edit Deployment web"
    assert body["summary"] == ["Saves the edited YAML."]
    assert body["apply_label"] == "Save" and body["blocked"] == []
    assert "replicas: 2" in body["diff"]["before"] and "replicas: 4" in body["diff"]["after"]
    assert "resourceVersion" not in body["diff"]["after"]  # server fields aren't reviewed
    [dry_run] = puts(env)
    assert dry_run["path"] == PATH and dry_run["query"] == {"dryRun": "All"}
    assert dry_run["body"]["spec"]["replicas"] == 4
    assert live(env)["spec"]["replicas"] == 2  # a dry run changes nothing


async def test_edit_refuses_name_namespace_kind_change(env):
    obj = await opened(env)
    md = obj["metadata"]
    for changed in (
        obj | {"metadata": md | {"name": "web-2"}},
        obj | {"metadata": md | {"namespace": "other"}},
        obj | {"metadata": {k: v for k, v in md.items() if k != "namespace"}},
        obj | {"kind": "StatefulSet"},
    ):
        r = await plan_edit(env, yaml.safe_dump(changed))
        assert r.status_code == 422, changed
        assert r.json() == {"detail": IDENTITY}
    assert puts(env) == []


async def test_edit_needs_the_update_verb(env):
    fake = env.fakes["dev-a"]
    fake.resources = [
        replace(r, verbs=("get", "list", "watch")) if r.plural == "deployments" else r
        for r in fake.resources
    ]

    r = await plan_edit(env, yaml.safe_dump(deployment(replicas=4)))

    assert r.status_code == 422
    assert r.json() == {
        "detail": "Deployment objects can't be edited on this cluster: it doesn't allow updates. "
        "Use kubectl if your access allows it."
    }
    assert fake.writes == []


async def test_edit_conflict_when_changed_since_opened(env):
    obj = await opened(env)
    live(env)["metadata"]["resourceVersion"] = "8"  # changed after the YAML was opened

    # Changed on purpose (X111c F1): the first review plans against the object as it is now,
    # with the amber note, instead of refusing; only an apply after the review is refused.
    r = await plan_edit(env, edited(obj, replicas=4))
    assert r.status_code == 200 and any(
        "changed while you were editing" in w for w in r.json()["warnings"]
    )
    assert all(w["query"] for w in puts(env))  # only the dry run was sent

    # Changed after the review: the PUT carries the reviewed resourceVersion and is refused.
    obj = await opened(env)
    plan_id = (await plan_edit(env, edited(obj, replicas=4))).json()["plan_id"]
    live(env)["metadata"]["resourceVersion"] = "9"
    r = await apply(env, plan_id)
    assert r.status_code == 409 and r.json() == {"detail": CONFLICT}
    assert live(env)["spec"]["replicas"] == 2
    [record] = await records(env)
    assert (record.outcome, record.message) == ("failed", CONFLICT)

    # No resourceVersion at all: never an unconditional replace.
    without = obj | {
        "metadata": {k: v for k, v in obj["metadata"].items() if k != "resourceVersion"}
    }
    r = await plan_edit(env, edited(without, replicas=4))
    assert r.status_code == 422
    assert "resourceVersion" in r.json()["detail"]


async def test_edit_nothing_changes(env):
    obj = await opened(env)

    r = await plan_edit(env, yaml.safe_dump(obj))

    assert r.status_code == 200
    assert r.json()["blocked"] == [NOTHING]
    r = await apply(env, r.json()["plan_id"])
    assert r.status_code == 422 and r.json() == {"detail": NOTHING}
    assert [w["query"] for w in puts(env)] == [{"dryRun": "All"}]
    assert await records(env) == []


async def test_edit_secret_refused(env):
    secret = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": "db", "namespace": "demo", "uid": "u-db", "resourceVersion": "3"},
        "data": {"password": "aHVudGVyMg=="},
    }
    env.fakes["dev-a"].objects["secrets"][("demo", "db")] = secret

    r = await plan_edit(env, yaml.safe_dump(secret), kind_key="secrets", name="db")

    assert r.status_code == 422 and r.json() == {"detail": SECRET}
    assert env.fakes["dev-a"].writes == []
    assert "aHVudGVyMg==" not in r.text


async def test_edit_invalid_yaml_plain(env):
    for text, words in (
        ("metadata: [unclosed\n", "The edited YAML can't be read"),
        ("a: 1\n---\nb: 2\n", "The edited YAML must hold one object"),
        ("- one\n- two\n", "The edited YAML must hold one object"),
        ("", "The edited YAML must hold one object"),
    ):
        r = await plan_edit(env, text)
        assert r.status_code == 422, text
        detail = r.json()["detail"]
        assert detail.startswith(words), detail
        assert "Traceback" not in detail and "yaml." not in detail
    r = await plan_edit(env, "kind: Deployment\nmetadata: name: web\n")
    assert r.json()["detail"] == (
        "The edited YAML can't be read: mapping values are not allowed here (line 2, column 15). "
        "Fix it and review again."
    )

    for params in ({}, {"yaml": 3}):
        r = await plan(env, "edit", params=params)
        assert r.status_code == 422 and r.json() == {"detail": "Send the edited YAML as text."}
    assert env.fakes["dev-a"].writes == []


async def test_edit_apply_puts_with_resource_version_and_audits_diff(env):
    env.fakes["dev-b"].objects["deployments.apps"][("demo", "web")] = deployment(uid="u-b")
    obj = await opened(env)
    r = await plan_edit(env, edited(obj, replicas=4))
    plan_id = r.json()["plan_id"]

    r = await apply(env, plan_id)

    assert r.status_code == 200, r.text
    assert r.json()["message"] == "Saved Deployment demo/web: changed spec.replicas."
    _, saved = puts(env)
    assert saved["path"] == PATH and saved["query"] == {}
    assert saved["body"]["metadata"]["resourceVersion"] == "7"
    assert saved["body"]["spec"]["replicas"] == 4
    assert live(env)["spec"]["replicas"] == 4
    assert live(env)["metadata"]["resourceVersion"] == "8"
    assert env.fakes["dev-b"].writes == []  # only the planned cluster
    [record] = await records(env)
    assert (record.action, record.outcome) == ("edit", "succeeded")
    assert "-  replicas: 2\n+  replicas: 4\n" in record.diff


async def test_edit_refuses_a_document_over_2_mb_and_keeps_the_loop_free(env):
    obj = await opened(env)
    obj["metadata"]["annotations"] = {"big": "x" * (2 * 1024 * 1024 + 10)}
    r = await plan_edit(env, yaml.safe_dump(obj, sort_keys=False))
    assert r.status_code == 413 and "kubectl" in r.json()["detail"]


async def test_edit_parse_does_not_block_other_tasks(env):
    import asyncio
    import time

    obj = await opened(env)
    obj["metadata"]["annotations"] = {f"k{i}": "v" * 200 for i in range(2500)}
    text = yaml.safe_dump(obj, sort_keys=False)
    gaps, stop = [], False

    async def ticker():
        last = time.monotonic()
        while not stop:
            await asyncio.sleep(0.01)
            now = time.monotonic()
            gaps.append(now - last)
            last = now

    task = asyncio.create_task(ticker())
    await plan_edit(env, text)
    stop = True
    await task
    assert max(gaps) < 0.5


async def test_edit_review_again_rebases_onto_the_live_version(env):
    obj = await opened(env)
    text = edited(obj, replicas=4)
    live(env)["metadata"]["resourceVersion"] = "8"  # someone else changed it
    live(env)["metadata"]["labels"] = {"other": "x"}  # ... and added a label the YAML lacks

    # The review is made against the live object, with a warning.
    r = await plan(env, "edit", params={"yaml": text, "rebase": True})
    assert r.status_code == 200, r.text
    body = r.json()
    assert any("changed while you were editing" in w for w in body["warnings"])
    assert "other" in str(body["diff"])  # the revert of their label is in the diff, not hidden
    assert (await apply(env, body["plan_id"])).status_code == 200
    assert live(env)["spec"]["replicas"] == 4
    assert puts(env)[-1]["body"]["metadata"]["resourceVersion"] == "8"


async def test_edit_moved_meanwhile_names_the_same_field_only_when_it_is_the_same(env):
    obj = await opened(env)
    base = yaml.safe_dump(obj, sort_keys=False)
    text = edited(obj, replicas=4)

    # Someone changed another field: the amber note, no field named.
    live(env)["metadata"]["resourceVersion"] = "8"
    live(env)["metadata"]["labels"] = {"other": "x"}
    r = await plan(env, "edit", params={"yaml": text, "base": base})
    notes = r.json()["warnings"]
    assert len(notes) == 1 and "changed while you were editing" in notes[0]

    # Someone changed the same field: it is named, its values are not.
    live(env)["metadata"]["resourceVersion"] = "9"
    live(env)["spec"]["replicas"] = 7
    r = await plan(env, "edit", params={"yaml": text, "base": base})
    notes = r.json()["warnings"]
    assert any("spec.replicas" in n for n in notes)
    assert not any("7" in n or "4" in n for n in notes[1:])


async def test_edit_refuses_aliases_before_they_grow(env):
    levels = ["a: &a [lol, lol, lol, lol, lol, lol, lol, lol, lol]"]
    for name, before in zip("bcdefghi", "abcdefgh", strict=True):
        levels.append(f"{name}: &{name} [{', '.join([f'*{before}'] * 9)}]")
    started = time.monotonic()

    r = await plan_edit(env, "\n".join(levels))

    assert time.monotonic() - started < 10
    assert r.status_code == 422 and r.json()["detail"].startswith("YAML anchors and aliases")
    assert env.fakes["dev-a"].writes == []


@pytest.mark.parametrize(
    "text",
    ["a: !!int word", "a: !!bool word", "a: !!timestamp word", 'a: !!int ""', "[" * 1_000_000],
    ids=["int", "bool", "timestamp", "empty-int", "endless-nesting"],
)
async def test_edit_unreadable_values_are_a_422(env, text):
    started = time.monotonic()

    r = await plan_edit(env, text)

    assert time.monotonic() - started < 10
    assert r.status_code == 422, r.text
    assert r.json()["detail"].startswith("The edited YAML can't be read")


def test_edit_size_cap_survives_half_a_character():
    # A request can carry it as a JSON escape; httpx cannot send it, so the parser is called.
    with pytest.raises(ActionError) as refused:
        _parse(chr(0xD800) + "x" * (2 * 1024 * 1024))

    assert refused.value.status == 413


def test_a_rebased_save_keeps_the_live_last_applied_copy():
    from omnikrux.actions.edit import _keep_live_last_applied
    from omnikrux.resources.yaml_out import LAST_APPLIED

    mine = {"annotations": {LAST_APPLIED: "old", "team": "a"}}
    _keep_live_last_applied(mine, {"metadata": {"annotations": {LAST_APPLIED: "new"}}})
    assert mine["annotations"] == {LAST_APPLIED: "new", "team": "a"}
    only = {"annotations": {LAST_APPLIED: "old"}}
    _keep_live_last_applied(only, {"metadata": {}})
    assert "annotations" not in only


async def test_a_save_never_replaces_the_live_last_applied_copy(env):
    from omnikrux.resources.yaml_out import LAST_APPLIED

    live(env)["metadata"]["annotations"] = {LAST_APPLIED: "live copy"}
    obj = await opened(env)
    obj["metadata"].setdefault("annotations", {})[LAST_APPLIED] = "typed by hand"

    r = await plan_edit(env, edited(obj, replicas=4))

    assert r.status_code == 200, r.text
    assert "typed by hand" not in r.text
    assert "annotation changes too" not in r.text


def test_annotations_that_are_not_a_mapping_are_left_for_the_dry_run_to_refuse():
    from omnikrux.actions.edit import _keep_live_last_applied

    mine = {"annotations": "oops"}
    _keep_live_last_applied(mine, {"metadata": {"annotations": {"a": "b"}}})
    assert mine == {"annotations": "oops"}


async def test_an_edit_that_adds_host_access_needs_the_person_and_a_plain_one_does_not(env):
    obj = await opened(env)
    plain = (await plan_edit(env, edited(obj, replicas=3))).json()
    assert plain["needs_person"] is False
    pod = {"hostNetwork": True, "containers": [{"name": "web", "image": "web:1"}]}
    template = {"spec": pod}
    risky = (await plan_edit(env, edited(obj, template=template))).json()
    assert risky["needs_person"] is True
