# Changes

## 1.10.0

- Each target has three named favourites. Slot 1 keeps the previous favourite, buttons and action defaults. Use the other two slots independently.
- Split beds open on **Both** by default. Choose another initial side in the card editor or YAML.
- A per-side native lift time lets Home Assistant estimate backrest movement when the alarm becomes due. This leaves the module’s lift unchanged.
- **Full rise if unanswered** is optional and disabled by default. Choose **Backrest** or **All sections** and set a delay from alarm time that covers the native lift. Each independent side has its own settings.
- Snooze and Dismiss work during the estimated lift and fully lower the backrest. Stop, manual movement, alarm changes and lost contact cancel the pending rise. Missed rises are never replayed.

## 1.9.1

- Holding an arrow during **Lower fully** now sends one Stop for the affected descent, waits for confirmation and allows 250 ms for the controller to settle. This applies even when the new direction is down or the chosen motor finished before another section.
- Release, Stop, connection loss, unload or a newer selection cancels a pending start. Ongoing hold renewals skip the pause. The other side keeps its own deadline.
- Native covers, position targets and nudge buttons use the same transition. Existing calibration, favourites and entity IDs carry over.

## 1.9.0

- Adds **Lower fully** to the dashboard and native buttons for each available target. Independent beds get Left, Both and Right. A single or synchronized base gets one button.
- Adds the `auping_connect.lower_fully` action. Select exactly one section cover to address the entire corresponding side.
- A full descent uses each fitted motor’s calibrated lower time, even at estimated 0%. Each channel has a bounded duration. Home Assistant sends an explicit Stop when the last motor on that side finishes. You can interrupt with Stop.
- Adds Marketplace metadata, brand images, repository validation workflows and a reproducible manual package.

Existing entries, favourites, motor timing settings, alarm configuration and dashboard YAML carry over. Restart Home Assistant after upgrading and fully reload the dashboard. Verify the physical bed before using position targets.

## 1.8.0

Recall a favourite from any known stationary position. The two sides can start at different heights. Review automations that previously depended on Recall being rejected above flat.

## 1.7.0

Improved movement estimates, stop handling, alarm reconciliation, device reconfiguration and card loading.

## Earlier versions

Added native covers, calculated positions, independent timings, the dashboard card, side synchronization, module alarms and Home Assistant alarm responses.
