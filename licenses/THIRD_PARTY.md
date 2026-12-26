# Third party software in the OmniKrux images

OmniKrux itself is AGPL-3.0-only. Each OmniKrux image also holds programs made by others. They are separate programs that sit in the same image, and each keeps its own licence. This file names them, says where their source is, and says where their licence text is in the image. It is installed in every image at `/usr/share/licenses/omnikrux/THIRD_PARTY.md`.

## Bundled tools and charts

The charts and pip are downloaded from their upstream release at the exact version below and checked against a pinned SHA-256. Helm, OpenTofu, Trivy, cosign and the Kyverno CLI are built from their upstream source at the exact commit of the tag below (see the `Dockerfile`): their own code is not changed, and some of the Go libraries they use are raised to versions with security fixes. The source of each is the tag named in the link.

| Tool | Version | Licence | Source at that version | Image | Licence text in the image |
|---|---|---|---|---|---|
| Helm | 4.3.2 | Apache-2.0 | https://github.com/helm/helm/tree/v4.3.2 | monitoring | `/usr/share/licenses/helm/LICENSE` |
| kube-prometheus-stack chart | 93.1.1 | Apache-2.0 | https://github.com/prometheus-community/helm-charts/tree/kube-prometheus-stack-93.1.1 | monitoring | `/usr/share/licenses/helm/LICENSE` (the charts are Apache-2.0, the same text) |
| Loki chart | 7.5.0 | Apache-2.0 | https://github.com/grafana/helm-charts/tree/helm-loki-7.5.0 | monitoring | `/usr/share/licenses/helm/LICENSE` (the charts are Apache-2.0, the same text) |
| Alloy chart | 1.15.0 | Apache-2.0 | https://github.com/grafana/helm-charts/tree/alloy-1.15.0 | monitoring | `/usr/share/licenses/helm/LICENSE` (the charts are Apache-2.0, the same text) |
| pip | 26.3 | MIT (with its vendored libraries' licences in the same folder) | https://github.com/pypa/pip/tree/26.3 | agents-shell | `/usr/local/lib/python3.12/site-packages/pip-26.3.dist-info/licenses/LICENSE.txt` |
| OpenTofu | 1.13.10 | MPL-2.0 | https://github.com/opentofu/opentofu/tree/v1.13.10 | infra | `/usr/share/licenses/tofu/LICENSE` |
| Trivy | 0.76.2 | Apache-2.0 | https://github.com/aquasecurity/trivy/tree/v0.76.2 | secops | `/usr/share/licenses/trivy/LICENSE` |
| cosign | 3.1.6 | Apache-2.0 | https://github.com/sigstore/cosign/tree/v3.1.6 | secops | `/usr/share/licenses/omnikrux/cosign/LICENSE` |
| Kyverno CLI | 1.19.2 | Apache-2.0 | https://github.com/kyverno/kyverno/tree/v1.19.2 | secops | `/usr/share/licenses/kyverno/LICENSE` |

The OpenTofu source above is the source of the binary in the image, for MPL-2.0 section 3.2. The raised library versions are named in the `Dockerfile` of this OmniKrux release, at https://github.com/omnikrux/omnikrux, and their sources are in the Go module proxy, https://proxy.golang.org.

The Security app also ships the Kyverno policy library with its own `LICENSE` and `NOTICE` files in `omnikrux/secops/kyverno/`.

## Python and its packages

The Python interpreter (3.12.16, PSF-2.0, https://github.com/python/cpython/tree/v3.12.16) comes from the official Python image. The Python packages in `/app/.venv` keep their licence files in their `*.dist-info` folders.

## The web pages

The user interface is built from OmniKrux's own code and npm packages. The licences of the packages in each build are written to `THIRD_PARTY_LICENSES.md` next to the pages (`/app/static`, and `/app/ui/<app>` in the hub image).

## Alpine Linux packages

Every image is built on Alpine Linux 3.24 and holds some of its packages (for example busybox, musl, tini, ca-certificates, and in the Cloud and agent terminal images git, bash, vim and others). Many are GPL or LGPL programs, used unchanged from the Alpine repository.

- The exact source of every Alpine package is in the Alpine `aports` repository at the branch `3.24-stable`: https://gitlab.alpinelinux.org/alpine/aports. Each package's folder holds its build recipe and the link to the upstream source archive it is built from.
- Each image lists its own packages in `/lib/apk/db/installed`: the name (`P:`), the exact version (`V:`), the licence (`L:`) and the `aports` commit it was built from (`c:`). Read it with `docker run --rm --entrypoint cat <image> /lib/apk/db/installed`.
