# MonkeyC Multicore Exporter

Build a signed Garmin Connect IQ `.iq` package for multiple watches in parallel on **Windows**. The exporter splits hardware targets across worker processes, then uses your installed Garmin tools to assemble and verify one package. A single hardware target still runs as one compilation job.

> **Already building Connect IQ apps?** You need a Garmin SDK, installed device definitions, Python and a full JDK. You can try `--plan` without a signing key. A signed export requires your own developer key.

## What you need to install first

| Required | How to check |
| --- | --- |
| Windows with [Python](https://www.python.org/downloads/windows/) **3.10 or later** | Run `python --version` in PowerShell. For the GUI, include Tcl/Tk in the Python installer. No pip packages are needed. |
| A full **Java Development Kit** with both `java.exe` and `javac.exe` | [Temurin JDK 21](https://adoptium.net/temurin/releases/?version=21) was tested. Run `java -version` and `javac -version`. A JRE alone cannot compile the helpers. |
| [Garmin Connect IQ SDK Manager and SDK](https://developer.garmin.com/connect-iq/sdk/) | Activate an SDK and install the devices your app targets. We tested Windows SDK 9.3.0. See [SDK compatibility](#sdk-compatibility). |
| A working Connect IQ app project | Build it once with Garmin’s normal tools to initialize the SDK. Locate the project’s `monkey.jungle`, manifest, source, resources and dependencies. |
| A developer signing key for export | Use your own **PKCS#8 DER** key. For an existing app, use its original signing key. Keep it outside this repository. |

**Included here** — `Start Exporter.cmd` runs the local checks in `check_setup.py` and opens the GUI. `Exporter.pyw` provides a small Windows GUI. `export.py` schedules the workers, `CompilerWorker.java` prepares and compiles targets, and `MergeIq.java` packages and verifies the result. The launcher compiles the Java helpers automatically.

**You supply separately** — Garmin’s SDK, compiler JAR, packager, device profiles, Python, Java, your project and your private key. No SDK binaries, prebuilt executables, example apps or signing credentials are bundled. The exporter does not upload your app to Garmin.

## Quick start with the Windows GUI

1. [Download the Windows x64 ZIP](https://github.com/Asparaguss/monkeyc-multicore-exporter/releases/download/v1.0.0/MonkeyC-Multicore-Exporter-v1.0.0-windows-x64.zip) and extract it. Keep the extracted files together. No file association or separate launcher installation is required.
2. Double-click **Start Exporter.cmd** inside the extracted folder. Under **Project**, browse to your app’s `monkey.jungle`. For multiple Jungle files, enter their full paths separated by semicolons in SDK order.
3. Keep **Garmin SDK** on **Automatic** to follow SDK Manager, or select an installed version or browse to its root folder for this window. Leave **JDK folder** blank if Java is on PATH. Otherwise choose the JDK folder containing `bin`. Leave the other options on **Auto** for your first run.
4. Click **Check setup & plan**. The log shows your targets and worker count. This step needs no key.
5. Under **Signing key**, select your own private `.der` file. Under **Save as**, choose an unused `.iq` filename in an existing folder.
6. Click **Export .iq**. Wait for **Signed package verified**, then click **Open folder** to find the package.

Click **Help** or press **F1** for a guide to each field and the active Garmin SDK folder. Press **Esc** to close Help.

The window runs the same exporter as the command line. It does not save your settings or copy your key. Only open projects you trust.

### Check your installation

The launcher checks the exporter files, Python 3.10+, Tk, the active SDK compiler checksum, SDK initialization, installed device definitions and the Java tools on PATH. If the active SDK or JDK is missing, the GUI still opens so you can select a folder. **Check setup & plan** checks your specific project and watch targets. Neither check requires a signing key.

To test the prerequisites without opening the GUI, run this in PowerShell from the extracted folder.

```powershell
& '.\Start Exporter.cmd' --check
```

The check returns exit code 0 on success and 1 if anything needs attention, including a missing JDK on PATH. It installs nothing.

**Window won’t open?** Open PowerShell in the extracted folder and run `python .\Exporter.pyw` to see startup errors. Run `python -m tkinter` to check the GUI dependency. If the demo window does not appear, modify your Python installation to include Tcl/Tk and IDLE.

## Command-line alternative

### 1. Download and extract

[Download the Windows x64 ZIP](https://github.com/Asparaguss/monkeyc-multicore-exporter/releases/download/v1.0.0/MonkeyC-Multicore-Exporter-v1.0.0-windows-x64.zip) and extract it. Open the extracted folder and find `export.py`. Keep the two `.java` files beside it. For the commands below, copy those three files into `C:\Tools\MonkeyCExporter`. No global installation or Git checkout is required.

### 2. Check your project without signing

Open PowerShell. Change the project path to your own folder containing `monkey.jungle`. Run the following in the same window.

```powershell
$export = 'C:\Tools\MonkeyCExporter\export.py'
Set-Location 'C:\Projects\MyWatchApp'
python $export --plan
```

Look for the number of models, hardware parts and workers. A model can have several hardware parts. This step checks the setup and resolves targets without creating an `.iq` file.

The default `--sdk auto` reads the active SDK on each run. To list installed SDKs or override the selection for one plan or signed export, use the same options in PowerShell.

```powershell
python $export --list-sdks
python $export --sdk 9.3.0 --plan
python $export --sdk 'C:\Garmin\SDKs\my-sdk' --plan
```

If several builds have the same version, specify the exact SDK folder. Neither interface changes SDK Manager settings.

### 3. Export a signed app

Replace the key path with your private key’s location. The output folder must exist. Use a fresh filename for each export.

```powershell
$key = 'C:\Keys\developer_key.der'
New-Item -ItemType Directory -Force -Path .\bin | Out-Null
$out = ".\bin\MyWatchApp-$(Get-Date -Format yyyyMMdd-HHmmss).iq"
python $export -y $key -o $out
```

A successful run ends with `Finished in` and the package path. The exporter verifies the manifest, target order, signatures and packaged files before publishing the local output. Test the result on your target devices before submitting it. Keep project files stable while the export runs.

## How much faster is it?

On a **10-core Intel Core i5-12600K** with 16 logical processors, one multi-watch export went from **32 min 33 s to 12 min 30 s** with six workers. That saved about **20 minutes** per export in this test, a **2.60× speedup**.

### Why the standard export can take a long time

One watch model can require multiple hardware-specific programs. In the standard Garmin SDK 9.3.0 export we measured, those programs were built one after another. Java could still use multiple threads, but the complete export averaged only 7.6% of the machine’s CPU capacity. A long target list left much of the CPU available for other work.

This exporter lets several Java processes compile different hardware parts at the same time. It still uses Garmin’s compiler. Resolving the project, starting the workers, assembling the final package and checking signatures take time too. A single target cannot be split among workers.

### Resource use on the 94-part export

| Measurement | Garmin export | Parallel export (6 workers) |
| --- | ---: | ---: |
| Elapsed time | 32 min 33 s (adjusted) | 12 min 30 s |
| Average Java CPU use | 7.6% | 28.3% |
| Sum of Java process peak working sets | 2,343 MiB | 4,813 MiB |

Individual processes may reach their memory peaks at different times.

<details>
<summary>Benchmark method and limitations</summary>

These are individual Windows runs using JDK 26.0.2.1, the same project snapshot, a disposable signing key, the same output basename and release settings equivalent to `-l 0 -O 3z -e -r`. Counts refer to hardware parts, which can exceed the number of watch models. CPU percentages are summed Java CPU time divided by elapsed time and 16 logical processors.

The raw Garmin export took 2,315.11 seconds including a manual pause. We excluded the entire 361.77-second interval between two program writes, including some active compilation, leaving 1,953.34 seconds. The parallel run took 749.98 seconds including startup, packaging and verification. These measurements predate the current one-core reserve and startup placement settings. Your results will depend on the project, CPU and available memory.

The compared builds produced identical program bytes and matching signatures for all 94 hardware parts. Archive timestamps and temporary paths in debug XML can differ, so the complete ZIP files can have different hashes.

</details>

## Optional settings

Automatic sizing considers available CPU cores, free RAM, Windows commit headroom and the number of hardware parts. By default one physical core is reserved where topology information allows it.

| Option | Use |
| --- | --- |
| `-j 4` | Cap the worker count at four. Omit for automatic sizing. |
| `--java-home 'C:\Tools\jdk-21'` | Use a particular JDK root containing the `bin` folder. |
| `-f monkey.jungle -f overrides.jungle` | Load additional Jungle files in order. |
| `-l 0 -O 3z` | Example type checking and optimization settings. Match your normal release build. |
| `--help` | Show all options, including memory and core reservations. |

The exporter is for release app packages. Continue using Garmin’s tools for single-device `.prg` builds, simulator runs, tests and standalone Monkey Barrel exports.

## SDK compatibility

This independent project uses undocumented Garmin Java interfaces, including reflection. It is not affiliated with or supported by Garmin. Review the [Connect IQ SDK agreement](https://developer.garmin.com/downloads/connect-iq/sdks/agreement.html) before use.

The launcher reads the active SDK from `%APPDATA%\Garmin\ConnectIQ\current-sdk.cfg`. It checks `bin\monkeybrains.jar` before compiling. The validated Windows SDK 9.3.0 JAR has this SHA-256 digest.

```text
f88ba0c640e4180d52187dadcaa3125a497632a8124cde5d5a55c03ebd837b0f
```

## Troubleshooting

- **SDK compatibility** - A newer SDK gets a small note. The compiler checksum identifies the tested build and does not block other builds. Use only trusted SDKs. Try a plan first. Undocumented interfaces may change, so compilation, packaging or signing can still fail. If needed, select the tested build or use Garmin’s exporter.
- **Missing Java compiler** — Point `--java-home` at a full JDK. The launcher looks for `javac.exe` beside `java.exe`.
- **Missing default.jungle or device definitions** — Install the relevant devices and run a normal Garmin build once with the selected SDK.
- **Insufficient memory** — Close memory-heavy programs and retry. The default launcher reserves 2,304 MiB and budgets roughly 1 GiB per worker.
- **Output already exists** — Choose a new filename. The exporter refuses to overwrite an existing package.

When reporting a problem, include Windows, SDK, Python and JDK versions and the failed stage. Remove private paths and project details from logs. Never attach a signing key.

## License and Garmin SDK disclaimer

The [MIT License](LICENSE) covers the original exporter code, GUI and documentation in this repository. Copyright (c) 2026 Asparaguss.

Garmin retains its rights to the Connect IQ SDK and its components. The MIT License grants no rights to Garmin software, device definitions, trademarks or other third-party materials. Obtain the SDK directly from Garmin and review the [Connect IQ SDK agreement](https://developer.garmin.com/downloads/connect-iq/sdks/agreement.html). You are responsible for complying with its terms.

This independent tool uses undocumented SDK interfaces through Java reflection. Garmin has not endorsed this project. The MIT License does not override Garmin's restrictions or establish that Garmin permits this use of its SDK.
