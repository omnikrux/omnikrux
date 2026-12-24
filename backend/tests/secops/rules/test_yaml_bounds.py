import pytest

from omnikrux.secops.clusterfacts import from_yaml
from omnikrux.secops.rules import RepoFacts, odd_yaml, scan

FACTS = RepoFacts(public=False, default_branch="main", paths=frozenset())


def merges(levels: int) -> str:
    """A few hundred bytes whose merge keys grow nine times with each line."""
    text = "a0: &a0 {" + ", ".join(f"k{i}: 1" for i in range(9)) + "}\n"
    for n in range(1, levels):
        text += f"a{n}: &a{n} {{<<: [" + ", ".join([f"*a{n - 1}"] * 9) + "]}\n"
    return text


def lists() -> str:
    text = "a0: &a0 [x, x, x, x, x, x, x, x, x]\n"
    for n in range(1, 9):
        text += f"a{n}: &a{n} [" + ", ".join([f"*a{n - 1}"] * 9) + "]\n"
    # read as text by a rule: without a bound this is hundreds of millions of letters
    return text + "resources:\n  repositories:\n    - repository: *a8\n      type: git\n"


ODD = {
    "merges": merges(7),
    "lists": lists(),
    "one long value": f"a: &a {'y' * 1900}\nb: [" + ", ".join(["*a"] * 2000) + "]\n",
    "itself": "a: &a {<<: *a, b: 1}\n",
    "too deep": "a: " + "[" * 150 + "]" * 150 + "\n",
    "far too deep": "a: " + "[" * 1900 + "]" * 1900 + "\n",
    "second document": "a: 1\n---\n" + merges(7),
    "long number": "a: 1" + ":0" * 400 + ".5\n",
    "many merge keys": "e: &e {}\nm:\n" + "  <<: *e\n" * 1001,
}


@pytest.mark.parametrize("text", ODD.values(), ids=ODD)
def test_yaml_that_grows_too_much_is_named_and_not_loaded(text):
    files = {
        ".github/workflows/ci.yml": text,
        ".gitlab-ci.yml": text,
        "azure-pipelines.yml": text,
    }
    assert odd_yaml(files) == sorted(files)
    scan(files, FACTS)  # returns, and does not raise
    assert from_yaml("r", "k8s/a.yaml", text) == []


@pytest.mark.parametrize("value", ["!!timestamp x", "!!bool x", "!!int ''"])
def test_a_value_that_cannot_be_built_does_not_stop_the_scan(value):
    text = f"a: {value}\n"
    scan({".github/workflows/ci.yml": text, "azure-pipelines.yml": text}, FACTS)
    assert from_yaml("r", "k8s/a.yaml", text) == []


def test_ordinary_anchors_aliases_and_merge_keys_are_still_read():
    text = """
.defaults: &defaults
  image: node:latest
  retry: &retry
    max: 2
include:
  - remote: https://example.com/ci.yml
build:
  <<: *defaults
  script:
    - &install npm ci
    - *install
test:
  <<: [*defaults]
  retry: *retry
  script: !reference [build, script]
"""
    assert odd_yaml({".gitlab-ci.yml": text, "broken.yml": "a: [", "Dockerfile": "&a *a"}) == []
    assert "gitlab.unpinned-include" in [h.check for h in scan({".gitlab-ci.yml": text}, FACTS)]
