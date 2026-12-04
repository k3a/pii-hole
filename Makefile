BUILDSTAMP := $(shell date -I)-$(shell git rev-parse --short HEAD)
IMAGE := ghcr.io/k3a/piihole

.PHONY: docker push test up

docker:
	docker build --platform linux/amd64 -t $(IMAGE):$(BUILDSTAMP) -t $(IMAGE):latest -f Dockerfile .

push: docker
	docker push $(IMAGE):$(BUILDSTAMP)
	docker push $(IMAGE):latest
