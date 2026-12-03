#!/bin/bash
# day mode: restore default CPU and docker containers

exec >> /var/log/night-mode.log 2>&1
echo "=== DAY MODE $(date) ==="

echo ondemand | tee /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor > /dev/null

cd "$(dirname "$0")/../.." || exit 1
/usr/bin/docker compose up -d

vcgencmd display_power 1

echo "Day mode completed"
