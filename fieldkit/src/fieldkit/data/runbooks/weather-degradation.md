# Weather Degradation

> Fictional runbook written for the fieldkit demo. Customer: Larkspur Rural Networks (fictional). Not a real operator procedure.

Owner: NOC Tier 1. Last reviewed: 2026-06-30.

## Rain fade

Heavy rain and wet snow attenuate the radio signal. Expect reduced throughput and a lower `snr_db` in fleet state during storms. Rain fade clears on its own when the cell passes.

## Snow and ice on the terminal

Terminals have a built-in heater that melts light snow. Heavy, wet snow can accumulate faster than it melts.

1. Advise the subscriber not to climb onto a roof to clear snow.
2. If the terminal is reachable from the ground, gently brush snow off with a soft broom.
3. Never use hot water, a heat gun or sharp tools on the terminal surface.

## When weather is the cause

Treat weather as the cause when the site has an active weather alert, `snr_db` is below 6, and the drop started with the storm. Do not open hardware tickets during an active weather alert. Note the alert in any subscriber communication.

## When weather is not the cause

If `snr_db` stays below 6 for more than 6 hours after the weather alert clears, troubleshoot as a hardware or obstruction problem using the terminal-offline runbook.
