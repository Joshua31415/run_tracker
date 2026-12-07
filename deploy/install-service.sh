#!/usr/bin/env bash
# Install the `experiment-tracker` systemd user service for this checkout.
# Fills the repo folder and the uv binary into deploy/experiment-tracker.service and writes the
# result to ~/.config/systemd/user/. Run it again after moving the repo or changing the template.
#
#   deploy/install-service.sh            # uv from $UV, else the first `uv` on PATH
#   UV=/path/to/uv deploy/install-service.sh
set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
uv="${UV:-$(command -v uv || true)}"
if [[ -z "$uv" || ! -x "$uv" ]]; then
    echo "uv not found; put it on PATH or set UV=/path/to/uv" >&2
    exit 1
fi
uv="$(realpath -s "$uv")"   # absolute, symlinks kept
# The service runs `tracker serve` in the repo folder with the environment of the user's systemd manager
# (`systemctl --user show-environment`), not this shell's: it reads $TRACKER_CONFIG if that is set there, else
# config.toml in the repo folder, else the file `tracker init` writes under the manager's XDG_CONFIG_HOME, by
# default ~/.config (tracker.config.config_path). Warn when it would find none, and when this shell has a
# $TRACKER_CONFIG the service does not see. Without a manager to ask, this shell's values stand in for its.
manager_env="$(systemctl --user show-environment 2>/dev/null || true)"
if [[ -n "$manager_env" ]]; then
    service_config="$(sed -n 's/^TRACKER_CONFIG=//p' <<<"$manager_env")"
    service_xdg="$(sed -n 's/^XDG_CONFIG_HOME=//p' <<<"$manager_env")"
else
    service_config="${TRACKER_CONFIG:-}"
    service_xdg="${XDG_CONFIG_HOME:-}"
fi
xdg_config="${service_xdg:-$HOME/.config}/experiment-tracker/config.toml"
if [[ -n "${TRACKER_CONFIG:-}" && "$TRACKER_CONFIG" != "$service_config" ]]; then
    echo "warning: the service does not see this shell's \$TRACKER_CONFIG ($TRACKER_CONFIG); set it in" \
         "a file in ~/.config/environment.d/ and log in again, or copy the file to $repo_dir/config.toml" >&2
fi
if [[ -n "$service_config" ]]; then
    if [[ ! -f "$service_config" ]]; then
        echo "warning: \$TRACKER_CONFIG names $service_config, which does not exist" >&2
    fi
elif [[ ! -f "$repo_dir/config.toml" && ! -f "$xdg_config" ]]; then
    echo "warning: no config for the service: neither $repo_dir/config.toml nor $xdg_config exists;" \
         "run \`uv run tracker init\` (or copy config.example.toml to $repo_dir/config.toml) and edit it" >&2
fi

unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
unit="$unit_dir/experiment-tracker.service"
mkdir -p "$unit_dir"
rm -f "$unit"   # an older install linked the template here
sed -e "s|@REPO_DIR@|$repo_dir|g" -e "s|@UV@|$uv|g" "$repo_dir/deploy/experiment-tracker.service" > "$unit"
systemctl --user daemon-reload
systemctl --user reenable --quiet experiment-tracker   # start at boot; also replaces a link to the template
echo "installed $unit (repo $repo_dir, uv $uv)"
echo "start it:  systemctl --user start experiment-tracker   (restart, if it already runs)"
echo "run it without a login (after a reboot):  loginctl enable-linger \$USER"
