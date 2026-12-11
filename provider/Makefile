# Builds and tests in the pinned golang container, so no Go is needed on the machine.
GO_IMAGE ?= golang:1.26.10-bookworm
RUN = docker run --rm -v "$(CURDIR):/src" -v omnikrux-go-cache:/go -w /src $(GO_IMAGE)

test:
	$(RUN) sh -c 'test -z "$$(gofmt -l .)" && go vet ./... && go test ./...'

# Binaries in bin/, linux and windows (the acceptance script runs the host's OpenTofu).
build:
	$(RUN) sh -c 'go build -o bin/terraform-provider-omnikrux . && GOOS=windows go build -o bin/terraform-provider-omnikrux.exe .'
