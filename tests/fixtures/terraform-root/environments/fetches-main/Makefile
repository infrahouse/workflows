# The drift fixture's fetches-main environment: in sync with its state, as in-sync is, and its make plan fetches main
# from origin first, as LoopProof production's make plan does (its www-release checks a commit against main).
include ../../terraform.mk

plan: fetch-main

# A private caller's fetch from origin needs the job's token, which the drift check's checkout keeps for git, as the
# callers' CI checkouts do. This repository is public, and git would fetch it without a token: so the target first
# checks that git has the token, the http extraheader that actions/checkout configures, and never prints it.
.PHONY: fetch-main
fetch-main:  ## Check that git has the checkout's token, and fetch main from origin
	@if ! git config --get-regexp '^http\..*\.extraheader$$' > /dev/null; then \
		echo "git has no token from the checkout: a private repository's fetch from origin would fail" >&2; \
		exit 1; \
	fi
	git fetch --no-tags origin +refs/heads/main:refs/remotes/origin/main
