#!/bin/bash
# ~/.config/custom_scripts/waybar_volume_control.sh

RAW=$(wpctl get-volume @DEFAULT_AUDIO_SINK@ | awk '{print $2}')
VOLUME=$(awk "BEGIN{printf \"%d\", $RAW*100}")

yad --scale --text="Volume" --title="Volume" \
    --value="$VOLUME" --min-value=0 --max-value=100 --step=1 \
    --print-partial --on-top --skip-taskbar --undecorated \
    --no-buttons --width=200 --height=50 \
    | while read vol; do
        wpctl set-volume @DEFAULT_AUDIO_SINK@ "${vol}%"
    done