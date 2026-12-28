# Direct capture pilot

## Driver guide

Use **AC-Telemetry-Recorder-Pilot.exe** on 64-bit Windows with Assetto Corsa in **Practice**. The pilot includes its own Python runtime. It does not install a game plugin or require Telemetry Tool, Java or a network connection. Close any other Recorder window first.

1. Choose your **Game folder** (the folder containing `content\tracks`) and **Recordings** folder. The first launch uses existing Recorder paths if available. Subsequent choices are kept separately in `direct-settings.json` under `%LOCALAPPDATA%\UBCO Motorsports\Michigan Telemetry`.
2. For Michigan 18, leave correction checked and use the default layout with an installed course profile. For a circuit such as Imola, the Recorder always uses the game's lap timing. Unchecking correction forces native timing for every track. On an open course, native timing may include the return loop or never count a lap.
3. Click **Start recording** before crossing the start line. Wait for **Ready** or **Recording**. Leave the pits and drive a full run. On a circuit, finish the out-lap and then drive a timed lap. Avoid pausing, resetting or returning to pits during the attempt.
4. Wait for **Saved** and the file path. The activity log shows the full name. **Open recordings** opens that folder. Keep each CSV alongside the matching JSON. Select this folder manually in the Viewer if it opens the legacy folder.
5. After **Saved**, choose **Open in Telemetry Viewer** to open the installed [AC Telemetry Viewer](https://github.com/UBCO-Motorsports/AC-Telemetry-Viewer). It reuses the Recorder folder and shows the newest completed run. If the Viewer is already open, the button focuses its window and refreshes the run. The button stays disabled until a complete run is saved. If the Viewer is missing or cannot launch, the Recorder explains how to recover and keeps the saved run, the recording controls and **Open recordings** available.
6. **Stop** ends the attempt and finishes queued saves. If a save is pending, restore folder access and start again with the same destination. If the local disk is full, free space and let the Recorder finish before closing Windows.

The optional Viewer button uses `%LOCALAPPDATA%\Programs\AC Telemetry Viewer\AC Telemetry Viewer.exe`, the entry point created by the Viewer installer. The Viewer remains independently installable, updatable and removable.

### Reading the dashboard

![Recorder preview with simulated Michigan 18 data](recorder-preview.png)

The preview uses synthetic readings and an example save path. **Runs saved** counts successful saves since the last **Start recording**, including any queued files recovered for that destination. **Last run** shows the duration of the most recent save. The full paths remain in **Session activity**.

**Live telemetry** shows the last ten seconds of speed in km/h and pedal inputs as percentages. Speed scales to fit the trace. Both pedals use a fixed 0–100% scale. The window reads the [live snapshot](#read-only-live-samples) up to five times per second. Dashes mean there is no fresh reading in the ready or recording state. The preview does not control capture or write to the export files.

### In-game overlay

Leave the Recorder open or minimized. **Show in-game overlay** is on by default under **Recording settings**, above the live graphs. Turn it off at any time. The Recorder remembers your choice.

![Recorder controls during a simulated run](overlay-preview.png)

The overlay follows the upper-right corner of the active Assetto Corsa driving window. **Start** and **Stop** use the same controls as the main window. **Armed** means the Recorder is waiting for Practice telemetry or the start line. **Recording** means a run is in progress. Check the main window for save confirmation or errors.

Use windowed or borderless mode if the overlay is hidden in exclusive fullscreen. It is a separate Windows window that hides when you switch apps. It does not install anything into Assetto Corsa.

### Incomplete attempts

If a run ends early, the Recorder asks **Keep this run?** and explains why. Common reasons include returning to the pits, resetting the timer, losing telemetry, missing a gate or stopping before the finish. Review attempts in the main window when convenient. Each decision applies to one run.

- **Keep run** saves the captured samples as a `*.partial.csv` under **Incomplete** in that run’s recordings folder. The activity log shows the path. These samples have no verified final time and stay out of the completed lap list.
- **Discard** removes that pending attempt. Completed runs and previously kept files are unaffected.
- Leaving the prompt unanswered keeps the run pending, even across a restart. The next attempt can start while you decide. If a save fails, restore access to the original folder and choose **Keep run** again.

The Recorder stores pending decisions under `%LOCALAPPDATA%\UBCO Motorsports\Michigan Telemetry\direct-review`. Each `.review` file contains a JSON header followed by the original CSV. There is no automatic expiry. A stop before data collection starts has no samples to review. A power loss before the pending file is written can still lose an attempt.

## Build and repeat the checks

Use 64-bit CPython 3.13 with the standard library and the .NET Framework 4.x compiler on Windows. From the repository root in PowerShell run

```powershell
$pythonRoot = python -c "import sys; print(sys.base_prefix)"
python -m unittest -v
.\build.ps1 -PythonRoot $pythonRoot -Direct -Output .\dist\AC-Telemetry-Recorder-Pilot.exe
```

The build prints the SHA-256 of the unsigned executable. Omitting `-Direct` builds the [original installer](../README.md). Use a different filename for that build.

[Two sample pairs](../examples/) exercise the actual completion and export code. Run `python make_examples.py` to reproduce them. **Both are synthetic**. A straight test path represents Michigan 18 v0.1 and a circle represents Imola. Neither contains real track geometry, car performance or driver data. Keep these fixtures separate from driver recordings. The Viewer can plot the native lap by time. Missing distance and single-run warnings are expected.

### Evidence and remaining in-game checks

The local installation identified AC 1.16.4 x64, Michigan 18 v0.1 (course 1, default layout) and stock `imola` (default layout, no separate release identified). The installed Michigan profile and pinned timing assets passed validation. A simulated pass along its reference line produced 4,001 rows over 80 simulated seconds. Windows tests used isolated named mappings and simulated signals. The executable was exercised with no game running and the packaged backend replayed both fixtures.

**Pending before sign-off** — test on a Windows PC without Telemetry Tool installed. Keep each genuine pair and record AC and shared-memory versions, track release or unknown, layout, car, Recorder build hash and observed timing differences.

- [ ] Start Practice on Michigan 18. Check identity, zero and moving speed, pedal direction and units against AC. With correction on, cross both gates, restart the session promptly, and verify one matching pair with the installed version and full reported length. Compare to independent gate timing.
- [ ] Disable correction and verify the Recorder uses native timing. Drive a full counted Practice lap at Imola without a Michigan profile. Compare the exported duration and lap number with AC's last-lap display.
- [ ] Stop mid-run, reset and start again. Confirm the recordings folder contains no partial or duplicate files. Temporarily make the destination unavailable after starting, restore it and verify a completed save recovers once.
- [ ] Read, close and reopen the snapshot during a drive. Verify fresh timestamps, uninterrupted saving and the final stopped or stale state. Open both real pairs in the Viewer.
- [ ] With the Recorder minimized, check the overlay in windowed and borderless Practice. Start before the line, check the change from Armed to Recording, then Stop mid-run. Check steering focus, switch apps, return to the game and disable the overlay.
- [ ] Interrupt two test attempts. Verify the reasons, keep one and discard the other. Restart with an unanswered prompt and check that it returns. Confirm that completed laps alone appear in the Viewer.

## Data source and boundaries

[ac_memory.py](../ac_memory.py) opens existing Windows mappings read-only and releases each handle after copying. The field order follows the [AC shared-memory structures](https://github.com/ac-custom-shaders-patch/acc-extension-apps/blob/master/apps/python/AccExtHelper/sim_info.py). Offsets are bytes from each page's beginning. Numbers are little-endian 32-bit integers or floats. Text is NUL-terminated UTF-16LE.

| Mapping under Local | Offsets and inputs | Interpretation |
| --- | --- | --- |
| acpmf_static | 0 smVersion, 30 acVersion, 68 carModel, 134 track, 524 trackConfiguration | Shared-memory and game versions, car, track and layout IDs. Empty layout means default. |
| acpmf_graphics | 0 packetId, 4 status, 8 session, 132 completedLaps, 140 iCurrentTime, 144 iLastTime, 160 isInPit | Packet counter, live = 2, Practice = 0, lap count, current and last lap in ms, pit flag |
| acpmf_graphics | 248 normalizedCarPosition, 252 carCoordinates | Raw spline fraction and world X, Y, Z in metres |
| acpmf_physics | 0 packetId, 4 gas, 8 brake, 28 speedKmh | Counter, two pedal fractions from 0 to 1, km/h |

The Recorder polls at up to 60 Hz. It rechecks both packet IDs and accepts advancing samples. Pages can update at different times. Do not assume simultaneous acquisition or a fixed sample interval. The session ID is a Recorder-generated UUID. Lost feeds, non-live states, changed identities, counter regressions and gaps over 750 ms break continuity. Pit entry, implausible position jumps, large reversals, skipped eighths and unexpected clock resets invalidate attempts. After all eight divisions, a native clock reset or lap increment within the last 5 m of the Michigan reference line allows up to one second for a forward finish crossing. A second timing change cannot extend the window. The gate crossing still determines the time. Attempts are limited to 240,000 rows. These are capture checks, not track-limit rulings.

- **Michigan** uses [the installed profile reader](../michigan_position.py) for `michigan18_complete/telemetry/course_profile.json`. It checks IDs, schema, AI line and timing model hashes. No bundled fallback is used. Forward crossings of both finite X/Z gates bound the run. Interpolate the crossing times between adjacent monotonic samples. Project X/Z onto the nearest AI segment, clip progress between the gates and scale it to the profile's reported length. Course 1 uses 1,137.918 m for v0.1. Course 2 uses 1,124.772 m for v0.2. The return loop is excluded. Gate timing measures real elapsed time at normal game speed.
- **Native** requires a start within the first second and 5% of the lap, ordered progress through all eight divisions, a wrap from the last 5% to the first 5%, one added lap and a positive last-lap time consistent with the preceding clock. The finish row uses AC's last-lap time. That packet can also start the next lap. No metric distance is inferred from a normalized spline.

## Export contract

[direct_exports.py](../direct_exports.py) writes UTF-8 comma-separated data with a header and one JSON object per completed attempt. Both filenames share `AC_<session_id>_<run_number>`. Metadata is installed first and CSV last. The writer stages completed pairs in `direct-pending` under the app folder, keyed by destination, and retries after a restart. Existing files must match byte for byte. An abrupt process or power loss before staging can still lose an in-memory drive.

| CSV fields | Source or derivation |
| --- | --- |
| utc_ns, tick_ns | Recorder Unix UTC and monotonic clock readings in ns at acquisition. Treat large integers as 64-bit values. |
| graphics_id, physics_id, status, session_type, in_pit | Raw AC counters and flags |
| current_ms, last_ms, completed_laps, spline_raw | Raw clocks, counter and normalized position |
| speed_kmh, x_m, y_m, z_m, gas_raw, brake_raw | Raw speed, world position and pedal inputs |
| throttle_pct, brake_pct | Raw fractions multiplied by 100 |
| elapsed_s, distance_m | Seconds from the selected timing basis and corrected metres, blank for native distance. Michigan endpoint values represent the crossings. Raw columns retain the first observed sample at or after each crossing. |

JSON uses `format = ac-standalone`, `schema_version = 1`, `completed = true`, `synthetic`, `csv`, `csv_sha256`, `sample_count` and `saved_at_utc` (UTC at staging). Identity fields include game and shared-memory versions, track and layout IDs, car, session type and ID, run number and native lap number. `lap_time_s` and `lap_boundaries_s` describe the relative time interval. `boundary_ticks_ns` gives interpolated gate ticks or the first and last acquisition ticks for native laps. `timing_basis` and `course_source` identify the method. Unavailable release, course version, profile token, length, direction and lap number are null. See the [Michigan](../examples/synthetic-michigan18.json) and [native](../examples/synthetic-imola.json) sidecars.

## Read-only live samples

While armed, the pilot replaces `%LOCALAPPDATA%\UBCO Motorsports\Michigan Telemetry\direct-live.json` at up to 10 Hz. Clients should open, read and close it on each poll. There is no command channel. A separate worker keeps only the newest snapshot and skips locked writes. Capture and completed saves never wait for a Viewer response.

Each JSON snapshot contains `schema_version` (1), `state` (disconnected, waiting, ready, recording or stopped), `utc_ns` (publication request), nullable `session_id` and nullable `sample`. The sample uses the [Sample fields](../ac_memory.py) with the raw page values and acquisition clocks above. In particular, `speed` is km/h, `gas` and `brake` are fractions, `spline` is normalized, and `x/y/z` are metres. Only use advancing packets in ready or recording states. Treat missing, unreadable or stale snapshots (over one second old) as unavailable and retry. A locked file or abrupt shutdown may prevent a final stopped snapshot.
