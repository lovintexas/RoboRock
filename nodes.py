"""IoX nodes; retained values are explicitly marked invalid during outages."""
import re
import time
import udi_interface
from core import UNKNOWN_CODE, ROBOT_ERRORS, DOCK_ERRORS, DRYING_STATES, WASHING_STATES, enum_index

def driver(key,uom,value=0):
    return {"driver":key,"value":value,"uom":uom}

class ManagedNode(udi_interface.Node):
    def __init__(self, poly, address, name, runtime):
        self.authoritative={}
        super().__init__(poly,"controller",address,name)
        self.runtime=runtime
        self.hint=[0,0,0,0]

    def updateDrivers(self,drivers):
        super().updateDrivers(drivers)
        current={d["driver"]:d for d in self.drivers}
        for default in type(self).drivers:
            if default["driver"] not in current:
                new=dict(default)
                self.drivers.append(new)
                current[new["driver"]]=new
            # An existing node may still have the old numeric UOM in the
            # manager database after a profile upgrade. Use the new profile.
            d=current[default["driver"]]
            if d.get("uom") != default["uom"]:
                d.update(uom=default["uom"],value=default["value"])
        for key,value in self.authoritative.items():
            current[key]["value"]=value

    def values(self,values,force=False):
        uoms={d["driver"]:d["uom"] for d in type(self).drivers}
        for key,value in values.items():
            self.authoritative[key]=value
            self.setDriver(key,value,uom=uoms[key],force=force)

    def query(self,command=None):
        self.runtime.request_refresh()
        self.reportDrivers()

    def send(self,action):
        try:
            self.runtime.submit("command",{"address":self.address,"action":action},wait=False)
        except Exception:
            udi_interface.LOGGER.warning("Roborock command not dispatched; worker unavailable.")

class Controller(ManagedNode):
    id="roborockctrl"
    drivers=[driver("ST",25),driver("GV1",2),driver("GV2",56),driver("GV3",56)]
    commands={"QUERY":ManagedNode.query,"REFRESH":ManagedNode.query}

class Vacuum(ManagedNode):
    id="roborockvac"
    drivers=[driver("ST",25),driver("GV1",2),driver("GV2",51,-1),driver("GV3",51,-1),
             driver("GV4",56,-1),driver("GV5",56,-1),driver("GV6",25,UNKNOWN_CODE),driver("GV7",2)]
    def start_clean(self,command=None): self.send("start")
    def pause(self,command=None): self.send("pause")
    def stop_clean(self,command=None): self.send("stop")
    def dock(self,command=None): self.send("dock")
    commands={"QUERY":ManagedNode.query,"START":start_clean,"PAUSE":pause,"STOP":stop_clean,"DOCK":dock}

class Dock(ManagedNode):
    id="roborockdock"
    drivers=[driver("ST",2),driver("GV1",25,UNKNOWN_CODE),driver("GV2",25,UNKNOWN_CODE),driver("GV3",25,UNKNOWN_CODE)]
    commands={"QUERY":ManagedNode.query}

class Maintenance(ManagedNode):
    id="roborockmaint"
    drivers=[driver("ST",2),driver("GV1",56,-1),driver("GV2",56,-1),driver("GV3",56,-1),
             driver("GV4",56,-1),driver("GV5",56,-1)]
    commands={"QUERY":ManagedNode.query}

class Room(ManagedNode):
    id="roborockroom"
    drivers=[driver("ST",2)]
    def clean(self,command=None): self.send("clean")
    commands={"QUERY":ManagedNode.query,"CLEAN":clean}

CLASSES={"vacuum":Vacuum,"dock":Dock,"maintenance":Maintenance,"room":Room}
def safe_name(name):
    return re.sub(r"[^A-Za-z0-9 _.()-]","",name).strip()[:64] or "Roborock"

def record_values(r):
    valid=int(r["valid"])
    d=r["data"]
    kind=r["kind"]
    if kind=="vacuum":
        if not valid:
            return {"GV1":0}
        return {"ST":d["state"],"GV2":d["battery"],"GV3":d["progress"],"GV4":d["minutes"],
                "GV5":d["area"],"GV6":enum_index(d["error"],ROBOT_ERRORS),"GV7":int(d["local"]),"GV1":1}
    out={}
    if valid and kind=="dock":
        out.update(GV1=enum_index(d["dock_error"],DOCK_ERRORS),
                   GV2=enum_index(d["drying"],DRYING_STATES),
                   GV3=enum_index(d["washing_state"],WASHING_STATES))
    if valid and kind=="maintenance":
        out.update(GV1=d["main_brush"],GV2=d["side_brush"],GV3=d["filter"],
                   GV4=d["sensors"],GV5=d["dust_collections"])
    out["ST"]=valid
    return out

class NodePublisher:
    def __init__(self,poly,runtime):
        self.poly=poly
        self.runtime=runtime
        self.controller=Controller(poly,"controller","Roborock Control",runtime)
        poly.addNode(self.controller,conn_status="ST")
        self.nodes={}
        self.last_force=0

    def publish(self,records,authorized):
        if hasattr(self.poly,"isConnected") and not self.poly.isConnected():
            raise RuntimeError("Plugin interface disconnected")
        now=time.monotonic()
        force=now-self.last_force>=60
        for addr,r in records.items():
            new=addr not in self.nodes
            name=safe_name(r["name"])
            if r["kind"]=="room":
                from core import address
                vacuum=records.get(address("v",r["device_id"]),{})
                prefix=safe_name(vacuum.get("name","Roborock"))[:30]
                name=safe_name(prefix+" - "+r["name"])
            if new:
                node=CLASSES[r["kind"]](self.poly,addr,name,self.runtime)
                valid_key="GV1" if r["kind"]=="vacuum" else "ST"
                node.authoritative[valid_key]=0
                node.setDriver(valid_key,0,report=False)
                self.poly.addNode(node,rename=True)
                self.nodes[addr]=node
            node=self.nodes[addr]
            # Do not delete or repurpose old nodes: existing IoX programs may use them.
            node.values(record_values(r),force=force or new)
        vac=[r for r in records.values() if r["kind"]=="vacuum"]
        self.controller.values({"GV1":int(authorized),"GV2":len(vac),
                                "GV3":sum(r["valid"] for r in vac)},force=force)
        if force:
            self.last_force=now
