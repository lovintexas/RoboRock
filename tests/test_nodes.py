import sys
import types
import copy
import logging
import unittest

class MockNode:
    def __init__(self,poly,primary,address,name):
        self.poly=poly;self.address=address;self.name=name
        self.drivers=copy.deepcopy(type(self).drivers)
    def setDriver(self,key,val,report=True,force=False,uom=None):
        d=next(d for d in self.drivers if d["driver"]==key)
        d["value"]=val
        if uom is not None:d["uom"]=uom
    def getDriver(self,key):
        return next(d["value"] for d in self.drivers if d["driver"]==key)
    def updateDrivers(self,drivers):self.drivers=copy.deepcopy(drivers)
    def reportDrivers(self):pass
mock=types.ModuleType("udi_interface");mock.Node=MockNode;mock.LOGGER=logging.getLogger("test")
sys.modules.setdefault("udi_interface",mock)
from nodes import NodePublisher,CLASSES,Controller,record_values
from test_runtime import DUID,status
from core import status_values,address,ENUM_LABELS,UNKNOWN_CODE,UNKNOWN_LABEL
from pathlib import Path
from xml.etree import ElementTree as ET

class Poly:
    def __init__(self):self.nodes={}
    def addNode(self,node,**kw):self.nodes[node.address]=node

class RuntimeMock:
    def __init__(self):self.calls=[]
    def submit(self,*args,**kwargs):self.calls.append((args,kwargs))
    def request_refresh(self):pass

class NodesTests(unittest.TestCase):
    def test_validity_and_command_dispatch(self):
        poly=Poly();rt=RuntimeMock();pub=NodePublisher(poly,rt)
        a=address("v",DUID)
        records={a:{"kind":"vacuum","device_id":DUID,"name":"Vacuum","valid":True,
                    "data":{**status_values(status()),"local":True}}}
        pub.publish(records,True)
        n=poly.nodes[a]
        self.assertEqual(n.getDriver("GV2"),50)
        self.assertEqual(n.getDriver("GV1"),1)
        n.start_clean()
        self.assertEqual(rt.calls[0][0],("command",{"address":a,"action":"start"}))
        records[a]["valid"]=False
        pub.publish(records,True)
        self.assertEqual(n.getDriver("GV2"),50)
        self.assertEqual(n.getDriver("GV1"),0)
        n.updateDrivers([{"driver":"ST","value":0,"uom":25}])
        self.assertEqual(n.getDriver("ST"),5)
        self.assertEqual(n.getDriver("GV1"),0)
    def test_profiles_match_node_classes(self):
        base=Path(__file__).resolve().parents[1]/"profile"
        defs=ET.parse(base/"nodedef/nodedefs.xml").getroot()
        editors={e.attrib["id"]:e.find("range") for e in ET.parse(base/"editor/editors.xml").getroot()}
        for cls in [Controller,*CLASSES.values()]:
            n=defs.find(f"./nodeDef[@id='{cls.id}']")
            self.assertIsNotNone(n)
            expected={s.attrib["id"]:int(editors[s.attrib["editor"]].attrib["uom"]) for s in n.findall("./sts/st")}
            self.assertEqual(expected,{d["driver"]:d["uom"] for d in cls.drivers})
            self.assertEqual({x.attrib["id"] for x in n.findall("./cmds/accepts/cmd")},set(cls.commands))

    def test_explicit_node_icons(self):
        nls=(Path(__file__).resolve().parents[1]/"profile/nls/en_us.txt").read_text()
        self.assertIn("ND-roborockvac-ICON = MotionSensor",nls)
        self.assertIn("ND-roborockctrl-ICON = GenericCtl",nls)
        for name in ("roborockdock","roborockmaint","roborockroom"):
            self.assertEqual(nls.count("ND-"+name+"-ICON = "),1)

    def test_named_profiles_are_complete_and_match_runtime(self):
        base=Path(__file__).resolve().parents[1]/"profile"
        editors={e.attrib["id"]:e.find("range") for e in ET.parse(base/"editor/editors.xml").getroot()}
        nls=dict(line.split(" = ",1) for line in (base/"nls/en_us.txt").read_text().splitlines() if " = " in line)
        for name,labels in ENUM_LABELS.items():
            expected={**labels,UNKNOWN_CODE:UNKNOWN_LABEL}
            self.assertEqual(set(map(int,editors[name].get("subset").split(","))),set(expected))
            self.assertEqual(editors[name].get("uom"),"25")
            for code,label in expected.items():
                self.assertEqual(nls[f"{name}-{code}"],label)

    def test_named_status_publication_and_legacy_uom_upgrade(self):
        poly=Poly();pub=NodePublisher(poly,RuntimeMock())
        a=address("v",DUID);b=address("d",DUID)
        s=status()
        records={a:{"kind":"vacuum","device_id":DUID,"name":"Vacuum","valid":True,
                    "data":{**status_values(s),"local":True}},
                 b:{"kind":"dock","device_id":DUID,"name":"Dock","valid":True,"data":status_values(s)}}
        pub.publish(records,True)
        vac=poly.nodes[a];dock=poly.nodes[b]
        self.assertEqual(vac.getDriver("GV6"),0)
        self.assertEqual([dock.getDriver(k) for k in ("GV1","GV2","GV3")],[38,0,0])
        # Simulate the manager's old profile driver echo after upgrade.
        dock.updateDrivers([{"driver":"ST","value":1,"uom":2},
                            *[{"driver":k,"value":-1,"uom":56} for k in ("GV1","GV2","GV3")]])
        self.assertEqual([d["uom"] for d in dock.drivers if d["driver"]!="ST"],[25,25,25])
        self.assertEqual(dock.getDriver("GV1"),38)
        s.dock_error_status=999;s.dry_status=None;s.wash_status=514;s.state=23;s.error_code=999
        records[a]["data"]={**status_values(s),"local":True}
        records[b]["data"]=status_values(s)
        pub.publish(records,True)
        self.assertEqual(vac.getDriver("GV6"),UNKNOWN_CODE)
        self.assertEqual([dock.getDriver(k) for k in ("GV1","GV2","GV3")],[UNKNOWN_CODE,UNKNOWN_CODE,1])
        records[b]["valid"]=False
        pub.publish(records,True)
        self.assertEqual(dock.getDriver("ST"),0)
        self.assertEqual(dock.getDriver("GV3"),1)

    def test_unknown_dock_values_never_become_no_error(self):
        s=status()
        s.dock_error_status=None;s.dry_status=99;s.wash_status=99
        result=record_values({"kind":"dock","valid":True,"data":status_values(s)})
        self.assertEqual([result[k] for k in ("GV1","GV2","GV3")],[UNKNOWN_CODE]*3)
