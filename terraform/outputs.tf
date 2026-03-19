output "vpc_id" {
  description = "VPC ID"
  value       = aws_vpc.main.id
}

output "asg_name" {
  description = "Auto Scaling Group name"
  value       = aws_autoscaling_group.app.name
}

output "sns_topic_arn" {
  description = "SNS alert topic ARN"
  value       = aws_sns_topic.alerts.arn
}

output "lambda_function_name" {
  description = "Remediation Lambda function name"
  value       = aws_lambda_function.remediate.function_name
}

output "cloudwatch_dashboard_url" {
  description = "CloudWatch dashboard URL"
  value       = "https://${var.aws_region}.console.aws.amazon.com/cloudwatch/home?region=${var.aws_region}#dashboards:name=${aws_cloudwatch_dashboard.main.dashboard_name}"
}

output "cpu_anomaly_alarm_name" {
  description = "CPU anomaly detection alarm name"
  value       = aws_cloudwatch_metric_alarm.cpu_anomaly.alarm_name
}
