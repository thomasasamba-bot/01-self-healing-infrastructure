"""
AIOps Self-Healing Remediation Lambda
======================================
Triggered by SNS when CloudWatch alarms fire.
Autonomously diagnoses and remediates unhealthy EC2 instances via SSM.

Remediation flow:
  1. Parse SNS alarm message
  2. Score anomaly severity (0.0 - 1.0)
  3. Identify affected instances in the ASG
  4. Run SSM diagnostic commands (CPU, memory, disk, services)
  5. Apply tiered remediation: restart services → mark unhealthy → ASG replaces
  6. Log full audit record to DynamoDB (MTTR tracking)
  7. Publish outcome notification back to SNS

Environment variables:
  SNS_TOPIC_ARN   - SNS topic for outcome notifications
  PROJECT_NAME    - Used for tagging and log context
  DYNAMODB_TABLE  - DynamoDB table name for audit logging (optional)
  LOG_LEVEL       - Logging level (default: INFO)
"""

import json
import os
import time
import uuid
import boto3
import logging
from datetime import datetime, timezone

logger = logging.getLogger()
logger.setLevel(os.environ.get("LOG_LEVEL", "INFO"))

# AWS clients
ec2        = boto3.client("ec2")
ssm        = boto3.client("ssm")
sns        = boto3.client("sns")
asg_client = boto3.client("autoscaling")
dynamodb   = boto3.resource("dynamodb")

# Config
SNS_TOPIC_ARN  = os.environ["SNS_TOPIC_ARN"]
PROJECT_NAME   = os.environ.get("PROJECT_NAME", "aiops-self-healing")
DYNAMODB_TABLE = os.environ.get("DYNAMODB_TABLE", "")

# Remediation playbook
REMEDIATION_PLAYBOOK = {
    "cpu-anomaly": {
        "action":   "restart-high-cpu-processes",
        "severity": "medium",
        "commands": [
            "echo '[REMEDIATION] CPU anomaly -- killing top CPU consumers'",
            "ps aux --sort=-%cpu | awk 'NR>1 && NR<=6 {print $2}' | xargs -r kill -15 || true",
            "sleep 3",
            "systemctl restart amazon-cloudwatch-agent || true",
            "echo '[REMEDIATION] CPU remediation complete at $(date)' >> /var/log/self-healing.log",
        ],
    },
    "high-cpu": {
        "action":   "restart-services-clear-cache",
        "severity": "medium",
        "commands": [
            "systemctl restart httpd || true",
            "systemctl restart amazon-cloudwatch-agent || true",
            "sync && echo 3 > /proc/sys/vm/drop_caches || true",
            "echo '[REMEDIATION] Service restart complete at $(date)' >> /var/log/self-healing.log",
        ],
    },
    "status-check-failed": {
        "action":   "mark-unhealthy-asg-replace",
        "severity": "high",
        "commands": [],
    },
    "memory": {
        "action":   "flush-memory-caches",
        "severity": "medium",
        "commands": [
            "echo '[REMEDIATION] Memory pressure -- flushing caches'",
            "sync && echo 3 > /proc/sys/vm/drop_caches || true",
            "ps aux | awk '$8==\"Z\" {print $2}' | xargs -r kill -9 || true",
            "echo '[REMEDIATION] Memory remediation complete at $(date)' >> /var/log/self-healing.log",
        ],
    },
    "disk": {
        "action":   "rotate-logs-purge-old-files",
        "severity": "low",
        "commands": [
            "echo '[REMEDIATION] Disk pressure -- rotating logs'",
            "journalctl --vacuum-time=2d || true",
            "find /var/log -name '*.log' -mtime +7 -delete || true",
            "rm -f /tmp/chaos_fill* || true",
            "echo '[REMEDIATION] Disk remediation complete at $(date)' >> /var/log/self-healing.log",
        ],
    },
}


def handler(event, context):
    logger.info("Remediation triggered: %s", json.dumps(event))
    detection_time = datetime.now(timezone.utc)
    results = []

    for record in event.get("Records", []):
        try:
            message = json.loads(record["Sns"]["Message"])
            result  = process_alarm(message, detection_time)
            results.append(result)
        except Exception as e:
            logger.error("Failed to process record: %s", str(e), exc_info=True)
            results.append({"error": str(e)})

    return {
        "statusCode": 200,
        "body": json.dumps({"processed": len(results), "results": results})
    }


def process_alarm(message: dict, detection_time: datetime) -> dict:
    alarm_name  = message.get("AlarmName", "unknown")
    alarm_state = message.get("NewStateValue", "unknown")
    reason      = message.get("NewStateReason", "")
    dimensions  = {
        d["name"]: d["value"]
        for d in message.get("Trigger", {}).get("Dimensions", [])
    }
    incident_id = str(uuid.uuid4())

    logger.info("Alarm: %s | State: %s | Incident: %s", alarm_name, alarm_state, incident_id)

    if alarm_state != "ALARM":
        logger.info("State is %s -- no remediation needed", alarm_state)
        _notify(f"Alarm resolved: {alarm_name}\nReason: {reason}", alarm_name, "RESOLVED")
        return {"incident_id": incident_id, "alarm": alarm_name, "action": "none", "reason": "not-alarm-state"}

    anomaly_score = score_anomaly(alarm_name, message)
    logger.info("Anomaly score: %s", anomaly_score)

    asg_name  = dimensions.get("AutoScalingGroupName")
    instances = get_asg_instances(asg_name) if asg_name else []

    if not instances:
        logger.warning("No instances found for alarm %s", alarm_name)
        return {"incident_id": incident_id, "alarm": alarm_name, "action": "none", "reason": "no-instances"}

    remediation_results = []
    for instance_id in instances:
        result = remediate_instance(instance_id, alarm_name, asg_name)
        remediation_results.append(result)

    resolution_time = datetime.now(timezone.utc)
    ttd_seconds     = (resolution_time - detection_time).seconds
    success_count   = sum(1 for r in remediation_results if r["status"] == "success")
    failed_count    = len(remediation_results) - success_count

    summary = (
        f"AIOps Remediation Report\n"
        f"Incident ID:  {incident_id}\n"
        f"Alarm:        {alarm_name}\n"
        f"Severity:     {anomaly_score['severity']}\n"
        f"TTD:          {ttd_seconds}s\n"
        f"Instances:    {len(remediation_results)} processed\n"
        f"Successful:   {success_count}  Failed: {failed_count}\n\n"
        + "\n".join(f"  {r['instance_id']}: {r['status']} -- {r['action']}" for r in remediation_results)
    )
    _notify(summary, alarm_name, "REMEDIATED")

    audit_payload = {
        "incident_id":         incident_id,
        "alarm_name":          alarm_name,
        "asg_name":            asg_name or "unknown",
        "anomaly_score":       anomaly_score,
        "instances_processed": len(remediation_results),
        "success_count":       success_count,
        "failed_count":        failed_count,
        "ttd_seconds":         ttd_seconds,
        "detection_time":      detection_time.isoformat(),
        "resolution_time":     resolution_time.isoformat(),
        "raw_alarm":           message,
    }
    _log_to_dynamodb(incident_id, audit_payload)

    return {
        "incident_id":   incident_id,
        "alarm_name":    alarm_name,
        "severity":      anomaly_score["severity"],
        "ttd_seconds":   ttd_seconds,
        "success_count": success_count,
        "failed_count":  failed_count,
    }


def score_anomaly(alarm_name: str, alarm_data: dict) -> dict:
    datapoints = alarm_data.get("TriggeringDatapoints", [{}])
    current    = datapoints[0].get("Value", 0) if datapoints else 0
    threshold  = alarm_data.get("Threshold", 0)

    if threshold and current:
        deviation = abs(current - threshold) / max(threshold, 1)
        score     = min(deviation / 2, 1.0)
    else:
        score = 0.5

    if "status-check" in alarm_name.lower():
        score    = 0.9
        severity = "critical"
    elif score > 0.7:
        severity = "high"
    elif score > 0.4:
        severity = "medium"
    else:
        severity = "low"

    return {"score": round(score, 3), "severity": severity, "current": current, "threshold": threshold}


def remediate_instance(instance_id: str, alarm_name: str, asg_name: str) -> dict:
    logger.info("Remediating instance: %s | Alarm: %s", instance_id, alarm_name)
    diagnostics = run_diagnostics(instance_id)
    playbook    = _get_playbook(alarm_name)

    if "status-check" in alarm_name.lower() or diagnostics.get("status_check_failed"):
        action  = "mark-unhealthy-asg-replace"
        success = mark_instance_unhealthy(instance_id)
    elif playbook and playbook["commands"]:
        action  = playbook["action"]
        success = run_ssm_remediation(instance_id, playbook["commands"])
    else:
        action  = "restart-services-default"
        success = restart_services(instance_id)

    return {
        "instance_id": instance_id,
        "action":      action,
        "status":      "success" if success else "failed",
        "diagnostics": diagnostics,
        "timestamp":   datetime.now(timezone.utc).isoformat(),
    }


def run_diagnostics(instance_id: str) -> dict:
    script = """#!/bin/bash
echo "=== CPU ==="
top -bn1 | grep "Cpu(s)" | awk '{print $2}' | tr -d '%us,'
echo "=== MEMORY ==="
free -m | awk '/Mem/{printf "%.0f", $3/$2*100}'
echo "=== DISK ==="
df -h / | awk 'NR==2{print $5}' | tr -d '%'
echo "=== SERVICES ==="
systemctl is-active httpd 2>/dev/null || echo "httpd-inactive"
systemctl is-active amazon-ssm-agent
echo "=== LOAD ==="
uptime | awk -F'load average:' '{print $2}' | awk '{print $1}' | tr -d ','
"""
    try:
        response   = ssm.send_command(
            InstanceIds=[instance_id],
            DocumentName="AWS-RunShellScript",
            Parameters={"commands": [script]},
            TimeoutSeconds=30,
            Comment=f"AIOps diagnostics -- {PROJECT_NAME}"
        )
        command_id = response["Command"]["CommandId"]
        time.sleep(6)
        output     = ssm.get_command_invocation(CommandId=command_id, InstanceId=instance_id)
        return _parse_diagnostics(output.get("StandardOutputContent", ""))
    except Exception as e:
        logger.error("Diagnostics failed for %s: %s", instance_id, str(e))
        return {"error": str(e), "status_check_failed": True}


def _parse_diagnostics(output: str) -> dict:
    lines  = [l.strip() for l in output.split("\n") if l.strip()]
    result = {}
    try:
        for i, line in enumerate(lines):
            if line == "=== CPU ===":
                cpu = float(lines[i + 1]) if i + 1 < len(lines) else 0
                result["cpu_pct"]  = cpu
                result["high_cpu"] = cpu > 80
            elif line == "=== MEMORY ===":
                mem = float(lines[i + 1]) if i + 1 < len(lines) else 0
                result["mem_pct"]     = mem
                result["high_memory"] = mem > 85
            elif line == "=== DISK ===":
                disk = float(lines[i + 1]) if i + 1 < len(lines) else 0
                result["disk_pct"]  = disk
                result["high_disk"] = disk > 90
            elif line == "=== SERVICES ===":
                svc = lines[i + 1] if i + 1 < len(lines) else ""
                result["service_down"] = "inactive" in svc or "failed" in svc
    except (IndexError, ValueError) as e:
        logger.warning("Diagnostics parse error: %s", str(e))
    result["status_check_failed"] = result.get("high_cpu", False) and result.get("high_memory", False)
    return result


def run_ssm_remediation(instance_id: str, commands: list) -> bool:
    try:
        response   = ssm.send_command(
            InstanceIds=[instance_id],
            DocumentName="AWS-RunShellScript",
            Parameters={"commands": commands},
            TimeoutSeconds=120,
            Comment=f"AIOps remediation -- {PROJECT_NAME}"
        )
        command_id = response["Command"]["CommandId"]
        time.sleep(8)
        result     = ssm.get_command_invocation(CommandId=command_id, InstanceId=instance_id)
        success    = result.get("StatusDetails") in ["Success", "InProgress"]
        logger.info("SSM remediation on %s: %s", instance_id, result.get("StatusDetails"))
        return success
    except Exception as e:
        logger.error("SSM remediation failed for %s: %s", instance_id, str(e))
        return False


def restart_services(instance_id: str) -> bool:
    commands = [
        "systemctl restart httpd || true",
        "systemctl restart amazon-cloudwatch-agent || true",
        "sync && echo 3 > /proc/sys/vm/drop_caches || true",
        "echo '[REMEDIATION] Default restart complete at $(date)' >> /var/log/self-healing.log",
    ]
    return run_ssm_remediation(instance_id, commands)


def mark_instance_unhealthy(instance_id: str) -> bool:
    try:
        asg_client.set_instance_health(
            InstanceId=instance_id,
            HealthStatus="Unhealthy",
            ShouldRespectGracePeriod=False
        )
        logger.info("Marked %s as Unhealthy -- ASG will terminate and replace", instance_id)
        return True
    except Exception as e:
        logger.error("mark_unhealthy failed for %s: %s", instance_id, str(e))
        return False


def get_asg_instances(asg_name: str) -> list:
    try:
        response  = asg_client.describe_auto_scaling_instances()
        instances = [
            i["InstanceId"]
            for i in response["AutoScalingInstances"]
            if i["AutoScalingGroupName"] == asg_name and i["LifecycleState"] == "InService"
        ]
        logger.info("Found %d InService instances in %s", len(instances), asg_name)
        return instances
    except Exception as e:
        logger.error("get_asg_instances failed: %s", str(e))
        return []


def _get_playbook(alarm_name: str):
    alarm_lower = alarm_name.lower()
    for pattern, playbook in REMEDIATION_PLAYBOOK.items():
        if pattern in alarm_lower:
            return playbook
    return None


def _log_to_dynamodb(incident_id: str, payload: dict) -> None:
    if not DYNAMODB_TABLE:
        logger.info("DYNAMODB_TABLE not set -- skipping audit log")
        return
    table = dynamodb.Table(DYNAMODB_TABLE)
    try:
        table.put_item(Item={
            "incident_id":         incident_id,
            "timestamp":           datetime.now(timezone.utc).isoformat(),
            "project":             PROJECT_NAME,
            "alarm_name":          payload.get("alarm_name", "unknown"),
            "asg_name":            payload.get("asg_name", "unknown"),
            "severity":            payload.get("anomaly_score", {}).get("severity", "unknown"),
            "anomaly_score":       str(payload.get("anomaly_score", {}).get("score", 0)),
            "instances_processed": payload.get("instances_processed", 0),
            "success_count":       payload.get("success_count", 0),
            "failed_count":        payload.get("failed_count", 0),
            "ttd_seconds":         str(payload.get("ttd_seconds", 0)),
            "detection_time":      payload.get("detection_time", ""),
            "resolution_time":     payload.get("resolution_time", ""),
            "raw_alarm":           json.dumps(payload.get("raw_alarm", {}))[:4000],
        })
        logger.info("Incident logged to DynamoDB: %s", incident_id)
    except Exception as e:
        logger.error("DynamoDB write failed: %s", str(e))


def _notify(message: str, alarm_name: str, action: str) -> None:
    try:
        sns.publish(
            TopicArn=SNS_TOPIC_ARN,
            Subject=f"[{PROJECT_NAME}] AIOps {action}: {alarm_name}",
            Message=message
        )
    except Exception as e:
        logger.error("SNS publish failed: %s", str(e))
