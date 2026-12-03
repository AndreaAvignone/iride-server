#!/bin/bash
# night mode: stop not necessary docker containers and lock the CPU to low freq.

exec >> /var/log/night-mode.log 2>&1
echo "=== NIGHT MODE $(date) ==="

cd "$(dirname "$0")/../.." || exit 1
/usr/bin/docker compose stop paperless db redis grafana homepage

echo powersave | tee /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor > /dev/null
vcgencmd display_power 0

echo "Night mode completed"
