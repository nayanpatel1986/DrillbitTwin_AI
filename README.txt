DRILLBIT TWIN - WINDOWS OFFLINE PACKAGE

Copy this ENTIRE folder to a writable local folder on the offline Windows x64 PC.
Do not copy just the BAT file. No Docker, WSL, Python or Node installation is needed.

1. Double-click DrillbitTwin start.exe. First startup restores the included databases.
2. The browser opens only after startup succeeds, at http://127.0.0.1:8081.
3. Double-click DrillbitTwin stop.exe to stop this application and keep saved data.

IMPORTANT: Start the application as a normal user, not with "Run as administrator".
PostgreSQL refuses to run with an elevated Administrator token. If Windows shows an
Administrator command window, close it and double-click the start file normally.
Existing database files in data/ are preserved if a previous elevated start failed.

Start and stop use private ports 15432, 11883, 18000, 8081 and 18091.
Existing applications are not stopped to free ports. If a port is occupied, startup fails
with details in logs/launcher.log. Run only one copy at a time.

Your existing application user accounts and Modbus/well settings are in the database backup.
The backup is restored only on first startup. Subsequent starts preserve local changes/history.
Do not delete the data folder. Stop before copying or moving a used package.

The start and stop EXE files carry the DrillbitTwin icon. The BAT files remain as fallback.
To create optional shortcuts after moving the folder, right-click Create Shortcuts.ps1
and Run with PowerShell, or run:
powershell -NoProfile -ExecutionPolicy Bypass -File "Create Shortcuts.ps1"
Use the resulting DrillbitTwin start shortcut. BAT files themselves cannot have custom icons.

The application opens locally on this PC. PLC TCP/IP access requires the correct network
and configured PLC addresses. Edge Sync remote server addresses must be reachable from
this PC. Replace any host.docker.internal addresses in Edge Sync with the real server IP.
Serial /dev/ttyUSB0 mappings from Linux require Windows COM-port reconfiguration.

Keep the package private: config.env and the backups contain application credentials/data.
Third-party runtime licenses are included alongside their executables.

Included: complete frontend and backend project trees, compiled frontend, Python and
installed Python dependencies, Telegraf, TimescaleDB/PostgreSQL server and
tools, Mosquitto MQTT broker, nginx, Node.js for frontend builds, configuration and
portable database backups. PostgreSQL optional GUI/development tools are not required
by the application. They are not part of the runtime ZIP.

Built frontend is served locally; internet access is not needed. Any integration with
an external central server naturally needs connectivity to that server.
