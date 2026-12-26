# Octaves (Random Octave Piano)

Each key plays the right note in a random octave. Upright or sideways, full screen, works with no internet (internet is only used to check for a newer version). Settings can be saved to a file and restored under the gear, Backup.

## Install on your phone
1. Open this repo's **Releases** page in your phone's browser (sign in to GitHub).
2. Download `RandomOctavePiano.apk` and open it. Allow "install unknown apps" if asked.

## Where things are
- `app/src/main/assets/www/` - the piano itself (page and sounds). Sound credits are in the app under the gear.
- `app/src/main/java/` - the Android shell.
- `ci/` - automatic test on a virtual phone. A build is released only if it passes.

The APK is signed with a fixed debug key so new builds install over old ones and keep settings.
