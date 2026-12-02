# Subscriber Speed Complaints

> Fictional runbook written for the fieldkit demo. Customer: Larkspur Rural Networks (fictional). Not a real operator procedure.

Owner: NOC Tier 1. Last reviewed: 2026-09-21.

## Triage

1. Ask the subscriber for a speed test result taken on a wired device, not over Wi-Fi.
2. Compare it with the plan's expected range. Results within the range are normal; explain this and close.
3. Check fleet state for obstruction, weather alerts and gateway status.

## Common causes

- In-home Wi-Fi interference or an old router. Outside this service; suggest moving closer to the router or a wired test.
- Peak-hour congestion on the gateway. See the capacity-congestion runbook.
- Partial obstruction. See the obstruction-diagnosis runbook.
- Rain fade during storms. See the weather-degradation runbook.

## Escalation

If wired speed tests are below half of the plan's expected range on three different days with no obstruction, weather or congestion, open a SEV4 ticket.
