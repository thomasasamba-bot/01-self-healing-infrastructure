variable "aws_region" {
  description = "AWS region to deploy resources"
  type        = string
  default     = "us-east-1"
}

variable "project_name" {
  description = "Project name used as prefix for all resources"
  type        = string
  default     = "self-healing-infra"
}

variable "vpc_cidr" {
  description = "CIDR block for the VPC"
  type        = string
  default     = "10.0.0.0/16"
}

variable "instance_type" {
  description = "EC2 instance type (t2.micro stays free-tier eligible)"
  type        = string
  default     = "t2.micro"
}

variable "asg_desired" {
  description = "Desired number of EC2 instances in ASG"
  type        = number
  default     = 2
}

variable "asg_min" {
  description = "Minimum number of EC2 instances in ASG"
  type        = number
  default     = 1
}

variable "asg_max" {
  description = "Maximum number of EC2 instances in ASG"
  type        = number
  default     = 4
}

variable "cpu_threshold" {
  description = "CPU utilization percentage that triggers scale-out alarm"
  type        = number
  default     = 75
}

variable "alert_email" {
  description = "Email address for SNS alert notifications (leave empty to skip)"
  type        = string
  default     = ""
}

variable "common_tags" {
  description = "Common tags applied to all resources"
  type        = map(string)
  default = {
    Project     = "self-healing-infra"
    ManagedBy   = "terraform"
    Environment = "demo"
    Owner       = "thomas-asamba"
  }
}
