# RTX Power Tray

RTX Power Tray controls the discrete NVIDIA device on a hybrid-graphics laptop. Its window shows the driver version, power draw, TGP, temperature and loaded Ollama models.

## What it does

- Click the tray icon to open the window. Right-click it to switch the GPU directly.
- While hidden, the app checks Windows GPU state every 15 seconds. It reads GPU telemetry every 5 seconds while the GPU window is visible and the GPU is running.
- Background failures appear in the window and tray tooltip without repeated notifications.
- Only an explicit switch can trigger a Windows elevation prompt for PnPUtil. Cancelling leaves the controls available for another attempt.
- The app blocks disabling when NVIDIA drives a display, Ollama has a loaded model, or either check is inconclusive.
- The app attempts the stored TGP target on startup with an active GPU and after enabling it. It leaves firmware settings alone.

The application is designed for the following device instance:

```text
PCI\VEN_10DE&DEV_249C&SUBSYS_22E417AA&REV_A1\4&33F38E31&0&0008
```

## Installation

1. Quit a running copy using the tray menu.
2. Run `RtxPowerTray-1.1.0.msi` to install or upgrade the application in Program Files.
3. Open **RTX Power Tray** from the Start menu.
4. The application appears in the notification area and configures startup for the current user.

To remove the application, use **Settings → Apps → Installed apps → RTX Power Tray → Uninstall**.

### Package signature

The MSI release is not Authenticode-signed. Windows may show a publisher or reputation warning before installation.

## Usage

- **Отключить RTX** disables the GPU after checking active displays and Ollama.
- **Включить RTX** enables the GPU and waits for Windows to report a running driver.
- **Запускать с Windows** controls startup for the current user.
- **Обновить** refreshes device state and telemetry.
- **TGP** shows the current, maximum and target limits. The default target is 100 W. The driver may reject `nvidia-smi -pl` under WDDM. This does not affect device switching.

Disabling the RTX device is a reversible Windows Plug and Play operation. It does not uninstall the driver or change firmware settings. Do not disable it while an external display is attached through the RTX, while a game is running, or while a model is loaded in Ollama.

## Performance diagnostics

Open **Диагностика** from the tray or the GPU window. The recorder samples Windows performance counters and battery state once a second on a separate thread. It works with RTX disabled and never launches a command to poll the CPU. Click **Отметить просадку** in the tray as soon as an interaction feels slow.

Select 1, 5 or 30 minutes and hover over a graph to inspect readings. Click an event for the minute before and after it. Missing periods stay blank. The cards at the top always show the latest readings.

- **Blue** shows actual CPU frequency. **Green** shows processor load.
- **Orange** shows CPU Package from HWiNFO when available. Otherwise it shows the ThinkPad's THM0 thermal zone. The two readings are labelled separately and the line breaks when the sensor changes.
- **Purple** shows the Windows guaranteed performance limit. A constant reading under 100% alone does not establish throttling.

Windows System events 105 and 37 supply power transitions and firmware reports, including events from before the recorder started. Per-core copies of the same firmware report are grouped. Without event log access, the recorder uses sampled power status and can miss brief transitions.

For optional CPU Package and CPU thermal or power limit flags, run HWiNFO64 with sensors active and enable **Shared Memory Support**. RTX Power Tray only reads the shared data. It neither starts HWiNFO nor changes its settings. Readings older than 20 seconds are discarded.

### Interpreting events

The journal distinguishes sensor flags and firmware reports from the following diagnostic rules. These rules identify times to investigate, without assigning a cause.

- Under at least 10% CPU load, two consecutive samples below 1.6 GHz or 60% of the recent busy median flag a frequency drop. Below 1 GHz one busy sample is sufficient.
- The guaranteed performance limit drops by at least ten percentage points from its recent peak.
- A temperature above 90 °C persists for ten seconds. The event names its sensor.
- The battery loses at least one percentage point over 45–120 seconds of continuous AC readings.

**Сохранить CSV** exports the previous 24 hours in local time. An event includes the nearest measurement within two seconds and its own timestamp. Positive battery watts indicate charging. No data is sent off the laptop.

The rolling SQLite journal is in `%LOCALAPPDATA%\RTX Power Tray\diagnostics.sqlite3`. It is trimmed every five minutes while running and at startup. To clear it manually, exit the tray app first, then remove its diagnostics database and any matching `-wal` and `-shm` sidecars.

## Build from source

Requirements:

- Windows 11 x64
- Python 3.12 through 3.14
- [uv](https://docs.astral.sh/uv/)
- [WiX Toolset CLI 7](https://wixtoolset.org/)

Review the WiX OSMF terms before accepting the WiX v7 EULA for the current build account:

```powershell
wix eula accept wix7
uv sync
uv run pytest
powershell -ExecutionPolicy Bypass -File .\scripts\build.ps1
```

The build creates:

```text
dist\RtxPowerTray.exe
dist\RtxPowerTray-1.1.0.msi
```

## License

MIT. See [LICENSE](LICENSE). Third-party notices are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
