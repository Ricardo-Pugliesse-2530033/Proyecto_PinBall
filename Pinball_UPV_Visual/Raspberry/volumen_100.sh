#!/bin/sh
# Ejecutar con el usuario del escritorio, también desde el instalador por SSH.
if [ -z "${XDG_RUNTIME_DIR:-}" ]; then
    runtime_audio="/run/user/$(id -u)"
    if [ -d "$runtime_audio" ]; then
        export XDG_RUNTIME_DIR="$runtime_audio"
    fi
fi

if command -v wpctl >/dev/null 2>&1 &&
    timeout 2s wpctl set-volume @DEFAULT_AUDIO_SINK@ 100% &&
    timeout 2s wpctl set-mute @DEFAULT_AUDIO_SINK@ 0; then
    exit 0
fi

if command -v pactl >/dev/null 2>&1 &&
    timeout 2s pactl set-sink-volume @DEFAULT_SINK@ 100% &&
    timeout 2s pactl set-sink-mute @DEFAULT_SINK@ 0; then
    exit 0
fi

exit 1
