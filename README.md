# nwleics-weekly

A weekly snapshot of [My North West Leicestershire](https://my.nwleics.gov.uk/) for one property: bin collection dates, councillors and local news on a small web page, plus an interactive map of everything the council lists nearby: schools, listed buildings, archaeological sites, ancient monuments, conservation areas, libraries, museums, wards, litter bins and more.

It uses only the Python standard library, and no login or API key is needed.

## Example

These examples use the council's own offices on Whitwick Road, Coalville, as the property. It's a public building, so the bin section is empty: commercial premises don't get household collections. A home address lists the upcoming collections grouped by day, coloured by container, with today and tomorrow highlighted.

The terminal image is the script's real coloured output, rendered to SVG; only the prompt line was added.

![Terminal summary for Council Offices, Whitwick Road, Coalville](docs/terminal.svg)

![Map of places within 5 km of the Council Offices, with layer toggles and a nearest-first list](docs/map.jpg)

## Setup

```sh
cp .env.example .env
./nwleics_weekly.py --address "your house number, street and postcode"   # prints your property id
```

Put that id in `.env` as `NWLEICS_PROPERTY_ID`. You can set `NWLEICS_ADDRESS` instead, but the id skips a lookup on every run.

## Run

```sh
./nwleics_weekly.py            # summary on stdout
./nwleics_weekly.py --quiet    # e.g. from cron
```

Each run writes the following to `~/nwleics-data/` (change it with `NWLEICS_OUT` or `--out`):

- `YYYY-MM-DD.json` and `latest.json`: bin collection dates, councillors, ward, MP, local news, and every map layer within `NWLEICS_RADIUS_KM` (default 20 km)
- `index.html`: the summary page, built from `summary_template.html`. It shows the next collection and the bins it covers, the dates after that, your representatives, local news and what's new since the last run. Dates that have already passed are dropped when you view the page, and it works on a phone and in dark mode.
- `map.html`: a self-contained map built from `map_template.html`. Tiles come from OpenStreetMap.

Open either page in a browser; each links to the other.

The terminal summary is coloured when printed to a terminal. Use `--color always` or `--color never` to override, or set `NO_COLOR`. It also lists anything that is new since the previous run.

Weekly with cron, Mondays at 07:00:

```cron
0 7 * * 1 /usr/bin/python3 /path/to/nwleics_weekly.py --quiet
```

On macOS, launchd is better: unlike cron, it runs a job missed while the Mac was asleep once it wakes. Save this as `~/Library/LaunchAgents/uk.nwleics.weekly.plist`, fixing the paths:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>uk.nwleics.weekly</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/python3</string>
    <string>/path/to/nwleics_weekly.py</string>
    <string>--quiet</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict><key>Weekday</key><integer>1</integer><key>Hour</key><integer>7</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>/Users/you/nwleics-data/launchd.log</string>
  <key>StandardErrorPath</key><string>/Users/you/nwleics-data/launchd.log</string>
</dict>
</plist>
```

Then load it and, optionally, run it once now:

```sh
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/uk.nwleics.weekly.plist
launchctl kickstart gui/$(id -u)/uk.nwleics.weekly
```

To remove it, run `launchctl bootout gui/$(id -u)/uk.nwleics.weekly` and delete the file.

## How it works

The site keys everything off a signed `my_location` cookie. It issues that cookie for any property id via `/location?put=<id>`. With the cookie set, the script reads:

- the home page, for bin dates and representatives (parsed from HTML)
- `/data.json`, the list of layers
- `/data/<layer>.json?page=N`, which returns results sorted by distance from the property

Much of the council's data is old: many records were last updated around 2010 to 2013, and some places listed have since closed. Each map popup shows the record's last-updated date.

## Privacy

`.env` and all output files are git-ignored, because the snapshots contain your address and coordinates.
