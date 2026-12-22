"""Suspend, resume and run now of a CronJob.

Suspend and resume patch `spec.suspend` only, with the uid and generation the plan read as `test`
ops (a changed spec bumps the generation). Run now creates one Job from the job template as
`kubectl create job --from=cronjob/<name>` does: the owner reference, the `instantiate`
annotation, a name that fits the 63 characters a Job's label value may have. The name is chosen at
the review, so a repeated apply of one review can only collide with itself."""

import copy
import secrets
import string

from kubernetes_asyncio.client import ApiClient
from kubernetes_asyncio.client.exceptions import ApiException

from omnikrux.actions.delete import controller_of
from omnikrux.actions.pipeline import (
    CONFLICT_STATUS,
    ActionError,
    Applied,
    ApplyContext,
    ClusterRef,
    Planned,
    Target,
)
from omnikrux.actions.workloads import (
    _generation,
    _patch,
    _read,
    _uid,
    _unchanged,
    _where,
)
from omnikrux.kube.connections import kube_error_message
from omnikrux.kube.http import KUBE_ERRORS, call_json
from omnikrux.kube.pods import REQUEST_TIMEOUT
from omnikrux.resources.kinds import KindSpec

KINDS = frozenset({"cronjobs.batch"})
INSTANTIATE = "cronjob.kubernetes.io/instantiate"
MAX_NAME = 63
SUFFIX_LENGTH = 5
ALPHABET = string.ascii_lowercase + string.digits

SUSPEND_MEANS = "No new Jobs start until you resume. Running Jobs go on."
RESUME_MEANS = "New Jobs start again on the schedule."
RUN_MEANS = "Creates one Job from the job template. The schedule is not changed."
WHILE_SUSPENDED = "It is suspended: it stays suspended, and only this one Job runs."
FORBID = "The concurrency policy is Forbid and {running}: the new Job runs at the same time."
ALREADY_SUSPENDED = "CronJob {name} is already suspended."
NOT_SUSPENDED = "CronJob {name} is not suspended."
NAME_TAKEN = "A Job with that name exists already. Review it again."


def manual_name(cronjob: str, suffix: str) -> str:
    """`<cronjob>-manual-<suffix>`, the CronJob's name cut so that all of it fits 63 characters."""
    tail = f"-manual-{suffix}"
    return cronjob[: MAX_NAME - len(tail)].rstrip("-.") + tail


def _suspended(obj: dict) -> bool:
    return (obj.get("spec") or {}).get("suspend") is True


class _Suspend:
    suspend: bool
    verb: str
    done: str
    means: str
    unchanged: str
    kinds = KINDS

    async def plan(
        self, api: ApiClient, spec: KindSpec, target: Target, params: dict, *, cluster: ClusterRef
    ) -> Planned:
        live = await _read(api, spec, target)
        after = copy.deepcopy(live)
        after.setdefault("spec", {})["suspend"] = self.suspend
        return Planned(
            title=f"{self.verb} {spec.kind} {target.name}",
            summary=[self.means],
            blocked=[self.unchanged.format(name=target.name)]
            if _suspended(live) == self.suspend
            else [],
            before=live,
            after=after,
            apply_label=self.verb,
            state={"uid": _uid(live), "generation": _generation(live)},
        )

    async def apply(
        self, ctx: ApplyContext, target: Target, spec: KindSpec, planned: Planned
    ) -> Applied:
        # `add` also sets a field the object never had.
        op = {"op": "add", "path": "/spec/suspend", "value": self.suspend}
        await _patch(ctx.api, spec, target, [*_unchanged(planned.state), op])
        return Applied(f"{self.done} {spec.kind} {_where(target)}.")


class SuspendAction(_Suspend):
    suspend = True
    verb = "Suspend"
    done = "Suspended"
    means = SUSPEND_MEANS
    unchanged = ALREADY_SUSPENDED


class ResumeAction(_Suspend):
    suspend = False
    verb = "Resume"
    done = "Resumed"
    means = RESUME_MEANS
    unchanged = NOT_SUSPENDED


def _jobs_path(spec: KindSpec, namespace: str | None) -> str:
    return spec.object_path(namespace, "x").rsplit("/", 2)[0] + "/jobs"


def build_job(cronjob: dict, name: str) -> dict:
    """The Job `kubectl create job --from` makes: the template's metadata and spec, owned by the
    CronJob, marked as made by hand."""
    md = cronjob.get("metadata") or {}
    template = (cronjob.get("spec") or {}).get("jobTemplate") or {}
    tmd = template.get("metadata") or {}
    return {
        "apiVersion": "batch/v1",
        "kind": "Job",
        "metadata": {
            "name": name,
            "namespace": md.get("namespace"),
            "labels": copy.deepcopy(tmd.get("labels") or {}),
            "annotations": {**copy.deepcopy(tmd.get("annotations") or {}), INSTANTIATE: "manual"},
            "ownerReferences": [
                {
                    "apiVersion": "batch/v1",
                    "kind": "CronJob",
                    "name": md.get("name"),
                    "uid": md.get("uid"),
                    "controller": True,
                }
            ],
        },
        "spec": copy.deepcopy(template.get("spec") or {}),
    }


async def _running_jobs(api: ApiClient, spec: KindSpec, target: Target, cronjob: dict) -> int:
    """Jobs this CronJob owns that are not finished. Read from the Jobs: `status.active` of the CronJob
    leaves out the ones started by hand, and a Job between retries has no active pod yet."""
    path = _jobs_path(spec, target.namespace)
    items = (await call_json(api, "GET", path, timeout=REQUEST_TIMEOUT)).get("items") or []
    uid = _uid(cronjob)
    count = 0
    for job in items:
        if (controller_of(job) or {}).get("uid") == uid:
            done = {
                c.get("type")
                for c in (job.get("status") or {}).get("conditions") or []
                if c.get("status") == "True"
            }
            count += not done & {"Complete", "Failed"}
    return count


async def _exists(api: ApiClient, spec: KindSpec, target: Target, job: dict) -> bool:
    path = f"{_jobs_path(spec, target.namespace)}/{job['metadata']['name']}"
    try:
        made = await call_json(api, "GET", path, timeout=REQUEST_TIMEOUT)
    except KUBE_ERRORS:
        return False
    owner = job["metadata"]["ownerReferences"][0]["uid"]
    return (controller_of(made) or {}).get("uid") == owner


class RunNowAction:
    kinds = KINDS

    async def plan(
        self, api: ApiClient, spec: KindSpec, target: Target, params: dict, *, cluster: ClusterRef
    ) -> Planned:
        live = await _read(api, spec, target)
        suffix = "".join(secrets.choice(ALPHABET) for _ in range(SUFFIX_LENGTH))
        name = manual_name(target.name, suffix)
        job = build_job(live, name)
        # The cluster's own refusals (access, quota, admission) are read now, not after a click.
        await call_json(
            api,
            "POST",
            _jobs_path(spec, target.namespace),
            timeout=REQUEST_TIMEOUT,
            query=(("dryRun", "All"),),
            body=job,
        )
        summary = [RUN_MEANS]
        if _suspended(live):
            summary.append(WHILE_SUSPENDED)
        forbid = (live.get("spec") or {}).get("concurrencyPolicy") == "Forbid"
        warnings = []
        running = 0
        if forbid:
            try:
                running = await _running_jobs(api, spec, target, live)
            except KUBE_ERRORS as exc:
                warnings.append(
                    kube_error_message(exc, f"check for running Jobs of CronJob {target.name}")
                )
        if running:
            who = "1 Job from this CronJob is running"
            if running > 1:
                who = f"{running} Jobs from this CronJob are running"
            warnings.append(FORBID.format(running=who))
        return Planned(
            title=f"Run {spec.kind} {target.name} now",
            summary=summary,
            warnings=warnings,
            before=None,
            after=job,
            apply_label="Run now",
            state={"uid": _uid(live), "generation": _generation(live), "job": job},
        )

    async def apply(
        self, ctx: ApplyContext, target: Target, spec: KindSpec, planned: Planned
    ) -> Applied:
        state = planned.state
        now = await _read(ctx.api, spec, target)
        if _uid(now) != state["uid"] or _generation(now) != state["generation"]:
            raise ApiException(status=CONFLICT_STATUS, reason="the CronJob changed")
        job = state["job"]
        try:
            await call_json(
                ctx.api,
                "POST",
                _jobs_path(spec, target.namespace),
                timeout=REQUEST_TIMEOUT,
                body=job,
            )
        except ApiException as exc:
            if exc.status == CONFLICT_STATUS:  # a create is its own precondition: the name is taken
                raise ActionError(CONFLICT_STATUS, NAME_TAKEN) from exc
            raise
        except KUBE_ERRORS:
            # The answer may have been lost after the Job was made: look before saying it failed.
            if not await _exists(ctx.api, spec, target, job):
                raise
        name = job["metadata"]["name"]
        return Applied(
            f"Started Job {name} from {spec.kind} {_where(target)}.",
            opens={"kind_key": "jobs.batch", "namespace": target.namespace, "name": name},
        )
