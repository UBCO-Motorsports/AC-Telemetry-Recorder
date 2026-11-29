# AC Telemetry Recorder

Windows setup and recording app for UBCO Motorsports' **Michigan 18 (Complete)** track in Assetto Corsa. The installer checks the installed components, applies the Michigan course-distance correction and creates a desktop shortcut. The recorder saves complete Practice runs as Telemetry Tool CSVs with companion JSON metadata.

## Build the installer

On 64-bit Windows, install 64-bit CPython 3.13 with its standard library and ensure the .NET Framework 4.x C# compiler is available under `%WINDIR%\Microsoft.NET\Framework64\v4.0.30319`. Run this from the repository root in PowerShell.

```powershell
$pythonRoot = python -c "import sys; print(sys.base_prefix)"
.\build.ps1 -PythonRoot $pythonRoot -Output ".\dist\Set-Up ACTelemetryRecorder.exe"
```

The build bundles an isolated Python runtime and prints the installer SHA-256. The installer uses the included icon. Install Assetto Corsa, Content Manager, Michigan 18 (Complete), Telemetry Tool 15.09 rev. 3474 with its bundled Java and AC relay 1.07, and the Telemetry Tool AC Python plugin 1.3 separately.

## Set up and record

1. Close Assetto Corsa, Telemetry Tool and any AC telemetry relays. Open the installer, confirm the game, Telemetry Tool and recordings folders, and click **Set Up**.
2. Choose **Start Recorder** on the confirmation screen or use the **AC Telemetry Recorder** desktop shortcut. Open Michigan 18 (Complete) in **Practice** through Content Manager.
3. Wait for **Recording**, drive through both timing gates and wait for **Run saved**. Use **Open Recordings Folder** to find the CSV and its metadata. The default folder is **Michigan Telemetry Recordings** in Windows Documents.
4. **Stop Recording** leaves the recorder open. Choose **Start Recording** to arm it again. To restore the previous plugin and Telemetry Tool settings, close all three apps, reopen the installer and choose **Undo Setup**. Existing exports are retained.

The recordings folder is stored in the `recordings_dir` field of `%LOCALAPPDATA%\UBCO Motorsports\Michigan Telemetry\settings.json` (schema version 1).

## Source layout

- `Setup.cs` contains the Windows setup and recorder interface.
- `build.ps1` and `build_payload.py` build the standalone installer.
- `install_telemetry.py`, `prepare_integration.py` and `deploy_integration.py` validate the prerequisites and handle setup and rollback.
- `record_michigan.py` manages the recording session and run exports.
- `michigan_position.py` and `course_definition.json` map position to the supported course's nominal 1,137.918 m distance.

The initial migration is based on the Task 5 Windows test candidate. A fresh end-to-end driving check and second-member setup remain pending. See the [implementation report and driver guide](https://docs.google.com/document/d/1D0Wqsuaz1VQBe-UBB2M4pBtAMPWemrn1rwLbKtWv-0o/edit?tab=t.q575js1o8qf) for validation details.
