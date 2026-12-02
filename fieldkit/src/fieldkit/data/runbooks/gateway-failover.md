# Gateway Failover

> Fictional runbook written for the fieldkit demo. Customer: Larkspur Rural Networks (fictional). Not a real operator procedure.

Owner: Network Operations Tier 2. Last reviewed: 2026-07-22.

## Detecting a gateway problem

Suspect the gateway, not individual terminals, when three or more terminals served by the same gateway go offline or degraded within 15 minutes. Fleet state lists each terminal's `gateway` and each gateway's `status`.

## Automatic failover

Each ground gateway has a paired standby. When the primary misses health checks for 5 minutes, traffic shifts to the standby automatically. During failover, terminals reacquire within about 2 minutes and subscribers see one short drop.

## Manual failover procedure

1. Confirm the primary gateway status is `degraded` or `down` and that automatic failover has not triggered.
2. Page the Tier 2 on-call engineer. Manual failover is a Tier 2 action only.
3. Tier 2 drains the primary and promotes the standby, then confirms terminal reacquisition in fleet state.
4. Open a SEV2 ticket for the gateway even if failover succeeds, so the primary is repaired.

## After failover

Do not fail back to the primary until it has passed health checks for 60 minutes. Failing back early causes a second outage for every terminal on the gateway.
