# The root configuration of the drift self-tests' two environments, linked from environments/<name>/main.tf, as a
# service repository's environments share its .terraform-version. It plans without AWS, and without a provider to
# download: terraform_data is Terraform's own. The environments differ only in their state,
# environments/<name>/terraform.tfstate, which terraform plan reads and never writes:
#
# - in-sync: the state matches this configuration, so the plan has no changes;
# - drifted: the input was changed outside Terraform, to "changed-by-hand", so the plan changes it back.
terraform {
  # ih-plan has-changes reads the JSON plan's applyable, which Terraform writes since 1.8.
  required_version = ">= 1.8"
}

resource "terraform_data" "this" {
  input = "configured"
}
