# Auping Connect for Home Assistant

Control your adjustable Auping bed from Home Assistant over your local network. This community integration is for the **separate Auping Connect Wi-Fi module**. The newer Smart Base with an integrated CBU5 Hive controller uses a different system (other systems might work anyways, they just have not been tested). [Identify your Auping hardware](https://www.auping.com/en/customer-service/smartbase-support).

![Dashboard with adjustable back and legs, three named favourites and a Lower fully button](bed-card-preview.png)

- Raise, lower, stop or set the estimated position of each section using native covers.
- The card opens on **Both** for independently adjustable beds. Choose **Left** or **Right** to control just one side. Choose **Lower fully** to return every fitted section on that target to flat.
- Hold an arrow to move and release to stop. Save and name up to three favourites per target. Recall any of them from a known position.
- Set one-time wake-up alarms on the module. Use Home Assistant for alarm events, Snooze, Dismiss and an optional [full rise after an unanswered alarm](USER_GUIDE.md#full-rise-after-an-unanswered-alarm).
- Calibrate raise time, lower time and the visual start delay separately per motor and side.

**Position is an estimate.** This module gives Home Assistant no measured motor position. Moving the bed with the remote or Auping app can put the estimate out of sync. Keep the bed in view and check that the path is clear. A network failure can delay or prevent a Stop command.

<!-- ha-marketplace:exclude-start -->

## Install

Requires Home Assistant Core 2026.10 or later. Open the link below as an administrator to add this repository directly, including while it awaits catalog review.

[![Open Auping Connect in the Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=svdb2008&repository=auping-connect&category=integration)

On Home Assistant 2026.11 and newer, use **Settings → Marketplace**. On 2026.10 use [HACS](https://my.home-assistant.io/redirect/hacs_repository/?owner=svdb2008&repository=auping-connect&category=integration). Select **Integration** if asked for the repository type. Install the latest release and restart if prompted.

For a manual installation or upgrade, follow the [installation guide](USER_GUIDE.md#first-installation). Use one installation method at a time.

<!-- ha-marketplace:exclude-end -->

## Connect the bed

1. Open **Settings → Devices & services → Add integration → Auping Connect**. Select the discovered module or enter its local IP address.
2. Enter the eight-character sharing code under the QR image in the Auping Connect app’s **Settings → Share**. Keep this code private.
3. Check the detected motors and mattress layout. Verify the controls with a short, supervised movement. Configure the [motor timings](USER_GUIDE.md#calibrate-the-percentages) before relying on position targets.

[Start setup in Home Assistant](https://my.home-assistant.io/redirect/config_flow_start/?domain=auping_connect)

## Dashboard card

Add a **Manual** card with this YAML. The integration serves the card automatically.

```yaml
type: custom:auping-bed-card
title: Auping Smart Base
```

If you have more than one module, [select an anchor cover](bed-card.yaml) from the correct device. The native entities also work without the card.

### Wake-up settings

Open **Wake-up alarm** to enter the duration of the module’s backrest lift in seconds. Home Assistant uses it to estimate position. **Full rise if unanswered** is off by default. Once calibrated, you can set a delay from alarm time and choose **Backrest** or **All sections** for each independently adjustable side. Press **Stop**, **Snooze** or **Dismiss** in Home Assistant to cancel a pending rise. [See the settings](alarm-settings.png).

### Returning to flat

**Lower fully** sends each motor on the selected side its full calibrated lower time, including when Home Assistant shows 0% or has lost its reference. The command can still be active after the drawing looks flat. **Stop** interrupts the movement. To change direction during a full descent, keep an arrow held through the brief pause after Stop. Releasing during the pause cancels the new movement. **Mark flat** only resets the estimate, so use it when the bed is already physically flat.

[User guide](USER_GUIDE.md) · [Examples](USER_GUIDE.md#control-from-scripts-and-automations) · [Changes](CHANGELOG.md) · [Report a problem](https://github.com/svdb2008/auping-connect/issues/new/choose) · [Contributing](CONTRIBUTING.md)

Independent community project. Auping and the Auping graphics belong to their respective owner. See [attribution and privacy](USER_GUIDE.md#branding).
