# Superior Plus Propane (US) and Superior Propane (Canada) for Home Assistant

[![Home Assistant Marketplace](https://img.shields.io/badge/Marketplace-custom_repository-41BDF5.svg)](https://www.home-assistant.io/integrations/marketplace/)
[![GitHub Release](https://img.shields.io/github/release/connorgallopo/Superior-Plus-Propane-US-and-CA.svg)](https://github.com/connorgallopo/Superior-Plus-Propane-US-and-CA/releases)
[![Tests](https://github.com/connorgallopo/Superior-Plus-Propane-US-and-CA/actions/workflows/tests.yml/badge.svg)](https://github.com/connorgallopo/Superior-Plus-Propane-US-and-CA/actions/workflows/tests.yml)

Shows your propane tank's level, volume, deliveries and price in Home Assistant, and tracks how much you use so propane can appear in the Energy Dashboard. It reads the same data you see when you sign in to the mySuperior customer portal.

| Country | Company | Portal you sign in to | Tank volume | Consumption |
|---------|---------|-----------------------|-------------|-------------|
| United States | [Superior Plus Propane](https://www.superiorpluspropane.com/) | [mysuperioraccountlogin.com](https://mysuperioraccountlogin.com/) | gallons | ft³ of gas |
| Canada | [Superior Propane](https://www.superiorpropane.com/) | [mysuperior.superiorpropane.com](https://mysuperior.superiorpropane.com/) | litres | m³ of gas |

The two companies run separate portals with separate logins. Pick the one you use during setup.

## What you need

- Home Assistant 2025.8 or newer
- A mySuperior portal account (the email and password you sign in with), with at least one tank on it

<!-- ha-marketplace:exclude-start -->
## Install

[![Open this repository in Home Assistant](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=connorgallopo&repository=Superior-Plus-Propane-US-and-CA&category=integration)

The button opens this repository in the Marketplace, or in HACS on older versions. To add it by hand:

### Home Assistant 2026.11 and newer: Marketplace

1. Go to **Settings > Marketplace** and select **Add from link** in the upper-right corner.
2. Enter `connorgallopo/Superior-Plus-Propane-US-and-CA` and select **Add**. The first time you add a repository from a link, Home Assistant asks you to connect a GitHub account.
3. Open **Superior Plus Propane (US & Canada)** and select **Install**. No restart is needed; go on to [Set up](#set-up).

Updates show up like any other Home Assistant update and need a restart, which Home Assistant offers to do for you.

### Home Assistant 2025.8 to 2026.10: HACS

1. In HACS, open the three-dot menu, choose **Custom repositories**, and add `https://github.com/connorgallopo/Superior-Plus-Propane-US-and-CA` as an **Integration**.
2. Download **Superior Plus Propane (US & Canada)**.
3. Restart Home Assistant.

### Manually

1. Download the latest [release](https://github.com/connorgallopo/Superior-Plus-Propane-US-and-CA/releases).
2. Copy `custom_components/superior_plus_propane` into the `custom_components` folder of your Home Assistant configuration.
3. Restart Home Assistant.

<!-- ha-marketplace:exclude-end -->

## Set up

[![Add the integration](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=superior_plus_propane)

1. Click the button above, or go to **Settings > Devices & services > Add integration** and search for **Superior Plus Propane**.
2. Choose your country.
3. Enter the email and password you use for the mySuperior portal.

Every tank on the account appears as a device. Tanks added to the account later show up on their own. Settings such as the polling interval start with defaults you can change later; see [Options](#options).

### Moving from the superior_propane integration

If your Canadian account is set up with the `superior_propane` custom integration, you can move it over without losing history. Install this integration and start setup as above. Home Assistant offers **Import an account** before asking for your country; choose it and pick the account. Settings, consumption totals and entity IDs carry over, so long-term statistics and Energy Dashboard settings keep working. The old entry is removed; uninstall the other integration from the Marketplace (or HACS) afterwards. Two of its entities have no counterpart here and are not carried over: its Delivery scheduled binary sensor (use Delivery status instead) and its liquid Total consumption.

## Sensors

Each tank gets these sensors:

| Sensor | US | Canada | What it shows |
|--------|----|--------|---------------|
| Level | % | % | How full the tank is |
| Current volume | gal | L | Propane in the tank |
| Capacity | gal | L | Tank size |
| Reading date | date | date and time | When the tank's monitor last reported |
| Last delivery | date | date | Most recent delivery |
| Days since delivery | days | days | Days since that delivery |
| Delivery status | | | Where the next delivery stands: No order, Scheduling delivery, Delivery scheduled or Delivered. The Canadian portal only shows whether a delivery is scheduled |
| Scheduled delivery | date | date | When the scheduled delivery should arrive; unknown while none is scheduled |
| Fill forecast | | date | When Superior expects the tank to need filling |
| Total consumption | ft³ | m³ | Propane used since the integration was set up, as gas volume, for the Energy Dashboard |
| Smoothed consumption | ft³ | m³ | The same total, spread evenly over time instead of rising in steps |
| Consumption rate | ft³/h | L/h | Average use per hour over the most recent drop |
| Price per unit | USD/ft³ | | Your current price, per ft³ so it matches consumption |
| Data quality | | | Whether the latest reading made sense (diagnostic) |

Canadian accounts also get two account-wide prices, averaged over your delivery history: **Average price per litre** (CAD/L) and **Average price per m³** (CAD/m³).

Sensors are named after the tank's device: the address for US tanks, the tank name from the portal for Canadian ones. A US tank at 123 Main Street gets `sensor.123_main_street_level`; a Canadian tank named "Cottage" gets `sensor.cottage_level`.

### How consumption is counted

Tank monitors report the level in steps, usually once a day. Each time the volume drops, the drop is added to Total consumption, converted to the volume the propane takes up as gas. That is the unit Home Assistant uses for gas meters, and what the Energy Dashboard expects.

- A rise of 5% of the tank or more counts as a delivery. Smaller rises are gauge noise and are ignored, so the same propane is never counted twice.
- A reading whose level and volume disagree is skipped, and Data quality says why: `good`, `invalid_tank_size`, `invalid_level` or `inconsistent_values`.
- A drop larger than expected for the time since the previous one is still counted, and Data quality's `consumption_anomaly` attribute turns on. A delivery turns on `refill_detected`.
- Totals are kept across restarts.

Total consumption rises in steps, one per reading. Smoothed consumption spreads each step over the time it took, which makes hourly graphs easier to read. Both work in the Energy Dashboard; pick one.

## Energy Dashboard

1. Go to **Settings > Dashboards > Energy** and add a **Gas** source.
2. Pick your tank's **Total consumption** (or **Smoothed consumption**).
3. For the cost, choose **Use an entity with current price**: **Price per unit** for US accounts, **Average price per m³** for Canadian accounts.

## Options

Open **Settings > Devices & services > Superior Plus Propane > Configure**. Saving reloads the integration.

| Option | Default | What it does |
|--------|---------|--------------|
| Polling interval | 1 hour (US), 2 hours (Canada) | How often to check the portal, between 5 minutes and 24 hours |
| Adaptive polling | On | After a few readings, checks only around the time a new one is due. A tank that reports daily is checked a handful of times a day instead of every interval. |
| Include tanks without a delivery plan | Off | Also add tanks on the account that are not on a delivery plan |
| Scale consumption limits to the tank | On | Decides what counts as an unusually large drop from the tank size and the time since the previous drop |
| Minimum / maximum consumption per reading | 0.01 / 25 | Fixed limits, used only when the option above is off |

The limits only decide what gets flagged. Every drop is counted.

## Automation examples

Replace the entity IDs with yours; the automation editor fills them in for you.

Low tank:

```yaml
automation:
  - alias: "Propane tank low"
    triggers:
      - trigger: numeric_state
        entity_id: sensor.123_main_street_level
        below: 20
    actions:
      - action: notify.mobile_app_your_phone
        data:
          message: "Propane tank is at {{ states('sensor.123_main_street_level') }}%"
```

No delivery in a year:

```yaml
automation:
  - alias: "Propane delivery overdue"
    triggers:
      - trigger: numeric_state
        entity_id: sensor.123_main_street_days_since_delivery
        above: 365
    actions:
      - action: persistent_notification.create
        data:
          message: "No propane delivery in over a year."
```

Delivery scheduled:

```yaml
automation:
  - alias: "Propane delivery scheduled"
    triggers:
      - trigger: state
        entity_id: sensor.123_main_street_delivery_status
        to: "scheduled"
    actions:
      - action: notify.mobile_app_your_phone
        data:
          message: "Propane delivery scheduled for {{ states('sensor.123_main_street_scheduled_delivery') }}"
```

## Upgrading from 1.x

Entity IDs and history carry over. After updating:

- Settings moved from the setup form to **Configure**. Your values are moved over on first start.
- Adaptive polling is on. Turn it off under Configure for a fixed interval.
- Data quality's state is now `good`, `invalid_tank_size`, `invalid_level` or `inconsistent_values`. Automations comparing it with `Good` need the new value. Its `anomaly_reason` and `refill_reason` attributes are gone.
- Reading date and Last delivery are date sensors instead of text.
- Canadian accounts: Total and Smoothed consumption are now in m³ of gas instead of litres of liquid. The litre sensors stay as `..._litres` entities with their history, and the m³ sensors take over the original entity IDs with the same running total. In the Energy Dashboard, use **Average price per m³** for the cost. Average price is now called Average price per litre.
- Smoothed consumption now trails the real total so it never moves backwards. On first start it drops once by up to one 1% step.
- US accounts: tank devices are named after the address, and the Average price sensor, which never had a value on US accounts, is removed.

## Troubleshooting

**Setup says the email or password was rejected.** Sign in at your portal ([US](https://mysuperioraccountlogin.com/), [Canada](https://mysuperior.superiorpropane.com/)) with the same details, and check you chose the right country. If the password changes later, Home Assistant asks for the new one under **Settings > Devices & services**.

**Setup says the account has no tanks.** The integration only sees tanks the portal lists. Tanks without a delivery plan are hidden until you turn on **Include tanks without a delivery plan**.

**Sensors are unavailable.** The integration keeps the last good data for 4 hours when the portal cannot be reached, retrying every 5 minutes (every hour during portal maintenance), then marks the sensors unavailable until it gets through. The log under **Settings > System > Logs** says why.

**A tank you no longer have still shows.** Open its device and delete it.

**Reporting a problem.** Attach the diagnostics file: **Settings > Devices & services > Superior Plus Propane**, three-dot menu, **Download diagnostics**. Your email, password, addresses, customer numbers and serial numbers are removed from it, and it works even when setup is failing.

## Privacy

Your email and password are stored in Home Assistant's configuration and sent only to the portal you chose. Nothing is sent anywhere else.

## Development

```bash
git clone https://github.com/connorgallopo/Superior-Plus-Propane-US-and-CA.git
cd Superior-Plus-Propane-US-and-CA
pip install -r requirements.txt   # Home Assistant and ruff
scripts/lint

pip install -r requirements_test.txt
pytest
```

Pull requests are welcome; CI runs ruff, the tests on the newest and the oldest supported Home Assistant, hassfest and the HACS checks.

## Support

- [Issues](https://github.com/connorgallopo/Superior-Plus-Propane-US-and-CA/issues) for bugs and feature requests
- [Discussions](https://github.com/connorgallopo/Superior-Plus-Propane-US-and-CA/discussions) for questions
- Account or billing questions go to [Superior Plus Propane](https://www.superiorpluspropane.com/) (US) or [Superior Propane](https://www.superiorpropane.com/) (Canada)

## License and disclaimer

MIT licensed; see [LICENSE](LICENSE).

This project is not affiliated with, endorsed by or supported by Superior Plus Propane or Superior Propane. Superior Plus Propane, Superior Propane and mySuperior are trademarks of Superior Plus LP.

<sub>Keywords: propane, propane tank, tank level, propane monitoring, propane delivery, Superior Plus, Superior Plus Propane, Superior Propane, mySuperior, Energy Dashboard, Home Assistant, Marketplace, HACS, Canada, US</sub>
