#!/usr/bin/env python3
"""
chaos_test.py — Validate self-healing behaviour by simulating real failures
============================================================================
Usage:
  python chaos/chaos_test.py --instance-id i-xxxx --test cpu
  python chaos/chaos_test.py --instance-id i-xxxx --test memory
  python chaos/chaos_test.py --instance-id i-xxxx --test service-kill
  python chaos/chaos_test.py --instance-id i-xxxx --test disk
  python chaos/chaos_test.py --asg-name self-healing-infra-asg --test mark-unhealthy
  python chaos/chaos_test.py --project self-healing-infra --test watch

Each test triggers the self-healing pipeline and watches the response.
"""

import argparse
import boto3
import time
import sys

ssm = boto3.client("ssm", region_name="us-east-1")
asg = boto3.client("autoscaling", region_name="us-east-1")
cw  = boto3.client("cloudwatch", region_name="us-east-1")

CHAOS_TESTS = {
    "cpu": {
        "description": "Spike CPU to 95%+ for 3 minutes",
        "setup":    ["yum install -y stress-ng 2>/dev/null || apt-get install -y stress-ng 2>/dev/null || true"],
        "commands": [
            "stress-ng --cpu $(nproc) --timeout 180s &",
            "echo 'CPU stress started -- watch CloudWatch for anomaly detection'",
        ],
    },
    "memory": {
        "description": "Consume 90% of available memory for 2 minutes",
        "setup":    ["yum install -y stress-ng 2>/dev/null || true"],
        "commands": [
            "stress-ng --vm 2 --vm-bytes 90% --timeout 120s &",
            "echo 'Memory stress started'",
        ],
    },
    "service-kill": {
        "description": "Kill httpd to simulate service crash",
        "setup":    [],
        "commands": [
            "systemctl stop httpd",
            "echo 'httpd stopped -- Lambda should detect and restart it'",
        ],
    },
    "disk": {
        "description": "Fill disk to ~95% temporarily",
        "setup":    [],
        "commands": [
            "dd if=/dev/zero of=/tmp/chaos_fill bs=1M count=2048 2>/dev/null || true",
            "df -h /",
            "echo 'Disk fill complete -- cleanup: rm /tmp/chaos_fill'",
        ],
    },
}


def run_ssm_command(instance_id, commands, timeout=120):
    print(f"  Sending SSM command to {instance_id}...")
    response   = ssm.send_command(
        InstanceIds=[instance_id],
        DocumentName="AWS-RunShellScript",
        Parameters={"commands": commands},
        TimeoutSeconds=timeout,
    )
    command_id = response["Command"]["CommandId"]
    time.sleep(6)
    result     = ssm.get_command_invocation(CommandId=command_id, InstanceId=instance_id)
    print(f"  Status: {result['StatusDetails']}")
    if result.get("StandardOutputContent"):
        print(f"  Output:\n{result['StandardOutputContent'][:300]}")
    return result["StatusDetails"] in ["Success", "InProgress"]


def run_test(instance_id, test_name):
    test = CHAOS_TESTS[test_name]
    print(f"\n[CHAOS] {test['description']}")
    if test["setup"]:
        print("  Installing dependencies...")
        run_ssm_command(instance_id, test["setup"], timeout=120)
    return run_ssm_command(instance_id, test["commands"])


def test_mark_unhealthy(asg_name):
    print(f"\n[CHAOS] Mark an instance unhealthy in ASG: {asg_name}")
    response  = asg.describe_auto_scaling_instances()
    instances = [
        i for i in response["AutoScalingInstances"]
        if i["AutoScalingGroupName"] == asg_name and i["LifecycleState"] == "InService"
    ]
    if not instances:
        print("  No InService instances found")
        return False
    target = instances[0]["InstanceId"]
    print(f"  Marking {target} as Unhealthy...")
    asg.set_instance_health(
        InstanceId=target,
        HealthStatus="Unhealthy",
        ShouldRespectGracePeriod=False
    )
    print(f"  Marked unhealthy -- ASG will terminate and replace it")
    return True


def watch_alarms(project_name, duration=300):
    print(f"\n[WATCH] Monitoring CloudWatch alarms for {duration}s...")
    alarm_names = [
        f"{project_name}-cpu-anomaly",
        f"{project_name}-status-check-failed",
        f"{project_name}-high-cpu",
    ]
    start = time.time()
    while time.time() - start < duration:
        response = cw.describe_alarms(AlarmNames=alarm_names)
        elapsed  = int(time.time() - start)
        print(f"\n[{elapsed}s elapsed]")
        for alarm in response.get("MetricAlarms", []):
            state  = alarm["StateValue"]
            symbol = "ALARM" if state == "ALARM" else "OK   " if state == "OK" else "INSUF"
            print(f"  [{symbol}] {alarm['AlarmName']}")
        if elapsed < duration:
            time.sleep(30)


def main():
    parser = argparse.ArgumentParser(description="AIOps self-healing chaos test")
    parser.add_argument("--instance-id", help="EC2 instance ID for SSM-based tests")
    parser.add_argument("--asg-name",    help="ASG name for ASG-level tests")
    parser.add_argument("--project",     default="self-healing-infra", help="Project name")
    parser.add_argument("--test", required=True,
                        choices=["cpu", "memory", "service-kill", "disk", "mark-unhealthy", "watch"],
                        help="Chaos test to run")
    parser.add_argument("--watch-duration", type=int, default=300)
    args = parser.parse_args()

    print("=" * 60)
    print("  AIOps Self-Healing Infrastructure -- Chaos Test")
    print("=" * 60)

    if args.test == "watch":
        watch_alarms(args.project, args.watch_duration)
        return

    if args.test == "mark-unhealthy":
        if not args.asg_name:
            print("ERROR: --asg-name required for mark-unhealthy test")
            sys.exit(1)
        success = test_mark_unhealthy(args.asg_name)
    else:
        if not args.instance_id:
            print("ERROR: --instance-id required for this test")
            sys.exit(1)
        success = run_test(args.instance_id, args.test)

    if success:
        print(f"\nChaos test launched. Watch the response:")
        print(f"  python chaos/chaos_test.py --project {args.project} --test watch")
    else:
        print("\nChaos test failed to launch -- check SSM connectivity")
        sys.exit(1)


if __name__ == "__main__":
    main()
