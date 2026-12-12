# The Checkov self-test's fixture: Checkov reads it, and nothing initializes, plans or applies it.
#
# The log group passes CKV_AWS_66 (retention set) and CKV_AWS_338 (at least a year), and fails CKV_AWS_158 (no KMS
# key), which .checkov.yml skips. So the self-test's log shows "Passed checks: 2, Failed checks: 0", and the job
# fails if Checkov doesn't read .checkov.yml.
resource "aws_cloudwatch_log_group" "fixture" {
  name              = "checkov-fixture"
  retention_in_days = 365
}
