"""
AIOps Self-Healing Remediation Lambda
======================================
Triggered by SNS when CloudWatch alarms fire.
Autonomously diagnoses and remediates unhealthy EC2 instances via SSM.

Remediation flow:
  1. Parse SNS alarm message
  2. Identify affected instances in the ASG
  3. Run SSM diagnostic commands
  4. Apply tiered remediation: restart services → reboot → mark unhealthy
  5. Publish outcome notification back to SNS
"""

import json
import os
import time
import boto3
import logging
from datetime import datetime, timezone

logger = logging.getLogger()
logger.setLevel(logging.INFO)

ec2    = boto3.client("ec2")
ssm    = boto3.client("ssm")
sns    = boto3.client("sns")
asg    = boto3.client("autoscaling")

SNS_TOPIC_ARN   = os.environ["SNS_TOPIC_ARN"]
PROJECT_NAME    = os.environ["PROJECT_NAME"]
REMEDIATION_CMD = os.environ.get("REMEDIATION_CMD", "restart-services")


# ─────────────────────────────────────────────
# ENTRY POINT
# ─────────────────────────────────────────────
def handler(event, context):
    logger.info("Remediation triggered: %s", json.dumps(event))

    for record in event.get("Records", []):
        try:
            message = json.loads(record["Sns"]["Message"])
            process_alarm(message)
        except Exception as e:
            logger.error("Failed to process record: %s", str(e))
            raise

    return {"statusCode": 200, "body": "Remediation complete"}


# ─────────────────────────────────────────────
# ALARM PROCESSING
# ─────────────────────────────────────────────
def process_alarm(message):
    alarm_name  = message.get("AlarmName", "unknown")
    alarm_state = message.get("NewStateValue", "unknown")
    reason      = message.get("NewStateReason", "")
    dimensions  = {d["name"]: d["value"] for d in
                   message.get("Trigger", {}).get("Dimensions", [])}

    logger.info("Alarm: %s | State: %s | Dimensions: %s",
                alarm_name, alarm_state, dimensions)

    # Only remediate on ALARM state
    if alarm_state != "ALARM":
        logger.info("State is %s — no remediation needed", alarm_state)
        _notify(f"✅ Alarm resolved: {alarm_name}", alarm_name, "RESOLVED", {})
        return

    asg_name = dimensions.get("AutoScalingGroupName")
    if not asg_name:
        logger.warning("No ASG dimension found — skipping")
        return

    instances = get_asg_instances(asg_name)
    if not instances:
        logger.warning("No instances found in ASG %s", asg_name)
        return

    remediation_results = []
    for instance_id in instances:
        result = remediate_instance(instance_id, alarm_name)
        remediation_results.append(result)

    # Summary notification
    success = sum(1 for r in remediation_results if r["status"] == "success")
    failed  = len(remediation_results) - success

    summary = (
        f"🔧 AIOps Remediation Report\n"
        f"Alarm: {alarm_name}\n"
        f"Timestamp: {datetime.now(timezone.utc).isoformat()}\n"
        f"Instances processed: {len(remediation_results)}\n"
        f"✅ Successful: {success}  ❌ Failed: {failed}\n\n"
        + "\n".join(f"  • {r['instance_id']}: {r['status']} — {r['action']}"
                    for r in remediation_results)
    )
    _notify(summary, alarm_name, "REMEDIATED", dimensions)


# ─────────────────────────────────────────────
# INSTANCE REMEDIATION — TIERED APPROACH
# ─────────────────────────────────────────────
def remediate_instance(instance_id, alarm_name):
    logger.info("Remediating instance: %s", instance_id)

    # Step 1: Diagnose
    diag = run_diagnostics(instance_id)
    logger.info("Diagnostics for %s: %s", instance_id, diag)

    # Step 2: Tiered remediation
    if "StatusCheckFailed" in alarm_name or diag.get("status_check_failed"):
        action = "mark_unhealthy"
        success = mark_instance_unhealthy(instance_id)
    elif diag.get("high_memory") or diag.get("service_down"):
        action = "restart_services"
        success = restart_services(instance_id)
    else:
        action = "restart_services"
        success = restart_services(instance_id)

    return {
        "instance_id": instance_id,
        "action":      action,
        "status":      "success" if success else "failed",
        "diagnostics": diag,
        "timestamp":   datetime.now(timezone.utc).isoformat()
    }


# ─────────────────────────────────────────────
# DIAGNOSTICS VIA SSM
# ─────────────────────────────────────────────
def run_diagnostics(instance_id):
    script = """
#!/bin/bash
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
        response = ssm.send_command(
            InstanceIds=[instance_id],
            DocumentName="AWS-RunShellScript",
            Parameters={"commands": [script]},
            TimeoutSeconds=30
        )
        command_id = response["Command"]["CommandId"]
        time.sleep(5)  # Wait for execution

        output = ssm.get_command_invocation(
            CommandId=command_id,
            InstanceId=instance_id
        )

        stdout = output.get("StandardOutputContent", "")
        return parse_diagnostics(stdout)

    except Exception as e:
        logger.error("Diagnostics failed for %s: %s", instance_id, str(e))
        return {"error": str(e), "status_check_failed": True}


def parse_diagnostics(output):
    lines  = [l.strip() for l in output.split("\n") if l.strip()]
    result = {}
    try:
        for i, line in enumerate(lines):
            if line == "=== CPU ===":
                cpu = float(lines[i + 1]) if i + 1 < len(lines) else 0
                result["cpu_pct"] = cpu
                result["high_cpu"] = cpu > 80
            elif line == "=== MEMORY ===":
                mem = float(lines[i + 1]) if i + 1 < len(lines) else 0
                result["mem_pct"] = mem
                result["high_memory"] = mem > 85
            elif line == "=== SERVICES ===":
                svc = lines[i + 1] if i + 1 < len(lines) else ""
                result["service_down"] = "inactive" in svc or "failed" in svc
    except (IndexError, ValueError) as e:
        logger.warning("Diagnostics parse error: %s", str(e))

    result["status_check_failed"] = result.get("high_cpu") and result.get("high_memory")
    return result


# ─────────────────────────────────────────────
# REMEDIATION ACTIONS
# ─────────────────────────────────────────────
def restart_services(instance_id):
    commands = [
        "systemctl restart httpd || true",
        "systemctl restart amazon-cloudwatch-agent || true",
        "sync && echo 3 > /proc/sys/vm/drop_caches || true",
        "echo 'AIOps remediation applied at $(date)' >> /var/log/self-healing.log"
    ]
    try:
        response = ssm.send_command(
            InstanceIds=[instance_id],
            DocumentName="AWS-RunShellScript",
            Parameters={"commands": commands},
            TimeoutSeconds=60
        )
        command_id = response["Command"]["CommandId"]
        time.sleep(8)
        result = ssm.get_command_invocation(
            CommandId=command_id,
            InstanceId=instance_id
        )
        success = result.get("StatusDetails") in ["Success", "InProgress"]
        logger.info("Restart services on %s: %s", instance_id, result.get("StatusDetails"))
        return success
    except Exception as e:
        logger.error("restart_services failed for %s: %s", instance_id, str(e))
        return False


def mark_instance_unhealthy(instance_id):
    try:
        asg.set_instance_health(
            InstanceId=instance_id,
            HealthStatus="Unhealthy",
            ShouldRespectGracePeriod=False
        )
        logger.info("Marked %s as Unhealthy — ASG will replace it", instance_id)
        return True
    except Exception as e:
        logger.error("mark_unhealthy failed for %s: %s", instance_id, str(e))
        return False


# ─────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────
def get_asg_instances(asg_name):
    try:
        response  = asg.describe_auto_scaling_instances()
        instances = [
            i["InstanceId"] for i in response["AutoScalingInstances"]
            if i["AutoScalingGroupName"] == asg_name
            and i["LifecycleState"] == "InService"
        ]
        logger.info("Found %d InService instances in %s", len(instances), asg_name)
        return instances
    except Exception as e:
        logger.error("get_asg_instances failed: %s", str(e))
        return []


def _notify(message, alarm_name, action, dimensions):
    try:
        sns.publish(
            TopicArn=SNS_TOPIC_ARN,
            Subject=f"[{PROJECT_NAME}] AIOps {action}: {alarm_name}",
            Message=message
        )
    except Exception as e:
        logger.error("SNS publish failed: %s", str(e))
