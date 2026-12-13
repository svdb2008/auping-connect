# Auping Connect for Home Assistant · 1.10.4

Control an adjustable bed over your home network with the **separate Auping Connect module**. The integration adds native covers, a dashboard card with hold-to-move arrows, saved favourites, and the module’s one-time wake-up alarm.

This version targets the original external Wi-Fi box supplied with the 2018–October 2022 Smart Base and compatible bases. The later CBU5 Hive uses different hardware. [Auping model guide](https://www.auping.com/en/customer-service/smartbase-support) · [Auping hardware FAQ](https://www.auping.com/en/customer-service/smartbase-support/auping-smart-base-faq)

## Changes in 1.10.4

**Snooze**, **Dismiss** and **Lower fully** now time the final Stop from the module’s acknowledgement. A delay delivering the command could previously shorten the descent. The [alarm card](wake-up-split.png) shows the full lower time for each selected motor in seconds.

## Changes in 1.10.3

With **Full rise if unanswered** enabled, **Snooze** and **Dismiss** fully lower the sections selected in **Full rise target**. This applies even if you answer before the automatic rise begins. With full rise switched off, both buttons lower only the backrest. [See the two targets side by side](wake-up-split.png).

## Changes in 1.10.2

**Snooze** and **Dismiss** stay available [while the bed rises](wake-up-full-rise.png) and after it reaches the top. On a split bed, you can answer each side independently, including when one side has finished rising and the other is still moving.

## Changes in 1.10.1

When both independent sides ring, [Both shows two separate rows](wake-up-split.png). Press **Snooze** or **Dismiss** on either side while the other is still responding. Each press cancels just that side’s pending full rise. Existing alarm settings, entity IDs and dashboard YAML carry over.

## Changes in 1.10

- The split-bed card opens on **Both**. An existing anchor cover continues to identify the module.
- Each target has [three named favourites](#save-and-recall-a-favourite). Your existing favourite stays in slot 1.
- Set the [native alarm lift time](#estimate-the-native-alarm-lift) to include alarm movement in position estimates. You can also enable [full rise after an unanswered alarm](#full-rise-after-an-unanswered-alarm) for the backrest or all fitted sections. Automatic full rise is off by default.

## Changes in 1.9

[Lower fully](#lower-fully) is available on the card, in native device controls and as an action for scripts. Use it when position estimates have drifted or after a restart. The motor can still be active while the drawing shows flat.

## Changes in 1.8

**Recall** now moves directly from any known, stationary position to the [saved favourite](#save-and-recall-a-favourite). The card, Home Assistant button and `auping_connect.recall_favourite` action all use the same calculation. On **Both**, sides can start at different heights. Existing favourites work without saving them again.

**Review automations that call Recall.** A call that used to be rejected when the bed was raised can now move sections up or down. If an automation should only run from flat, add a condition that its **All sections** cover is `closed` (use **Back** for a single motor).

## Changes in 1.7

- **Motor travel.** Short movements retain fractional travel internally. The cover, slider, favourite and side comparison use the same sample time. If one side keeps moving while the other acknowledges a request, Home Assistant recalculates the remaining movement before sending the second command.
- **Stop and hold.** A lost connection ends renewals of the old press. Release and the last pulse’s final Stop still have a chance to reach the module. An endpoint request cannot leave a delayed Stop behind a pending movement. Holding Escape or Enter on Stop sends one Stop per keypress.
- **Alarms.** Set, Clear and Snooze check the module’s reported time for each selected slot. Home Assistant reads the schedule again after a lost reply and never retries the alarm write automatically. A backrest alarm keeps the estimates of other stationary sections. Unknown or invalid slots can recover on the next poll.
- **Setup and editing.** If the module changes address, discovery can update its existing entry after you enter a working sharing code and the MAC address matches. The calibration form checks for layout changes and waits for confirmed stationary motors. A timing editor closes if its entity disappears. Unrelated updates preserve snooze drafts.
- **Card loading.** The card waits for Home Assistant to finish setting up its browser component registry. This fixes an intermittent configuration error on the older frontend when the card loaded very early.
- **Dashboard performance.** During movement, the integration updates position entities on the affected side and the combined controls. The card uses Home Assistant’s entity registry to avoid repeatedly scanning the full installation.

## Upgrading from 1.10.3 or earlier

If you already use **All sections** with full rise enabled, check each side’s target before the next alarm. Snooze and Dismiss will now lower those sections even if the automatic rise has yet to start.

1. With the bed stationary, install the update from the Marketplace if you installed it there. For a manual installation, replace the entire `custom_components/auping_connect` folder on your Home Assistant server with the folder of the same name from the ZIP, including `auping-bed-card.js`. Keep your existing integration entry and card YAML.
2. Restart Home Assistant. **Fully refresh the dashboard on every device**, including reopening the Companion app. If you manually served an older copy of the JavaScript, switch to the bundled copy.
3. Check [Motor travel times](#calibrate-the-percentages). Your existing entity IDs, timings and favourites carry over. A restart clears the current position estimates. Fully raise or lower each unknown section with Home Assistant to establish a reference. If the selected bed is already physically flat, select **Mark flat** instead.

The module keeps its one-time wake-up schedule during the upgrade. Setup reads the module without sending alarm changes or movement commands. Your saved snooze intervals carry over. If you use restricted accounts, grant control of the corresponding **Wake-up time** entity to set an alarm and **Clear alarm** button to clear it. A whole-bed action needs the corresponding permission on each independent side.

### Notes for earlier releases

Version 1.6 introduced the [Alarm due event, Snooze and Dismiss](#wake-up-alarm) and revised [Stop handling](#how-stopping-works).

**If updating from 1.4 or earlier, review automations that set a percentage.** Since 1.5, percentages count motor travel from the moment the motor starts. The upward delay only affects the drawing. A 50% target on a 12-second motor with a 1.5-second delay now takes 6 seconds from flat. The same target took 6.75 seconds in version 1.4. Existing favourites keep their saved motor times, so their displayed percentages may change.

The [Both tab](sync-sides.png) shows estimated percentages for shared motors and two one-time sync buttons. Hold arrows also work at estimated endpoints. Release the arrow to send Stop.

Version 1.3 exposed motor timings only through the integration’s **Configure** dialog. Later versions also have editable timing entities on the device and a timing panel on the card. [See the device settings](device-configuration.png) · [See the card settings](motor-travel-times.png)

If upgrading from 1.1, review automations using `cover.open_cover` or `cover.close_cover`. Those actions run to an endpoint. The original button entities still perform short nudges. The integration uses default delays if you have no saved delay, or zero if the default would exceed or equal a saved raise time. An older card’s optional `travel_seconds` drawing settings do not automatically migrate.

## First installation

For a Marketplace installation use the [project installation link](README.md#install). After downloading the integration go to step 2. For a manual installation follow all steps below.

1. Use Home Assistant Core 2026.10 or later. Extract [auping-connect-1.10.4.zip](https://github.com/svdb2008/auping-connect/releases/download/1.10.4/auping-connect-1.10.4.zip) into the Home Assistant server’s configuration directory, the folder containing `configuration.yaml`. The resulting path should be `custom_components/auping_connect/manifest.json`.
2. Restart Home Assistant after a manual install or when prompted. Go to **Settings → Devices & services** and choose the discovered module or **Add integration → Auping Connect**. Enter the module’s IP address and the eight-character code under the QR image in **Settings → Share** in the Auping Connect app. [Auping setup](https://www.auping.com/en/customer-service/smartbase-support/installation) · [App settings](https://github.com/ToracX/homebridge-auping-connect)
3. Confirm the detected layout and nudge duration. For an unfamiliar layout code, select the motor count for each base. Choose synchronized movement when two bases support a single mattress. Setup reads the module configuration without sending any motor commands.
4. Refresh the dashboard in your browser or reopen the Companion app. The integration loads the dashboard card automatically. Go to **Edit dashboard → Add card → Manual** and paste the YAML below, or find **Auping Smart Base** in the card picker.

```yaml
type: custom:auping-bed-card
title: Smart Base
```

With one Connect module, the card finds its covers automatically. With several modules, use the visual editor to select one cover from the intended bed or add `entity: cover.auping_connect_c12b_left_back` with your own entity ID. The card starts on **Both** on split beds, even when the anchor is a left or right cover. To change the initial view, choose the side in the card editor or add `side: left` or `side: right` to the YAML. [Home Assistant custom cards](https://contributors.home-assistant.io/frontend/custom-ui/card/)

## Adjust the bed

| Base | Individually adjustable sections |
| --- | --- |
| Standard 1M | Back |
| Standard 2M | Back, legs |
| Standard 3M | Head, back, legs |
| Royal 2M | Back, legs |
| Royal 5M | Head, back, upper legs, lower back, feet |

On a split bed, choose **Left**, **Both**, or **Right**. The **Both** tab includes every fitted motor. For example, with 2M on the left and 3M on the right, **Head (right only)** controls the right headrest without interrupting the left side. Common sections operate on both sides. A single synchronized mattress continues to use only matched motors. [See the mixed-base card](bed-card-both.png).

To display native controls directly on a dashboard, add a [Tile card with Cover open/close and Cover position features](https://www.home-assistant.io/dashboards/features/#cover-openclose). See [cover-tile.yaml](cover-tile.yaml) and replace the example entity ID with one of your Auping covers. Your existing [Auping Smart Base card](bed-card.yaml) also gains position sliders automatically.

| Control | What happens |
| --- | --- |
| Native cover ↑ or ↓ | Runs for the remaining calibrated stroke, or the full calibrated time if the starting point is unknown. Press **Stop** to interrupt it. |
| Native cover percentage or card slider | Moves from the calculated position to the selected target. The card sends the selected target on release. |
| Arrows on the Auping Smart Base card | Hold to move, even at an estimated 0% or 100%. Release to send Stop. Supports touch, pen, mouse, Space and Enter. |
| Standard button entity | Moves once for the configured nudge duration, initially one second. |
| Lower fully | Run every section on the selected side for its full calibrated lower time. |
| Stop | Stops every motor on the addressed side. The large **Stop** button on **Both** stops both sides. Releasing a one-sided arrow stops only its fitted side. Escape works while the card has focus or an arrow is held. |

Each motor command replaces the commands for the other sections on that side. The **All sections** slider sets each fitted section to the chosen percentage of its own travel. The displayed group percentage is the average, so moving a group to its displayed value can still move individual motors when their positions differ. [Home Assistant cover controls](https://contributors.home-assistant.io/core/entities/cover/) · [Local protocol](https://community.home-assistant.io/t/auping-connect-integration/267770/3)

Home Assistant’s standard [hold action](https://www.home-assistant.io/dashboards/actions/#hold-action) runs once. The Auping card handles the press and release events directly. It renews a 1.2-second motor command about every half second while held, for up to 30 seconds. Release, pointer cancellation, leaving the page or loss of focus requests a stop. If a release is lost, the last accepted pulse has a short expiry. The actual stopping delay and smoothness depend on the network and module firmware.

### Lower fully

With the bed stationary, check that it is clear and select **Left**, **Both** or **Right**. Press **Lower fully** once. On a single or synchronized base there is just one target. Home Assistant uses each fitted motor’s own full lower time, including motors fitted on just one side of an independent bed. Allow the last section to finish. A completed full descent sets that motor’s estimate to 0%. Confirm the physical position before relying on the estimate.

| Control | Effect |
| --- | --- |
| **Lower fully** | Commands the full calibrated descent, even at 0% or with unknown estimates. Can correct drift after remote use. |
| **Down** on a cover | Uses the estimated remaining descent. If its position is unknown, it uses the calibrated full time. |
| **Mark flat** | Sets the selected target’s estimates to zero without moving the bed. Use only if physically flat. |

To interrupt a full descent with an arrow, keep the arrow held. Home Assistant stops the affected side, waits for confirmation and pauses for 250 milliseconds before it starts the requested motor. Releasing during that pause cancels the new motion. Only the transition has a pause. A continuing hold sends normal short pulses. Selecting a single side leaves the other side’s descent running. **Stop** on **Both** stops both sides.

This pause is an integration setting in the code, chosen to give the controller time to settle. It is independent of the visual start delays. The module acknowledges commands without reporting measured travel. If the physical bed and estimate disagree, stop movement and re-establish the reference before using percentages.

Press **Stop** to interrupt. A previously unknown motor that has only partially descended stays unknown. If you see 0% before the command finishes, the card continues to show movement until the timer expires. Do not rely on the command duration as physical position feedback. Check the [timings](#calibrate-the-percentages) if the bed did not fully lower.

To run this from a script, select exactly one cover for the intended target. Even if you select the back cover, the action lowers **every section** on that side. Replace the example ID with your own. You can also use `button.press` on the corresponding **Lower fully** button.

```yaml
action: auping_connect.lower_fully
target:
  entity_id: cover.auping_connect_c12b_left_back
```

[Example action](lower-fully.yaml) · [Card on an independent split bed](sync-sides.png)

### Match one side to the other

Open [Both → Motor estimates](sync-sides.png) on an independently adjustable bed. Each row shows the **Left** and **Right** percentages for a shared motor. The sliders above show the combined averages. When both sides have stopped and the shared positions are known, **Sides differ** means at least one pair of displayed whole percentages differs. A few milliseconds of difference within the same displayed percentage will not trigger the message. The module cannot confirm physical alignment.

| Button | What moves |
| --- | --- |
| **Sync right to left** | The right side moves to match the left side’s percentages. The left stays put. |
| **Sync left to right** | The left side moves to match the right side’s percentages. The right stays put. |

Sync is a one-time movement. It uses the moving side’s own raise and lower times. Sections fitted to only one side keep their positions. The buttons are disabled on the card while moving, when shared positions are unknown, or when all shared percentages already match. Use **Stop** to interrupt. If the estimates have drifted, fully lower both sides and use **Mark flat** before syncing.

Both buttons also appear on the device and work with `button.press` in automations. Replace this example entity ID with yours.

```yaml
action: button.press
target:
  entity_id: button.auping_connect_c12b_sync_right_to_left
```

### How stopping works

- Home Assistant sends the module a separate duration for each motor. Shorter movements expire on the module. When the last motor on an addressed side finishes, Home Assistant sends one explicit Stop. This avoids restarting other motors halfway through a group move.
- For **Lower fully**, **Snooze** and **Dismiss**, the module still receives one command with the calibrated durations. Home Assistant starts the full descent estimate and final Stop timer when the module acknowledges the command. Manual Stop can still interrupt the descent. A missing acknowledgement triggers the existing recovery handling.
- Native covers, nudges and percentage targets respect the calculated endpoints. The custom card’s held arrows keep sending brief movement requests even when the estimate reaches a limit. The percentage stays within 0–100%. Let go when the bed reaches the intended position. Release sends Stop for the active press. If its final pulse has already timed out and received Stop, a late release sends no duplicate.
- Pressing **Stop** interrupts the addressed side. A quick **Down** or **Up** can wait for the module to acknowledge Stop. A direct reversal of a running motor also waits for a confirmed Stop. If that fails, the new movement is cancelled and the affected position reference is discarded.
- Each new move supersedes its previous stop timer. A card release or renewal belongs to one press, so it cannot interrupt a later cover command. Independent sides retain their own timers.
- The card sends **Stop** on touch-down, including when a second finger presses Stop while holding an arrow. On **Both**, this stops both sides, even if the held motor exists on just one side. Releasing a mixed-base hold before the second side starts cancels that pending movement.
- If an early Stop fails, Home Assistant retains the original final Stop deadline. If a movement acknowledgement is lost, it attempts a recovery Stop without replaying the movement. An unconfirmed side cannot be recalibrated or marked flat. Establish a confirmed Stop and check the bed before resetting its reference.
- A module identity or layout mismatch cancels old timers and blocks further writes to the changed target. Reloading or shutting down attempts to stop ongoing Home Assistant moves on the known module.
- A lost network connection can prevent a Stop from reaching the module. Keep the bed in view and check that the physical movement has stopped if a command fails.

## Native entities

Open the Auping device under **Settings → Devices & services** to use these controls without adding the custom card. The [example Entities card](bed-entities.yaml) uses short labels and example entity IDs. Replace them with your own.

| Entity | Use |
| --- | --- |
| Cover for each section and group | Up, Down, Stop and set position |
| Position number for each section and group | Read or set the same estimated 0–100% value as the cover, also via `number.set_value` |
| Sync right to left and Sync left to right buttons | Match the shared motor percentages on an independently adjustable split bed |
| Three timing numbers per fitted motor under **Configuration** | Set total raise time, full lower time and upward start delay in seconds, independently for each adjustable side |
| Lower fully button | Lower every fitted section on the selected side for its calibrated descent time |
| Mark flat button | Reset the selected side to 0% after checking it is fully lowered |
| Save and Recall buttons for favourites 1–3 | Save a stationary pose or move the selected sections to the saved targets |
| Favourite 1, 2 and 3 name text entities | Rename a saved or empty slot under **Configuration** or via `text.set_value` |
| Wake-up time date and time | Set a one-time wake-up using the device controls or `datetime.set_value` |
| Clear alarm button | Cancel the corresponding wake-up with `button.press` |
| Alarm due event | Trigger an automation at a known scheduled time |
| Snooze alarm button | Schedule another native lift and fully lower the selected sections |
| Dismiss alarm button | Fully lower the selected sections without rescheduling |
| Snooze duration number | Select 1–60 whole minutes for that side under **Configuration** |
| Native alarm lift time number | Enter the backrest motor run time during the built-in alarm, in seconds |
| Full rise delay number | Set seconds from the alarm until an unanswered full rise, at least the lift time |
| Full rise target selector | Choose **Backrest** or **All sections** for automatic rise and the subsequent descent |
| Full rise if unanswered switch | Enable automatic movement after the delay for future alarms |
| Alarm A and B timestamp sensors | Read the alarm slots exposed by the module |

Independent split bases have Left, Both and Right position and favourite controls. They have separate left and right wake-up times. Single and synchronized bases have one wake-up time. The card can set or clear both independent alarms together.

## Calibrate the percentages

The separate Connect module [does not report motor positions](https://community.home-assistant.io/t/auping-connect-integration/267770/7). Home Assistant estimates them from elapsed motor time. A section at 50% has travelled roughly half of its timed stroke. The percentage does not measure the angle of the mattress.

1. With the path clear and the bed in view, use the original remote to measure the time from the fully lowered motor position to the highest point, including the delay before visible movement. Time a full descent separately, ending with the motors fully lowered.
2. With the bed stationary, expand **Motor travel times** below **Wake-up alarm** on the [card](motor-travel-times.png). Select **Both** to see separate left and right tables. Edit a value and press **Save**. You can also use **Settings → Devices & services → Devices → your Auping Connect module → Configuration**. Look for [number entities](device-configuration.png) such as **Left back total raise time**, **Left back full lower time** and **Left back upward start delay**. Both methods update live without moving the bed or reloading the integration.
3. Repeat for each fitted motor. Use 0.1-second increments up to 30 seconds. The delay can be zero and must be shorter than the total raise time, which includes that delay. When the selected side is fully lowered, use **Mark flat** on the device or **Mark flat → Confirm flat** in the card. Choose **Both** only if both sides are fully lowered. Marking flat sends no motor command.
4. Drag a position slider. The drawing, number and cover use the same calibration and update together.

On independent split bases, **Both** calculates each motor’s run time from its own side’s calibration. Single and synchronized bases have one shared set of timings. To edit all timings in one form, use **Settings → Devices & services → Auping Connect → Configure → Motor travel times**. Saving that form reloads the integration and clears its position reference. Mark the bed flat again once fully lowered.

| Section | Default start delay | Initial total raise | Initial full lower |
| --- | ---: | ---: | ---: |
| Head | 1.5 s | 8 s | 8 s |
| Back | 1.5 s | 12 s | 12 s |
| Legs | 1.0 s | 10 s | 10 s |
| Lower back | 0 s | 6 s | 6 s |
| Feet | 0 s | 10 s | 10 s |

The total raise and lower times are starting estimates. Replace them with your measurements. Percentages, targets, side comparisons and saved motor times use the full motor stroke. Changing only the delay on the card or device leaves the position and target timing unchanged. **Raise** and **Lower** are independent. Changing one leaves the other unchanged.

With the default 12-second backrest, after one second the motor reads about 8% and the drawing is still flat. The drawing starts to rise after 1.5 seconds. At six seconds the motor reads 50%. If you pause after one second, only 0.5 seconds of visual delay remain. During lowering, the drawing can reach flat slightly before the motor returns to the bottom. Allow the motor to finish before marking flat or recalling a favourite.

A continuous full stroke in Home Assistant also establishes a reference for that section. Before the reference is known, the section accepts Up, Down, Stop and the 0% or 100% endpoints. Intermediate targets and the custom slider become available once the section has a reference. A group needs a reference for every motor it controls.

Estimates can drift with load, speed or unobserved movement. The Auping app and physical remote can move the bed without Home Assistant knowing. After using them, physically flatten the bed and mark it flat again. A restart, calibration reload, uncertain command result or lost module connection resets affected estimates to unknown. A native alarm without a calibrated lift time clears the backrest estimate. Home Assistant never moves the bed automatically to find a reference.

## Save and recall a favourite

Each target has three slots. On split beds, **Left**, **Both** and **Right** have separate sets of three. A star beside a name means the slot contains a saved position.

1. Choose a slot under **Favourites**. Selecting a slot leaves the motors still.
2. Select **Rename** or the pencil icon, enter a name of 1–32 printable characters, then select **Done**. You can rename an empty slot. The name is independent of its saved position.
3. Adjust the bed through Home Assistant and wait for it to stop. At least one section must be raised. For a fully flat position, use **Lower fully**. Select **Save**. To replace a saved position, select **Update** and confirm **Replace**. A combined favourite requires matching estimates for shared sections and includes motors fitted to only one side.
4. To return to a saved position, select its name and press **Recall**.

The original favourite is in slot 1. Its existing Save and Recall buttons keep their entity IDs. The cover’s `favourites` attribute lists each slot, name and saved status. The older `favourite_saved` attribute refers to slot 1.

Select **Recall** from any stationary position that Home Assistant has tracked. Each motor moves only the remaining distance to its saved target. For example, if the favourite has the back at 40% and legs at 30%, recalling from 70% and 10% lowers the back by 30 percentage points and raises the legs by 20. Both movements can run together. Motors already at their targets stay still. Recalling a position that already matches sends no command.

On **Both**, the starting positions can differ. Each side uses its own calibrated raise and lower times, including sections fitted on only one side. The calculation uses motor travel in milliseconds, so rounding the displayed percentages or changing the drawing delay has no effect. If a saved target exceeds a newly shortened travel time, it is limited to the calibrated maximum.

Use **Stop** to interrupt. After the stop is acknowledged, **Recall** continues from the updated estimates. If any selected motor has an unknown position, Home Assistant leaves all selected motors still. Fully raise or lower each unknown section through Home Assistant, or use **Mark flat** when the selected bed is physically flat. Favourites survive a restart and are stored independently from those on your phone.

## Wake-up alarm

Expand [Wake-up alarm](wake-up-scheduled.png), choose a date and time, and select **Set alarm**. The module stores a one-time backrest lift. **Clear alarm** cancels a future lift, including a snoozed one, without moving the bed. On a split bed, **Both** sets or clears both alarms. Left and right can also have independent alarms. The date field uses the Home Assistant time zone shown underneath it.

If Home Assistant reports an unconfirmed change, check the displayed wake-up times and the original app before trying again. A lost acknowledgement can mean the module saved the change even though Home Assistant received no reply. For **Both**, one slot may have changed while the other stayed the same. Snooze skips lowering when confirmation fails.

### Estimate the native alarm lift

Open **Wake-up alarm** on the card or **Configuration** on the Auping device. On a split bed choose the side, or use the two separate settings groups under **Both**. [View the settings](alarm-settings.png).

Measure how long the backrest motor runs during the built-in wake-up, including the time before the surface starts moving. Enter that duration as **Native alarm lift time** and select **Save**. It accepts 0–30 seconds in steps of 0.1. The default 0 means uncalibrated. This is a measurement for Home Assistant. The Connect module still controls the native lift.

From a known starting point, the cover, position number and drawing follow the estimated lift. For example, a 3-second lift with a 12-second full raise takes the backrest from 25% to 50%. The visual delay only affects the drawing. Travel stops at 100%. A partial lift from an unknown starting point leaves the position unknown. With zero lift time the integration discards the backrest estimate at alarm time. Stationary sections other than the backrest keep their positions.

### Full rise after an unanswered alarm

**Off by default.** Home Assistant can start automatic movement after a native alarm. Check the physical travel and timing under supervision before enabling it. Check the entire path of every selected section. A late or missed Stop can allow a complete stroke.

1. Save a positive **Native alarm lift time** for the selected side.
2. Set **Full rise delay** in seconds from when the alarm becomes due. The default is 300 seconds and the maximum is 1,800. The minimum follows the measured lift time. Increasing the lift time beyond the current delay increases the delay automatically. For a 4-second lift and a 60-second delay you have about 56 seconds after the lift finishes.
3. Choose **Backrest** or **All sections** in **Full rise target**. All sections includes the head, legs and any other fitted motors on the side that rang. Independent sides can have different settings. A synchronized bed has a single target.
4. Turn on **Full rise if unanswered**. Set it before the alarm becomes due. Resetting lift time to 0 switches it off. A change to the physical bed layout resets these alarm settings.

The card shows the planned rise time when an alarm is due. **Stop**, **Snooze** or **Dismiss** in Home Assistant cancels the pending rise. An accepted manual move, marking flat, changing the schedule, changing lift or rise settings, changing motor calibration, disabling the switch, losing contact or reloading also cancels it. Re-enabling the option allows future alarms to start an automatic rise. Use **Stop** to interrupt an active rise without starting a descent.

When the card shows **Full rise in progress**, **Snooze** or **Dismiss** first stops every moving section on that side. After Home Assistant confirms the Stop and checks the alarm, it fully lowers the sections shown in the alarm row. If the rise has already finished, the buttons still work and the integration uses the Stop it already confirmed.

Home Assistant checks the module schedule shortly before an opted-in alarm, then verifies it again before moving. It skips a missed or unverified rise. The scheduled time is the only wake-up signal. A cleared slot can also mean the alarm was consumed, so last-second app changes and remote movements may go undetected. Use Home Assistant to cancel a pending rise. The setting applies to any schedule Home Assistant observes on that side, including a snoozed alarm. A phone-only snooze or dismissal cannot reliably cancel this action.

For a known position the integration sends only the remaining calibrated raise time. Unknown sections receive at most one full calibrated stroke. A confirmed Stop separates the native lift from further motor commands. A final Stop follows the last moving section. The Snooze and Dismiss button attributes include `full_rise_at` for the pending rise time in UTC and `full_rise_active` for an active automatic rise. The `lower_target` attribute shows which sections either button will lower. The `lower_times_ms` attribute gives the planned full descent in milliseconds for each selected motor. Motor 2 is the backrest. The original alarm timestamp in `due_utc` stays the same throughout. The rise does not trigger a second alarm event.

### Trigger an automation

Select **Event received** in Home Assistant and choose **Left alarm due**, **Right alarm due**, or **Alarm due** for a single or synchronized base. The event type is `alarm_due`. Its attributes include `side` and `scheduled_utc` in Unix seconds. [Example automation](alarm-due.yaml) · [Home Assistant event trigger](https://www.home-assistant.io/triggers/event.received/)

The event means Home Assistant reached a scheduled time it read from the Connect module. There is no confirmed signal for a physical lift, the phone’s ringtone or an earlier sound-sensitive wake-up. Home Assistant must be running to publish the event. An external schedule change can take up to the next successful poll to appear, typically one minute. During a network outage the last known schedule may be stale. Elapsed alarms do not replay on restart. A synchronized mattress produces one event when both slots report the same time.

### Snooze or dismiss

When an alarm is due, [the card shows two buttons](wake-up-due.png) for that side. A single or synchronized mattress has one set of controls. Check the message below the buttons before pressing either one.

| Full rise if unanswered | Full rise target | What Snooze and Dismiss lower |
| --- | --- | --- |
| On | All sections | Every fitted section on that side, including sections already raised before the alarm |
| On | Backrest | Only the backrest |
| Off | Either setting | Only the backrest |

The **Lower** line in each alarm row shows the full descent times for that side. For example, with 12 seconds of total upward travel and a 3-second native alarm lift from flat, the extra rise takes 9 seconds. If the measured top-to-flat time is 11 seconds, Snooze and Dismiss each request an 11-second backrest descent. The native lift is already included in that full trip.

These choices apply during the native lift, during the delay, while the bed rises and after it reaches the top. Home Assistant uses the settings in effect when you press the button. If the lowering target changes during verification, the pending descent is cancelled. Check the schedule and the displayed target before trying again.

On a split bed, [the Both tab shows four buttons](wake-up-split.png) when both alarms ring, even if they were set together. The **Left alarm due** and **Right alarm due** rows show each side’s own snooze interval and any pending full rise. You can press the two rows in quick succession. Only the side handling a response disables its buttons. The other side keeps its own schedule and pending rise until you respond to it.

For example, set the left side to **Backrest** and the right to **All sections** with full rise enabled on both. Press **Snooze** on the left and **Dismiss** on the right. The left backrest lowers and the left legs stay in position. The right side lowers all its sections. Only the left alarm is scheduled again. The module handles requests in sequence, so the two descents can start a short time apart. If a response is still waiting, pressing **Stop** on that side prevents its delayed movement. **Stop** on **Both** cancels both sides’ pending rises and movements.

You can also use the four Home Assistant button entities **Snooze left alarm**, **Dismiss left alarm**, **Snooze right alarm** and **Dismiss right alarm**. The [optional native alarm card](split-alarm-buttons.yaml) keeps those buttons on the dashboard. Replace the sample entity IDs with yours. A button can only act while its own alarm is due. Restricted accounts need control of each section that will lower. Snooze also requires control of the corresponding **Wake-up time** entity.

- **Snooze** sets another one-time alarm on the module, measured from the button press. Home Assistant checks the time the module reports before lowering the selected sections fully. The module performs the next lift. Set the interval on the card or in the device’s **Configuration** section. Each side defaults to 9 minutes and accepts 1–60 whole minutes.
- **Dismiss** fully lowers the selected sections without scheduling another lift. If you have already snoozed and want to cancel the next lift, use **Clear alarm**.
- Each selected motor runs for its own calibrated full lower time, even if its estimate reads 0%. Home Assistant sends one final Stop to that side when its longest descent finishes. Use **Stop** to interrupt motion at any point. Stopping a descent leaves an already programmed snooze in place.

At the scheduled time the Connect module performs its own lift. Home Assistant only observes it. An alarm supersedes older Home Assistant movement timers for its side. You have about 30 minutes to answer an alarm. When Home Assistant starts the automatic full rise, the 30 minutes start again, even with the longest rise delay. Answering, moving the bed manually through Home Assistant, marking it flat, changing the alarm or reloading the integration ends the response window. The buttons recheck the module before responding and reject conflicting future schedules. If rearming cannot be verified, check the module’s alarm time before trying again. A simultaneous edit in the phone app can race the check because the module has no conditional update operation.

These are Home Assistant controls for the movement alarm. The phone retains its own [sound, snooze and smart alarm behaviour](https://www.auping.com/en/customer-service/smartbase-support/usage). The separate module’s [reported configuration](https://community.home-assistant.io/t/auping-connect-integration/267770/3) exposes alarm times. No supported native alarm height control could be verified. The integration leaves the lift profile alone.

### Schedule from an automation

For automations use **Auping Connect → Set wake-up alarm** or **Clear wake-up alarm**. Select the device and choose `bed`, `left`, or `right` as the side. The set action accepts a local date and time or a timestamp with an explicit UTC offset. For example, a daily automation can schedule the next morning’s alarm. Replace the placeholder with your actual device ID.

```yaml
action: auping_connect.set_alarm
data:
  device_id: YOUR_CONNECT_DEVICE_ID
  side: bed
  time: "{{ (today_at('07:00') + timedelta(days=1)).isoformat() }}"
```

## Control from scripts and automations

Use `cover.open_cover`, `cover.close_cover`, and `cover.stop_cover` with a section cover. To move to 40%, substitute your own entity ID in this action.

```yaml
action: cover.set_cover_position
target:
  entity_id: cover.auping_connect_c12b_left_back
data:
  position: 40
```

For `auping_connect.mark_flat`, `auping_connect.save_favourite`, and `auping_connect.recall_favourite`, select one section cover on the desired side. Each favourite action applies to that entire side. Include `slot` as a whole number from 1 to 3. Omitting it uses slot 1, so existing automations still work.

```yaml
action: auping_connect.recall_favourite
target:
  entity_id: cover.auping_connect_c12b_left_back
data:
  slot: 2
```

For a specific duration, use `auping_connect.move_for` with one raise or lower **button** and a whole number from 1 through 30,000 milliseconds.

```yaml
action: auping_connect.move_for
target:
  entity_id: button.auping_connect_c12b_left_raise_back
data:
  duration_ms: 2000
```

## Troubleshooting

- **Module unavailable.** Compare the app’s current module address with the configured address. Home Assistant needs a route to the module over HTTP on TCP port 80. Discovery uses mDNS. Manual setup also works across routed networks.
- **New address, sharing code, or layout.** Use **Settings → Devices & services → Auping Connect → ⋮ → Reconfigure**. This also changes the nudge duration. Leaving the sharing code blank here keeps the existing one.
- **Unknown custom element.** Check that `auping-bed-card.js` is alongside `manifest.json`, restart Home Assistant, then fully reload the dashboard. The card is served from `/auping_connect/auping-bed-card.js?v=1.10.4`.
- **Backrest stops above flat after an alarm.** Compare the **Lower** time under the alarm buttons with the full motor travel from the highest position to flat. Use **Motor travel times → Back → Lower** for the affected side to enter that measurement. The native alarm lift time only describes the upward movement. If **Lower fully** from the top reaches flat but Snooze or Dismiss stops short, compare the `Full descent confirmed` and `Motor request timed stop` debug lines for the same side. The first records the requested motor times and the interval to the planned Stop. These are command timings. The module does not report physical height.
- **Unexpected pauses.** Refresh all open dashboards first. To check for extra Stop commands, enable debug logging for Auping Connect, reproduce the issue once with the bed in view and disable logging. Look for `Motor request` in the log. A line with `signed_ms={}` is a Stop. A native single-section Down should normally show one negative duration followed by a timed Stop at the end. The card’s hold arrows deliberately renew short commands.
- **Recall disabled.** Check that the selected target has a saved favourite and is stationary and online. Its cover attribute `favourite_recall_ready` becomes true once every fitted section has a position estimate. Fully raise or lower any unknown sections through Home Assistant. For **Both**, unequal sides block saving a new combined favourite but still allow Recall.
- **Missing hold response.** Use the arrows within **Auping Smart Base** and leave dashboard editing mode. A standard **Press** button only sends one event. If the module does not acknowledge a command, check the physical bed before issuing another command.

## Removal

Stop movement and check the bed. If you want to cancel a wake-up stored on the module, clear it first and verify the schedule. Removing Home Assistant software does not cancel an alarm stored on the module. Remove the card, automations and integration entry. Uninstall the downloaded repository under **Settings → Marketplace** or HACS and restart when prompted. For a manual install, remove only `custom_components/auping_connect` and restart. Deleting the integration entry also removes its saved favourites and calibrations.

## Verification

A simulated split Royal 5M with 130 entities produced 120 Home Assistant state writes during one 0.85-second left backrest movement in 1.7, down from 650 in 1.6. Both runs sent the same motor requests, one Raise and one Stop. This measures Home Assistant state updates. Motor speed and network latency depend on your installation. In the card test with 4,000 other entities, 25 unrelated updates caused no full state scans or DOM changes with the registry loaded.

The source includes tests using a local HTTP module simulator. Run the tests on Python 3.14 in an isolated environment from the source folder.

```sh
python -m pip install -r tests/requirements.txt
python -m pytest -q -p no:respx -o asyncio_mode=auto -o asyncio_default_fixture_loop_scope=function tests
```

With Playwright and its Chromium browser available, run `node tests/card.cjs` to check favourite recall, slider targets, press, renewal, cancellation and release events.

All 386 Python tests passed on Home Assistant Core 2026.10.4 and 2026.12.2 using local HTTP simulators for single, split and synchronized systems. The included browser checks use the actual card with simulated Home Assistant states. On both versions, Chromium tested Snooze and Dismiss on the Both tab before the automatic rise, while either or both sides were moving, and after they finished. The simulator delayed alarm verification by 800 ms to check that each active rise stopped before the read finished. With **Backrest** on the left and **All sections** on the right, the left leg section stayed raised. The right backrest and legs lowered for different durations. Each side received a final Stop and only the snoozed alarm was rescheduled. Pressing **Both → Recall** moved simulated backrests from 25% and 75% to 50% each while lowering both leg sections from 50% to 25%. The recall tests also verify that a second press sends no commands. Tests for full lowering include mixed motors, independent timing, delayed delivery, unknown estimates, permission checks and interruption. In a separate simulator test with 3 seconds of native lift, 9 seconds of additional rise and a deliberately imposed 3-second delay delivering the descent command, the module received Stop about 12 seconds after receiving the 12-second descent. Version 1.10.3 sent Stop about 9 seconds into the same descent. Physical movement and wake-up alarm activation on a real bed remain unverified. [Original app](https://apps.apple.com/nl/app/auping-connect/id1160119660) · [Community protocol trace](https://community.home-assistant.io/t/auping-connect-integration/267770/3)

## Branding

This is an independent integration. The bundled light and dark [Home Assistant brand assets](https://contributors.home-assistant.io/core/integrations/brands/) use Auping’s [wordmark](https://www.auping.com/images/Logo-Auping-white.svg) and [site icon](https://www.auping.com/favicon.ico). The Auping name and logos belong to their respective owner.

The module uses HTTP on the local network. The integration uses a sharing code in its Home Assistant entry. The dashboard reads Home Assistant entity states. There is no third-party analytics service in this integration. See [security reporting and data handling](SECURITY.md).
