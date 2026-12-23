import copy

import pytest
from pydantic import ValidationError

from omnikrux.appkit_assistant import Pack, _owner, fill_path, pack_path, validate_pack
from omnikrux.hub import APP_NEEDS, APP_PREFIXES, KNOWN_APPS

SAMPLE = {
    "app": "kubernetes",
    "version": "1.4.0",
    "summary": "Clusters, workloads and their state.",
    "instructions": "Name the cluster and namespace of every object.",
    "tools": [
        {
            "name": "list_workloads",
            "description": "Workloads in one namespace.",
            "args_schema": {
                "type": "object",
                "properties": {
                    "cluster": {"type": "string"},
                    "namespace": {"type": "string", "maxLength": 63},
                },
                "required": ["cluster"],
                "additionalProperties": False,
            },
            "method": "GET",
            "path": "/api/clusters/{cluster}/workloads",
            "shape": {
                "keep": ["name", "metadata.namespace", "status"],
                "limit": 50,
                "items": "items",
                "coverage": "partial",
            },
        }
    ],
    "changes": [
        {
            "kind": "scale",
            "description": "Set the replicas of a Deployment or StatefulSet.",
            "args_schema": {
                "type": "object",
                "properties": {
                    "action": {"const": "scale"},
                    "target": {"type": "object"},
                    "params": {"type": "object"},
                },
                "required": ["action", "target", "params"],
                "additionalProperties": False,
            },
            "plan": {"method": "POST", "path": "/api/actions/plan"},
            "destructive": False,
        }
    ],
    "related": {"path": "/internal/hub/related"},
}


def edited(change):
    pack = copy.deepcopy(SAMPLE)
    change(pack)
    return pack


def test_a_sample_pack_validates_and_has_a_json_schema():
    pack = validate_pack(SAMPLE)
    assert pack.tools[0].shape.coverage == "partial"
    assert Pack.model_json_schema()["title"] == "Pack"


@pytest.mark.parametrize(
    "change",
    [
        # a read tool that is not a GET
        lambda p: p["tools"][0].update(method="POST"),
        # a change without a plan path, or pointing at a write instead of a plan step
        lambda p: p["changes"][0].pop("plan"),
        lambda p: p["changes"][0]["plan"].pop("path"),
        lambda p: p["changes"][0]["plan"].update(path="/api/actions/abc/apply"),
        lambda p: p["changes"][0]["plan"].update(method="DELETE"),
        lambda p: p["changes"][0].pop("destructive"),
        # paths outside the app's own, or climbing out of them
        lambda p: p["tools"][0].update(path="/api/monitoring/alerts"),
        lambda p: p["tools"][0].update(path="/api/actions/monitoring-x"),
        lambda p: p["tools"][0].update(path="/internal/hub/related"),
        lambda p: p["tools"][0].update(path="/api/resources/../hub/people"),
        lambda p: p["tools"][0].update(path="/api/resources?all=1"),
        lambda p: p["tools"][0].update(path="/api/clusters/{cluster}/uses"),
        # a path place the model may leave out
        lambda p: p["tools"][0]["args_schema"]["required"].clear(),
        # read args are flat values, and say no more
        lambda p: p["tools"][0]["args_schema"]["properties"].update(q={"type": "object"}),
        lambda p: p["tools"][0]["args_schema"].pop("additionalProperties"),
        lambda p: p["tools"][0]["args_schema"]["required"].append("nope"),
        # a kept secret, or no coverage said at all
        lambda p: p["tools"][0]["shape"]["keep"].append("spec.password"),
        lambda p: p["tools"][0]["shape"]["keep"].append("stringData.db"),
        lambda p: p["tools"][0]["shape"]["keep"].append("auth.client_secret"),
        lambda p: p["tools"][0]["shape"].pop("coverage"),
        lambda p: p["tools"][0]["shape"].update(limit=201),
        # repeats, unknown fields, related where the hub never asks
        lambda p: p["tools"].append(copy.deepcopy(p["tools"][0])),
        lambda p: p["changes"].append(copy.deepcopy(p["changes"][0])),
        lambda p: p.update(extra=1),
        lambda p: p.pop("related"),
        lambda p: p.update(related={"path": "/api/kubernetes/related"}),
        # only the apps the assistant reads, never itself
        lambda p: p.update(app="assistant", tools=[], changes=[], related=None),
        lambda p: p.update(app="someone-else", tools=[], changes=[], related=None),
    ],
)
def test_a_pack_outside_the_contract_is_refused(change):
    with pytest.raises(ValidationError):
        validate_pack(edited(change))


def test_an_app_without_related_leaves_it_out():
    pack = {"app": "email", "version": "1.0.0", "summary": "Mail.", "instructions": ""}
    assert validate_pack({**pack, "tools": []}).related is None
    with pytest.raises(ValidationError):
        validate_pack({**pack, "tools": [], "related": {"path": "/internal/hub/related"}})


def test_the_hub_knows_the_assistant_and_every_pack_path_reaches_its_app():
    assert KNOWN_APPS["assistant"] == "OmniKrux assistant" and APP_NEEDS["assistant"] == set()
    assert _owner("/api/assistant/turns") == "assistant"
    for app in APP_PREFIXES:
        assert _owner(pack_path(app)) == app


def test_a_filled_path_stays_one_segment_per_value_and_in_its_app():
    assert fill_path("kubernetes", "/api/clusters/{c}/pods", {"c": "prod eu"}) == (
        "/api/clusters/prod%20eu/pods"
    )
    for path, args in [
        ("/api/actions/{id}", {"id": "monitoring-x"}),  # another app's prefix
        ("/api/clusters/{c}/{view}", {"c": "prod", "view": "uses"}),  # the hub's own path
        ("/api/clusters/{c}/pods", {"c": "a/b"}),
        ("/api/clusters/{c}/pods", {"c": ".."}),
        ("/api/clusters/{c}/pods", {}),
    ]:
        with pytest.raises(ValueError):
            fill_path("kubernetes", path, args)


THIRD = {
    "app": "email",
    "version": "1.0.0",
    "summary": "Mail.",
    "instructions": "",
    "tools": [],
    "changes": [
        {
            "kind": "folder_rename",
            "description": "Rename a folder.",
            "args_schema": {
                "type": "object",
                "properties": {"id": {"type": "string"}, "name": {"type": "string"}},
                "required": ["id", "name"],
                "additionalProperties": False,
            },
            "plan": {"method": "POST", "path": "/api/email/folders/{id}/plan"},
            "apply": {"method": "PATCH", "path": "/api/email/folders/{id}"},
            "destructive": False,
        }
    ],
}


def test_a_change_names_its_own_write_route_to_apply():
    assert validate_pack(THIRD).changes[0].apply.method == "PATCH"
    for method in ("POST", "PUT", "DELETE"):
        third = copy.deepcopy(THIRD)
        third["changes"][0]["apply"]["method"] = method
        validate_pack(third)


@pytest.mark.parametrize(
    "apply",
    [
        {"method": "PATCH", "path": "/api/monitoring/dashboards/{id}"},  # another app's path
        {"method": "PATCH", "path": "/api/hub/people/{id}"},  # the hub's own
        {"method": "PATCH", "path": "/api/email/folders/{other}"},  # a place not required
        {"method": "PATCH", "path": "/api/email/folders/../hub"},
        {"method": "GET", "path": "/api/email/folders/{id}"},
        {"method": "PATCH"},
    ],
)
def test_an_apply_outside_the_app_is_refused(apply):
    third = copy.deepcopy(THIRD)
    third["changes"][0]["apply"] = apply
    with pytest.raises(ValidationError):
        validate_pack(third)


def test_kubernetes_changes_have_no_apply_and_then_is_the_assistants_own():
    with pytest.raises(ValidationError):
        validate_pack(edited(lambda p: p["changes"][0].update(
            apply={"method": "POST", "path": "/api/actions"})))  # fmt: skip
    third = copy.deepcopy(THIRD)
    third["changes"][0]["args_schema"]["properties"]["then"] = {"type": "string"}
    with pytest.raises(ValidationError):
        validate_pack(third)
