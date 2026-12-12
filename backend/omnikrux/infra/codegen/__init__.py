"""The translator: neutral definitions to plain OpenTofu code and back from what a cloud shows.
Pure functions, no network. A definition is
`{key, type, provider, account_id, region, core, extras, links, adopted_from}`.

`extras` are native provider arguments (a list of objects is a repeated block); keys starting
with `_` are OmniKrux's own (`_import_id`, `_scope`). `variables.tf` descriptions say what the
engine passes in: `password:<key>` or `scope:<account id>` (subscription, project, compartment).
"""

import hashlib

from omnikrux.infra.codegen import (
    aws,
    azure,
    cloudflare,
    digitalocean,
    gcp,
    hetzner,
    oci,
    proxmox,
    vsphere,
)
from omnikrux.infra.codegen.base import Broken, Doc, One, ident
from omnikrux.infra.codegen.check import field_label, validate
from omnikrux.infra.codegen.hcl import Ref, block, quote
from omnikrux.infra.codegen.live import Unsupported, drift, from_live

__all__ = ["Unsupported", "drift", "from_live", "render", "validate"]

CLOUDS = {"aws": (aws, "aws"), "azure": (azure, "azurerm"), "gcp": (gcp, "google"),
          "oci": (oci, "oci"), "hetzner": (hetzner, "hcloud"),
          "digitalocean": (digitalocean, "digitalocean"),
          "cloudflare": (cloudflare, "cloudflare"),
          "proxmox": (proxmox, "proxmox"), "vsphere": (vsphere, "vsphere")}  # fmt: skip
HEADER = "# Written by OmniKrux. Plain OpenTofu: it is yours to read and to keep.\n"


def _scope(doc: Doc, d: dict):
    """The subscription, project or compartment: the adopted one's own, else the account's."""
    known = (d.get("extras") or {}).get("_scope")
    if known:
        return known
    return doc.variable(f"scope_{ident(d['account_id'])}", f"scope:{d['account_id']}")


def _provider(doc: Doc, providers: dict, d: dict) -> str:
    """The alias of the definition's provider block: one per account and region."""
    module, tf = CLOUDS[d["provider"]]
    region = d["region"]
    scope = _scope(doc, d) if d["provider"] in ("azure", "gcp") else None
    settings = module.provider(region, scope)
    if module is aws and doc.endpoints is not None:
        settings |= aws.local(doc.endpoints, settings["region"])
    where = settings.get("region") or ("global" if d["provider"] == "gcp" else region)
    alias = ident(f"{where}_{d['account_id'][:8]}")
    if scope is not None and not isinstance(scope, Ref):
        alias += f"_{hashlib.sha256(scope.encode()).hexdigest()[:6]}"
    providers.setdefault((tf, alias), block(f'provider "{tf}"', {"alias": alias, **settings}))
    return alias


def _import(o: One, imports: dict | None) -> str | None:
    """`imports` (key to native id) is what is not in state yet; without it, every adopted one."""
    if imports is None:
        native = (o.d.get("extras") or {}).get("_import_id")
    else:
        native = imports.get(o.key)
    if not o.adopted or not native or not o.main:
        return None
    module, tf = CLOUDS[o.d["provider"]]
    found = module.import_id(o.d["type"], native)
    expression = quote(found)
    if o.d["provider"] == "oci" and o.d["type"] == "bucket":
        namespace = f"data.oci_objectstorage_namespace._shared_{o.alias}.namespace"
        name = quote(o.extras.get("name") or "")[1:-1]
        expression = f'"n/${{{namespace}}}/b/{name}"'
    return block(
        "import",
        {"provider": Ref(f"{tf}.{o.alias}"), "to": Ref(o.main), "id": Ref(expression)},
    )


def _stop(doc: Doc, key, messages: list[str]) -> None:
    """A line no plan gets past. Leaving the definition out would read as "delete it"."""
    name = ident(str(key))
    said = "".join(f"# {' '.join(str(m).split())}\n" for m in messages)
    doc.main[f"stop {name} {len(doc.main)}"] = (
        f"{said}# Nothing is planned until this is fixed: the line below stops the plan.\n"
        f"locals {{\n  fix_{name}_{len(doc.main)} = var.fix_the_problems_of_{name}\n}}\n"
    )


def render(environment: dict) -> dict[str, str]:
    """File name to `.tf` text. `environment["removed"]` (definitions still in state but deleted)
    keeps their provider blocks, without which they cannot be destroyed."""
    doc = Doc(environment)
    providers: dict[tuple[str, str], str] = {}
    seen: set = set()
    taken: set = set()  # import ids: one resource managed twice is destroyed by removing one
    accounts: dict[str, str] = {}  # a run has one set of credentials per cloud
    for d in environment.get("definitions") or []:
        key = d.get("key")
        problems = [
            f"{key}: {field_label(p['field'])}: {p['message']}" for p in validate(d, doc.defs)
        ]
        if not problems and key in seen:
            problems = [f"{key}: two definitions have this key"]
        seen.add(key)
        if not problems:
            native = (d.get("extras") or {}).get("_import_id")
            if native and native in taken:
                problems = [f"{key}: this resource is already in the environment"]
            elif accounts.setdefault(d["provider"], d["account_id"]) != d["account_id"]:
                problems = [f"{key}: one environment uses one account per cloud"]
            taken.add(native)
        if problems:
            _stop(doc, key, problems)
            continue
        alias = _provider(doc, providers, d)
        if d["provider"] == "oci":
            d = d | {"_compartment": _scope(doc, d)}
        if d["provider"] == "cloudflare":
            d = d | {"_account": _scope(doc, d)}
        o = One(doc, d, alias)
        try:
            CLOUDS[d["provider"]][0].TYPES[d["type"]](o)
        except Broken as exc:
            _stop(doc, key, [str(exc)])
            continue
        imported = _import(o, environment.get("imports"))
        if imported:
            doc.imports.append(imported)
    for d in environment.get("removed") or []:
        if d.get("provider") in CLOUDS and d.get("account_id") and d.get("region"):
            _provider(doc, providers, d)

    used = sorted({tf for tf, _ in providers})
    required = {
        "required_providers": [
            {
                tf: {"source": module.SOURCE, "version": module.VERSION}
                for module, tf in CLOUDS.values()
                if tf in used
            }
        ]
    }
    files = {
        "providers.tf": [block("terraform", required if used else {}), *providers.values()],
        "main.tf": list(doc.main.values()),
        "variables.tf": [doc.variables[k] for k in sorted(doc.variables)],
    }
    if doc.imports:
        files["imports.tf"] = doc.imports
    return {name: "\n".join([HEADER, *parts]) for name, parts in files.items()}
