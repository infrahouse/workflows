# The Trivy self-tests' failing resource: Trivy reads it, and nothing initializes, plans or applies it.
#
# The log group has no KMS key, so it fails AVD-AWS-0017 ("Log group is not encrypted"). The trivy self-test's
# trivy.yaml skips this directory; scanned without it, the job fails.
resource "aws_cloudwatch_log_group" "fails" {
  name              = "trivy-fixture-fails"
  retention_in_days = 365
}
