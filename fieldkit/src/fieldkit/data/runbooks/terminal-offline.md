# Terminal Offline Troubleshooting

> Fictional runbook written for the fieldkit demo. Customer: Larkspur Rural Networks (fictional). Not a real operator procedure.

Owner: NOC Tier 1. Last reviewed: 2026-09-14.

## When to use this runbook

Use this when a user terminal (UT) shows status `offline` in fleet state, or a subscriber reports no connectivity at all. If the terminal is online but slow, use the latency-spikes or speed-complaints runbooks instead.

## Step 1: Confirm the outage scope

1. Look up the terminal with the fleet status tool and note `last_seen`, `gateway` and `site`.
2. Check whether other terminals on the same gateway are also offline. Three or more offline terminals on one gateway is a gateway problem: switch to the gateway-failover runbook.
3. Check the maintenance calendar. An offline terminal inside an announced window needs no action until the window closes.

## Step 2: Power and cabling checks

1. Ask the subscriber whether the power supply LED is lit. No LED means a power fault: follow the power-and-cabling runbook.
2. Confirm the cable between the terminal and the power supply is fully seated at both ends.
3. Have the subscriber power-cycle the power supply: unplug for 60 seconds, then reconnect. Wait 10 minutes for the terminal to reacquire.

## Step 3: Check for obstruction and weather

1. If `obstruction_pct` in fleet state is above 5 percent, follow the obstruction-diagnosis runbook before anything else.
2. If the site has an active weather alert, follow the weather-degradation runbook. Do not open a hardware ticket during heavy precipitation.

## Step 4: Escalate

If the terminal is still offline 30 minutes after a successful power-cycle, with no obstruction and no weather alert, open a ticket at severity SEV3 for a single terminal. Use the escalation-policy runbook to pick severity when more than one terminal is affected. Include the terminal ID, last_seen time, and every step already tried.
