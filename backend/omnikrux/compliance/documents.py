"""The document templates a company adopts and fills in: policies (G0 D13), record kinds (D14)
and the system description (D12). All wording is OmniKrux's own; the standards' text is never
shipped. Text in [square brackets] is for the company to replace."""

from dataclasses import dataclass

from omnikrux.compliance import library


@dataclass(frozen=True)
class Policy:
    id: str
    title: str
    controls: tuple[str, ...]  # library control ids
    body: str


def _policy(id: str, title: str, controls: str, purpose: str, *rules: str) -> Policy:
    body = "\n".join(
        [
            "Purpose",
            purpose,
            "",
            "Who it applies to",
            "Everyone who works for [Company], including contractors with access to its systems.",
            "",
            "Rules",
            *(f"{n}. {rule}" for n, rule in enumerate(rules, 1)),
            "",
            "Exceptions and review",
            (
                "An exception needs a reason, an owner and an end date, and goes into the risk "
                "register. The owner of this policy reviews it at least once a year and after a "
                "serious incident."
            ),
        ]
    )
    return Policy(id, title, tuple(controls.split()), body)


POLICIES = (
    _policy(
        "information-security", "Information security policy", "GOV-1 GOV-2 GOV-4 GOV-9",
        "[Company] protects the confidentiality, integrity and availability of the information "
        "it holds for itself and its customers.",
        "Management sets the security objectives each year and gives the people and time to meet them.",
        "[Name or role] is accountable for security; each policy and system has a named owner.",
        "Legal, regulatory and contract duties are listed, and each has someone who watches it.",
        "Everyone follows the security policies and reports anything that looks wrong.",
        "Breaking a policy on purpose can lead to disciplinary action.",
    ),
    _policy(
        "access-control", "Access control policy", "ACC-1 ACC-2 ACC-3 ACC-4 ACC-5 ACC-8",
        "People and services get the access their work needs and no more.",
        "Every person has their own account through single sign-on. Shared accounts are not used.",
        "Multi-factor sign-in is required wherever a system supports it.",
        "Access is granted by role, approved by the system owner and recorded.",
        "Administrator access is kept to as few people as possible.",
        "System owners review who has access at least every [3] months.",
        "Passwords, keys and tokens are kept in [the secret store], never in code or chat.",
    ),
    _policy(
        "acceptable-use", "Acceptable use policy", "AST-2 AST-8 PHY-5",
        "Company systems, devices and information are used for work, safely and lawfully.",
        "Lock your screen when you leave it and keep your device encrypted and updated.",
        "Install only software from sources [Company] allows.",
        "Do not put company or customer data into services [Company] has not approved.",
        "Report a lost device or a suspicious message the same day.",
        "Limited personal use is fine when it puts nothing at risk.",
    ),
    _policy(
        "change-management", "Change management policy", "OPS-17 RSK-3 GOV-3 DEV-6",
        "Changes to production are planned, reviewed and can be undone.",
        "Every change has a record: what, why, who, when and how to roll it back.",
        "A second person reviews a change before it reaches production.",
        "Changes are tested somewhere other than production first.",
        "An emergency change may go first and is reviewed within [2] working days.",
    ),
    _policy(
        "logging-monitoring", "Logging and monitoring policy", "OPS-9 OPS-10 OPS-11 GOV-10",
        "What happens in our systems is recorded, watched and kept long enough to investigate.",
        "Sign-ins, access changes and administrator actions are logged with the person's name.",
        "Logs are protected from change and kept for at least [400] days.",
        "Alerts for security events and outages go to a channel someone watches.",
        "System clocks are synchronised from a trusted time source.",
    ),
    _policy(
        "backup", "Backup policy", "OPS-7 OPS-8",
        "Information can be restored after loss, damage or an attack.",
        "Each important system has a backup owner, a schedule and a retention time.",
        "Backups are encrypted, kept apart from the system and their keys kept apart from them.",
        "A restore is tested at least once a year and the result is recorded.",
        "A failed backup is treated as an incident if it is not fixed within [1] day.",
    ),
    _policy(
        "incident-response", "Incident response policy", "INC-1 INC-2 INC-3 INC-4 INC-5 PPL-8",
        "Security incidents are reported, contained, answered and learned from.",
        "Anyone who suspects an incident reports it to [contact] at once.",
        "An incident owner judges how serious it is and leads the response.",
        "Evidence is kept: logs, times, screenshots and decisions.",
        "Customers and authorities are told within the times that law and contracts require.",
        "A serious incident gets a written review with actions, owners and dates.",
    ),
    _policy(
        "vulnerability-patching", "Vulnerability and patch management policy", "OPS-3 OPS-2 OPS-4 GOV-7",
        "Known weaknesses are found and fixed before they are used against us.",
        "Software and images are scanned at least every [week].",
        "Fix times by severity: critical [7] days, high [30], medium [90].",
        "A weakness that cannot be fixed in time becomes a recorded risk.",
        "Devices and servers follow a secure baseline and run malware protection where it applies.",
    ),
    _policy(
        "supplier", "Supplier security policy", "SUP-1 SUP-2 SUP-3 SUP-4",
        "Suppliers that touch our systems or data protect them as well as we would.",
        "Every supplier is listed with its owner, the data it gets and its risk level.",
        "A security check is done before signing and contracts state the security duties.",
        "Important suppliers are reviewed at least once a year.",
        "When a supplier ends, its access is removed and its copies of our data are dealt with.",
    ),
    _policy(
        "cryptography", "Cryptography and keys policy", "OPS-16 ACC-3",
        "Sensitive information is encrypted in transit and at rest, and keys are looked after.",
        "Network connections use current TLS.",
        "Disks, databases and backups holding sensitive data are encrypted.",
        "Each key has an owner, a storage place, and a plan for rotation and loss.",
        "Home-made encryption is not used.",
    ),
    _policy(
        "secure-development", "Secure development policy",
        "DEV-1 DEV-2 DEV-3 DEV-4 DEV-5 DEV-7 ACC-7",
        "Software we build is designed, written and tested with security in mind.",
        "Security needs are written down before building starts.",
        "Code changes are reviewed and automated tests run before merging.",
        "Dependencies are tracked and updated; secrets never enter the code.",
        "Real personal data is not used for testing.",
        "Access to source code is limited to those who need it.",
    ),
    _policy(
        "continuity", "Business continuity policy", "BCP-1 BCP-2 BCP-3",
        "Important services keep running, or come back in an agreed time, after a disruption.",
        "Each important service has a recovery time and a tolerable data loss.",
        "A written recovery plan names who does what and how to reach them.",
        "The plan is exercised at least once a year and the gaps are fixed.",
        "Security controls stay in force during a disruption.",
    ),
    _policy(
        "asset-management", "Asset management policy", "AST-1 AST-3 AST-6 AST-9",
        "We know what we own, who looks after it and where it is.",
        "Devices, servers, cloud accounts and important data sets are listed with an owner.",
        "Equipment that leaves the site stays protected and is encrypted.",
        "Assets are handed back on the last working day at the latest.",
        "Removable media is avoided; when used it is encrypted.",
    ),
    _policy(
        "classification", "Information classification policy", "AST-4 AST-5 OPS-5 OPS-6",
        "Information is handled according to how much harm its loss would cause.",
        "There are three classes: public, internal and confidential. Customer data is confidential.",
        "Documents and data stores are labelled or listed with their class.",
        "Confidential information moves only over approved, encrypted routes.",
        "Confidential data is masked outside production where possible.",
    ),
    _policy(
        "retention-deletion", "Data retention and deletion policy", "AST-7 PRV-4 PRV-5 GOV-10",
        "Information is kept as long as it is needed or required, and then removed safely.",
        "Each type of record has a retention time and an owner.",
        "Records needed for audits are kept for at least the audit period plus margin.",
        "Data is deleted or made unreadable when its time ends or a contract requires it.",
        "Devices and media are wiped or destroyed before disposal.",
    ),
    _policy(
        "joiners-leavers", "Joiners, movers and leavers policy",
        "PPL-1 PPL-2 PPL-3 PPL-5 PPL-6 ACC-2",
        "Access and duties follow a person from their first day to after their last.",
        "Checks before hiring match the role and local law.",
        "Contracts include security duties and confidentiality.",
        "New joiners read the policies and take security training in their first [2] weeks, then yearly.",
        "A change of role removes access that is no longer needed.",
        "A leaver's accounts are disabled on their last day, and equipment comes back.",
    ),
    _policy(
        "risk-method", "Risk assessment method", "RSK-1 RSK-2 RSK-3",
        "Risks are judged the same way each time, so they can be compared and acted on.",
        "Each risk has an owner and is rated for likelihood and impact, low, medium or high.",
        "A risk rated high on either count needs a treatment plan and a date.",
        "Treatments are: reduce, accept, avoid or pass on. Accepting needs an owner and an end date.",
        "The register is reviewed at least every [6] months and after large changes.",
        "Fraud, including misuse of access by insiders, is assessed too.",
    ),
    _policy(
        "remote-work", "Remote work policy", "PPL-7 AST-8 AST-9",
        "Work done outside the office is as safe as work done in it.",
        "Use a company-managed or approved device with disk encryption and a screen lock.",
        "Use trusted networks, or the company's protected connection.",
        "Keep others from seeing your screen or hearing confidential calls.",
        "Keep printed confidential material to a minimum and destroy it safely.",
    ),
)  # fmt: skip


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    type: str = "text"  # text, long, date, choice, person
    required: bool = False
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class RecordKind:
    id: str
    title: str
    hint: str
    controls: tuple[str, ...]
    fields: tuple[Field, ...]


_LEVELS = ("low", "medium", "high")


def _f(spec: str, label: str) -> Field:
    """`name`, `name*` (required), `name:type` or `name:choice=a,b`."""
    name, _, kind = spec.partition(":")
    kind, _, choices = kind.partition("=")
    return Field(
        name.rstrip("*"),
        label,
        kind or "text",
        name.endswith("*"),
        tuple(choices.split(",")) if choices else (),
    )


def _kind(id: str, title: str, controls: str, hint: str, *fields: Field) -> RecordKind:
    return RecordKind(id, title, hint, tuple(controls.split()), fields)


def _level(name: str, label: str) -> Field:
    return Field(name, label, "choice", True, _LEVELS)


RECORDS = (
    _kind(
        "risk", "Risk register", "RSK-1 RSK-2 RSK-3", "A risk, its rating and what is done about it.",
        _f("title*", "Risk"), _f("description:long", "What could happen"), _f("owner*:person", "Owner"),
        _level("likelihood", "Likelihood"), _level("impact", "Impact"),
        _f("treatment*:choice=reduce,accept,avoid,pass on", "Treatment"),
        _f("due:date", "Due"), _f("status*:choice=open,closed", "Status"), _f("plan:long", "Plan"),
    ),
    _kind(
        "access-review", "Access review records", "ACC-4 ACC-5", "Who had access, and what was kept or removed.",
        _f("title*", "System"), _f("date*:date", "Reviewed on"), _f("reviewer*:person", "Reviewer"),
        _f("kept:long", "Kept"), _f("removed:long", "Removed"),
    ),
    _kind(
        "incident", "Incidents", "INC-1 INC-2 INC-3 INC-4 INC-5", "A security event and how it was answered.",
        _f("title*", "What happened"), _f("date*:date", "Noticed on"), _f("owner*:person", "Incident owner"),
        _level("severity", "Severity"), _f("response:long", "Response"),
        _f("notified:long", "Who was told, and when"), _f("lessons:long", "Lessons"),
        _f("status*:choice=open,closed", "Status"),
    ),
    _kind(
        "change", "Changes", "OPS-17 RSK-3", "A change made outside OmniKrux's own audited actions.",
        _f("title*", "Change"), _f("date*:date", "Made on"), _f("by*:person", "Made by"),
        _f("reviewer:person", "Reviewed by"), _f("rollback:long", "How to undo it"),
    ),
    _kind(
        "restore-test", "Restore tests", "OPS-7 BCP-2", "A backup restored to prove it works.",
        _f("title*", "System"), _f("date*:date", "Tested on"), _f("by*:person", "Tested by"),
        _f("result*:choice=passed,failed", "Result"), _f("notes:long", "Notes"),
    ),
    _kind(
        "management-review", "Management reviews", "GOV-4 GOV-12",
        "Leadership looks at how security is going and decides what changes.",
        _f("title*", "Review"), _f("date*:date", "Held on"), _f("attendees*:long", "Attendees"),
        _f("inputs:long", "What was looked at: audits, incidents, risks, objectives"),
        _f("decisions*:long", "Decisions and actions"),
    ),
    _kind(
        "internal-audit", "Internal audits", "GOV-11 GOV-12", "A check by someone who does not run what is checked.",
        _f("title*", "Audit"), _f("date*:date", "Date"), _f("auditor*:person", "Auditor"),
        _f("scope*:long", "Scope"), _f("findings:long", "Findings"),
        _f("status*:choice=planned,done", "Status"),
    ),
    _kind(
        "corrective-action", "Corrective actions", "GOV-11 INC-4", "Fixing the cause of a finding or incident.",
        _f("title*", "Action"), _f("source*", "From which audit, incident or review"),
        _f("cause:long", "Root cause"), _f("owner*:person", "Owner"), _f("due*:date", "Due"),
        _f("status*:choice=open,done", "Status"), _f("verified:long", "How it was checked"),
    ),
    _kind(
        "training", "Training", "PPL-3", "Training that people confirm they have done.",
        _f("title*", "Training"), _f("link", "Link to the material"), _f("due:date", "Due"),
    ),
    _kind(
        "supplier", "Supplier register", "SUP-1 SUP-2 SUP-3 SUP-4", "Who handles our data or systems.",
        _f("title*", "Supplier"), _f("service*:long", "What they do"), _f("data:long", "Data they get"),
        _f("owner:person", "Owner"), _level("risk", "Risk"), _f("reviewed:date", "Last reviewed"),
        _f("review_due:date", "Next review"),
    ),
    _kind(
        "audit-period", "Audit periods", "GOV-1",
        "The dates an auditor looks at. An open one holds back the removal of old audit records.",
        _f("title*", "Name"), _f("framework*:choice=ISO 27001,SOC 2,both", "Framework"),
        _f("from*:date", "From"), _f("to*:date", "To"),
        _f("status*:choice=planned,open,closed", "Status"),
    ),
    _kind(
        "soa", "Statement of Applicability", "GOV-1",
        "Whether each Annex A control applies, and why.",
        _f("title*:choice=" + ",".join(library.ISO), "Control"),
        _f("applicable*:choice=yes,no", "Applies"), _f("reason*:long", "Why"),
    ),
)  # fmt: skip

# Added to a new supplier register: OmniKrux runs on the company's own machines.
SELF_SUPPLIER = {
    "title": "OmniKrux",
    "service": "Operations software that [Company] installs and runs itself.",
    "data": "None is shared with the OmniKrux project: it runs no service and has no subprocessors.",
    "risk": "low",
}

SYSTEM_DESCRIPTION = """\
System description: the part about OmniKrux

What it is
[Company] runs OmniKrux, a self-hosted web console, on its own infrastructure. It is used to \
operate [clusters, cloud accounts and tools]. The OmniKrux project runs no service and receives \
no data from [Company].

Parts and boundaries
A hub signs people in, holds their grants and keeps the audit log. Each app (Kubernetes, \
Monitoring, Email, Calendar, Cloud, Compliance) runs as its own service that only the hub \
reaches, proving itself with a join key. Browsers and scripts reach the hub over HTTPS through \
[proxy]. The hub reaches [identity provider] and [notification channels]; the apps reach the \
clusters, clouds, mail servers and monitoring tools [Company] connects.

Data held
The hub holds people, grants, sessions, service tokens, the audit log and the connections' \
credentials. The apps hold their own settings and records, in volumes on [Company]'s hosts. \
Credentials are encrypted with keys kept in those volumes or supplied by [Company].

Controls OmniKrux provides
Single sign-on, roles with scopes, service tokens with an expiry, a tamper-evident audit log \
with export and retention, and reviewed changes for resource actions and cloud plans.

What stays with [Company]
Disk encryption, the TLS proxy, network rules, time synchronisation, backup storage, the \
identity provider, the clusters and cloud accounts themselves, and every policy and review.

In scope
[Which environments, teams and services are inside the audit, and what is outside it.]
"""
