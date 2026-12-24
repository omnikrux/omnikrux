import time

import pytest

from omnikrux.secops.rules import (
    CHECKS,
    Edit,
    EditFailed,
    RepoFacts,
    apply_edits,
    long_lines,
    scan,
    wanted,
)
from omnikrux.secops.rules.base import mask, repl

from .samples import BAD, FACTS, GOOD

CASES = [(cid, i) for cid, (_, ms) in BAD.items() for i in range(len(ms))]


def ids(files, facts=FACTS):
    return [h.check for h in scan(files, facts)]


def test_every_check_has_a_bad_sample():
    assert set(BAD) == {c for c, k in CHECKS.items() if k.area in ("cicd", "dockerfile")}


def test_clean_files_have_no_findings():
    assert scan(GOOD, FACTS) == []


@pytest.mark.parametrize(("cid", "n"), CASES)
def test_bad_sample_is_found_and_its_edit_fixes_it(cid, n):
    path, muts = BAD[cid]
    text = muts[n](GOOD[path])
    assert text != GOOD[path]
    files = {path: text}
    hits = [h for h in scan(files, FACTS) if h.check == cid]
    assert len(hits) == 1, [h.check for h in scan(files, FACTS)]
    h = hits[0]
    assert h.path == path and h.severity == CHECKS[cid].severity and h.title and h.why
    assert bool(h.edits) != bool(h.steps)  # exactly one of the two
    paths = set(FACTS.paths)
    for e in h.edits:
        files[e.path] = apply_edits(files.get(e.path, ""), [e])
        paths.add(e.path)
    if h.edits:
        facts = RepoFacts(True, "main", frozenset(paths))
        assert cid not in ids(files, facts)


def test_findings_name_their_line():
    h = next(
        h
        for h in scan(
            {
                ".github/workflows/ci.yml": BAD["gha.unpinned-action"][1][0](
                    GOOD[".github/workflows/ci.yml"]
                )
            },
            FACTS,
        )
    )
    assert h.line == 18 and h.evidence.startswith("- uses: actions/checkout@v4")


def test_self_hosted_runner_only_matters_on_public_repos():
    text = BAD["gha.self-hosted-public"][1][0](GOOD[".github/workflows/ci.yml"])
    private = RepoFacts(False, "main", FACTS.paths)
    assert "gha.self-hosted-public" in ids({".github/workflows/ci.yml": text})
    assert "gha.self-hosted-public" not in ids({".github/workflows/ci.yml": text}, private)


def test_secrets_are_masked_in_evidence():
    text = BAD["docker.secret-in-env"][1][0](GOOD["Dockerfile"])
    (h,) = [h for h in scan({"Dockerfile": text}, FACTS) if h.check == "docker.secret-in-env"]
    assert "hunter22" not in h.evidence
    gl = BAD["gitlab.job-token-scope"][1][0](GOOD[".gitlab-ci.yml"])
    (g,) = [h for h in scan({".gitlab-ci.yml": gl}, FACTS) if h.check == "gitlab.job-token-scope"]
    assert "gitlab-ci-token" not in g.evidence and "***" in g.evidence
    assert mask("token: ghp_" + "a" * 30) == "token: ***"
    assert mask("url https://bob:pw123@host/x") == "url https://***@host/x"
    assert mask("x: ${{ secrets.A }}") == "x: ${{ secrets.A }}"
    assert mask("AKIA" + "A" * 16) == "***"


def test_wanted_paths():
    for p in (
        ".github/workflows/ci.yml",
        ".gitlab-ci.yml",
        "azure-pipelines.yml",
        "ci/azure-pipelines-pr.yaml",
        "Jenkinsfile",
        "svc/Jenkinsfile.prod",
        "Dockerfile",
        "api/Dockerfile.dev",
        "api/web.Dockerfile",
        "svc/.github/workflows/ci.yaml",
        ".github/actions/setup/action.yml",
        "team.gitlab-ci.yml",
        ".gitlab/ci/build.yaml",
        "x/.azure-pipelines/build.yml",
        ".azuredevops/pr.yaml",
        "img/Containerfile",
    ):
        assert wanted(p), p
    for p in (
        "README.md",
        "src/main.py",
        ".github/dependabot.yml",
        "docs/Dockerfile/readme.md",
        "Dockerfile.md",
        "api/Dockerfile.txt",
        "Dockerfile.rst",
        "Dockerfile.orig",
        ".github/workflows/notes.txt",
    ):
        assert not wanted(p), p


def test_files_nobody_asked_for_are_ignored():
    assert scan({"README.md": "FROM x\nuses: a@b"}, FACTS) == []


def test_apply_edits_rules():
    assert apply_edits("a b a", [Edit("f", "b", "c")]) == "a c a"
    with pytest.raises(EditFailed):
        apply_edits("a b a", [Edit("f", "a", "c")])
    with pytest.raises(EditFailed):
        apply_edits("a", [Edit("f", "zzz", "c")])
    assert apply_edits("", [Edit("f", "", "new")]) == "new"
    with pytest.raises(EditFailed):
        apply_edits("old", [Edit("f", "", "new")])


def test_edit_is_unique_even_when_the_line_repeats():
    text = GOOD["Dockerfile"].replace("USER 10001:10001\n", "") + 'CMD ["a"]\n'
    two = text.replace("EXPOSE 8080", "EXPOSE 22\nEXPOSE 22")
    hits = [h for h in scan({"Dockerfile": two}, FACTS) if h.check == "docker.ssh-exposed"]
    assert len(hits) == 2
    for h in hits:
        assert two.count(h.edits[0].old) == 1
        apply_edits(two, h.edits)


def test_windows_line_endings_keep_working():
    path, muts = BAD["gha.no-timeout"]
    text = muts[0](GOOD[path]).replace("\n", "\r\n")
    (h,) = [h for h in scan({path: text}, FACTS) if h.check == "gha.no-timeout"]
    fixed = apply_edits(text, h.edits)
    assert "\r\n" in fixed and "\n" not in fixed.replace("\r\n", "")
    assert "gha.no-timeout" not in ids({path: fixed})


def test_broken_yaml_does_not_crash():
    out = scan({".github/workflows/x.yml": "a: [\n  - uses: a/b@v1\n"}, FACTS)
    assert [h.check for h in out] == ["gha.unpinned-action"]


def _size(piece, size=100_000):
    return piece * (size // len(piece))


@pytest.mark.parametrize(
    ("path", "text"),
    [
        (".gitlab-ci.yml", "job:\n  script:\n    - " + _size("echo $") + "\n"),
        ("Jenkinsfile", "pipeline {\n" + _size("a") + "\n}\n"),
        ("azure-pipelines.yml", "jobs:\n" + _size("- job: a\n  steps:\n  - script: ls\n")),
    ],
    ids=["echo", "word", "jobs"],
)
def test_a_hostile_file_is_scanned_quickly(path, text):
    start = time.monotonic()
    scan({path: text}, FACTS)
    assert time.monotonic() - start < 10  # room for a busy machine; the old code took over 90 s


def test_a_long_line_is_left_out_named_and_the_rest_still_checked():
    text = "FROM node:22\nRUN echo " + "a" * 3000 + "\r\nFROM node:latest\n"
    hits = scan({"Dockerfile": text}, FACTS)
    assert ("docker.base-image-latest", 3) in [(h.check, h.line) for h in hits]
    assert long_lines({"Dockerfile": text, "notes.txt": "a" * 3000}) == {"Dockerfile": [2]}
    for h in hits:
        for e in h.edits:
            assert not e.old or text.count(e.old) == 1


@pytest.mark.parametrize("piece", ["curl curl curl curl ", "apt-get -apt-get -apt-get "])
def test_a_long_run_of_short_lines_is_scanned_quickly(piece):
    text = "FROM a:1\nRUN x \\\n" + (piece + "\\\n") * 4000 + "y\n"
    start = time.monotonic()
    scan({"Dockerfile": text}, FACTS)
    assert time.monotonic() - start < 2


def test_a_long_line_inside_a_run_keeps_the_rest_of_it():
    long = "    && echo " + "x" * 3000 + " \\\n"
    for text in (
        "FROM a:1\nRUN set -ex \\\n" + long + "    && curl https://x/y | sh\n",
        "FROM a:1\nRUN " + "x" * 3000 + " \\\n    && curl https://x/y | sh\n",
        "FROM a:1\nRUN set -ex \\\n# " + "x" * 3000 + "\n    && curl https://x/y | sh\n",
    ):
        assert "docker.curl-pipe-shell" in ids({"Dockerfile": text})


def test_a_file_with_a_line_left_out_gets_no_ready_edit():
    text = "FROM a:1\nRUN apt-get update && apt-get install -y \\\n    " + "p " * 1500 + "\n"
    hits = scan({"Dockerfile": text}, FACTS)
    assert hits and all(not h.edits for h in hits)
    assert all(h.steps for h in hits if h.check == "docker.apt-lists-not-cleaned")


GL_INCLUDE = "include:\n  - remote: https://example.com/ci.yml\n"


def test_gitlab_reference_tags_and_a_spec_document_still_get_read():
    reference = GL_INCLUDE + "build:\n  script: !reference [.setup, script]\n"
    spec = "spec:\n  inputs:\n    env: {}\n---\n" + GL_INCLUDE + "build:\n  script: [make]\n"
    for text in (reference, spec):
        assert "gitlab.unpinned-include" in ids({".gitlab-ci.yml": text})


def test_an_impossible_date_in_a_workflow_does_not_crash():
    for path in (".github/workflows/x.yml", ".gitlab-ci.yml", "azure-pipelines.yml"):
        ids({path: "on:\n  push:\n    when: 2024-02-30\n"})


def test_a_comment_naming_a_cloud_key_does_not_hide_the_real_use():
    text = "# AWS_SECRET_ACCESS_KEY is not used\nbuild:\n  script: [make]\n  variables:\n    AWS_SECRET_ACCESS_KEY: x\n"
    assert "gitlab.long-lived-cloud-keys" in ids({".gitlab-ci.yml": text})


def test_a_gitlab_spec_header_does_not_get_the_default_block():
    text = "spec:\n  inputs:\n    env: {}\n---\nbuild:\n  script: [make]\n"
    hits = [h for h in scan({".gitlab-ci.yml": text}, FACTS) if h.check == "gitlab.no-timeout"]
    assert hits and hits[0].edits
    e = hits[0].edits[0]
    fixed = text.replace(e.old, e.new, 1)
    assert "default:" not in fixed.split("\n---\n")[0] and "default:" in fixed


def test_an_edit_is_made_where_a_window_of_lines_is_unique_and_not_otherwise():
    same = "- job: a\n" * 200
    assert repl("p.yml", same, 100, "x") is None
    one = same + "- job: b\n" + same
    edit = repl("p.yml", one, 210, "x")
    assert edit is not None and one.count(edit.old) == 1
