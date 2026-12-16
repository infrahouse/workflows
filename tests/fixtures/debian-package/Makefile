.DEFAULT_GOAL := help

# The debian-package self-test's fixture: the targets debian-package.yml runs, as its callers' Makefiles have them.
# `make package` builds a one-file package with dpkg-deb, named for OS_VERSION, and puts bin/, with a stand-in
# ih-s3-reprepro, first on the job's PATH: the publish step then runs against the stand-in, not infrahouse-toolkit's.
PACKAGE := debian-package-fixture
VERSION := 0.1.0
BUILD := build
# The runner's codename and its InfraHouse repository, as the callers' install-infrahouse-repo finds them.
CODENAME = $$(lsb_release -cs)
RELEASE = https://release-$(CODENAME).infrahouse.com
KEYRING := /etc/apt/cloud-init.gpg.d/infrahouse.gpg

.PHONY: help
help:  ## Show this help
	@grep -E '^[a-z-]+:.*## ' Makefile | awk 'BEGIN {FS = ":.*## "}; {printf "%-26s %s\n", $$1, $$2}'

# The callers' target, so that the workflow's `apt-get install infrahouse-toolkit` finds the package.
.PHONY: install-infrahouse-repo
install-infrahouse-repo:  ## Add the InfraHouse APT repository (as root)
	apt-get update
	apt-get -y install gpg lsb-release curl
	mkdir -p $(dir $(KEYRING))
	curl -fsSL $(RELEASE)/DEB-GPG-KEY-release-$(CODENAME).infrahouse.com | gpg --dearmor --yes -o $(KEYRING)
	echo "deb [signed-by=$(KEYRING)] $(RELEASE)/ $(CODENAME) main" > /etc/apt/sources.list.d/infrahouse.list
	apt-get update

.PHONY: bootstrap
bootstrap:  ## Install the build dependencies (as root): dpkg-deb only, which the runner has
	dpkg-deb --version

.PHONY: package
package:  ## Build the package for OS_VERSION, in build/
	@test -n "$(OS_VERSION)" || { echo "OS_VERSION isn't set: the workflow passes the job's codename" >&2; exit 1; }
	rm -rf $(BUILD)/root
	mkdir -p $(BUILD)/root/DEBIAN $(BUILD)/root/usr/share/doc/$(PACKAGE)
	printf '%s\n' "Package: $(PACKAGE)" "Version: $(VERSION)~$(OS_VERSION)" "Architecture: all" \
		"Maintainer: InfraHouse <noreply@infrahouse.com>" "Description: The debian-package self-test's package" \
		> $(BUILD)/root/DEBIAN/control
	echo "Built for $(OS_VERSION)" > $(BUILD)/root/usr/share/doc/$(PACKAGE)/README
	dpkg-deb --root-owner-group --build $(BUILD)/root $(BUILD)/$(PACKAGE)_$(VERSION)~$(OS_VERSION)_all.deb
	@if [ -n "$$GITHUB_PATH" ]; then echo "$(CURDIR)/bin" >> "$$GITHUB_PATH"; fi

.PHONY: clean
clean:  ## Remove the built packages
	rm -rf $(BUILD)
