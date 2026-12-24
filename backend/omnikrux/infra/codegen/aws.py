"""AWS: neutral definitions as hashicorp/aws resources."""

import json
import re
from dataclasses import fields

from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.infra.codegen.base import Broken, One, ident, is_cidr, span
from omnikrux.infra.codegen.disks import SLOT
from omnikrux.infra.codegen.hcl import Ref

SOURCE, VERSION = "hashicorp/aws", "6.73.0"


def provider(region: str, scope) -> dict:
    return {"region": "us-east-1" if region in ("", "global") else region}


# The provider's name of every service the code below touches, and the endpoint that overrides it.
_SERVICES = {"acm": "aws_acm", "ec2": "aws_ec2", "eks": "aws_eks", "elbv2": "aws_elbv2",
             "iam": "aws_iam", "rds": "aws_rds", "route53": "aws_route53", "s3": "aws_s3",
             "s3control": "aws_s3", "sts": "aws_sts"}  # fmt: skip


def _faked(endpoints: CloudEndpoints) -> bool:
    """Whether OMNIKRUX_CLOUD_ENDPOINTS points AWS at a fake. Half a fake is refused: the other
    half would send the keys to the real AWS."""
    changed = {
        f.name
        for f in fields(endpoints)
        if f.name.startswith("aws_") and getattr(endpoints, f.name) != f.default
    }
    missing = sorted(set(_SERVICES.values()) - changed)
    if changed and missing:
        raise ValueError(f"OMNIKRUX_CLOUD_ENDPOINTS must also set {', '.join(missing)}.")
    return bool(changed)


def local(endpoints: CloudEndpoints, region: str) -> dict:
    """Extra `provider "aws"` arguments against a local fake AWS; none without an override."""
    if not _faked(endpoints):
        return {}
    return {
        "skip_credentials_validation": True,
        "skip_requesting_account_id": True,
        "skip_metadata_api_check": "true",
        "s3_use_path_style": True,
        "endpoints": [{name: endpoints.url(of, region) for name, of in _SERVICES.items()}],
    }


def local_env(endpoints: CloudEndpoints) -> dict[str, str]:
    """The catch-all for a run: a service or a saved plan with no endpoint of its own stays local."""
    if not _faked(endpoints):
        return {}
    return {"AWS_ENDPOINT_URL": endpoints.url("aws_sts", "us-east-1")}


def stale(endpoints: CloudEndpoints, code: dict[str, str]) -> bool:
    """A saved plan carries the provider it was made with: refuse it once the override changed."""
    planned = any(re.search(r"(?m)^\s*s3_use_path_style\s*=", text) for text in code.values())
    return planned != _faked(endpoints)


def _subnet_refs(o: One, network: dict | None, public: bool | None = None) -> list[Ref]:
    return [Ref(f"aws_subnet.{s}.id") for s in o.subnets(network, public)]


def _vpc(network: dict | None) -> Ref | None:
    return Ref(f"aws_vpc.{ident(network['key'])}.id") if network else None


def _groups(o: One) -> list[Ref] | None:
    found = [
        Ref(f"aws_security_group.{ident(f['key'])}.id") for f in o.linked("firewall", "firewall")
    ]
    return found or None


def vm(o: One) -> None:
    public = o.core.get("public_ip")
    subnets = _subnet_refs(o, o.network(), bool(public))
    disk = o.core.get("disk_gb")
    o.resource("aws_instance", {
        "ami": o.core.get("image"),
        "instance_type": o.core.get("size"),
        "subnet_id": subnets[0] if subnets else None,
        "vpc_security_group_ids": _groups(o),
        "associate_public_ip_address": o.new(public),
        "root_block_device": [{"volume_size": disk, "encrypted": o.new(True)}] if disk else None,
        "tags": o.tags(Name=o.name()),
    }, extras=True)  # fmt: skip


DEVICES = "fghijklmnop"  # what AWS keeps for data disks


def disk(o: One) -> None:
    vm_ = o.one("attach", "vm")
    zone = f"aws_instance.{ident(vm_['key'])}.availability_zone" if vm_ else None
    ref = o.resource("aws_ebs_volume", {
        "availability_zone": Ref(zone) if zone else o.new(f"{o.region}a"),
        "size": o.core.get("size_gb"),
        "type": o.core.get("disk_type"),
        "encrypted": o.new(True),
        "final_snapshot": True,
        "tags": o.tags(Name=o.name()),
    }, extras=True, keep=("encrypted",))  # fmt: skip
    if vm_:
        slot = (o.d.get("extras") or {}).get(SLOT) or 1
        if slot > len(DEVICES):
            raise Broken(f"{o.key}: an AWS machine takes eleven data disks here")
        o.resource("aws_volume_attachment", {
            "device_name": f"/dev/sd{DEVICES[slot - 1]}",
            "volume_id": Ref(f"{ref}.id"),
            "instance_id": Ref(f"aws_instance.{ident(vm_['key'])}.id"),
        })  # fmt: skip


def network(o: One) -> None:
    vpc = o.resource("aws_vpc", {
        "cidr_block": o.core.get("cidr"),
        "enable_dns_hostnames": o.new(True),
        "tags": o.tags(Name=o.name()),
    }, extras=True)  # fmt: skip
    public = []
    for i, s in enumerate(o.core.get("subnets") or []):
        # load balancers and EKS need two zones, so subnets without one take turns
        zone = s.get("zone") or f"{o.region}{'ab'[i % 2]}"
        ref = o.resource("aws_subnet", {
            "vpc_id": Ref(f"{vpc}.id"),
            "cidr_block": s.get("cidr"),
            "availability_zone": zone,
            "map_public_ip_on_launch": bool(s.get("public")),
            "tags": o.tags(Name=o.name(suffix=s.get("name"))),
        }, suffix=s.get("name"))  # fmt: skip
        if s.get("public"):
            public.append((s.get("name"), ref))
    if public:
        gateway = o.resource(
            "aws_internet_gateway", {"vpc_id": Ref(f"{vpc}.id"), "tags": o.tags(Name=o.name())}
        )
        table = o.resource("aws_route_table", {
            "vpc_id": Ref(f"{vpc}.id"),
            "route": [{"cidr_block": "0.0.0.0/0", "gateway_id": Ref(f"{gateway}.id")}],
            "tags": o.tags(Name=o.name()),
        })  # fmt: skip
        for name, ref in public:
            o.resource(
                "aws_route_table_association",
                {"subnet_id": Ref(f"{ref}.id"), "route_table_id": Ref(f"{table}.id")},
                suffix=name,
            )


def _rule(o: One, rule: dict) -> dict:
    protocol = rule.get("protocol")
    if protocol == "all":
        low = high = 0
        protocol = "-1"
    elif protocol == "icmp":
        low = high = -1
    else:
        low, high = span(rule.get("ports")) or (0, 65535)
    out = {"protocol": protocol, "from_port": low, "to_port": high}
    peer = rule.get("peer") or ""
    target = o.peer(peer)
    if target:
        kind, other = target
        if kind == "firewall" and other["key"] == o.key:
            out["self"] = True
        elif kind == "firewall":
            out["security_groups"] = [Ref(f"aws_security_group.{ident(other['key'])}.id")]
        elif kind == "network":
            out["cidr_blocks"] = [(other.get("core") or {}).get("cidr")]
        else:
            raise Broken(f"{o.key}: a rule can only name a firewall or a network")
    elif peer.startswith("sg-"):
        out["security_groups"] = [peer]
    elif peer.startswith("pl-"):
        out["prefix_list_ids"] = [peer]
    elif is_cidr(peer):
        out["ipv6_cidr_blocks" if ":" in peer else "cidr_blocks"] = [peer]
    else:
        raise Broken(f"{o.key}: nothing here is called {peer}")
    return out


def _grouped(rules: list[dict]) -> list[dict]:
    grouped: dict[tuple, dict] = {}
    for rule in rules:
        key = (rule["protocol"], rule["from_port"], rule["to_port"])
        into = grouped.setdefault(key, {})
        for name, item in rule.items():
            into[name] = into.get(name, []) + item if isinstance(item, list) else item
    return list(grouped.values())


def firewall(o: One) -> None:
    network_ = o.network()
    if network_ is None:  # the network of a VM that uses this firewall
        for d in o.doc.defs.values():
            linked = {x.get("kind"): x.get("to") for x in d.get("links") or []}
            if linked.get("firewall") == o.key and linked.get("network") in o.doc.defs:
                network_ = o.doc.defs[linked["network"]]
                break
    rules = o.core.get("rules") or []
    ingress = _grouped([_rule(o, r) for r in rules if r.get("direction") == "in"])
    egress = _grouped([_rule(o, r) for r in rules if r.get("direction") == "out"])
    o.resource("aws_security_group", {
        "name": o.new(o.name()),
        "vpc_id": _vpc(network_),
        "ingress": ingress or None,
        "egress": egress or None,
        "tags": o.tags(Name=o.name()),
    }, extras=True)  # fmt: skip


def database(o: One) -> None:
    network_ = o.network()
    group = None
    if network_:
        subnets = _subnet_refs(o, network_, False)
        ref = o.resource(
            "aws_db_subnet_group",
            {"name": o.name(), "subnet_ids": subnets, "tags": o.tags()},
        )
        group = Ref(f"{ref}.name")
    engine = o.core.get("engine")
    o.resource("aws_db_instance", {
        "identifier": o.new(o.name()),
        "engine": engine,
        "engine_version": o.core.get("version"),
        "instance_class": o.core.get("size"),
        "allocated_storage": o.core.get("storage_gb"),
        "backup_retention_period": o.core.get("backups_days"),
        "publicly_accessible": o.core.get("public"),
        "storage_encrypted": o.new(True),
        "username": o.new("omnikrux"),
        "password": None if o.adopted else o.password(),
        "db_subnet_group_name": group,
        "vpc_security_group_ids": _groups(o),
        "skip_final_snapshot": False,
        # shortcut: fixed name, a second delete of the same key must remove the old snapshot first
        "final_snapshot_identifier": o.name(suffix="final"),
        "tags": o.tags(Name=o.name()),
    }, extras=True, keep=("storage_encrypted", "deletion_protection"))  # fmt: skip


def bucket(o: One) -> None:
    ref = o.resource("aws_s3_bucket", {"bucket": o.new(o.name()), "tags": o.tags()}, extras=True)
    target = {"bucket": Ref(f"{ref}.id")}
    public = o.core.get("public")
    if public is False or (public and not o.adopted):
        blocked = not public
        o.resource("aws_s3_bucket_public_access_block", target | {
            "block_public_acls": blocked, "block_public_policy": blocked,
            "ignore_public_acls": blocked, "restrict_public_buckets": blocked,
        })  # fmt: skip
        if public:
            o.resource("aws_s3_bucket_policy", target | {
                "policy": json.dumps({"Version": "2012-10-17", "Statement": [{
                    "Effect": "Allow", "Principal": "*", "Action": "s3:GetObject",
                    "Resource": f"arn:aws:s3:::{o.extras.get('bucket') or o.name()}/*"}]}),
                "depends_on": [Ref(f"aws_s3_bucket_public_access_block.{o.n}")],
            })  # fmt: skip
    versioning = o.core.get("versioning")
    if versioning is not None:
        status = "Enabled" if versioning else "Suspended"
        o.resource(
            "aws_s3_bucket_versioning",
            target | {"versioning_configuration": [{"status": status}]},
        )
    if o.core.get("encryption"):
        o.resource("aws_s3_bucket_server_side_encryption_configuration", target | {
            "rule": [{"apply_server_side_encryption_by_default": [{"sse_algorithm": "AES256"}]}],
        })  # fmt: skip


def _record_values(o: One, record: dict) -> list:
    values = []
    for v in record.get("values") or []:
        target = o.doc.defs.get(v)
        if target is not None and target.get("type") == "load_balancer":
            values.append(Ref(f"aws_lb.{ident(v)}.dns_name"))
        else:
            values.append(v)
    return values


def dns_zone(o: One) -> None:
    zone = o.resource(
        "aws_route53_zone", {"name": o.core.get("domain"), "tags": o.tags()}, extras=True
    )
    for r in o.core.get("records") or []:
        values = r.get("values") or []
        target = o.doc.defs.get(values[0]) if len(values) == 1 else None
        if r.get("type") in ("A", "AAAA") and (target or {}).get("type") == "load_balancer":
            lb = f"aws_lb.{ident(values[0])}"
            answer = {"alias": [{"name": Ref(f"{lb}.dns_name"), "zone_id": Ref(f"{lb}.zone_id"),
                                 "evaluate_target_health": True}]}  # fmt: skip
        else:
            answer = {"ttl": r.get("ttl"), "records": _record_values(o, r)}
        apex = r.get("name") in (None, "", "@")
        o.resource("aws_route53_record", {
            "zone_id": Ref(f"{zone}.zone_id"),
            "name": o.core.get("domain") if apex else r.get("name"),
            "type": r.get("type"),
            **answer,
        }, suffix=o.record_suffix(f"{r.get('name') or 'root'}_{r.get('type')}"))  # fmt: skip


def load_balancer(o: One) -> None:
    network_ = o.network()
    http = o.core.get("scheme") == "http"
    subnets = _subnet_refs(o, network_, True)
    lb = o.resource("aws_lb", {
        "name": o.new(o.name(32)),
        # unknown on an adopted one: guessing would replace it
        "load_balancer_type": None if o.core.get("scheme") is None
        else "application" if http else "network",
        "subnets": subnets or None,
        "security_groups": _groups(o),
        "tags": o.tags(Name=o.name()),
    }, extras=True)  # fmt: skip
    targets = o.linked("target", "vm")
    for listener in o.core.get("listeners") or []:
        port, protocol = listener.get("port"), str(listener.get("protocol")).upper()
        back = ("HTTP" if http else "TCP") if protocol != "UDP" else "UDP"
        # TLS ends at the load balancer: the machines answer plain HTTP on 80
        behind = 80 if listener.get("certificate_key") else port
        group = o.resource("aws_lb_target_group", {
            "name": o.name(32, suffix=str(port)),
            "port": behind,
            "protocol": back,
            "vpc_id": _vpc(network_),
            "tags": o.tags(),
        }, suffix=str(port))  # fmt: skip
        certificate = listener.get("certificate_key")
        arn = None
        if certificate:
            # shortcut: the apply fails until the certificate is validated in DNS, add
            # aws_acm_certificate_validation when OmniKrux writes the validation records
            if (o.doc.defs.get(certificate) or {}).get("type") != "certificate":
                raise Broken(f"{o.key}: no certificate is called {certificate}")
            arn = Ref(f"aws_acm_certificate.{ident(certificate)}.arn")
        o.resource("aws_lb_listener", {
            "load_balancer_arn": Ref(f"{lb}.arn"),
            "port": port,
            "protocol": "TLS" if certificate and protocol == "TCP" else protocol,
            "certificate_arn": arn,
            "default_action": [{"type": "forward", "target_group_arn": Ref(f"{group}.arn")}],
        }, suffix=str(port))  # fmt: skip
        for target in targets:
            o.resource("aws_lb_target_group_attachment", {
                "target_group_arn": Ref(f"{group}.arn"),
                "target_id": Ref(f"aws_instance.{ident(target['key'])}.id"),
                "port": behind,
            }, suffix=f"{port}_{target['key']}")  # fmt: skip


def certificate(o: One) -> None:
    domains = o.core.get("domains") or []
    o.resource("aws_acm_certificate", {
        "domain_name": domains[0] if domains else None,
        "subject_alternative_names": domains[1:] or None,
        "validation_method": o.new("DNS"),
        "tags": o.tags(Name=o.name()),
    }, extras=True)  # fmt: skip


def _role(o: One, suffix: str, service: str, policies: tuple[str, ...]) -> tuple[Ref, list[Ref]]:
    trust = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Principal": {"Service": service}, "Action": "sts:AssumeRole"}]}  # fmt: skip
    role = o.resource(
        "aws_iam_role",
        {"name": o.name(64, suffix=suffix), "assume_role_policy": json.dumps(trust)},
        suffix=suffix,
    )
    attached = []
    for policy in policies:
        ref = o.resource("aws_iam_role_policy_attachment", {
            "role": Ref(f"{role}.name"),
            "policy_arn": f"arn:aws:iam::aws:policy/{policy}",
        }, suffix=f"{suffix}_{policy}")  # fmt: skip
        attached.append(Ref(ref))
    return Ref(f"{role}.arn"), attached


def kubernetes(o: One) -> None:
    subnets = _subnet_refs(o, o.network())
    role, wait = (None, None) if o.adopted else _role(
        o, "cluster", "eks.amazonaws.com", ("AmazonEKSClusterPolicy",))  # fmt: skip
    cluster = o.resource("aws_eks_cluster", {
        "name": o.new(o.name()),
        "version": o.core.get("version"),
        "role_arn": role,
        "vpc_config": [{"subnet_ids": subnets}] if subnets else None,
        "depends_on": wait,
        "tags": o.tags(),
    }, extras=True)  # fmt: skip
    pools = o.core.get("node_pools") or []
    if not pools:
        return
    nodes, attached = _role(o, "nodes", "ec2.amazonaws.com", (
        "AmazonEKSWorkerNodePolicy", "AmazonEKS_CNI_Policy", "AmazonEC2ContainerRegistryReadOnly"))  # fmt: skip
    for p in pools:
        o.resource("aws_eks_node_group", {
            "cluster_name": Ref(f"{cluster}.name"),
            "node_group_name": p.get("name"),
            "node_role_arn": nodes,
            "subnet_ids": subnets,
            "instance_types": [p.get("size")],
            "scaling_config": [{"min_size": p.get("min"), "max_size": p.get("max"),
                                "desired_size": p.get("min")}],
            "depends_on": attached,
            "tags": o.tags(),
        }, suffix=p.get("name"))  # fmt: skip


TYPES = {
    f.__name__: f
    for f in (vm, disk, network, firewall, database, bucket, dns_zone, load_balancer,
              certificate, kubernetes)
}  # fmt: skip


def import_id(type_: str, native_id: str) -> str:
    if type_ in ("load_balancer", "certificate"):
        return native_id  # the ARN
    return native_id.rsplit("/", 1)[-1].rsplit(":", 1)[-1]
