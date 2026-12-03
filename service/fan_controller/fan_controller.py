#!/usr/bin/env python3
"""Temperature-driven PWM fan controller for Raspberry Pi, with InfluxDB telemetry."""

import logging
import os
import signal
import socket
import subprocess
import threading
import time

import lgpio
import psutil
import requests
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

THERMAL_ZONE = "/sys/class/thermal/thermal_zone0/temp"

# vcgencmd get_throttled: bit 1 = ARM frequency capped, bit 2 = currently throttled
THROTTLE_ACTIVE_MASK = 0x2 | 0x4

LOAD_HIGH = 4.0          # 1-min load average: raise the minimum duty
LOAD_CRITICAL = 10.0     # 1-min load average: fan at 100%
HIGH_LOAD_MIN_DUTY = 50  # minimum duty (%) under high load


def read_cpu_temp() -> float:
    """CPU temperature in Celsius (0.0 if the sensor is unavailable)."""
    try:
        with open(THERMAL_ZONE) as f:
            return int(f.read()) / 1000.0
    except FileNotFoundError:
        return 0.0


def read_throttle_flags() -> int:
    """Raw bitmask from `vcgencmd get_throttled` (0 if unavailable)."""
    try:
        out = subprocess.check_output(["vcgencmd", "get_throttled"]).decode()
        return int(out.strip().split("=")[1], 16)
    except Exception:
        return 0


def calculate_duty(temp: float, load: float, throttle: int,
                   t_min: float, t_max: float, min_duty: int) -> int:
    """Fan duty cycle (0-100) for the given temperature, load and throttle state."""
    # Throttling or extreme load: cool at all costs.
    if (throttle & THROTTLE_ACTIVE_MASK) or load > LOAD_CRITICAL:
        return 100

    if temp < t_min:
        return 0
    if temp >= t_max:
        return 100

    # Heavy load (e.g. Paperless OCR): once the fan is running, keep it at 50% or more.
    floor = max(min_duty, HIGH_LOAD_MIN_DUTY) if load > LOAD_HIGH else min_duty

    # Linear mapping between t_min and t_max.
    return int(floor + (temp - t_min) * (100 - floor) / (t_max - t_min))


class Fan:
    """PWM fan on a GPIO pin (driven through a transistor)."""

    KICKSTART_SECONDS = 0.4

    def __init__(self, pin: int, freq: int):
        self.pin = pin
        self.freq = freq
        self.last_duty = 0
        self.handle = lgpio.gpiochip_open(0)
        lgpio.gpio_claim_output(self.handle, self.pin)

    def set_duty(self, duty: int) -> None:
        # Starting from standstill needs a short full-power pulse to spin up.
        if duty > 0 and self.last_duty == 0:
            lgpio.tx_pwm(self.handle, self.pin, self.freq, 100)
            time.sleep(self.KICKSTART_SECONDS)
        lgpio.tx_pwm(self.handle, self.pin, self.freq, duty)
        self.last_duty = duty

    def shutdown(self) -> None:
        lgpio.tx_pwm(self.handle, self.pin, self.freq, 0)
        lgpio.gpiochip_close(self.handle)


class InfluxExporter:
    """Sends telemetry to InfluxDB v2 using the line protocol."""

    def __init__(self):
        url = os.getenv("INFLUXDB_URL", "http://localhost:8086")
        token = os.getenv("INFLUXDB_TOKEN")
        org = os.getenv("INFLUXDB_ORG")
        bucket = os.getenv("INFLUXDB_BUCKET")

        self.host = os.getenv("HOST_NAME", socket.gethostname())
        self.endpoint = f"{url}/api/v2/write"
        self.params = {"org": org, "bucket": bucket, "precision": "s"}
        self.headers = {
            "Authorization": f"Token {token}",
            "Content-Type": "text/plain; charset=utf-8",
        }
        self.enabled = all((token, org, bucket))
        if not self.enabled:
            logging.warning("InfluxDB not configured (INFLUXDB_TOKEN/ORG/BUCKET): telemetry disabled")

    def send(self, temp: float, duty: int, load: float, throttle: int) -> None:
        if not self.enabled:
            return

        ram = psutil.virtual_memory()
        swap = psutil.swap_memory()
        fields = ",".join([
            f"temp_celsius={temp:.2f}",
            f"fan_duty_percent={duty}i",
            f"sys_load_1min={load:.2f}",
            f"throttle_bitmask={throttle}i",
            f"ram_usage_pct={ram.percent:.1f}",
            f"swap_usage_pct={swap.percent:.1f}",
        ])
        payload = f"hw_telemetry,host={self.host},component=cpu {fields} {int(time.time())}"

        # Background thread so a slow network never delays the control loop.
        threading.Thread(target=self._post, args=(payload,), daemon=True).start()

    def _post(self, payload: str) -> None:
        try:
            response = requests.post(self.endpoint, params=self.params, data=payload,
                                     headers=self.headers, timeout=2)
            response.raise_for_status()
        except requests.HTTPError as e:
            logging.error(f"InfluxDB export error: {e} - {e.response.text.strip()}")
        except Exception as e:
            logging.error(f"InfluxDB export error: {e}")


class FanController:
    """Control loop: read sensors, set the fan speed, export telemetry."""

    def __init__(self, fan: Fan, exporter: InfluxExporter,
                 t_min: float, t_max: float, min_duty: int):
        self.fan = fan
        self.exporter = exporter
        self.t_min = t_min
        self.t_max = t_max
        self.min_duty = min_duty
        self._stop = threading.Event()

    def stop(self) -> None:
        self._stop.set()

    def run(self, interval: float) -> None:
        logging.info(f"Controller started: {self.t_min}-{self.t_max}°C, every {interval:g}s")
        while not self._stop.is_set():
            temp = read_cpu_temp()
            load = os.getloadavg()[0]
            throttle = read_throttle_flags()

            duty = calculate_duty(temp, load, throttle, self.t_min, self.t_max, self.min_duty)

            if duty == 100 and temp < self.t_max:
                logging.warning(f"Forcing 100% duty: load {load:.2f}, throttle flags 0x{throttle:x}")

            self.fan.set_duty(duty)
            self.exporter.send(temp, duty, load, throttle)

            self._stop.wait(interval)  # returns early on shutdown


def main() -> None:
    try:
        fan = Fan(pin=int(os.getenv("FAN_GPIO", 18)), freq=int(os.getenv("PWM_FREQ", 25)))
    except Exception as e:
        logging.critical(f"GPIO error: {e}. Check permissions (user must be in the 'gpio' group).")
        raise SystemExit(1)

    controller = FanController(
        fan=fan,
        exporter=InfluxExporter(),
        t_min=float(os.getenv("TEMP_MIN", 48)),
        t_max=float(os.getenv("TEMP_MAX", 62)),
        min_duty=int(os.getenv("MIN_DUTY", 35)),
    )

    def handle_signal(signum, _frame):
        logging.info(f"Received signal {signum}, shutting down")
        controller.stop()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    try:
        controller.run(interval=float(os.getenv("FAN_INTERVAL", 30)))
    finally:
        fan.shutdown()
        logging.info("Fan stopped")


if __name__ == "__main__":
    main()
