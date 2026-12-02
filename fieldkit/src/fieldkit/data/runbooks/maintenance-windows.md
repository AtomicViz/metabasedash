# Maintenance Windows

> Fictional runbook written for the fieldkit demo. Customer: Larkspur Rural Networks (fictional). Not a real operator procedure.

Owner: Change Management. Last reviewed: 2026-07-09.

## Standard window

Planned gateway maintenance runs Tuesdays and Thursdays between 02:00 and 05:00 local time. Subscribers on the affected gateway are notified 72 hours in advance.

## During a window

1. Terminals on the affected gateway may drop for up to 20 minutes.
2. Do not open tickets for terminals that drop inside an announced window.
3. If a terminal is still offline 60 minutes after the window closes, troubleshoot it with the terminal-offline runbook.

## Emergency maintenance

Emergency maintenance can happen outside the standard window with 1 hour notice. It is announced in the NOC channel and logged by Change Management. Treat it like a standard window for ticketing.

## Freeze periods

No planned maintenance runs during declared freeze periods, such as regional emergencies. Change Management announces freezes.
