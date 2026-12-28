# AC Telemetry Recorder

The [direct capture pilot](docs/direct.md) records Practice runs on Windows from Assetto Corsa shared memory. It runs without Telemetry Tool and automatically selects gate timing for [profiled autocross courses](docs/direct.md#adding-an-autocross-course) such as Michigan 18 and native AC timing for ordinary circuits. See the [driver guide, build steps and test checklist](docs/direct.md) and [synthetic sample exports](examples/). Clean-PC driving checks are still pending.

![Direct capture with simulated telemetry](docs/recorder-preview.png)

The instructions below cover the original **Michigan 18** installer. It checks the installed components, applies the Michigan course-distance correction and creates a desktop shortcut. This version saves complete Practice runs as Telemetry Tool CSVs with companion JSON metadata.

## Build the installer

On 64-bit Windows, install 64-bit CPython 3.13 with its standard library and ensure the .NET Framework 4.x C# compiler is available under `%WINDIR%\Microsoft.NET\Framework64\v4.0.30319`. Run this from the repository root in PowerShell.

```powershell
$pythonRoot = python -c "import sys; print(sys.base_prefix)"
.\build.ps1 -PythonRoot $pythonRoot -Output ".\dist\Set-Up ACTelemetryRecorder.exe"
```

The build bundles an isolated Python runtime and prints the installer SHA-256. The installer uses the included icon. Install Assetto Corsa, Content Manager, Michigan 18, Telemetry Tool 15.09 rev. 3474 with its bundled Java and AC relay 1.07, and the Telemetry Tool AC Python plugin 1.3 separately.

## Set up and record

1. Close Assetto Corsa, Telemetry Tool and any AC telemetry relays. Open the installer, confirm the game, Telemetry Tool and recordings folders, and click **Set Up**.
2. Choose **Start Recorder** on the confirmation screen or use the **AC Telemetry Recorder** desktop shortcut. Open Michigan 18 in **Practice** through Content Manager.
3. Wait for **Recording** with the track release and course version, drive through both timing gates and wait for **Run saved**. Use **Open Recordings Folder** to find the CSV and its metadata, or choose **Open in Telemetry Viewer** after the save to review the run in the installed [AC Telemetry Viewer](https://github.com/UBCO-Motorsports/AC-Telemetry-Viewer). The default folder is **Michigan Telemetry Recordings** in Windows Documents.
4. **Stop Recording** leaves the recorder open. Choose **Start Recording** to arm it again. To restore the previous plugin and Telemetry Tool settings, close all three apps, reopen the installer and choose **Undo Setup**. Existing exports are retained.

The recordings folder is stored in the `recordings_dir` field of `%LOCALAPPDATA%\UBCO Motorsports\Michigan Telemetry\settings.json` (schema version 1).

## Course profiles and saved runs

When updating an existing recorder installation, use **Undo Setup**, then run **Set Up** with the new installer. Saved recordings stay in place. Subsequent track releases can supply updated settings without another recorder setup. Start a fresh Practice session after installing a track update.

The recorder and plugin select a profile using Assetto Corsa's track and layout IDs. For the default layout, put the profile at `telemetry/course_profile.json` inside the track folder. For a named layout, use `telemetry/<layout_id>/course_profile.json` or `<layout_id>/telemetry/course_profile.json` within that folder. Keep one profile per layout. All asset paths in a profile are relative to the track folder.

Recording starts after both components validate the same profile. Restore missing or modified timing files from the matching track ZIP, then restart Practice. An older default Michigan 18 install can use the bundled 1,137.918 m scale if its AI line and timing model match the bundled hashes.

New run JSON files include the track ID, layout ID, track release version, course version, and configured distance in metres. Existing exports keep their original metadata. Michigan recordings with no course version that use 1,137.918 m belong to the legacy scale associated with course version `1`. Compare runs using matching track, layout and course versions, and confirm their distance scales agree.

## Source layout

- `Setup.cs` contains the Windows setup and recorder interface.
- `build.ps1` and `build_payload.py` build the standalone installer.
- `install_telemetry.py`, `prepare_integration.py` and `deploy_integration.py` validate the prerequisites and handle setup and rollback.
- `record_michigan.py` manages the recording session and run exports.
- `michigan_position.py` validates installed course profiles and maps positions along the timed course. `course_definition.json` defines the bundled legacy fallback.

The initial migration is based on the Task 5 Windows test candidate. A fresh end-to-end driving check and second-member setup remain pending. See the [implementation report and driver guide](https://docs.google.com/document/d/1D0Wqsuaz1VQBe-UBB2M4pBtAMPWemrn1rwLbKtWv-0o/edit?tab=t.q575js1o8qf) for validation details.
