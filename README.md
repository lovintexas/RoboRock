# Roborock Control for IoX

Integrate your Roborock robotic vacuum with Universal Devices eisy and IoX. Monitor your vacuum, control cleaning, and automate individual rooms through IoX programs. A built-in HTTPS dashboard makes account authorization, device discovery, and vacuum control straightforward.

## Features

- Automatically discover compatible vacuums and rooms associated with your Roborock account.
- Start whole-home cleaning or resume an existing cleaning session, pause, stop, and return to the dock.
- Clean individual rooms directly from IoX programs.
- Monitor battery level, operating state, cleaning progress, cleaning time, cleaned area, and robot errors.
- Monitor available dock status, including dock errors, washing and drying status.
- Track brush, filter, and sensor usage and dust collection count.
- Prefer local communication when available, with Roborock cloud connectivity as required.
- Configure and control the plugin through a password-protected local HTTPS dashboard.

## Compatibility

The plugin has been tested on eisy with the **Roborock QX Revo Ultra 2**. It supports Roborock vacuums that use the V1 protocol supported by the `python-roborock` library. Other compatible models may work, but have not yet been individually verified. Devices using the A01 or B01 protocols are not supported by this version.

Available status information varies by vacuum and dock model. The Roborock mobile app remains useful for maps, cleaning preferences, schedules, and other model-specific settings.

## Installation and initial setup

1. Install **Roborock Control** from the plugin store.
2. Open the plugin's **Overview** page. The first-time setup notification contains a clickable dashboard link and a temporary one-time setup code.
3. Open the link, enter the setup code, and create a web password of at least 12 characters. The setup code expires after 15 minutes. If it expires, restart the plugin to obtain a new one.
4. Sign in to the dashboard with username `admin` and the password you just created.
5. Open **Account & settings**, enter the email address associated with your Roborock account, and click **Send verification code**.
6. Enter the verification code received by email and click **Connect account**.
7. After successful verification, click **Restart plugin** in the dashboard. Your account authorization and web password are saved. Sign in again if prompted.
8. Allow discovery to finish. Open **Overview** in the dashboard or find the new vacuum and room nodes in IoX.

**API Access is not required.** Leave it disabled for this plugin. Roborock authorization is completed within the HTTPS dashboard; no separate OAuth setup or manually entered API key is needed.

After web password creation, the temporary setup notification is removed. The permanent dashboard link remains available under the plugin's **Configuration → Show Configuration Help**.

### Dashboard address

The plugin automatically detects the local device address and includes it in its dashboard link. The dashboard uses HTTPS port **8781**.

If necessary, open `https://YOUR-EISY-IP:8781/`, replacing `YOUR-EISY-IP` with the address of your eisy.

A locally generated certificate may produce a browser certificate warning. Verify that you are connecting to your own eisy and trust the correct certificate before entering credentials. Use the dashboard only on a trusted local network or secure VPN; do not forward the dashboard port to the internet.

## IoX nodes

| Node | Commands and status information |
|---|---|
| Controller | Plugin connection, Roborock account authorization, known vacuums, responding vacuums, refresh. |
| Vacuum | Clean All / Resume (called Start / Resume in earlier builds), Pause, Stop Cleaning, Return to Dock. Operating state, battery, progress, cleaning time, area, named robot error, local connection, and Data Valid. |
| Dock | Data Valid, named dock error, drying and washing status, where available. |
| Maintenance | Data Valid, accumulated brush/filter/sensor usage in hours, and dust collection count. |
| Room | Room Available status and Clean Room command. |

### Whole-home cleaning

**Clean All / Resume** starts normal cleaning using the vacuum's current settings or resumes an interrupted cleaning task. If a room-cleaning task is paused, resuming may continue that task rather than start a new whole-home session.

### Individual rooms

A separate IoX node is created for each discovered room on the active map. Use **Clean Room** to initiate one cleaning pass with the robot's current cleaning settings. The plugin verifies the active map and room mapping before sending the command. It does not automatically switch floors or maps.

### Automation examples

- Clean the kitchen after a scheduled meal.
- Clean a selected room after the house is unoccupied.
- Return the vacuum to the dock when cleaning needs to be interrupted.
- Notify the homeowner when a monitored robot or dock error occurs.

Check **Data Valid** before using a vacuum, dock, or maintenance value in an IoX program. Check **Room Available** before issuing room commands. If communication is lost, the plugin retains last known values and marks the affected data invalid rather than falsely reporting a new status. Unknown numeric measurements are represented by `-1`. Robot error, dock error, drying and washing are named IoX status values. Unrecognized or missing named values read **Unknown / not reported** rather than No error. Known robot/dock error codes retain their original numeric indices; drying and washing use named states, with washing inferred from the reported operating state and inactive wash code. The dashboard also shows the available original codes for troubleshooting. After upgrading from v0.1.1, refresh the IoX profile and review any existing numeric comparisons against the four newly named properties. Vacuum status is normally checked every 30 seconds; room and maintenance information is normally refreshed every five minutes.

## Network requirements

The plugin prefers the local Roborock connection when it is available. It also uses Roborock cloud services for account authentication, device discovery, and communication as needed. This is not a completely cloud-independent integration.

If your vacuum and eisy are on different VLANs, permit the necessary local traffic from eisy to the vacuum. On the tested model, local communication uses **TCP port 58867**. Allow established return traffic, maintain the isolation of your IoT network, and retain the internet connectivity needed for Roborock services. A DHCP reservation for the vacuum is recommended.

The dashboard's Local connection indicator confirms that a local channel is connected; it does not guarantee that every request uses that channel.

## Troubleshooting

| Issue | What to check |
|---|---|
| Setup code expired | Restart the plugin and copy the new one-time code from the plugin Overview. |
| No devices found | Verify that the authorized account is the same one used in the Roborock app. Wait for discovery to finish, click **Discover devices**, or restart the plugin. |
| Local connection unavailable | Check the vacuum's Wi-Fi connection and any VLAN or firewall rules between eisy and the vacuum. |
| Room unavailable | Verify the correct map is active in the Roborock app. Refresh status and allow room discovery to complete. |
| Data invalid | Check network connectivity, account authorization, and whether the vacuum is online. |
| Clean water tank empty (dock error 38) | The clean-water tank reports empty. Check the tank and the Roborock app. |
| Forgot web password | An administrator can reset it using `python3.12 roborock_web.py set-password` from the installed plugin directory as the plugin owner. |

If a cleaning command times out, check the vacuum's actual state before retrying. A device may have acted without returning a confirmation.

## Privacy and security

The local web password is stored as a salted password hash. Roborock session credentials are stored privately in the plugin's persistent data directory. The plugin does not require the Roborock account password; it uses email verification. Do not share your setup codes, account verification codes, persistent credential files, or TLS private keys.

## Support

For questions or problems, visit the [Roborock Control GitHub repository](https://github.com/lovintexas/RoboRock). Include your plugin version, eisy firmware version, vacuum model, and a description of the problem. Remove any credentials or private identifiers from diagnostic logs before sharing them.

Roborock Control is an independent IoX integration using the open-source `python-roborock` library. It is not an official Roborock product.
