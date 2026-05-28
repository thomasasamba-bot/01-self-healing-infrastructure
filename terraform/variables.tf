variable "aws_region" {
  description = "AWS region to deploy into"
  type        = string
  default     = "us-east-1"
}

variable "project_name" {
  description = "Project name — used as prefix for all resource names"
  type        = string
  default     = "self-healing-infra"
}

variable "vpc_cidr" {
  description = "CIDR block for the VPC"
  type        = string
  default     = "10.0.0.0/16"
}

variable "instance_type" {
  description = "EC2 instance type (t2.micro = free-tier eligible)"
  type        = string
  default     = "t2.micro"
  validation {
    condition     = contains(["t2.micro", "t2.small", "t3.micro", "t3.small"], var.instance_type)
    error_message = "Must be a small instance type to keep costs low."
  }
}

variable "asg_desired" {
  description = "Desired number of EC2 instances"
  type        = number
  default     = 2
}

variable "asg_min" {
  description = "Minimum number of EC2 instances"
  type        = number
  default     = 1
}

variable "asg_max" {
  description = "Maximum number of EC2 instances"
  type        = number
  default     = 4
}

variable "cpu_threshold" {
  description = "CPU % threshold for scale-out alarm"
  type        = number
  default     = 75
}

variable "alert_email" {
  description = "Email address for SNS alert notifications (leave empty to skip)"
  type        = string
  default     = ""
}

variable "dynamodb_table_name" {
  description = "DynamoDB table name for incident audit logging (leave empty to skip)"
  type        = string
  default     = ""
}

variable "common_tags" {
  description = "Tags applied to all resources"
  type        = map(string)
  default = {
    Project     = "aiops-self-healing"
    Environment = "demo"
    ManagedBy   = "terraform"
  }
}
