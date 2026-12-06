# A fixture module for the self-test of terraform-module-ci.yml and terraform-module-cd.yml.
# It uses only Terraform's built-in provider, so `terraform init -backend=false` downloads nothing.
locals {
  greeting = "Hello, ${var.name}!"
}

resource "terraform_data" "greeting" {
  input = local.greeting
}
