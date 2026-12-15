"""A clean file per system and, per check, the smallest change that breaks it."""

from __future__ import annotations

from collections.abc import Callable

from omnikrux.secops.rules import RepoFacts

SHA = "0123456789abcdef0123456789abcdef01234567"
DIGEST = "sha256:" + "ab" * 32
FACTS = RepoFacts(
    public=True, default_branch="main", paths=frozenset({"package-lock.json", "requirements.txt"})
)

GHA = f"""name: ci
on:
  pull_request:
    paths: ["src/**"]
  push:
    branches: [main]
    paths: ["src/**"]
permissions:
  contents: read
concurrency:
  group: ${{{{ github.workflow }}}}-${{{{ github.ref }}}}
  cancel-in-progress: true
jobs:
  test:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    steps:
      - uses: actions/checkout@{SHA}
      - uses: actions/setup-node@{SHA}
        with:
          node-version: 20
          cache: npm
      - run: npm ci && npm test
"""

GITLAB = f"""include:
  - project: group/shared
    ref: {SHA}
    file: ci.yml
default:
  image: node:20@{DIGEST}
  timeout: 30 minutes
  interruptible: true
  cache:
    key: npm
    paths: [node_modules/]
stages: [test, deploy]
test:
  stage: test
  script:
    - npm ci
    - npm test
  rules:
    - changes: ["src/**"]
deploy:
  stage: deploy
  script:
    - ./deploy.sh
  rules:
    - if: '$CI_COMMIT_REF_PROTECTED == "true"'
"""

AZURE = """trigger:
  branches:
    include: [main]
  paths:
    include: [src]
resources:
  repositories:
    - repository: tpl
      type: git
      name: proj/templates
      ref: refs/tags/v1.2.0
jobs:
  - job: build
    timeoutInMinutes: 30
    pool:
      vmImage: ubuntu-latest
    steps:
      - task: Cache@2
        inputs:
          key: npm | package-lock.json
          path: node_modules
      - script: npm ci && npm test
        displayName: Test
"""

JENKINS = """pipeline {
    agent { label 'build' }
    options {
        timeout(time: 30, unit: 'MINUTES')
    }
    stages {
        stage('Build') {
            steps {
                sh 'make build'
            }
        }
    }
}
"""

DOCKER = f"""FROM python:3.12-slim@{DIGEST} AS build
RUN pip install --no-cache-dir build==1.2.1
WORKDIR /src
COPY pyproject.toml .
FROM python:3.12-slim@{DIGEST}
RUN apt-get update \\
    && apt-get install -y --no-install-recommends curl=7.88.1-10 \\
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /src /app
USER 10001:10001
EXPOSE 8080
HEALTHCHECK CMD curl -f http://localhost:8080/ || exit 1
CMD ["python", "-m", "app"]
"""

GOOD = {
    ".github/workflows/ci.yml": GHA,
    ".gitlab-ci.yml": GITLAB,
    "azure-pipelines.yml": AZURE,
    "Jenkinsfile": JENKINS,
    "Dockerfile": DOCKER,
}

Mutation = Callable[[str], str]


def sub(old: str, new: str) -> Mutation:
    def f(text: str) -> str:
        assert old in text, old
        return text.replace(old, new)

    return f


def _drop(text: str, *parts: str) -> str:
    for p in parts:
        assert p in text, p
        text = text.replace(p, "")
    return text


def drop(*parts: str) -> Mutation:
    return lambda text: _drop(text, *parts)


RUN = "      - run: npm ci && npm test"
G_DEFAULT = GITLAB[GITLAB.index("default:") : GITLAB.index("stages:")]
G_PROTECT = "  rules:\n    - if: '$CI_COMMIT_REF_PROTECTED == \"true\"'\n"
DOCKER_ONE = (
    f"FROM python:3.12-slim@{DIGEST}\nRUN make build\nUSER 10001:10001\n"
    'HEALTHCHECK CMD true\nCMD ["app"]\n'
)

# check id -> (file, [ways to break it])
BAD: dict[str, tuple[str, list[Mutation]]] = {
    "gha.unpinned-action": (
        ".github/workflows/ci.yml",
        [sub(f"actions/checkout@{SHA}", "actions/checkout@v4")],
    ),
    "gha.pull-request-target-checkout": (
        ".github/workflows/ci.yml",
        [
            lambda t: sub("on:\n  pull_request:", "on:\n  pull_request_target:")(
                sub(
                    f"      - uses: actions/checkout@{SHA}",
                    f"      - uses: actions/checkout@{SHA}\n        with:\n"
                    "          ref: ${{ github.event.pull_request.head.sha }}",
                )(t)
            )
        ],
    ),
    "gha.permissions-not-narrowed": (
        ".github/workflows/ci.yml",
        [
            drop("permissions:\n  contents: read\n"),
            sub("permissions:\n  contents: read\n", "permissions: write-all\n"),
        ],
    ),
    "gha.untrusted-input-in-run": (
        ".github/workflows/ci.yml",
        [sub(RUN, "      - run: echo ${{ github.event.pull_request.title }}")],
    ),
    "gha.long-lived-cloud-keys": (
        ".github/workflows/ci.yml",
        [sub(RUN, RUN + "\n        env:\n          K: ${{ secrets.AWS_SECRET_ACCESS_KEY }}")],
    ),
    "gha.self-hosted-public": (
        ".github/workflows/ci.yml",
        [sub("runs-on: ubuntu-latest", "runs-on: [self-hosted, linux]")],
    ),
    "gha.secret-echoed": (
        ".github/workflows/ci.yml",
        [sub(RUN, "      - run: echo ${{ secrets.NPM_TOKEN }}")],
    ),
    "gha.no-timeout": (".github/workflows/ci.yml", [drop("    timeout-minutes: 15\n")]),
    "gha.no-concurrency": (
        ".github/workflows/ci.yml",
        [
            drop(
                "concurrency:\n  group: ${{ github.workflow }}-${{ github.ref }}\n"
                "  cancel-in-progress: true\n"
            )
        ],
    ),
    "gha.no-cache": (
        ".github/workflows/ci.yml",
        [
            drop("          cache: npm\n"),
            drop("        with:\n          node-version: 20\n          cache: npm\n"),
        ],
    ),
    "gha.no-path-filter": (".github/workflows/ci.yml", [drop('    paths: ["src/**"]\n')]),
    "gha.curl-pipe-shell": (
        ".github/workflows/ci.yml",
        [sub(RUN, "      - run: curl -sSL https://example.com/i.sh | bash")],
    ),
    "gha.image-latest": (
        ".github/workflows/ci.yml",
        [
            sub(
                "runs-on: ubuntu-latest",
                "runs-on: ubuntu-latest\n    container:\n      image: node:latest",
            )
        ],
    ),
    "gitlab.unpinned-include": (
        ".gitlab-ci.yml",
        [
            sub(f"ref: {SHA}", "ref: main"),
            sub(
                "  - project: group/shared",
                "  - remote: https://x.io/a.yml\n  - project: group/shared",
            ),
        ],
    ),
    "gitlab.job-token-scope": (
        ".gitlab-ci.yml",
        [sub("./deploy.sh", "git clone https://gitlab-ci-token:${CI_JOB_TOKEN}@host/x.git")],
    ),
    "gitlab.deploy-job-unprotected": (".gitlab-ci.yml", [drop(G_PROTECT)]),
    "gitlab.long-lived-cloud-keys": (
        ".gitlab-ci.yml",
        [lambda t: "variables:\n  AWS_SECRET_ACCESS_KEY: $KEY\n" + t],
    ),
    "gitlab.secret-echoed": (".gitlab-ci.yml", [sub("./deploy.sh", "echo $DEPLOY_TOKEN")]),
    "gitlab.curl-pipe-shell": (
        ".gitlab-ci.yml",
        [sub("./deploy.sh", "curl -sSL https://example.com/i.sh | sh")],
    ),
    "gitlab.image-latest": (".gitlab-ci.yml", [sub(f"node:20@{DIGEST}", "node:latest")]),
    "gitlab.no-timeout": (
        ".gitlab-ci.yml",
        [drop("  timeout: 30 minutes\n"), drop(G_DEFAULT)],
    ),
    "gitlab.no-interruptible": (
        ".gitlab-ci.yml",
        [drop("  interruptible: true\n"), drop(G_DEFAULT)],
    ),
    "gitlab.no-cache": (
        ".gitlab-ci.yml",
        [drop("  cache:\n    key: npm\n    paths: [node_modules/]\n")],
    ),
    "gitlab.no-path-filter": (".gitlab-ci.yml", [drop('  rules:\n    - changes: ["src/**"]\n')]),
    "azure.unpinned-template": (
        "azure-pipelines.yml",
        [sub("refs/tags/v1.2.0", "refs/heads/main"), drop("      ref: refs/tags/v1.2.0\n")],
    ),
    "azure.untrusted-variable-in-script": (
        "azure-pipelines.yml",
        [sub("npm ci && npm test", "./build.sh $(Build.SourceBranchName)")],
    ),
    "azure.long-lived-cloud-keys": (
        "azure-pipelines.yml",
        [sub("jobs:\n", "variables:\n  AWS_SECRET_ACCESS_KEY: $(k)\njobs:\n")],
    ),
    "azure.secret-echoed": (
        "azure-pipelines.yml",
        [sub("npm ci && npm test", "echo $(MY_TOKEN)")],
    ),
    "azure.curl-pipe-shell": (
        "azure-pipelines.yml",
        [sub("npm ci && npm test", "curl -sSL https://example.com/i.sh | bash")],
    ),
    "azure.image-latest": (
        "azure-pipelines.yml",
        [sub("    timeoutInMinutes: 30", "    timeoutInMinutes: 30\n    container: node:latest")],
    ),
    "azure.no-timeout": ("azure-pipelines.yml", [drop("    timeoutInMinutes: 30\n")]),
    "azure.no-cache": (
        "azure-pipelines.yml",
        [
            drop(
                "      - task: Cache@2\n        inputs:\n          key: npm | package-lock.json\n"
                "          path: node_modules\n"
            )
        ],
    ),
    "azure.no-trigger-filter": ("azure-pipelines.yml", [drop("  paths:\n    include: [src]\n")]),
    "jenkins.sh-interpolated-params": (
        "Jenkinsfile",
        [
            sub("sh 'make build'", 'sh "make build ${params.TARGET}"'),
            sub(
                "sh 'make build'",
                'sh """\n                    make ${env.BRANCH_NAME}\n                    """',
            ),
        ],
    ),
    "jenkins.credentials-echoed": (
        "Jenkinsfile",
        [
            sub(
                "sh 'make build'",
                "withCredentials([string(credentialsId: 'x', variable: 'API_TOKEN')]) {\n"
                '                    echo "token is ${API_TOKEN}"\n                }',
            )
        ],
    ),
    "jenkins.agent-any": ("Jenkinsfile", [sub("agent { label 'build' }", "agent any")]),
    "jenkins.curl-pipe-shell": (
        "Jenkinsfile",
        [sub("sh 'make build'", "sh 'curl -s https://example.com/i.sh | sh'")],
    ),
    "jenkins.image-latest": (
        "Jenkinsfile",
        [sub("agent { label 'build' }", "agent { docker { image 'node:latest' } }")],
    ),
    "jenkins.no-timeout": (
        "Jenkinsfile",
        [
            drop("    options {\n        timeout(time: 30, unit: 'MINUTES')\n    }\n"),
            sub("timeout(time: 30, unit: 'MINUTES')", "disableConcurrentBuilds()"),
        ],
    ),
    "docker.runs-as-root": (
        "Dockerfile",
        [drop("USER 10001:10001\n"), sub("USER 10001:10001", "USER root")],
    ),
    "docker.base-image-latest": (
        "Dockerfile",
        [
            sub(f"FROM python:3.12-slim@{DIGEST}\nRUN apt", "FROM python:latest\nRUN apt"),
            sub(f"FROM python:3.12-slim@{DIGEST}\nRUN apt", "FROM python\nRUN apt"),
        ],
    ),
    "docker.base-image-no-digest": (
        "Dockerfile",
        [sub(f"FROM python:3.12-slim@{DIGEST}\nRUN apt", "FROM python:3.12-slim\nRUN apt")],
    ),
    "docker.secret-in-env": (
        "Dockerfile",
        [
            sub("EXPOSE 8080", "ENV DB_PASSWORD=hunter22\nEXPOSE 8080"),
            sub("EXPOSE 8080", "ARG NPM_TOKEN\nEXPOSE 8080"),
        ],
    ),
    "docker.add-url": (
        "Dockerfile",
        [sub("EXPOSE 8080", "ADD https://example.com/x.tgz /tmp/\nEXPOSE 8080")],
    ),
    "docker.curl-pipe-shell": (
        "Dockerfile",
        [sub("EXPOSE 8080", "RUN curl -fsSL https://example.com/i.sh | sh\nEXPOSE 8080")],
    ),
    "docker.unpinned-packages": ("Dockerfile", [sub("curl=7.88.1-10", "curl")]),
    "docker.no-healthcheck": (
        "Dockerfile",
        [drop("HEALTHCHECK CMD curl -f http://localhost:8080/ || exit 1\n")],
    ),
    "docker.copy-all-no-dockerignore": ("Dockerfile", [sub("COPY pyproject.toml .", "COPY . .")]),
    "docker.no-multistage": ("Dockerfile", [lambda _: DOCKER_ONE]),
    "docker.apt-lists-not-cleaned": (
        "Dockerfile",
        [drop(" \\\n    && rm -rf /var/lib/apt/lists/*")],
    ),
    "docker.sudo": ("Dockerfile", [sub("&& apt-get install", "&& sudo -E apt-get install")]),
    "docker.ssh-exposed": (
        "Dockerfile",
        [sub("EXPOSE 8080", "EXPOSE 22 8080"), sub("EXPOSE 8080", "EXPOSE 22/tcp")],
    ),
}
