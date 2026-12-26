import logging

import pytest

from tests.cloud.test_store import cloud_db as cloud_db  # noqa: PLC0414 (shared fixture)
from tests.clusters.test_kubeconfig import kc


async def test_reimport_is_idempotent_and_updates_credentials(registry):
    text = kc([("aks-prod-weu", "https://p.hcp.westeurope.azmk8s.io", None)])
    first = await registry.upsert_from_kubeconfig(text, rewrite_loopback=False, source="file")
    second = await registry.upsert_from_kubeconfig(
        text.replace("token: t", "token: t2"), rewrite_loopback=False, source="file"
    )
    assert [c.id for c in first] == [c.id for c in second]
    assert len(await registry.list()) == 1
    assert (await registry.get_kubeconfig(first[0].id))["users"][0]["user"]["token"] == "t2"


async def test_list_orders_production_first(registry):
    await registry.upsert_from_kubeconfig(
        kc([("a-dev", "https://a", None), ("z-prod", "https://z", None)]),
        rewrite_loopback=False,
        source="file",
    )
    assert [c.name for c in await registry.list()] == ["z-prod", "a-dev"]


async def test_get_unknown_raises_key_error(registry):
    with pytest.raises(KeyError):
        await registry.get("nope")
    with pytest.raises(KeyError):
        await registry.get_kubeconfig("nope")


async def test_original_server_is_stored_and_follows_reimport(registry):
    text = kc([("kind-dev", "https://127.0.0.1:6443", None)])
    [info] = await registry.upsert_from_kubeconfig(text, rewrite_loopback=True, source="file")
    assert info.server == "https://host.docker.internal:6443"
    assert info.original_server == "https://127.0.0.1:6443"
    assert (await registry.list())[0].original_server == "https://127.0.0.1:6443"
    assert (await registry.get(info.id)).original_server == "https://127.0.0.1:6443"
    [plain] = await registry.upsert_from_kubeconfig(
        kc([("lab", "https://k8s.lab:6443", None)]), rewrite_loopback=True, source="file"
    )
    assert plain.original_server is None


async def test_recreated_kind_cluster_updates_server_in_place(registry):
    [first] = await registry.upsert_from_kubeconfig(
        kc([("kind-dev", "https://127.0.0.1:41001", None)]), rewrite_loopback=False, source="file"
    )
    [second] = await registry.upsert_from_kubeconfig(
        kc([("kind-dev", "https://127.0.0.1:52002", None)]), rewrite_loopback=False, source="file"
    )
    [only] = await registry.list()
    assert second.id == first.id == only.id
    assert only.server == "https://127.0.0.1:52002"
    kubeconfig = await registry.get_kubeconfig(only.id)
    assert kubeconfig["clusters"][0]["cluster"]["server"] == "https://127.0.0.1:52002"


async def test_same_context_from_file_and_upload_are_separate_clusters(registry):
    text = kc([("kind-dev", "https://127.0.0.1:6443", None)])
    [file] = await registry.upsert_from_kubeconfig(text, rewrite_loopback=False, source="file")
    [upload] = await registry.upsert_from_kubeconfig(text, rewrite_loopback=False, source="upload")
    assert file.id != upload.id and len(await registry.list()) == 2


async def test_reconcile_removes_vanished_file_contexts_only(registry):
    files = await registry.upsert_from_kubeconfig(
        kc([("kept", "https://k", None), ("gone", "https://g", None)]),
        rewrite_loopback=False,
        source="file",
    )
    [upload] = await registry.upsert_from_kubeconfig(
        kc([("uploaded", "https://u", None)]), rewrite_loopback=False, source="upload"
    )
    gone_id = next(c.id for c in files if c.context_name == "gone")
    assert await registry.reconcile_files({"kept"}) == [gone_id]
    assert sorted(c.name for c in await registry.list()) == ["kept", "uploaded"]
    assert (await registry.get(upload.id)).name == "uploaded"
    assert await registry.reconcile_files({"kept"}) == []


async def test_delete_removes_the_cluster(registry):
    [info] = await registry.upsert_from_kubeconfig(
        kc([("lab", "https://k8s.lab:6443", None)]), rewrite_loopback=False, source="upload"
    )
    await registry.delete(info.id)
    assert await registry.list() == []
    with pytest.raises(KeyError):
        await registry.get(info.id)


async def test_delete_unknown_is_keyerror(registry):
    with pytest.raises(KeyError):
        await registry.delete("nope")


async def test_upload_of_a_known_context_on_another_server_conflicts(registry):
    from omnikrux.clusters.registry import ClusterConflict

    [original] = await registry.upsert_from_kubeconfig(
        kc([("lab", "https://lab-a:6443", None)]), rewrite_loopback=False, source="upload"
    )
    with pytest.raises(ClusterConflict) as caught:
        await registry.upsert_from_kubeconfig(
            kc([("other", "https://other:6443", None), ("lab", "https://lab-b:6443", None)]),
            rewrite_loopback=False,
            source="upload",
        )
    assert isinstance(caught.value, ValueError)
    assert str(caught.value) == (
        "A cluster called lab was already uploaded for https://lab-a:6443."
        " Remove it first to replace it."
    )
    # The whole upload is rejected: nothing from it is stored, the original is untouched.
    assert [(c.id, c.server) for c in await registry.list()] == [
        (original.id, "https://lab-a:6443")
    ]


async def test_upload_of_a_known_context_on_the_same_server_updates_in_place(registry):
    text = kc([("lab", "https://lab-a:6443", None)])
    [first] = await registry.upsert_from_kubeconfig(text, rewrite_loopback=False, source="upload")
    [second] = await registry.upsert_from_kubeconfig(
        text.replace("token: t", "token: t2"), rewrite_loopback=False, source="upload"
    )
    assert second.id == first.id and len(await registry.list()) == 1
    assert (await registry.get_kubeconfig(first.id))["users"][0]["user"]["token"] == "t2"


async def test_reconcile_logs_the_removed_context_names(registry, caplog):
    await registry.upsert_from_kubeconfig(
        kc([("kept", "https://k", None), ("gone", "https://g", None)]),
        rewrite_loopback=False,
        source="file",
    )
    with caplog.at_level(logging.WARNING, logger="omnikrux.clusters.registry"):
        await registry.reconcile_files({"kept"})
    [warning] = [r for r in caplog.records if r.name == "omnikrux.clusters.registry"]
    assert warning.levelno == logging.WARNING and "gone" in warning.getMessage()
    assert "kept" not in warning.getMessage()


async def test_a_cluster_added_again_stays_read_only(cloud_db):
    from tests.cloud.test_store import account, add, found

    store, registry, _ = cloud_db
    first = await add(registry, await account(store), found())
    text = kc([("same", first.server, None), ("other", "https://other.example.test", None)])
    await registry.set_read_only(first.id, True)
    added = await registry.upsert_from_kubeconfig(text, rewrite_loopback=False, source="upload")
    assert {c.name: c.read_only for c in added} == {"same": True, "other": False}
    [same] = [c for c in added if c.name == "same"]
    await registry.set_read_only(first.id, False)
    await registry.set_read_only(same.id, True)
    assert (await add(registry, await account(store, "aws"), found("again"))).read_only


async def test_cloud_cluster_identity_is_resource_id(cloud_db):
    from dataclasses import replace

    from omnikrux.clusters.models import Provider
    from tests.cloud.test_store import account, add, found

    store, registry, _ = cloud_db
    azure, aws = await account(store), await account(store, "aws")
    a, b = found("azure-resource"), found("aws-resource")
    first, second = await add(registry, azure, a), await add(registry, aws, b)
    assert first.name == second.name == "prod"
    assert first.provider == Provider.AKS and second.provider == Provider.EKS
    assert first.id != second.id
    renamed = await add(registry, azure, replace(a, name="renamed"))
    assert renamed.id == first.id and len(await registry.list()) == 2
    assert renamed.name == "renamed" and renamed.context_name == a.resource_id
    assert renamed.cloud_account_id == azure.id and renamed.source == "cloud"
    ref = await registry.cloud_ref(first.id)
    assert ref.resource_id == a.resource_id and ref.details == a.details and ref.name == "renamed"


async def test_cloud_cluster_kubeconfig_has_no_user_credentials(cloud_db):
    from tests.cloud.test_store import account, add, found

    store, registry, _ = cloud_db
    owner = await account(store)
    cluster = found()
    info = await add(registry, owner, cluster, ca_data="synthetic-ca")
    kubeconfig = await registry.get_kubeconfig(info.id)
    assert kubeconfig["users"][0]["user"] == {}
    assert kubeconfig["clusters"][0]["cluster"] == {
        "server": info.server,
        "certificate-authority-data": "synthetic-ca",
    }
    assert (
        len(kubeconfig["users"]) == len(kubeconfig["clusters"]) == len(kubeconfig["contexts"]) == 1
    )
    assert kubeconfig["current-context"] == cluster.resource_id


async def test_reconcile_files_keeps_cloud_clusters(cloud_db):
    from tests.cloud.test_store import account, add, found

    store, registry, _ = cloud_db
    owner = await account(store)
    cloud = await add(registry, owner, found())
    [local] = await registry.upsert_from_kubeconfig(
        kc([("local", "https://cluster.example.test", None)]), rewrite_loopback=False, source="file"
    )
    assert await registry.cloud_ref(local.id) is None
    assert await registry.reconcile_files(set()) == [local.id]
    assert await registry.list() == [cloud]
    with pytest.raises(KeyError):
        await registry.cloud_ref(local.id)


async def test_cloud_cluster_upsert_rejects_removed_account(cloud_db):
    from tests.cloud.test_store import account, add, found

    store, registry, _ = cloud_db
    owner = await account(store)
    await store.delete(owner.id)
    with pytest.raises(KeyError):
        await add(registry, owner, found())
    assert await registry.list() == []


async def test_cloud_cluster_upsert_rejects_wrong_account_provider(cloud_db):
    from dataclasses import replace

    from tests.cloud.test_store import account, add, found

    store, registry, _ = cloud_db
    owner = await account(store)
    with pytest.raises(KeyError):
        await add(registry, replace(owner, provider="aws"), found())
    assert await registry.list() == []
