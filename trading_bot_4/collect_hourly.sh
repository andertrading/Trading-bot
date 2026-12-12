#!/usr/bin/env bash
# Collect public Bitvavo book snapshots for up to seven days on Linux.
set -euo pipefail

output_dir="${1:?Usage: collect_hourly.sh OUTPUT_DIRECTORY}"
mkdir -p -- "$output_dir"
output_dir="$(realpath -- "$output_dir")"
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

exec 9>"$output_dir/.collector.lock"
if ! flock -n 9; then
    echo "A collector is already using $output_dir" >&2
    exit 1
fi

scratch_dir="$(mktemp -d -- "$output_dir/.capture.XXXXXX")"
trap 'rm -rf -- "$scratch_dir"' EXIT
end_time=$(($(date +%s) + 7 * 86400))
while true; do
    now="$(date +%s)"
    if (( now >= end_time )); then
        break
    fi

    hour_name="$(date -u -d "@$now" +%Y%m%dT%H00Z)"
    destination="$output_dir/$hour_name.json"
    if [[ ! -e "$destination" ]]; then
        candidate="$scratch_dir/$hour_name.json"
        if python3 -m trading_bot_4.book_costs --save "$candidate"; then
            mv -- "$candidate" "$destination"
        else
            rm -f -- "$candidate"
            echo "Capture failed for $hour_name. Retrying at the next UTC hour." >&2
        fi
    fi

    next_hour=$(( (now / 3600 + 1) * 3600 ))
    current="$(date +%s)"
    if (( next_hour > current && next_hour < end_time )); then
        sleep "$((next_hour - current))"
    elif (( next_hour >= end_time )); then
        break
    fi
done
