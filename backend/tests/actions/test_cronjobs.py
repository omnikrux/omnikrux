"""Suspend, resume and run now of a CronJob through the action pipeline, against a fake
Kubernetes API: suspend and resume patch `spec.suspend` only (with the uid and generation the plan
read as `test` ops); run now creates one Job from the job template, as `kubectl create job
--from=cronjob/<name>` does."""

import asyncio

import httpx
import pytest
import yaml

from omnikrux.security.identity import Grant
from tests.actions.clusters import apply, plan, records
from tests.actions.test_authorize import as_caller, person

CRONJOBS = "cronjobs.batch"
JOBS = "jobs.batch"
SUSPEND_NOTE = "No new Jobs start until you resume. Running Jobs go on."


def cronjob(
    *,
    name: str = "nightly",
    suspend: bool | None = None,
    policy: str | None = None,
    uid: str = "u-cj",
) -> dict:
    spec: dict = {
        "schedule": "0 3 * * *",
        "jobTemplate": {
            "metadata": {"labels": {"tier": "batch"}, "annotations": {"team": "ops"}},
            "spec": {
                "backoffLimit": 2,
                "template": {
                    "spec": {
                        "restartPolicy": "Never",
                        "containers": [{"name": "run", "image": "busybox:1", "command": ["true"]}],
                    }
                },
            },
        },
    }
    if suspend is not None:
        spec["suspend"] = suspend
    if policy:
        spec["concurrencyPolicy"] = policy
    return {
        "apiVersion": "batch/v1",
        "kind": "CronJob",
        "metadata": {
            "name": name,
            "namespace": "demo",
            "uid": uid,
            "resourceVersion": "5",
            "generation": 1,
            "creationTimestamp": "2026-11-01T10:00:00Z",
        },
        "spec": spec,
        "status": {},
    }


def seed(env, cluster: str = "dev-a", active: int = 0, **kwargs) -> dict:
    obj = cronjob(**kwargs)
    # Jobs with pods running, owned by the CronJob (by hand or by the schedule: status.active of the CronJob says neither).
    for i in range(active):
        name = f"{obj['metadata']['name']}-run-{i}"
        owner = {
            "kind": "CronJob",
            "name": obj["metadata"]["name"],
            "uid": obj["metadata"]["uid"],
            "controller": True,
        }
        env.fakes[cluster].objects[JOBS][("demo", name)] = {
            "apiVersion": "batch/v1",
            "kind": "Job",
            "metadata": {
                "name": name,
                "namespace": "demo",
                "uid": f"u-job-{i}",
                "resourceVersion": "1",
                "ownerReferences": [owner],
            },
            "status": {"active": 1},
        }
    env.fakes[cluster].objects[CRONJOBS][("demo", obj["metadata"]["name"])] = obj
    return obj


def live(env, name: str = "nightly", cluster: str = "dev-a") -> dict:
    return env.fakes[cluster].objects[CRONJOBS][("demo", name)]


def jobs(env, cluster: str = "dev-a") -> list[dict]:
    return list(env.fakes[cluster].objects[JOBS].values())


async def changed_elsewhere(env, patch: dict, name: str = "nightly") -> None:
    """Someone else changes the CronJob through the API (a merge patch), as kubectl would."""
    path = f"/apis/batch/v1/namespaces/demo/cronjobs/{name}"
    async with httpx.AsyncClient(base_url=env.fakes["dev-a"].url) as client:
        r = await client.patch(
            path, json=patch, headers={"Content-Type": "application/merge-patch+json"}
        )
    assert r.status_code == 200, r.text


async def ask(env, action: str, name: str = "nightly", cluster: str = "dev-a"):
    return await plan(env, action, cluster, kind_key=CRONJOBS, name=name)


# --- suspend and resume ---------------------------------------------------------------------


async def test_suspend_plan_says_what_it_means_and_changes_nothing(env):
    seed(env)

    r = await ask(env, "suspend")

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["title"] == "Suspend CronJob nightly"
    assert body["summary"] == [SUSPEND_NOTE]
    assert body["blocked"] == [] and body["apply_label"] == "Suspend"
    assert "suspend: true" in body["diff"]["after"] and "suspend" not in body["diff"]["before"]
    assert [w for w in env.fakes["dev-a"].writes if w["method"] == "PATCH"] == []


async def test_suspend_then_resume_patch_only_spec_suspend(env):
    seed(env)
    plan_id = (await ask(env, "suspend")).json()["plan_id"]

    r = await apply(env, plan_id)

    assert r.status_code == 200, r.text
    assert r.json()["message"] == "Suspended CronJob demo/nightly."
    assert live(env)["spec"]["suspend"] is True
    [patch] = [w for w in env.fakes["dev-a"].writes if w["method"] == "PATCH"]
    writes = [op for op in patch["body"] if op["op"] != "test"]
    assert writes == [{"op": "add", "path": "/spec/suspend", "value": True}]
    [record] = await records(env)
    assert (record.action, record.kind, record.name, record.outcome) == (
        "suspend",
        CRONJOBS,
        "nightly",
        "succeeded",
    )

    plan_id = (await ask(env, "resume")).json()["plan_id"]
    assert (await apply(env, plan_id)).json()["message"] == "Resumed CronJob demo/nightly."
    assert live(env)["spec"]["suspend"] is False


async def test_suspend_or_resume_that_changes_nothing_is_blocked(env):
    seed(env, suspend=True)
    r = await ask(env, "suspend")
    assert r.json()["blocked"] == ["CronJob nightly is already suspended."]
    assert (await apply(env, r.json()["plan_id"])).status_code == 422

    seed(env)  # not suspended: no spec.suspend at all
    r = await ask(env, "resume")
    assert r.json()["blocked"] == ["CronJob nightly is not suspended."]
    assert await records(env) == []


async def test_a_change_between_preview_and_apply_is_refused(env):
    seed(env)
    plan_id = (await ask(env, "suspend")).json()["plan_id"]
    await changed_elsewhere(env, {"spec": {"schedule": "5 4 * * *"}})

    r = await apply(env, plan_id)

    assert r.status_code == 409
    assert (
        r.json()["detail"]
        == "CronJob nightly changed since you reviewed this change. Review it again."
    )
    assert "suspend" not in live(env)["spec"]


async def test_a_replaced_cronjob_is_not_touched(env):
    seed(env)
    plan_id = (await ask(env, "suspend")).json()["plan_id"]
    seed(env, uid="u-other")  # deleted and created again under the same name

    assert (await apply(env, plan_id)).status_code == 409
    assert "suspend" not in live(env)["spec"]


async def test_suspend_twice_with_one_review_changes_once(env):
    seed(env)
    plan_id = (await ask(env, "suspend")).json()["plan_id"]

    first, second = await asyncio.gather(apply(env, plan_id), apply(env, plan_id))

    assert sorted([first.status_code, second.status_code]) == [200, 404]
    assert len([w for w in env.fakes["dev-a"].writes if w["method"] == "PATCH"]) == 1


# --- run now --------------------------------------------------------------------------------


async def test_run_now_plan_shows_the_job_and_creates_nothing(env):
    seed(env)

    r = await ask(env, "run_now")

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["title"] == "Run CronJob nightly now"
    assert body["summary"] == [
        "Creates one Job from the job template. The schedule is not changed."
    ]
    assert body["warnings"] == [] and body["blocked"] == []
    assert body["apply_label"] == "Run now"
    assert body["diff"]["before"] == "" and "kind: Job" in body["diff"]["after"]
    assert jobs(env) == []


async def test_run_now_creates_the_job_as_kubectl_does(env):
    seed(env)
    plan_id = (await ask(env, "run_now")).json()["plan_id"]

    r = await apply(env, plan_id)

    assert r.status_code == 200, r.text
    [job] = jobs(env)
    md = job["metadata"]
    assert md["name"].startswith("nightly-manual-") and len(md["name"]) <= 63
    assert md["namespace"] == "demo"
    assert md["annotations"] == {"team": "ops", "cronjob.kubernetes.io/instantiate": "manual"}
    assert md["labels"] == {"tier": "batch"}
    assert md["ownerReferences"] == [
        {
            "apiVersion": "batch/v1",
            "kind": "CronJob",
            "name": "nightly",
            "uid": "u-cj",
            "controller": True,
        }
    ]
    assert job["spec"] == live(env)["spec"]["jobTemplate"]["spec"]
    body = r.json()
    assert body["message"] == f"Started Job {md['name']} from CronJob demo/nightly."
    assert body["opens"] == {"kind_key": JOBS, "namespace": "demo", "name": md["name"]}
    assert "suspend" not in live(env)["spec"]  # the CronJob itself is left as it was
    [record] = await records(env)
    assert (record.action, record.name, record.outcome) == ("run_now", "nightly", "succeeded")


async def test_run_now_works_while_suspended_and_says_so(env):
    seed(env, suspend=True)

    r = await ask(env, "run_now")

    assert (
        r.json()["summary"][-1]
        == "It is suspended: it stays suspended, and only this one Job runs."
    )
    assert (await apply(env, r.json()["plan_id"])).status_code == 200
    assert len(jobs(env)) == 1 and live(env)["spec"]["suspend"] is True


async def test_run_now_with_forbid_and_a_running_job_warns(env):
    seed(env, policy="Forbid", active=1)

    r = await ask(env, "run_now")

    forbid = (
        "The concurrency policy is Forbid and 1 Job from this CronJob is running: "
        "the new Job runs at the same time."
    )
    assert r.json()["warnings"] == [forbid]
    # A Job between retries has no active pod and is not finished: it still counts.
    job = next(iter(env.fakes["dev-a"].objects[JOBS].values()))
    job["status"] = {}
    assert (await ask(env, "run_now")).json()["warnings"] == [forbid]
    job["status"] = {"conditions": [{"type": "Complete", "status": "True"}]}
    assert (await ask(env, "run_now")).json()["warnings"] == []
    env.fakes["dev-a"].objects[JOBS].clear()
    seed(env, policy="Forbid", active=0)
    assert (await ask(env, "run_now")).json()["warnings"] == []
    seed(env, policy="Allow", active=2)
    assert (await ask(env, "run_now")).json()["warnings"] == []


async def test_run_now_names_fit_63_characters_and_do_not_collide(env):
    long = "a" * 52  # the longest a CronJob name may be
    seed(env, name=long)
    names = set()
    for _ in range(2):
        plan_id = (await ask(env, "run_now", name=long)).json()["plan_id"]
        assert (await apply(env, plan_id)).status_code == 200
    for job in jobs(env):
        names.add(job["metadata"]["name"])
        assert len(job["metadata"]["name"]) <= 63
        assert job["metadata"]["name"].startswith("a" * 50 + "-manual-")
    assert len(names) == 2


async def test_run_now_twice_with_one_review_makes_one_job(env):
    seed(env)
    plan_id = (await ask(env, "run_now")).json()["plan_id"]

    first, second = await asyncio.gather(apply(env, plan_id), apply(env, plan_id))

    assert sorted([first.status_code, second.status_code]) == [200, 404]
    assert len(jobs(env)) == 1


async def test_run_now_after_the_cronjob_changed_is_refused(env):
    seed(env)
    plan_id = (await ask(env, "run_now")).json()["plan_id"]
    await changed_elsewhere(env, {"spec": {"schedule": "5 4 * * *"}})

    r = await apply(env, plan_id)

    assert r.status_code == 409
    assert jobs(env) == []


async def test_run_now_refusal_from_the_cluster_is_said_in_words(env):
    seed(env)
    planned = (await ask(env, "run_now")).json()
    name = yaml.safe_load(planned["diff"]["after"])["metadata"]["name"]
    env.fakes["dev-a"].create_refusals = {
        name: (403, 'jobs.batch is forbidden: User "x" cannot create resource "jobs"')
    }

    r = await apply(env, planned["plan_id"])

    assert r.status_code == 403
    assert "forbidden" in r.json()["detail"] and jobs(env) == []
    [record] = await records(env)
    assert record.outcome == "failed"


# --- roles and production -------------------------------------------------------------------


@pytest.mark.parametrize("action", ["suspend", "resume", "run_now"])
async def test_a_viewer_may_not_plan_it(env, action):
    seed(env, suspend=action == "resume")
    viewer = person(Grant("viewer", "kubernetes", env.ids["dev-a"]))
    async with as_caller(env, viewer) as client:
        body = {
            "action": action,
            "target": {
                "cluster_id": env.ids["dev-a"],
                "kind_key": CRONJOBS,
                "namespace": "demo",
                "name": "nightly",
            },
        }
        r = await client.post("/api/actions/plan", json=body)
    assert r.status_code == 403
    assert r.json()["detail"]["message"] == "You need Operator on demo in dev-a."


async def test_the_same_protection_as_restart_on_production(env):
    seed(env, cluster="prod-east")

    for action in ("suspend", "run_now"):
        r = await ask(env, action, cluster="prod-east")
        assert r.status_code == 200, r.text
        assert r.json()["warnings"][0] == "This is a production cluster."


async def test_only_cronjobs_can_be_asked(env):
    r = await plan(env, "run_now", kind_key="deployments.apps", name="web")
    assert r.status_code == 422
    assert r.json()["detail"] == "Can't run_now deployments.apps."
