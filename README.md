<p align="center">
  <img src="docs/logo.png" alt="iride-server logo" width="140">
</p>

# iride-server

[![CI](https://github.com/AndreaAvignone/iride-server/actions/workflows/ci.yml/badge.svg)](https://github.com/AndreaAvignone/iride-server/actions/workflows/ci.yml)

A self-hosted home server on a Raspberry Pi 4B. It runs a few everyday services (document management, network-wide ad blocking, LAN file sharing) and doubles as a staging environment for the Docker-based systems I develop.

Persistent data lives on an SSD attached to the Pi. Part of it is shared on the local network with Samba (SMB), so the files are reachable from any device at home.

The repo also includes the small hardware and OS-level pieces that keep a Pi stable 24/7: a temperature-driven fan controller and a night mode that cuts resource usage.

<p align="center">
  <img src="docs/fan-circuit.jpg" alt="Fan driver circuit on perfboard" width="320"><br>
  <sub>Fan driver circuit, soldered on perfboard</sub>
</p>

## Services

Everything runs with Docker Compose on a shared bridge network (`iride-net`).

| Service | Purpose | Port |
|---|---|---|
| [Paperless-ngx](https://docs.paperless-ngx.com/) (+ PostgreSQL, Redis) | Document archive with OCR (Italian + English) | 8000 |
| [AdGuard Home](https://adguard.com/adguard-home.html) | Network-wide DNS and ad blocking | 53, 3005 (UI) |
| [Nginx](https://nginx.org/) | Reverse proxy with local TLS (`*.iride.local`) | 80, 443 |
| [InfluxDB 2.7](https://www.influxdata.com/) | Time-series storage for system metrics | 8086 |
| [Grafana](https://grafana.com/) | Dashboards and alerts on top of InfluxDB | 3001 |
| [Homepage](https://gethomepage.dev/) | Landing page with service status | 8080 |
| [Mosquitto](https://mosquitto.org/) | MQTT broker for IoT experiments | 1883 |

Samba instead runs on the host. It relies on the host's users and file permissions and on network discovery, and file sharing stays available when the stack is stopped.

## Personal needs I'm trying to cover
This project idea started from real needs I experience:

- I've owned a Raspberry Pi 4B for 6+ years. At first I used it for prototyping, labs and simple experiments, but modern laptops are far faster, so it no longer made sense to use it as a daily desktop. Time for a new life: a headless home server, managed over SSH only.
- I've always used the Pi to run databases and server services for my projects (e.g., IoT). Now I can make that setup official and build a more professional infrastructure, instead of running everything on a desktop OS.
- I wanted useful services such as ad blocking and monitoring dashboards to check performance, bottlenecks and issues. This way I'm ready for future projects without building everything from scratch.
- I still use my laptop for development and coding, but I needed a machine for staging and hosting the services I build for myself and my personal life. This keeps the environments separate and stops my laptop from running 24/7 services.
- A single place to collect, store and consult my digital resources (e.g., papers, documents).
- Lastly... it was fun!

## Architecture

```mermaid
flowchart LR
    subgraph Pi["Raspberry Pi 4B"]
        FC["Fan controller"] -->|PWM via GPIO 18| FAN["Fan + transistor"]
        FC -->|telemetry| IDB[(InfluxDB)]
        IDB --> GF[Grafana]
        NG[Nginx] --> PL[Paperless-ngx]
        NG --> GF
        NG --> AG[AdGuard Home]
        HP[Homepage] --> IDB
        PL --> PG[(PostgreSQL)]
        PL --> RD[(Redis)]
    end
    LAN["Local network"] --> NG
    GF -->|alerts| DC["Discord"]
```

## Repository layout

```
iride-server/
├── docker-compose.yml
├── .env.example
├── .gitignore
├── LICENSE
├── README.md
├── .github/workflows/ci.yml
├── docs/                    # images used in this README
├── tests/                   # unit tests for the fan logic
└── service/
    ├── fan_controller/      # PWM fan control + telemetry
    │   ├── fan_controller.py
    │   ├── fancontrol.service
    │   └── requirements.txt
    └── power_saving/        # night / day mode scripts
        ├── night.sh
        └── day.sh
```

## Getting started

Requirements: Raspberry Pi OS, Docker with the Compose plugin, and the storage mounted at `/data` (an SSD in my case).

```bash
git clone https://github.com/AndreaAvignone/iride-server.git
cd iride-server

cp .env.example .env        # then fill in your own values
sudo mkdir -p /data/{adguard/{work,conf},paperless/{db,data,media,consume},homepage/config,nginx/{conf.d,html,certs},influxdb/data,grafana,mosquitto/{config,data}}

docker compose up -d
```

Persistent data lives under `/data` and is not part of the repo (see below).

## Not included in this repo

The per-service configuration files live under `/data` and are kept out of the repo, since they contain local configuration and credentials:

- Samba: share definitions and users (`/etc/samba/smb.conf`)
- Nginx: virtual hosts and TLS certificates
- AdGuard Home: DNS settings and users
- Mosquitto: broker configuration
- Homepage: dashboard layout and widgets
- Grafana: dashboards, data sources and alert rules (including the Discord contact point)

## Fan controller

The Pi runs warm under load (OCR jobs in particular), so I added an active cooling stage: a fan switched by a transistor and driven with PWM from GPIO 18.

**Hardware.** The fan is switched by a small circuit I soldered on a piece of perfboard cut to size (photo at the top of this page):

- 2N2222 NPN transistor used as a low-side switch for the fan
- 1 kΩ resistor between GPIO 18 and the transistor base
- 10 kΩ pull-down resistor on the base, so the transistor stays off while the GPIO is not driven (boot, service stopped)
- Flyback diode across the fan, to absorb the voltage spike when the motor is switched off

**Control logic** (`service/fan_controller/fan_controller.py`):

- Reads the CPU temperature from `/sys/class/thermal/thermal_zone0/temp` every 30 seconds (configurable).
- Fan is off below `TEMP_MIN`, runs at full speed above `TEMP_MAX`, and scales linearly in between starting from `MIN_DUTY`.
- Proactive mode: with a 1-minute load average above 4 (e.g. OCR running), the minimum duty rises to 50% as soon as the fan starts. Above 10, or when the firmware reports throttling (`vcgencmd get_throttled`), the fan goes to 100%.
- Kickstart pulse of 0.4 s at full duty when spinning up from standstill.
- Exports temperature, duty cycle, load, throttle flags, RAM and swap usage to InfluxDB, visualised in Grafana.
- Handles SIGINT/SIGTERM and turns the fan off cleanly on exit.

**Run it:**

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r service/fan_controller/requirements.txt
python service/fan_controller/fan_controller.py
```

On Raspberry Pi OS, if `pip install lgpio` fails, install `python3-lgpio` with apt and create the venv with `--system-site-packages`. The script reads the `.env` file in the repo root.

**Run it as a service** (starts at boot, restarts on failure). Adjust `User` and the paths in `service/fan_controller/fancontrol.service` to your setup, then:

```bash
sudo cp service/fan_controller/fancontrol.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now fancontrol
journalctl -u fancontrol -f      # follow the logs
```

The user running the service must be in the `gpio` group.

## Monitoring and alerts

Screenshot of the Grafana dashboard: ![Grafana dashboard](docs/grafana-dashboard.png)

Telemetry from the fan controller goes to InfluxDB and is visualised in Grafana. Two Grafana alert rules post a message to a Discord channel:

- CPU temperature above 60 °C for 1 minute
- 1-minute system load above 4 for 1 hour, kept firing for 30 minutes after it recovers (the threshold is the same one the fan controller uses for its high-load behaviour)

The Discord webhook is configured as a contact point in Grafana and is not stored in this repo. Grafana is stopped during night mode, so there are no notifications overnight, on purpose.

## Night mode

Two scripts in `service/power_saving/` reduce power and heat during the night:

- `night.sh` stops the heavy services (Paperless, PostgreSQL, Redis, Grafana, Homepage), switches the CPU governor to `powersave` and turns the display output off.
- `day.sh` restores the `ondemand` governor, starts the stopped services again and re-enables the display output.

AdGuard Home, InfluxDB, Nginx and Mosquitto keep running overnight, so DNS for the whole network and the metrics collection are never interrupted.

Both append to `/var/log/night-mode.log`. They need root (CPU governor and log file), so schedule them in root's crontab (`sudo crontab -e`):

```cron
0 2 * * * /path/to/iride-server/service/power_saving/night.sh
0 6 * * * /path/to/iride-server/service/power_saving/day.sh
```

## Running Paperless-ngx on a Pi

Paperless OCR is the heaviest workload on the board, so the compose file constrains it explicitly:

- One web worker, one task worker and one OCR thread.
- `PAPERLESS_OCR_MODE: skip_noarchive` and a 50-page cap per document to avoid memory spikes on huge PDFs.
- Thumbnail optimisation disabled to save CPU.
- Container memory limit of 2000 MB (reservation 512 MB), so Docker stops a runaway container before the kernel OOM killer picks a victim.

## Optional services

[Netdata](https://www.netdata.cloud/) is defined under the `diagnostics` profile, so it does not start with the rest of the stack. It is useful for troubleshooting, but too heavy to leave running on a Pi.

```bash
docker compose --profile diagnostics up -d netdata   # start it
docker compose stop netdata                          # stop it
```

## Versions

Image versions are pinned for reproducibility. To upgrade, change the tag, read the release notes (especially for Paperless and PostgreSQL), then:

```bash
docker compose pull && docker compose up -d
```

## Configuration

All secrets and settings live in `.env` (see `.env.example`).

| Variable | Used by | Notes |
|---|---|---|
| `POSTGRES_PASSWORD`, `PAPERLESS_DBPASS` | PostgreSQL, Paperless | Must have the same value |
| `PAPERLESS_ADMIN_USER`, `PAPERLESS_ADMIN_PASSWORD` | Paperless | Initial admin account |
| `IP_ADDRESS` | Paperless | Added to CSRF trusted origins |
| `INFLUXDB_USERNAME`, `INFLUXDB_PASSWORD`, `INFLUXDB_ORG`, `INFLUXDB_BUCKET`, `INFLUXDB_TOKEN` | InfluxDB, Homepage, fan controller | Initial setup of InfluxDB |
| `ADGUARD_PASSWORD`, `GRAFANA_ADMIN_PASSWORD` | Homepage | Used for the dashboard widgets |
| `FAN_GPIO`, `PWM_FREQ`, `MIN_DUTY`, `TEMP_MIN`, `TEMP_MAX`, `FAN_INTERVAL` | Fan controller | Optional, defaults: 18, 25, 35, 48, 62, 30 |
| `INFLUXDB_URL`, `HOST_NAME` | Fan controller | Optional, defaults: `http://localhost:8086` and the system hostname. `HOST_NAME` is the `host` tag in InfluxDB |

## Notes

- Services are meant for the local network only and are not exposed to the internet.
- Homepage mounts the Docker socket read-only to show container status.
