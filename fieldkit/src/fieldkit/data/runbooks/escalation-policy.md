# Escalation Policy

> Fictional runbook written for the fieldkit demo. Customer: Larkspur Rural Networks (fictional). Not a real operator procedure.

Owner: NOC Manager. Last reviewed: 2026-10-20.

## Severity levels

- SEV1: a whole gateway or region is down, or a critical-service subscriber (clinic, emergency services) has no connectivity. Page Tier 2 and the NOC manager immediately. Response within 15 minutes.
- SEV2: a gateway is degraded, a failover happened, or a firmware rollout wave regressed. Page Tier 2. Response within 1 hour.
- SEV3: a single terminal is offline after Tier 1 troubleshooting. No page. Response within 1 business day.
- SEV4: degraded performance, questions, or follow-up work. Response within 3 business days.

## Who can raise severity

Any NOC engineer may open a ticket at any severity. Only Tier 2 or the NOC manager may downgrade a SEV1 or SEV2.

## Paging rules

1. Page through the on-call tool, never by personal phone.
2. If the page is not acknowledged within 10 minutes, page the secondary.
3. Record every page in the ticket timeline.

## Automated tools and tickets

Automated assistants may draft tickets at any severity, but a human must review and file any ticket. A drafted SEV1 must be read out to the on-call engineer before it is filed.
