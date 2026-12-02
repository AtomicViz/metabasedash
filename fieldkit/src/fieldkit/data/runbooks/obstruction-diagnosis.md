# Obstruction Diagnosis

> Fictional runbook written for the fieldkit demo. Customer: Larkspur Rural Networks (fictional). Not a real operator procedure.

Owner: NOC Tier 1. Last reviewed: 2026-08-02.

## Background

A user terminal needs a clear view of the sky. Trees, roof lines, chimneys and new construction block the beam and cause short, repeated drops. Fleet state reports `obstruction_pct`, the share of the last 12 hours in which the field of view was blocked.

## Thresholds

- Below 2 percent: normal, no action.
- 2 to 5 percent: expect brief interruptions on video calls. Advise the subscriber; no ticket.
- Above 5 percent: service-affecting. Relocation is required.

## Relocation procedure

1. Ask the subscriber to run the sky-view check in the subscriber app and send a screenshot.
2. Identify the obstruction direction from the screenshot. Most obstructions are north-facing at mid latitudes in this customer's region.
3. Recommend a new mount location at least 3 metres from the obstruction, or a pole mount that clears it.
4. After relocation, wait 12 hours and confirm `obstruction_pct` is below 2 percent.

## Seasonal obstructions

Leaf growth in late spring can push a previously clean site above 5 percent. Record seasonal sites in the ticket so the next review does not repeat the diagnosis.
