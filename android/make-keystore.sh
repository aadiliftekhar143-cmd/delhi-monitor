#!/bin/sh
# Run once. Keep monitor.jks and the password safe: without them the app cannot be updated.
set -eu
[ ! -e monitor.jks ] || { echo "monitor.jks पहले से है"; exit 1; }
keytool -genkeypair -keystore monitor.jks -alias monitor -keyalg RSA -keysize 3072 -validity 10000 -dname "CN=Delhi Monitor"
echo "GitHub > Settings > Secrets > Actions में KEYSTORE_B64 के नाम से यह डालें:"
base64 < monitor.jks | tr -d '\n'; echo
