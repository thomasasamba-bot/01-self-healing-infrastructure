#!/usr/bin/env python3
"""
chaos_test.py — Simulate failures to validate self-healing behaviour
=====================================================================
Usage:
  python scripts/chaos_test.py --instance-id i-xxxx --test cpu
  python scripts/chaos_test.py --instance-id i-xxxx --test memory
  python scripts/chaos_test.py --instance-id i-xxxx --test service-kill
  python scripts/chaos_test.py --asg-name self-healing-infra-asg --test mark-unhealthy
"""

import argparse
import boto3
import json
import time
import sys

ssm = boto3.client("ssm", region_name="us-east-1")
asg = boto3.client("autoscaling", region_name="us-east-1")
cw  = boto3.client("cloudwatch", region_name="us-east-1")

CHAOS_TESTS = {
    "cpu": {
        "description": "Spike CPU to 95% for 3 minutes",
        "commands": [
            "stress-ng --cpu $(nproc) --timeout 180s &",
            "echo 'CPU stress started — watch CloudWatch for anomaly detection'"
        ],
        "setup": ["yum install -y stress-ng 2>/dev/null || apt-get install -y stress-ng 2>/dev/null || true"]
    },
    "memory": {
        "description": "Consume 90% of available memory for 2 minutes",
        "commands": [
            "stress-ng --vm 2 --vm-bytes 90% --timeout 120s &",
            "echo 'Memory stress started'"
        ],
        "setup": ["yum install -y stress-ng 2>/dev/null || true"]
    },
    "service-kill": {
        "description": "Kill httpd to simulate service crash",
        "commands": [
            "systemctl stop httpd",
            "echo 'httpd stopped — Lambda should detect and restart it'"
        ],
        "setup": []
    },
    "disk": {
        "description": "Fill disk to 95% temporarily",
        "commands": [
            "dd if=/dev/zero of=/tmp/chaos_fill bs=1M count=2048 2>/dev/null || true",
            "df -h /",
            "echo 'Disk fill complete — cleanup: rm /tmp/chaos_fill'"
        ],
        "setup": []
    }
}


def run_ssm_command(instance_id, commands, timeout=60):
    print(f"  Running SSM command on {instance_id}...")
    response = ssm.send_command(
        InstanceIds=[instance_id],
        DocumentName="AWS-RunShellScript",
        Parameters={"commands": commands},
        TimeoutSeconds=timeout
    )
    command_id = response["Command"]["CommandId"]
    time.sleep(5)

    result = ssm.get_command_invocation(CommandId=command_id, InstanceId=instance_id)
    print(f"  Status: {result['StatusDetails']}")
    if result.get("StandardOutputContent"):
        print(f"  Output:\n{result['StandardOutputContent'][:500]}")
    return result["StatusDetails"] in ["Success", "InProgress"]


def test_cpu(instance_id):
    test = CHAOS_TESTS["cpu"]
    print(f"\n🔥 TEST: {test['description']}")
    if test["setup"]:
        run_ssm_command(instance_id, test["setup"])
    return run_ssm_command(instance_id, test["commands"])


def test_memory(instance_id):
    test = CHAOS_TESTS["memory"]
    print(f"\n🔥 TEST: {test['description']}")
    if test["setup"]:
        run_ssm_command(instance_id, test["setup"])
    return run_ssm_command(instance_id, test["commands"])


def test_service_kill(instance_id):
    test = CHAOS_TESTS["service-kill"]
    print(f"\n🔥 TEST: {test['description']}")
    return run_ssm_command(instance_id, test["commands"])


def test_mark_unhealthy(asg_name):
    print(f"\n🔥 TEST: Mark an instance unhealthy in ASG {asg_name}")
    response = asg.describe_auto_scaling_instances()
    instances = [i for i in response["AutoScalingInstances"]
                 if i["AutoScalingGroupName"] == asg_name and i["LifecycleState"] == "InService"]

    if not instances:
        print("  No InService instances found")
        return False

    target = instances[0]["InstanceId"]
    print(f"  Marking {target} as Unhealthy...")
    asg.set_instance_health(InstanceId=target, HealthStatus="Unhealthy", ShouldRespectGracePeriod=False)
    print(f"  ✅ Marked unhealthy — ASG will terminate and replace it")
    print(f"  Watch: aws autoscaling describe-auto-scaling-instances --query 'AutoScalingInstances[?AutoScalingGroupName==`{asg_name}`]'")
    return True


def watch_alarms(project_name, duration=300):
    print(f"\n👁  Watching CloudWatch alarms for {duration}s...")
    alarm_names = [
        f"{project_name}-cpu-anomaly",
        f"{project_name}-status-check-failed",
        f"{project_name}-high-cpu"
    ]
    start = time.time()
    while time.time() - start < duration:
        response = cw.describe_alarms(AlarmNames=alarm_names)
        print(f"\n[{int(time.time() - start)}s elapsed]")
        for alarm in response.get("MetricAlarms", []):
            state  = alarm["StateValue"]
            symbol = "🔴" if state == "ALARM" else "🟢" if state == "OK" else "⚪"
            print(f"  {symbol} {alarm['AlarmName']}: {state}")
        time.sleep(30)


def main():
    parser = argparse.ArgumentParser(description="Chaos test for self-healing infrastructure")
    parser.add_argument("--instance-id", help="EC2 instance ID for SSM-based tests")
    parser.add_argument("--asg-name",    help="ASG name for ASG-level tests")
    parser.add_argument("--project",     default="self-healing-infra", help="Project name for alarm watching")
    parser.add_argument("--test", required=True,
                        choices=["cpu", "memory", "service-kill", "mark-unhealthy", "watch"],
                        help="Chaos test to run")
    parser.add_argument("--watch-duration", type=int, default=300, help="Seconds to watch alarms")
    args = parser.parse_args()

    print("=" * 60)
    print("  AIOps Self-Healing Infrastructure — Chaos Test")
    print("=" * 60)

    success = False
    if args.test == "cpu":
        success = test_cpu(args.instance_id)
    elif args.test == "memory":
        success = test_memory(args.instance_id)
    elif args.test == "service-kill":
        success = test_service_kill(args.instance_id)
    elif args.test == "mark-unhealthy":
        success = test_mark_unhealthy(args.asg_name)
    elif args.test == "watch":
        watch_alarms(args.project, args.watch_duration)
        return

    if success:
        print(f"\n✅ Chaos test launched. Now watch the self-healing response:")
        print(f"   python scripts/chaos_test.py --project {args.project} --test watch")
    else:
        print("\n❌ Chaos test failed to launch — check SSM connectivity")
        sys.exit(1)


if __name__ == "__main__":
    main()
