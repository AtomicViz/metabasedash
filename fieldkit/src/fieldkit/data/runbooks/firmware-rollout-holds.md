# Firmware Rollout Holds

> Fictional runbook written for the fieldkit demo. Customer: Larkspur Rural Networks (fictional). Not a real operator procedure.

Owner: Fleet Engineering. Last reviewed: 2026-10-01.

## What a hold is

A firmware hold pins a terminal to its current firmware version and excludes it from staged rollouts. Fleet state shows `firmware_hold: true` and a `hold_reason`.

## When to place a hold

- The terminal is part of an open investigation and its behaviour must not change.
- The subscriber runs a critical service (clinic, emergency services) and has asked for change control.
- A staged rollout wave showed a regression on this hardware revision.

## How to place or lift a hold

1. Holds are placed and lifted by Fleet Engineering only. NOC staff request a hold through a ticket; they do not set it themselves.
2. The ticket must state the terminal ID, the hold reason and a review date no more than 30 days out.
3. Lifting a hold requires the ticket owner to confirm the investigation is closed.

## Rollout wave regressions

If more than 1 percent of terminals in a rollout wave go offline within 24 hours of the update, pause the wave and open a SEV2 ticket for Fleet Engineering. Do not roll terminals back manually.

## Held terminals that go offline

A held terminal that goes offline is still troubleshot with the terminal-offline runbook. Do not lift the hold as a troubleshooting step.
