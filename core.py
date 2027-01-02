"""Persistence, validation and stable identities; no device or SDK dependencies."""
import hashlib
import json
import os
import logging
import subprocess
import sys
import tempfile
from pathlib import Path

VERSION = "0.1.4"
ACTIONS = {"start": "app_start", "pause": "app_pause", "stop": "app_stop", "dock": "app_charge"}
STATES = {0:"Unknown",1:"Starting",2:"Charger disconnected",3:"Idle",4:"Remote control",5:"Cleaning",
          6:"Returning home",7:"Manual mode",8:"Charging",9:"Charging problem",10:"Paused",
          11:"Spot cleaning",12:"Error",13:"Shutting down",14:"Updating",15:"Docking",
          16:"Going to target",17:"Zone cleaning",18:"Room cleaning",22:"Emptying dustbin",
          23:"Washing mop",25:"Washing mop",26:"Returning to wash mop",28:"In call",29:"Mapping",
          30:"Egg attack",32:"Patrol",33:"Attaching mop",34:"Detaching mop",37:"Dancing",
          38:"Sorting items",39:"Remote pickup",41:"Retracting arm",100:"Charging complete",
          101:"Offline",103:"Locked",202:"Air drying stopping",6301:"Mopping",6302:"Vacuuming",
          6303:"Mopping",6304:"Room mopping",6305:"Room vacuuming",6306:"Room mopping",
          6307:"Zone mopping",6308:"Zone vacuuming",6309:"Zone mopping",6310:"Returning to wash mop"}
# V1 error definitions from python-roborock 7.41.0; wording is simplified
# for the IoX status selector. Unknown is a distinct, nonzero index.
UNKNOWN_CODE = 255
UNKNOWN_LABEL = "Unknown / not reported"
ROBOT_ERRORS = {
    0:"No error",1:"LiDAR blocked",2:"Bumper stuck",3:"Wheels suspended",
    4:"Cliff sensor error",5:"Main brush jammed",6:"Side brush jammed",7:"Wheels jammed",
    8:"Robot trapped",9:"Dustbin missing",10:"Filter wet or blocked",11:"Magnetic field detected",
    12:"Low battery",13:"Charging error",14:"Battery error",15:"Wall sensor dirty",
    16:"Robot tilted",17:"Side brush error",18:"Fan error",19:"Dock power disconnected",
    20:"Optical flow sensor dirty",21:"Vertical bumper pressed",22:"Dock locator error",
    23:"Failed to return to dock",24:"No-go zone detected",25:"Camera error",
    26:"Wall sensor error",27:"VibraRise jammed",28:"Robot on carpet",29:"Filter blocked",
    30:"Invisible wall detected",31:"Cannot cross carpet",32:"Internal error",
    34:"Check auto-empty dock",35:"Auto-empty dock voltage error",36:"Wash roller may be jammed",
    37:"Wash roller not lowered",38:"Check clean water tank",39:"Check dirty water tank",
    40:"Reinstall water filter",41:"Clean water tank empty",42:"Check water filter installation",
    43:"Positioning button error",44:"Clean dock water filter",45:"Wash roller may be jammed (45)",
    48:"Water supply error",49:"Water drainage error",51:"Temperature protection",
    52:"Cleaning carousel error",53:"Cleaning carousel full",54:"Water carriage error",
    55:"Check cleaning carousel",56:"Audio error",
}
DOCK_ERRORS = {0:"No error",32:"Dustbin or filter missing",33:"Dock fan error",34:"Duct blockage",
               35:"Dock voltage error",38:"Clean water tank empty",39:"Dirty water tank full",
               42:"Maintenance brush jammed",44:"Dirty tank latch open / water filter blocked",
               46:"Dustbin missing",53:"Cleaning tank full or blocked"}
DRYING_STATES = {0:"Not drying",1:"Drying"}
# These are normalized plugin states, NOT the undocumented raw wash_status
# field. Confirm actual washing/returning from the V1 operating state.
WASHING_STATES = {0:"Not washing",1:"Washing mop",2:"Returning to wash mop"}
ENUM_LABELS = {"roboterror":ROBOT_ERRORS,"dockerror":DOCK_ERRORS,
               "drying":DRYING_STATES,"washing":WASHING_STATES}


def enum_index(value, labels):
    return value if value in labels else UNKNOWN_CODE


def enum_name(value, labels):
    return labels.get(value, UNKNOWN_LABEL)


def wash_state(state, raw):
    if state in (23,25):
        return 1
    if state in (26,6310):
        return 2
    # Zero is the observed inactive code. Other raw values may be bitfields;
    # do not invent meanings or report normal for an unsupported code.
    return 0 if raw == 0 and state in STATES and state not in (0,101) else -1


class UserError(ValueError):
    """Only messages deliberately safe to present to the user."""


def backup_access(path, directory=False):
    """Permit eisy system backups without making files public."""
    if not sys.platform.startswith("freebsd"):
        return
    permissions = "rx" if directory else "r"
    try:
        subprocess.run(
            ["/bin/setfacl", "-m",
             f"u:eisyui:{permissions}:allow", str(path)],
            check=True, capture_output=True, timeout=5
        )
    except (OSError, subprocess.SubprocessError):
        logging.getLogger(__name__).warning(
            "Unable to grant backup access")


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    backup_access(path.parent, directory=True)
    fd, name = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        backup_access(name)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def read_json(path, default):
    try:
        with Path(path).open(encoding="utf-8") as f:
            value = json.load(f)
        backup_access(Path(path).parent, directory=True)
        backup_access(path)
        return value
    except FileNotFoundError:
        return default


def address(prefix, *parts):
    return prefix + hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()[:13]


def integer(value, lo=0, hi=2147483647):
    return int(value) if isinstance(value, int) and not isinstance(value, bool) and lo <= value <= hi else -1


def scaled(value, divisor):
    v = integer(value, 0, 10**15)
    return round(v/divisor, 2) if v >= 0 else -1


def status_values(s):
    state = integer(s.state)
    battery = integer(s.battery, 0, 100)
    error = integer(s.error_code)
    if state < 0 or battery < 0:
        raise UserError("Incomplete vacuum status")
    dock = integer(s.dock_error_status)
    dry = integer(s.dry_status)
    wash = integer(s.wash_status)
    washing = wash_state(state, wash)
    return {"state":state if state in STATES else 0, "state_name":STATES.get(state,"Unknown"),
            "battery":battery, "progress":integer(s.clean_percent,0,100),
            "minutes":scaled(s.clean_time,60), "area":scaled(s.clean_area,1e6),
            "error":error, "error_name":enum_name(error,ROBOT_ERRORS),
            "dock_error":dock, "dock_error_name":enum_name(dock,DOCK_ERRORS),
            "drying":dry, "drying_name":enum_name(dry,DRYING_STATES),
            "washing":wash, "washing_state":washing, "washing_name":enum_name(washing,WASHING_STATES),
            "map":integer(s.current_map,0,62)}


def room_records(rooms, map_id, device_id):
    if map_id < 0 or rooms is None:
        return {}
    result = {}
    for r in rooms:
        segment = integer(r.segment_id,1,255)
        iot = str(r.iot_id or "")
        if segment < 0 or not iot or iot == "0":
            continue
        addr = address("r",device_id,map_id,segment,iot)
        result[addr] = {"kind":"room","device_id":device_id,"map":map_id,
                        "segment":segment,"iot_id":iot,"name":str(r.raw_name or f"Room {segment}")[:100]}
    return result


def consumable_values(c):
    return {"main_brush":scaled(c.main_brush_work_time,3600),
            "side_brush":scaled(c.side_brush_work_time,3600),
            "filter":scaled(c.filter_work_time,3600),
            "sensors":scaled(c.sensor_dirty_time,3600),
            "dust_collections":integer(c.dust_collection_work_times)}
