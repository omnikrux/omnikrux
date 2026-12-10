"""Every grade rule fires on its failing case and passes its passing one."""

import pytest

from omnikrux.infra.grade import RULES, Seen, letter, rules_for
from tests.infra.conftest import NOW
from tests.infra.grade_estate import CASES, stored


def test_every_rule_has_cases_and_the_list_is_whole():
    assert set(CASES) == set(RULES)
    assert len(RULES) >= 25
    for rule in RULES.values():
        assert rule.category in ("security", "reliability", "cost", "tidiness")
        assert rule.severity in ("high", "medium", "low")
        assert rule.why and rule.fix and rule.title
        assert {p for pair in CASES[rule.id] for p in ("aws" if pair[0].native_id.startswith("arn:")
                                                      else "azure",)} == set(rule.providers)  # fmt: skip


@pytest.mark.parametrize("rule_id", sorted(CASES))
def test_rule(rule_id):
    rule = RULES[rule_id]
    for bad, good in CASES[rule_id]:
        for found, fires in ((bad, True), (good, False)):
            row, doc = stored(found)
            assert rule in rules_for(row), found.name
            seen = Seen(row, doc, NOW)
            assert rule.when(seen), found.name
            assert rule.fires(seen) is fires, found.name


def test_unread_input_is_not_checked():
    from tests.infra.grade_estate import aws, az

    bucket, _ = stored(aws("acme-unknown", "s3:bucket"))
    assert RULES["public-storage"].fires(Seen(bucket, {}, NOW)) is None
    vault, _ = stored(az("kv-unread", "microsoft.keyvault/vaults"))
    assert RULES["azure-keyvault-purge"].fires(Seen(vault, None, NOW)) is None
    db, doc = stored(aws("db-dev", "rds:db", {"MultiAZ": False}))
    assert not RULES["aws-rds-single-az"].when(Seen(db, doc, NOW))  # production only
    balancer, _ = stored(aws("alb-unread", "elasticloadbalancing:loadbalancer"))
    assert RULES["aws-lb-http"].fires(Seen(balancer, None, NOW)) is None


def test_aurora_zones_and_deletion_protection_are_the_clusters():
    from tests.infra.grade_estate import PROD, aws

    member = {"DBClusterIdentifier": "shop", "MultiAZ": False, "DeletionProtection": False}
    db, doc = stored(aws("aurora-1", "rds:db", member, tags=PROD))
    assert not RULES["aws-rds-single-az"].when(Seen(db, doc, NOW))
    assert not RULES["aws-rds-deletion-protection"].when(Seen(db, doc, NOW))
    cluster, doc = stored(aws("shop", "rds:cluster", {"DBClusterIdentifier": "shop",
                                                      "DeletionProtection": False}, tags=PROD))  # fmt: skip
    assert RULES["aws-rds-deletion-protection"].fires(Seen(cluster, doc, NOW)) is True


def test_letters():
    assert [letter(s) for s in (100, 90, 89, 80, 70, 60, 59, 0, None)] == [
        "A",
        "A",
        "B",
        "B",
        "C",
        "D",
        "F",
        "F",
        None,
    ]
