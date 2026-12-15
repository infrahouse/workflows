# The Trivy self-tests' passing resource: Trivy reads it, and nothing initializes, plans or applies it.
#
# The log group has a KMS key and a retention, so it passes every check Trivy has for it. The trivy-without-config
# self-test scans this directory, which has no trivy.yaml: Trivy runs with its defaults.
resource "aws_cloudwatch_log_group" "passes" {
  name              = "trivy-fixture-passes"
  retention_in_days = 365
  kms_key_id        = "arn:aws:kms:us-west-2:123456789012:key/00000000-0000-0000-0000-000000000000"
}
