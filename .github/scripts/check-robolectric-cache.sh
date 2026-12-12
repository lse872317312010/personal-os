#!/usr/bin/env bash
# Check the cached JAR against the sidecar retained by Robolectric's resolver.
# These move together and establish consistency, not a separate trust root.
set -euo pipefail
shopt -s nullglob
directory="$HOME/.m2/repository/org/robolectric/android-all-instrumented"
jars=("$directory"/*/android-all-instrumented-*.jar)
for jar in "${jars[@]}"; do
  sidecar="$jar.sha512"
  if [[ ! -f "$jar" || -L "$jar" || ! -f "$sidecar" || -L "$sidecar" ]]; then
    echo "Robolectric test dependency or SHA-512 sidecar is missing or not a regular file" >&2
    exit 1
  fi
  expected=$(<"$sidecar")
  actual=$(sha512sum -- "$jar")
  if [[ ! "$expected" =~ ^[[:xdigit:]]{128}$ || "${actual%% *}" != "${expected,,}" ]]; then
    echo "Robolectric test dependency failed SHA-512 verification" >&2
    exit 1
  fi
done
echo "Verified ${#jars[@]} Robolectric Android JAR(s) against their SHA-512 sidecars"
