# RTX Power Tray

RTX Power Tray is a Windows tray application for explicit control of a discrete NVIDIA RTX device on hybrid-graphics laptops. It shows device status, driver version, power draw, TGP, temperature, Ollama model state, and provides safe Enable/Disable actions. On startup and after enabling the GPU it pins a 100 W TGP target.

## What it does

- lives in the Windows notification area and opens its status window by click;
- enables current-user startup during its first launch after installation;
- disables the RTX device when it is not needed for games or local GPU workloads;
- enables the RTX device before a game or Ollama workload;
- blocks disabling when NVIDIA drives an active display or Ollama has a loaded model;
- pins a 100 W TGP target in the current-user registry and reapplies it on launch and after Enable RTX;
- tries `nvidia-smi -pl 100`, then Lenovo `AdaptiveThermalManagementAC=MaximizePerformance` so Dynamic Boost can use the 100 W ceiling;
- requests UAC confirmation for device enable/disable and for the one-time Lenovo thermal-mode change.

The application is designed for the following device instance:

```text
PCI\VEN_10DE&DEV_249C&SUBSYS_22E417AA&REV_A1\4&33F38E31&0&0008
```

## Installation

1. Download `RtxPowerTray-1.0.5.msi` from the repository releases.
2. Run the MSI and complete the per-user installation.
3. Open **RTX Power Tray** from the Start menu.
4. The application appears in the notification area and configures startup for the current user.

To remove the application, use **Settings → Apps → Installed apps → RTX Power Tray → Uninstall**.

### Package signature

The MSI release is not Authenticode-signed. Windows may show a publisher or reputation warning before installation.

## Usage

- **Disable RTX**: use before ordinary work when no external display, game, or GPU workload is active.
- **Enable RTX**: use before starting Ollama with a model, a game, or another CUDA workload.
- **Start with Windows**: controls the current-user startup entry.
- **Refresh**: immediately updates the device state and telemetry.
- **TGP 100 W**: stored as the pinned target. The tray reapplies it automatically; `nvidia-smi -pl` is attempted first. On this ThinkPad the driver may reject `-pl` in WDDM scope, so the app also sets Lenovo AC thermal management to Maximize Performance.

Disabling the RTX device is a reversible Windows Plug and Play operation. It does not uninstall the driver or change firmware settings. Do not disable it while an external display is attached through the RTX, while a game is running, or while a model is loaded in Ollama.

## Build from source

Requirements:

- Windows 11 x64
- Python 3.12 or later
- [uv](https://docs.astral.sh/uv/)
- [WiX Toolset CLI 7](https://wixtoolset.org/)

Review the WiX OSMF terms before accepting the WiX v7 EULA for the current build account:

```powershell
wix eula accept wix7
uv sync
powershell -ExecutionPolicy Bypass -File .\scripts\build.ps1
```

The build creates:

```text
dist\RtxPowerTray.exe
dist\RtxPowerTray-1.0.5.msi
```

## License

MIT. See [LICENSE](LICENSE). Third-party notices are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
