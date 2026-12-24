#!/bin/bash
# Runs inside the virtual phone step of the workflow.
set -e
mkdir -p out
adb shell settings put global hide_error_dialogs 1   # the virtual phone's own popups
adb shell wm size 1080x2340
adb shell wm density 450   # same page size as the S25+ (384 wide)
adb shell settings put secure immersive_mode_confirmations confirmed
adb shell cmd overlay enable-exclusive --category com.android.internal.display.cutout.emulation.hole || true   # camera hole, like the S25+
sleep 5
adb install app/build/outputs/apk/debug/app-debug.apk
adb logcat -c
set +e
python3 ci/test_phone.py | tee out/test.txt
code=${PIPESTATUS[0]}
adb logcat -d | grep -E 'FATAL|AndroidRuntime|chromium|randomoctave' | tail -150 > out/logcat.txt
exit $code
