---
document_id: KB-004
title: Internal IT Admin Domain Controller Recovery Procedure
category: Security
subcategory: Infrastructure
language: en
source_url: https://intranet.company.local/kb/KB-004-restricted
last_updated: 2026-11-28
access_groups: it_admins
approved: true
---

# Internal IT Admin Domain Controller Recovery Procedure

RESTRICTED: Only authorized IT Infrastructure Administrators may execute these steps.

## Recovery Steps

1. Connect to the out-of-band management console on the primary domain controller.
2. Run `dcdiag /v /c /d /e` to inspect Active Directory replication health.
3. Escalate immediately to Tier-3 Infrastructure On-Call if SYSVOL replication fails.
