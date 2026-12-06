variable "name" {
  type        = string
  description = "Who the module greets."

  validation {
    condition     = can(regex("^[a-z0-9_]+$", var.name))
    error_message = "name must contain only lowercase letters, numbers and underscores. Got: ${var.name}"
  }
}
