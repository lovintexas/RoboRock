"""Persistence, validation and stable identities; no device or SDK dependencies."""
import hashlib
import json
import os
import tempfile
from pathlib import Path

VERSION = "0.1.0"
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
DOCK_ERRORS = {0:"No error",32:"Dustbin or filter missing",33:"Dock fan error",34:"Duct blockage",
               35:"Dock voltage error",38:"Clean water tank empty",39:"Dirty water tank full",
               42:"Maintenance brush jammed",44:"Dirty tank latch open / water filter blocked",
               46:"Dustbin missing",53:"Cleaning tank full or blocked"}
class UserError(ValueError):
    """Only messages deliberately safe to present to the user."""


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(prefix=".tmp-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def read_json(path, default):
    try:
        with Path(path).open(encoding="utf-8") as f:
            return json.load(f)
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
    return {"state":state if state in STATES else 0, "state_name":STATES.get(state,"Unknown"),
            "battery":battery, "progress":integer(s.clean_percent,0,100),
            "minutes":scaled(s.clean_time,60), "area":scaled(s.clean_area,1e6),
            "error":error, "error_name":str(s.error_code_name or "Unknown") if error >= 0 else "Unknown",
            "dock_error":dock, "dock_error_name":DOCK_ERRORS.get(dock,"Unknown"),
            "drying":integer(s.dry_status), "washing":integer(s.wash_status),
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
