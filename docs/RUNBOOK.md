# Operational Runbook — AIOps Self-Healing Infrastructure

## Overview
This runbook covers alert response, manual override, escalation paths,
and audit log queries for the AIOps self-healing pipeline.

---

## Alert Response Procedures

### CPU Anomaly (`*-cpu-anomaly`)
**Auto-remediation:** Kills top CPU processes, restarts CloudWatch agent
**If auto-remediation fails:**
1. `aws ssm start-session --target <instance-id>`
2. `ps aux --sort=-%cpu | head -10` — identify top consumers
3. `kill -15 <PID>` — graceful kill; use `-9` if unresponsive
4. Check crontab and systemd for runaway scheduled jobs
5. Escalate if a specific application is leaking CPU

### High CPU Threshold (`*-high-cpu`)
**Auto-remediation:** Restarts services, flushes OS cache, ASG scales out
**If auto-remediation fails:**
1. Check if ASG scale-out fired: `aws autoscaling describe-auto-scaling-groups`
2. Manually trigger scale-out if needed
3. Identify which workload is driving sustained CPU

### Status Check Failed (`*-status-check-failed`)
**Auto-remediation:** Marks instance Unhealthy → ASG terminates and replaces
**Expected behaviour:** ASG launches a replacement within 5 minutes
**If ASG replacement doesn't start within 10 minutes:**
1. Check ASG activity: `aws autoscaling describe-scaling-activities`
2. Verify ASG has capacity to scale within min/max bounds
3. Check for Launch Template errors in EC2 console

### Memory Anomaly
**Auto-remediation:** Flushes page cache, kills zombie processes
**If auto-remediation fails:**
1. `free -m` — check current memory usage
2. `ps aux --sort=-%mem | head -10` — identify top consumers
3. Consider instance resize if baseline memory has grown

### Disk Anomaly
**Auto-remediation:** Rotates logs, purges files older than 7 days
**If auto-remediation fails:**
1. `du -sh /* | sort -rh | head -20` — find largest directories
2. `find / -size +500M 2>/dev/null` — find large unexpected files
3. Check application log rotation configuration

---

## Manual Override

### Disable auto-remediation temporarily (e.g. during maintenance)
```bash
aws cloudwatch disable-alarm-actions \
  --alarm-names self-healing-infra-cpu-anomaly \
                self-healing-infra-status-check-failed \
                self-healing-infra-high-cpu
```

### Re-enable after maintenance
```bash
aws cloudwatch enable-alarm-actions \
  --alarm-names self-healing-infra-cpu-anomaly \
                self-healing-infra-status-check-failed \
                self-healing-infra-high-cpu
```

---

## Audit Log Queries

Query DynamoDB for recent incidents (requires DYNAMODB_TABLE env var set):

```python
import boto3
from datetime import datetime, timezone, timedelta

dynamodb = boto3.resource('dynamodb', region_name='us-east-1')
table    = dynamodb.Table('self-healing-infra-audit-log')

response = table.scan(
    FilterExpression="#ts >= :since",
    ExpressionAttributeNames={"#ts": "timestamp"},
    ExpressionAttributeValues={
        ":since": (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    }
)
for item in sorted(response['Items'], key=lambda x: x['timestamp']):
    print(f"{item['timestamp']} | {item['alarm_name']} | "
          f"{item['severity']} | {item['success_count']} OK | TTD: {item['ttd_seconds']}s")
```

---

## Escalation Path

| Severity | Auto-remediation | Escalate if fails |
|---|---|---|
| Low | Yes | On-call engineer (next business day) |
| Medium | Yes | On-call engineer (within 1 hour) |
| High | Yes | On-call engineer (immediate) |
| Critical | Yes (mark unhealthy) | Engineering lead (immediate) |

---

## Chaos Testing for Validation

```bash
# Get a live instance ID
INSTANCE_ID=$(aws autoscaling describe-auto-scaling-instances \
  --query 'AutoScalingInstances[0].InstanceId' --output text)

# Test CPU self-healing
python chaos/chaos_test.py --instance-id $INSTANCE_ID --test cpu

# Watch the response
python chaos/chaos_test.py --project self-healing-infra --test watch
```

---

## Key Resource References

| Resource | Name |
|---|---|
| ASG | `self-healing-infra-asg` |
| Lambda | `self-healing-infra-remediate` |
| SNS Topic | `self-healing-infra-alerts` |
| CloudWatch Dashboard | `self-healing-infra-dashboard` |
| Log Group | `/aws/lambda/self-healing-infra-remediate` |
