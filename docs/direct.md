# Direct capture pilot

## Driver guide

Use **AC-Telemetry-Recorder-Pilot.exe** on 64-bit Windows with Assetto Corsa in **Practice**. The pilot includes its own Python runtime. It does not install a game plugin or require Telemetry Tool, Java or a network connection. Close any other Recorder window first.

1. Use **Browse** to choose your **Game folder** (the one containing `content\tracks`) and **Recordings** folder. Both Windows folder pickers support search and pasting a path. The first launch uses existing Recorder paths if available. Later choices are stored in `direct-settings.json` under `%LOCALAPPDATA%\UBCO Motorsports\Michigan Telemetry`.
2. Before starting, use **Run context** if you want to attach a driver, setup ID, tire set or compound, pressures with units, weather or a note. The values apply to upcoming attempts until edited or the window closes. Click the teal **Start recording** button before the line. It turns red and changes to **Stop recording**. Check **Session activity** for the timing method. The Recorder selects it for the active track and layout each time it connects. Older manual timing preferences are ignored.
3. When you see **Ready – cross start line**, leave the pits and drive through the start. **Recording** means the timed attempt is underway. On a circuit, finish the out-lap and then drive a timed lap. Avoid pausing, resetting or returning to the pits during the attempt.
4. Wait for **Saved** and the file path. **Open recordings** opens the folder. Keep each CSV alongside the matching JSON. **Open in Viewer** saves the active folder in the shared settings and opens **Run comparison**. A folder chosen in the Viewer also becomes the next Recorder destination.
5. **Stop recording** ends the session and finishes queued saves. If a save is pending, restore folder access and start again with the same destination. If the local disk is full, free space and let the Recorder finish before closing Windows. If saving stalls, choose **No** to keep waiting or **Yes** to force exit. The prompt lists unsaved attempts when the backend responds. Force exit can lose data still in memory.

| Installed course | Automatic timing |
| --- | --- |
| Michigan 18 or another layout with a valid [course profile](#adding-an-autocross-course) | Interpolate the start and finish gate crossings and use the profile's distance scale. |
| Ordinary circuit such as Imola without a matching profile | Use AC's lap counter and last-lap time. |
| Missing Michigan profile, or a damaged, mismatched or ambiguous profile | Show a warning and wait for a valid installation. Check the game folder, layout and track files. |

### Optional recording hotkey

Click **Set hotkey**, then press and release a single key, a key combination or a button on your wheel. That first press saves the binding. Each subsequent press starts or stops recording. Holding a button down counts once. The setting starts empty and persists across restarts. Click the current binding to change it, press Esc to cancel or use **Clear** to remove it.

| Input | When it works |
| --- | --- |
| Single letter, number, Space, arrow, numpad or punctuation key, optionally with Shift | While the AC driving window or Recorder has focus. You can still type in other applications and in the Recorder's folder fields. |
| Function key or Ctrl/Alt shortcut | Globally while the Recorder is open. F12 is reserved. If a shortcut shows **busy**, check **Session activity** and choose another. |
| Wheel or controller button | While the Recorder is open, including when minimized. Look for a label such as **Controller button 12**. |

Choose an unused control. AC can still act on the same input. The overlay can be turned off independently. The Recorder reads standard Windows HID buttons from wheels, joysticks, gamepads and multi-axis controllers. It ignores analog steering and pedal axes. Devices that expose only proprietary controls may need a keyboard mapping in their software.

The binding identifies a specific device and button. If a USB port or driver change prevents detection, bind it again. Test while stationary before driving. Confirm that pressing once changes **Start recording** to **Stop recording**, then press again to stop. A controller button that is already down when the device reconnects must be released before it can trigger another toggle.

### Reading the dashboard

![Recorder preview with simulated Michigan 18 data](recorder-preview.png)

The preview uses synthetic readings and an example save path. **Runs saved** counts successful saves since the last **Start recording**, including any queued files recovered for that destination. **Last run** shows the duration of the most recent save. The full paths remain in **Session activity**.

**Live telemetry** shows the last ten seconds of speed in km/h and pedal inputs as percentages. Speed scales to fit the trace. Both pedals use a fixed 0–100% scale. The window reads the [live snapshot](#read-only-live-samples) up to five times per second. Dashes mean there is no fresh reading in the ready or recording state. The preview does not control capture or write to the export files.

### In-game overlay

Leave the Recorder open or minimized. **Show in-game overlay** is on by default under **Recording settings**, above the live graphs. Turn it off at any time. The Recorder remembers your choice.

![Recorder controls during a simulated run](overlay-preview.png)

The bordered overlay follows the upper-right corner of the active Assetto Corsa driving window. Its button switches between **Start recording** and **Stop recording**. **Ready / Cross start line** means the Recorder is waiting for the start. **Recording** means it is collecting a timed run. Check the main window for save confirmation or errors.

Use windowed or borderless mode if the overlay is hidden in exclusive fullscreen. It is a separate Windows window that hides when you switch apps. It does not install anything into Assetto Corsa.

### Incomplete attempts

If a run ends early, the Recorder asks **Keep this run?** and explains why. Common reasons include returning to the pits, resetting the timer, losing telemetry, missing a gate or stopping before the finish. Review attempts in the main window when convenient. **1 pending** means one run is waiting for your decision, including the one shown. Each decision applies to one run.

- **Keep run** saves the captured samples as a `*.partial.csv` under **Incomplete** in that run’s recordings folder. The activity log shows the path. These samples have no verified final time and stay out of the completed lap list.
- **Discard** removes that pending attempt. Completed runs and previously kept files are unaffected.
- Leaving the prompt unanswered keeps the run pending, even across a restart. The next attempt can start while you decide. If a save fails, restore access to the original folder and choose **Keep run** again.

The Recorder stores pending decisions under `%LOCALAPPDATA%\UBCO Motorsports\Michigan Telemetry\direct-review`. Each `.review` file contains a JSON header followed by the original CSV. The review bar shows the total size. **Cleanup** lists each interrupted attempt with its size and reason. Select one and confirm to discard it. There is no automatic expiry. A stop before data collection starts has no samples to review. A power loss before the pending file is written can still lose an attempt.

## Adding an autocross course

A track author can ship a schema 1 `course_profile.json` with an open, forward course. The Recorder reads the file directly from the installed map. No per-track code or driver setting is required. See [the synthetic profile generator](../make_examples.py) and [tests for custom layouts](../test_direct_capture.py).

Use the exact track and layout IDs reported by AC. Under `content/tracks/<track_id>/`, install **one** profile for each configured layout.

- Default layout, with `layout_id` set to `""` — `telemetry/course_profile.json`
- Named layout — `telemetry/<layout_id>/course_profile.json` or `<layout_id>/telemetry/course_profile.json`

A named layout never inherits the default profile. An unprofiled custom map uses native timing, which may include a return loop or fail to count a lap on an open course. Confirm **Gate timing** in the log before collecting data.

| Required JSON field | Value |
| --- | --- |
| `schema_version` | Integer `1` |
| `track_id`, `layout_id` | Exact AC IDs as strings |
| `track_release_version`, `course_version` | Release string such as `"1.0"` or `"1.0.1"` and a nonempty course revision string such as `"1"` |
| `start_gate_xz`, `finish_gate_xz` | Two distinct world X/Z endpoints per gate, in metres, shaped like `[[0,-5],[0,5]]`. Use actual map coordinates. The AI line must cross each segment once, start first. |
| `reported_length_m`, `distance_basis`, `gate_source` | Positive numeric distance and two nonempty strings documenting how the distance and gates were determined |
| `ai_path` | Track-relative path such as `ai/fast_lane.ai` or `sprint/ai/fast_lane.ai`. Version 7 AI line, distinct horizontal points, maximum spacing 10 m. |
| `timing_file_sha256` | Object mapping the AI path and at least one timing model `.kn5` path to their lowercase SHA-256 hashes. All paths use forward slashes relative to the track root. |

From the track root, use `(Get-FileHash -Algorithm SHA256 -LiteralPath .\ai\fast_lane.ai).Hash.ToLowerInvariant()` in PowerShell. Repeat for each asset. Update hashes and release information when timing files change.

Test each layout independently in Practice. Check the logged course and release, drive through both gates, and compare exported time and distance against an independent reference. Try a missed gate and verify that it produces no completed run. Keep the raw exports and document the versions and observed differences. A valid profile alone does not verify the track geometry.

## Build and repeat the checks

Use 64-bit CPython 3.13 with the standard library and the .NET Framework 4.x compiler on Windows. From the repository root in PowerShell run

```powershell
$pythonRoot = python -c "import sys; print(sys.base_prefix)"
python -m unittest -v
.\build.ps1 -PythonRoot $pythonRoot -Direct -Output .\dist\AC-Telemetry-Recorder-Pilot.exe
```

The build prints the SHA-256 of the unsigned executable. Omitting `-Direct` builds the [original installer](../README.md). Use a different filename for that build.

[Two sample pairs](../examples/) exercise the actual completion and export code. Run `python make_examples.py` to reproduce them. **Both are synthetic**. A straight test path represents Michigan 18 v0.1 and a circle represents Imola. Neither contains real track geometry, car performance or driver data. Keep these fixtures separate from driver recordings. Select the synthetic run manually. Compatible native AC laps compare by elapsed time.

### Evidence and remaining in-game checks

The local installation identified AC 1.16.4 x64, Michigan 18 v0.1 (course 1, default layout) and stock `imola` (default layout, no separate release identified). The installed Michigan profile and pinned timing assets passed validation. A simulated pass along its reference line produced 4,001 rows over 80 simulated seconds. Windows tests used isolated named mappings and simulated signals. The executable was exercised with no game running and the packaged backend replayed both fixtures.

On 2026-12-28 a stationary Michigan 18 v0.1 Practice session selected gate timing automatically, displayed zero speed and reached **Ready - cross start line**. A temporary Ctrl+Shift+F9 shortcut started and stopped capture and was cleared. This check used build SHA-256 `36DB7910AF2839CD69E12E7A116B4A375AE5EE4383153AAB909862A0BB7A4033`. The subsequent borderless build, `534E6A0F19DDFBC4BD4080BAF224B86EC2C39756ABED3ECCD83ABB5C354E7AE9`, passed the isolated start, stop and close checks. The desktop window remained borderless after dismissing the searchable folder picker. Overlay placement and controls were tested with a simulated game window. No full lap was driven for these checks.

In the 2026-12-28 controller update, a desktop test with AC closed verified that assigning R leaves the Recorder stopped, the next two presses start and stop it, and **Clear** removes the binding. Windows accepted registration for the four supported controller classes. The [input tests](../tests/DirectWindowTests.cs) use simulated button states to check device identity, button numbers above 32, release, reconnect and repeat suppression. No physical wheel was connected. The final build (`80C02CC05B3CF5957FBE32F5138F4B576D41A818B36B297C08DD54D000917633`) passed isolated startup and shutdown checks and displayed a standard Windows frame with a custom header.

**Pending before sign-off** - test on a Windows PC without Telemetry Tool installed. Keep each genuine pair and record AC and shared-memory versions, track release or unknown, layout, car, Recorder build hash and observed timing differences.

- [ ] Start Practice on Michigan 18. Check identity, zero and moving speed, pedal direction and units against AC. Confirm **Gate timing** in the log. Cross both gates, restart the session promptly, and verify one matching pair with the installed version and full reported length. Compare to independent gate timing.
- [ ] Switch to Imola and verify **Native AC timing** in the log. Drive a full counted Practice lap. Compare the exported duration and lap number with AC's last-lap display.
- [ ] Stop mid-run, reset and start again. Confirm the recordings folder contains no partial or duplicate files. Temporarily make the destination unavailable after starting, restore it and verify a completed save recovers once.
- [ ] Read, close and reopen the snapshot during a drive. Verify fresh timestamps, uninterrupted saving and the final stopped or stale state. Open both real pairs in the Viewer.
- [ ] With the Recorder minimized, check the overlay in windowed and borderless Practice. Start before the line, check the change from Ready to Recording, then stop mid-run. Repeat with a hotkey and clear it afterward. Check steering focus, switch apps, return to the game and disable the overlay.
- [ ] On the simulator, bind a spare wheel button. Record the wheel and driver version. Verify a single toggle per press, no response to steering or pedals, and the same binding after restart. Check that another controller's matching button number does nothing. Before release, repeat with a keyboard-mapped wheel while AC has focus. Test both a real HID wheel and a keyboard-mapped wheel. Keep the binding active while editing controls are locked during recording.
- [ ] Interrupt two test attempts. Verify the reasons, keep one and discard the other. Restart with an unanswered prompt and check that it returns. Confirm that completed laps alone appear in the Viewer.

## Data source and boundaries

[ac_memory.py](../ac_memory.py) opens existing Windows mappings read-only and releases each handle after copying. The field order follows the [AC shared-memory structures](https://github.com/ac-custom-shaders-patch/acc-extension-apps/blob/master/apps/python/AccExtHelper/sim_info.py). Offsets are bytes from each page's beginning. Numbers are little-endian 32-bit integers or floats. Text is NUL-terminated UTF-16LE.

| Mapping under Local | Offsets and inputs | Interpretation |
| --- | --- | --- |
| acpmf_static | 0 smVersion, 30 acVersion, 68 carModel, 134 track, 520 trackSPlineLength, 524 trackConfiguration | Shared-memory and game versions, car, track and layout IDs. Empty layout means default. |
| acpmf_graphics | 0 packetId, 4 status, 8 session, 132 completedLaps, 140 iCurrentTime, 144 iLastTime, 160 isInPit | Packet counter, live = 2, Practice = 0, lap count, current and last lap in ms, pit flag |
| acpmf_graphics | 248 normalizedCarPosition, 252 carCoordinates | Raw spline fraction and world X, Y, Z in metres |
| acpmf_physics | 0 packetId, 4 gas, 8 brake, 28 speedKmh, 72 wheelLoad[4], 152 tyreCoreTemperature[4], 348 brakeTemp[4] | Counter, two pedal fractions from 0 to 1, km/h, N, °C, °C |

The Recorder polls at up to 60 Hz. It rechecks both packet IDs and accepts advancing samples. Pages can update at different times. Do not assume simultaneous acquisition or a fixed sample interval. The session ID is a Recorder-generated UUID. Lost feeds, non-live states, changed identities, counter regressions and gaps over 750 ms break continuity. Pit entry, implausible position jumps, large reversals, skipped eighths and unexpected clock resets invalidate attempts. After all eight divisions, a native clock reset or lap increment within the last 5 m of the profiled reference line allows up to one second for a forward finish crossing. A second timing change cannot extend the window. The gate crossing still determines the time. Attempts are limited to 240,000 rows. Only the scored part of the AI line participates in projection. The reversal limit is 3 m. The jump allowance in metres is 1 + min(110, 1.25 × v + 3) × dt, using the higher adjacent speed v in m/s and interval dt in seconds. These are software guards pending real-run checks.

- **Gate timing** uses [the installed profile reader](../michigan_position.py) for the active track and layout. It checks IDs, schema, AI line and timing model hashes. No bundled fallback is used. Forward crossings of both finite X/Z gates bound the run. Interpolate the crossing times between adjacent monotonic samples. Project X/Z onto the nearest AI segment, clip progress between the gates and scale it to the profile's reported length. On Michigan 18, course 1 uses 1,137.918 m for v0.1. Course 2 uses 1,124.772 m for v0.2. The return loop is excluded. Gate timing measures real elapsed time at normal game speed.
- **Native** requires a start within the first second and 5% of the lap, ordered progress through all eight divisions, a wrap from the last 5% to the first 5%, one added lap and a positive last-lap time consistent with the preceding clock. The finish row uses AC's last-lap time. That packet can also start the next lap. No metric distance is inferred from a normalized spline.

## Export contract

[direct_exports.py](../direct_exports.py) writes UTF-8 comma-separated data with a header and one JSON object per completed attempt. Both filenames share `AC_<session_id>_<run_number>`. Metadata is installed first and CSV last. The writer stages completed pairs in `direct-pending` under the app folder, keyed by destination, and retries after a restart. Existing files must match byte for byte. An abrupt process or power loss before staging can still lose an in-memory drive.

| CSV fields | Source or derivation |
| --- | --- |
| utc_ns, tick_ns | Recorder Unix UTC and monotonic clock readings in ns at acquisition. Treat large integers as 64-bit values. |
| graphics_id, physics_id, status, session_type, in_pit | Raw AC counters and flags |
| tire_temp, brake_temp, suspension_load | Four-wheel means of tire core temperature (°C), brake temperature (°C) and wheel load (N). Wheel load is a proxy for suspension load. It does not measure spring force. Missing values are blank. |
| current_ms, last_ms, completed_laps, spline_raw | Raw clocks, counter and normalized position |
| speed_kmh, x_m, y_m, z_m, gas_raw, brake_raw | Raw speed, world position and pedal inputs |
| throttle_pct, brake_pct | Raw fractions multiplied by 100 |
| elapsed_s, distance_m | Seconds from the selected timing basis and corrected metres, blank for native distance. Gate-timed endpoint values represent the crossings. Raw columns retain the first observed sample at or after each crossing. |

Optional `context` keys are `driver`, `setup_id`, `tires`, `pressures`, `weather` and `note`. Empty context is omitted. `channel_units` and `channel_source` describe the additional dynamics data.

JSON uses `format = ac-standalone`, `schema_version = 1`, `completed = true`, `synthetic`, `csv`, `csv_sha256`, `sample_count` and `saved_at_utc` (UTC at staging). Identity fields include game and shared-memory versions, track and layout IDs, car, session type and ID, run number and native lap number. `lap_time_s` and `lap_boundaries_s` describe the relative time interval. `boundary_ticks_ns` gives interpolated gate ticks or the first and last acquisition ticks for native laps. `timing_basis` and `course_source` identify the method. Unavailable release, course version, profile token, length, direction and lap number are null. See the [Michigan](../examples/synthetic-michigan18.json) and [native](../examples/synthetic-imola.json) sidecars.

## Read-only live samples

While armed, the pilot replaces `%LOCALAPPDATA%\UBCO Motorsports\Michigan Telemetry\direct-live.json` on state or health changes, at up to 10 Hz during a run, and once per second when idle values are unchanged. Clients should open, read and close it on each poll. There is no command channel. A separate worker keeps only the newest snapshot and skips locked writes. Capture and completed saves never wait for a Viewer response.

Each JSON snapshot contains `schema_version` (1), `state` (disconnected, waiting, ready, recording or stopped), `utc_ns` (publication request), nullable `session_id` and nullable `sample`. The sample uses the [Sample fields](../ac_memory.py) with the raw page values and acquisition clocks above. In particular, `speed` is km/h, `gas` and `brake` are fractions, `spline` is normalized, and `x/y/z` are metres. Only use advancing packets in ready or recording states. Treat missing, unreadable or stale snapshots (over one second old) as unavailable and retry. A locked file or abrupt shutdown may prevent a final stopped snapshot.

The overlay and Viewer read optional `last_lap_s`, `best_lap_s`, `live_delta_s` and `health`. The delta is elapsed time minus the session best at matching gate-course progress or native spline position. Positive means slower. Dashes indicate no matching best yet. Unstable reads and gaps over 100 ms trigger a dropped-samples warning. A profile error prevents capture until the check succeeds.
