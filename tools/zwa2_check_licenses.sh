#!/bin/sh
# Checks a kept build directory (--no-clean-build-dir) of a ZWA-2 firmware for MSLA-licensed
# Silicon Labs files. A firmware we publish must contain only Zlib/MIT/Apache parts
# (no MSLA-licensed Silicon Labs code in a published binary).
# Usage: check_licenses.sh <build-dir>
set -eu
dir=${1:?build directory}
fail=0
msla=$(grep -rl "Master Software License" "$dir" \
         --include='*.c' --include='*.h' --include='*.s' --include='*.S' --include='*.ld' \
       | grep -v '/CMakeFiles/3' || true)
if [ -n "$msla" ]; then
  echo "MSLA files in the build:"; echo "$msla"; fail=1
fi
libs=$(find "$dir" -name '*.a' | grep -v 'librail_release/' || true)
if [ -n "$libs" ]; then
  echo "Libraries other than librail_release (check their license):"; echo "$libs"; fail=1
fi
[ $fail -eq 0 ] && echo "OK: no MSLA files, only librail_release (Zlib) as library"
exit $fail
