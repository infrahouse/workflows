# The root configuration of the drift self-tests' four environments, linked from environments/<name>/main.tf. It plans
# without AWS, and without a provider to download: terraform_data is Terraform's own. Each environment has its own
# state, environments/<name>/terraform.tfstate, which terraform plan reads and never writes:
#
# - in-sync: the state matches this configuration, so the plan has no changes;
# - drifted: the input was changed outside Terraform, to "changed-by-hand", so the plan changes it back;
# - fetches-main: in sync, as in-sync is, and its make plan first checks that git has the checkout's token and fetches
#   main from origin, as LoopProof production's does;
# - version-at-root: in sync, as in-sync is, and without a .terraform-version of its own, as
#   aws-service-infrahouse-app's environments are, so the drift check reads the repository root's.
#
# The others link .terraform-version to this directory's, which links to the repository root's, the one version.
terraform {
  # ih-plan has-changes reads the JSON plan's applyable, which Terraform writes since 1.8.
  required_version = ">= 1.8"
}

resource "terraform_data" "this" {
  input = "configured"
}
