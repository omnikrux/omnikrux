"""The cluster facts reader: one failing read ends the others."""

import asyncio

import pytest

from omnikrux.actions.pipeline import ClusterRef
from omnikrux.monitoring.install import facts


async def test_a_failing_read_cancels_the_reads_still_running(monkeypatch):
    started, cancelled = asyncio.Event(), []

    async def slow(_api):
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.append("version")
            raise

    async def fails(_api):
        await started.wait()
        raise RuntimeError("403")

    monkeypatch.setattr(facts, "_kube_version", slow)
    monkeypatch.setattr(facts, "_default_storage_class", fails)

    async def idle(*_args, **_kwargs):
        await asyncio.sleep(30)

    monkeypatch.setattr(facts, "_get_or_none", idle)
    cluster = ClusterRef(id="c", name="c", provider="kubeconfig", environment="dev")
    with pytest.raises(RuntimeError):
        await asyncio.wait_for(facts.read_facts(None, cluster, "monitoring"), 5)
    assert cancelled == ["version"]


def test_release_list_asks_for_the_list_form_of_the_metadata_type():
    # A current API server answers 406 to "PartialObjectMetadata" on a list.
    from omnikrux.monitoring.install.facts import PARTIAL_META

    assert "as=PartialObjectMetadataList;" in PARTIAL_META
