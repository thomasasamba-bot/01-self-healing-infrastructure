# Blameless Post-Mortem Template

---

## Incident Details
- **Incident ID:** `[uuid]`
- **Date:** `[YYYY-MM-DD]`
- **Duration:** `[X minutes — detection to resolution]`
- **Severity:** `[Low | Medium | High | Critical]`
- **Status:** `[Resolved | Ongoing]`
- **Incident Commander:** `[Name]`

---

## Summary
_One paragraph: what happened, what was impacted, how it was resolved, and whether it was automatic or manual._

---

## Timeline

| Time (UTC) | Event |
|---|---|
| HH:MM | Anomaly detection alarm entered ALARM state |
| HH:MM | SNS triggered Lambda remediation function |
| HH:MM | Lambda scored anomaly and selected remediation action |
| HH:MM | SSM command executed on affected instance(s) |
| HH:MM | Alarm returned to OK state |
| HH:MM | Incident record written to DynamoDB audit log |

---

## Root Cause
_What was the underlying technical cause?_

---

## Contributing Factors
_What conditions made this possible or worse?_

---

## What Went Well
_Self-healing worked? Detection was fast? Communication was clear?_

---

## What Could Be Improved
_Monitoring gaps? Runbook missing? Alert came too late?_

---

## Action Items

| Action | Owner | Due Date | Status |
|---|---|---|---|
| [Action 1] | [Name] | [Date] | Open |
| [Action 2] | [Name] | [Date] | Open |

---

## Metrics

| Metric | Value |
|---|---|
| Time to Detect (TTD) | X minutes |
| Time to Resolve (TTR) | X minutes |
| Human intervention required | Yes / No |
| SLA breached | Yes / No |
| Auto-remediation successful | Yes / No |

---

## Example: Completed Post-Mortem

**Incident ID:** `a3f7c291-disk-2024-11-14`
**Date:** 14 November 2024 · **Duration:** 11 minutes · **Severity:** Low

**Summary:** A disk pressure anomaly was detected on worker node `i-0abc123def456` at 03:14 UTC.
The self-healing pipeline autonomously identified the issue, rotated stale logs, and resolved the anomaly
without human intervention. No SLA breach occurred. MTTR: 11 minutes.

**Root Cause:** Application debug logging left at DEBUG level following a deployment three days prior.
Over 72 hours, debug logs accumulated ~18GB, consuming 94% of root volume.

**What Went Well:** Pipeline detected and resolved at 3am without paging anyone. DynamoDB audit log enabled
full post-incident reconstruction.

**Action Items:**
- Add logrotate config for all application log paths — due 21 Nov
- Add log level check to deployment checklist — due 21 Nov

---

*This post-mortem is blameless. The goal is systemic improvement, not individual fault.*
