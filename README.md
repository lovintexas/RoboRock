# Roborock Control — 0.1.1 development preview

An IoX plugin for Roborock vacuums using python-roborock 7.41.0. This initial build
supports the library's V1 vacuum protocol, including the QX Revo Ultra 2 tested
with the standalone CLI and the installed 0.1.0 plugin on eisy. Other models
and the new restart/discovery flow have not yet been live tested. A01 and B01 devices are not supported in this build.

## Setup

1. Install the plugin and start it. No IoX API Access permission is required.
2. On the plugin Overview, click the HTTPS dashboard link (port 8781).
   Create the local web password using the one-time setup code in the same
   notice. The code is valid for 15 minutes; restart for a fresh code.
   The code and setup notice disappear once the password is created.
   Configuration Help retains the dashboard link.
3. Sign in as `admin` with your new web password.
4. In Account & settings, enter the Roborock account email and request
   a verification code. Enter the email code in the dashboard, not the
   plugin Configuration parameters or terminal. This is separate from the
   plugin web password and one-time setup code.
5. After verification, click Restart plugin in Account & settings (or
   Restart on the plugin Overview). Your account authorization and web password
   persist; sign in again if prompted. Discovery starts automatically, shows
   progress and retries initially empty results twice. Refresh now checks
   status. Discover devices reconnects and reloads the account's device list.
6. Test Start / Resume, Pause, Return to Dock, Stop Cleaning, and one room
   from IoX when the vacuum is in a suitable location.

HTTPS uses a local self-signed certificate if no TLS files are present.
Access the dashboard only from a trusted local network; don't forward its port
to the internet. If a browser shows a certificate warning, verify the device
address and certificate before proceeding. If automatic IP selection picks an
unreachable address, use your plugin manager's device address on HTTPS port
8781. If needed, recover the web password by running
`python3.12 roborock_web.py set-password` as the installed plugin owner.

## Network and authorization

The tested V1 vacuum connected locally using TCP port 58867 from eisy on a
separate IoT VLAN. Permit only the necessary traffic from eisy to the vacuum
and established return traffic. Keep the IoT VLAN isolated otherwise.
The library prefers local communication when available and can use Roborock
cloud MQTT. Cloud access is needed for account authentication/discovery and
may be needed for other functions; this is not an offline-only integration.
The local indicator means the local channel is connected, not that every
individual command necessarily used it. The plugin maintains one native
async device manager instead of invoking the CLI for each poll.

The account session is saved under the plugin's private persist directory and
never returned to the dashboard or put in plugin notices. The web password is
hashed and salted; API calls use secure sessions and CSRF checks. Keep the
persist directory private. Reauthorization is done through the dashboard.
The upstream library's internal logs are suppressed because they can include
account data. Plugin logs report operation categories and error types.

## IoX nodes

| Node | Status / controls |
|---|---|
| Controller | Plugin connection, account authorized, known vacuum count, responding vacuum count; Refresh |
| Vacuum | Operating state, Data Valid, battery %, cleaning progress %, cleaning time (minutes), cleaned area (m²), robot error code, local connection; Start/Resume, Pause, Stop Cleaning, Return to Dock |
| Dock | Data Valid, dock error code, drying and wash status codes |
| Maintenance | Data Valid, main brush, side brush, filter and sensors usage (hours), dust collection count |
| Room | Room Available; Clean Room (one pass, current robot cleaning settings) |

Status polling defaults to 30 seconds; room and consumable refreshes occur
every five minutes, and room discovery repeats if the current map changes.
A command requests a fresh status update. Offline or incomplete responses
invalidate relevant data; prior valid values are retained instead of falsely
reporting idle or zero battery. Unknown numeric values are -1. Check Data
Valid and Room Available in IoX programs. The robot's operating state is the
confirmed response, not an optimistic change after a command.

Node addresses are derived from stable identifiers. Room addresses include
device, active map, segment and room identifier. The plugin rechecks current
map and room mapping immediately before a room command. It does not switch
maps or guess a room from a segment alone. There is still a small unavoidable
race if another client changes the map at the same instant. Old nodes are
retained and marked unavailable rather than automatically removed, to protect
IoX program references. No automatic cleaning or commands are issued during
startup or discovery.

Maintenance values show reported usage rather than assumed service-life
percentages. Dock error 38 means clean water tank empty; error 0 means no error.
Drying and wash values are raw device-specific codes. The separate dock-summary
CLI command failed in the tested library, so this plugin uses the normal
status response. Commands are accepted only on valid nodes; a timeout may mean
the vacuum acted without returning a confirmation. Check status before retrying.

## Development and testing

The CLI on eisy confirmed account login, local channel, status, consumables,
room discovery, app_start, app_pause, app_charge and app_segment_clean on the
QX Revo Ultra 2. app_stop appears in the same installed library but has not
yet been live-tested. The plugin wrapper uses the exact APIs inspected from
the uploaded v7.41.0 library source. Offline tests use simulated responses
and SDK objects; actual cloud authorization, driver display and plugin
installation must be validated on eisy.

Run `python3.12 -m unittest discover -s tests -v` from the source directory.
The plugin manager installs the pinned library from requirements.txt.
Do not add persist, logs, account tokens, local keys or TLS keys to Git.

## Changelog

- 0.1.1: Added authenticated manager restart button and post-verification instructions, automatic retries for empty discovery, accurate discovery status, and node icons (vacuum matches the installed Roomba icon).
- 0.1.0: Initial V1 vacuum, dock, maintenance and room nodes, secure HTTPS setup and Roborock email authorization.
