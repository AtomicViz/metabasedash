# Latency Spikes

> Fictional runbook written for the fieldkit demo. Customer: Larkspur Rural Networks (fictional). Not a real operator procedure.

Owner: NOC Tier 1. Last reviewed: 2026-09-03.

## Normal latency

Median round-trip latency to the gateway is normally 25 to 45 ms. Short spikes above 100 ms during satellite handovers are expected and last under one second.

## Diagnosing sustained latency

1. Check fleet state for the terminal's `latency_ms_p50`. Sustained values above 80 ms are abnormal.
2. Check `obstruction_pct`. Partial obstruction often shows up as latency spikes before it causes drops.
3. Check whether the gateway is congested. If several terminals on the same gateway show high latency at peak hours, use the capacity-congestion runbook.
4. Ask the subscriber to test with a wired connection. In-home Wi-Fi problems are a common cause and are outside this service.

## Escalation

Open a SEV4 ticket for sustained latency above 80 ms on a single terminal with no obstruction and no congestion. Attach latency readings from at least two different hours.
