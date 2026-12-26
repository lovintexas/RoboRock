import asyncio
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from core import UserError, address, status_values, room_records, consumable_values, UNKNOWN_LABEL
from runtime import Runtime
from native import Native

DUID="simulated-vacuum"
ROOM="simulated-room"
def status(map_id=0):
    return SimpleNamespace(state=5,battery=50,clean_percent=35,clean_time=5479,clean_area=96600000,
             error_code=0,error_code_name="none",dock_error_status=38,dry_status=0,wash_status=0,current_map=map_id)
def rooms(map_id=0,iot=ROOM):
    return room_records([SimpleNamespace(segment_id=3,iot_id=iot,raw_name="Corridor")],map_id,DUID)
def maintenance():
    return SimpleNamespace(main_brush_work_time=9661,side_brush_work_time=17038,filter_work_time=9661,
                           sensor_dirty_time=17038,dust_collection_work_times=2)
class FakeNative:
    def __init__(self):
        self.devices={}
        self.map=0
        self.iot=ROOM
        self.sent=[]
        self.fail=False
        self.fail_rooms=False
        self.fail_maintenance=False
        self.email=None
        self.empty_discoveries=0
        self.connect_calls=0
    async def request_code(self,email): self.email=email
    async def verify(self,code):
        if code!="123456":raise ValueError("remote response includes sensitive data")
        return {"token":"private-account-token"}
    async def connect(self,account,unauthorized):
        self.connect_calls+=1
        self.devices={} if self.connect_calls<=self.empty_discoveries else {DUID:SimpleNamespace(name="Simulated Roborock")}
        self.unauthorized=unauthorized
        return self.devices
    async def close(self): self.devices={}
    async def status(self,duid):
        if self.fail:raise ConnectionError("private payload")
        return {**status_values(status(self.map)),"local":True}
    async def rooms(self,duid,map_id):
        if self.fail_rooms:raise ConnectionError
        return rooms(map_id,self.iot)
    async def consumables(self,duid):
        if self.fail_maintenance:raise ConnectionError
        return consumable_values(maintenance())
    async def send(self,duid,command,params=None):self.sent.append((duid,command,params))

class CoreTests(unittest.TestCase):
    def test_status_units_and_dock_error(self):
        d=status_values(status())
        self.assertEqual(d["state_name"],"Cleaning")
        self.assertEqual(d["area"],96.6)
        self.assertEqual(d["minutes"],91.32)
        self.assertEqual(d["dock_error_name"],"Clean water tank empty")
        self.assertEqual(d["map"],0)
    def test_unknown_values_not_false_zero(self):
        s=status()
        s.clean_percent=None;s.clean_time=None;s.dock_error_status=None;s.current_map=None
        d=status_values(s)
        self.assertEqual((d["progress"],d["minutes"],d["dock_error"],d["map"]),(-1,-1,-1,-1))
        s.battery=None
        with self.assertRaises(UserError):status_values(s)
    def test_named_errors_and_drying(self):
        s=status()
        s.error_code=5;s.dry_status=1
        d=status_values(s)
        self.assertEqual(d["error_name"],"Main brush jammed")
        self.assertEqual(d["dock_error_name"],"Clean water tank empty")
        self.assertEqual(d["drying_name"],"Drying")
        s.error_code=999;s.dock_error_status=None;s.dry_status=17
        d=status_values(s)
        self.assertEqual([d[k] for k in ("error_name","dock_error_name","drying_name")],[UNKNOWN_LABEL]*3)
        self.assertEqual(d["drying"],17)
    def test_washing_uses_operating_state_and_preserves_raw_code(self):
        s=status()
        for state,raw,name,index in [(8,0,"Not washing",0),(23,514,"Washing mop",1),
            (25,0,"Washing mop",1),(26,0,"Returning to wash mop",2),
            (6310,None,"Returning to wash mop",2),(8,514,UNKNOWN_LABEL,-1),
            (8,None,UNKNOWN_LABEL,-1),(999,0,UNKNOWN_LABEL,-1)]:
            s.state=state;s.wash_status=raw
            d=status_values(s)
            self.assertEqual((d["washing_name"],d["washing_state"]),(name,index))
            self.assertEqual(d["washing"],raw if raw is not None else -1)
    def test_room_ids_map_and_identity_scoped(self):
        self.assertNotEqual(set(rooms(0)),set(rooms(1)))
        self.assertNotEqual(set(rooms(0)),set(rooms(0,"other")))
        self.assertEqual(rooms(-1),{})
    def test_consumables_hours(self):
        self.assertEqual(consumable_values(maintenance())["main_brush"],2.68)

class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.rt=Runtime(self.tmp.name,FakeNative())
        self.n=self.rt.native
        self.vac=address("v",DUID)
        self.room=next(iter(rooms()))
    async def login(self):
        await self.rt._operation("request_code",{"email":"test@example.com"})
        await self.rt._operation("verify",{"code":"123456"})
        await self.rt.poll_once()
    async def test_account_login_persistence_and_secret_removal(self):
        await self.login()
        self.assertTrue(self.rt.status()["authorized"])
        self.assertFalse(self.rt.status()["auth_required"])
        self.assertTrue(self.rt.records[self.vac]["valid"])
        self.assertTrue(self.rt.records[self.room]["valid"])
        path=Path(self.tmp.name)/"roborock_account.json"
        self.assertEqual(os.stat(path).st_mode & 0o777,0o600)
        self.assertIn("private-account-token",path.read_text())
        snapshot=json.dumps(self.rt.status())
        for secret in ("private-account-token","test@example.com",DUID,ROOM):
            self.assertNotIn(secret,snapshot)
        restored=Runtime(self.tmp.name,FakeNative())
        self.assertIn(self.room,restored.records)
        self.assertFalse(restored.records[self.room]["valid"])
        await restored.poll_once()
        self.assertTrue(restored.records[self.room]["valid"])
    async def test_discovery_retries_empty_then_recovers(self):
        self.n.empty_discoveries=1
        await self.rt._operation("request_code",{"email":"test@example.com"})
        await self.rt._operation("verify",{"code":"123456"})
        self.assertEqual(self.rt.status()["discovery"],"discovering")
        self.assertEqual(self.rt.status()["discovered_count"],0)
        await self.rt.poll_once()
        self.assertEqual(self.rt.status()["discovery"],"retrying")
        self.assertNotIn(self.vac,self.rt.records)
        await self.rt.poll_once()
        self.assertEqual(self.n.connect_calls,1)
        self.rt._next_connect=0
        await self.rt.poll_once()
        self.assertEqual(self.rt.status()["discovery"],"complete")
        self.assertEqual(self.rt.status()["discovered_count"],1)
        self.assertTrue(self.rt.records[self.vac]["valid"])
    async def test_empty_discovery_finishes_and_manual_discovery_restarts(self):
        self.n.empty_discoveries=10
        await self.login()
        for _ in range(2):
            self.rt._next_connect=0
            await self.rt.poll_once()
        self.assertEqual(self.rt.status()["discovery"],"empty")
        self.assertEqual(self.rt.status()["discovered_count"],0)
        await self.rt.poll_once()
        self.assertEqual(self.n.connect_calls,3)
        self.n.empty_discoveries=0
        await self.rt._operation("discover",{})
        self.assertEqual(self.rt.status()["discovery"],"discovering")
        await self.rt.poll_once()
        self.assertEqual(self.rt.status()["discovery"],"complete")
        self.assertEqual(self.rt.status()["discovered_count"],1)
    async def test_manual_discover_requires_authorization(self):
        with self.assertRaisesRegex(UserError,"Authorize"):
            await self.rt._operation("discover",{})
    async def test_code_rate_limit_and_only_verified_persisted(self):
        await self.rt._operation("request_code",{"email":"test@example.com"})
        with self.assertRaisesRegex(UserError,"one minute"):
            await self.rt._operation("request_code",{"email":"test@example.com"})
        with self.assertRaisesRegex(UserError,"Authorization failed"):
            await self._bad_verify()
        self.assertFalse(self.rt.account_path.exists())
    async def _bad_verify(self):
        self.rt._op_lock=asyncio.Lock()
        await self.rt._serialized("verify",{"code":"000000"},1)
    async def test_expired_code(self):
        await self.rt._operation("request_code",{"email":"test@example.com"})
        self.rt._login_until=0
        with self.assertRaisesRegex(UserError,"Request a new"):
            await self.rt._operation("verify",{"code":"123456"})
    async def test_offline_status_retains_values_invalidates_all(self):
        await self.login()
        before=self.rt.records[self.vac]["data"].copy()
        self.n.fail=True
        await self.rt.poll_once()
        self.assertEqual(before,self.rt.records[self.vac]["data"])
        self.assertTrue(all(not x["valid"] for x in self.rt.records.values()))
        with self.assertRaises(UserError):
            await self.rt._command({"address":self.vac,"action":"start"})
        self.assertEqual(self.n.sent,[])
    async def test_partial_dock_response_publishes_unknown_instead_of_old_error(self):
        await self.login()
        s=status()
        s.dock_error_status=None
        async def partial(_):return {**status_values(s),"local":True}
        self.n.status=partial
        await self.rt.poll_once()
        dock=self.rt.records[address("d",DUID)]
        self.assertTrue(dock["valid"])
        self.assertEqual(dock["data"]["dock_error_name"],UNKNOWN_LABEL)
        s.dry_status=None;s.wash_status=None
        await self.rt.poll_once()
        self.assertFalse(self.rt.records[address("d",DUID)]["valid"])
    async def test_dock_and_room_failure_independence(self):
        self.n.fail_rooms=True;self.n.fail_maintenance=True
        await self.login()
        self.assertTrue(self.rt.records[self.vac]["valid"])
        self.assertTrue(self.rt.records[address("d",DUID)]["valid"])
        self.assertFalse(self.rt.records[address("m",DUID)]["valid"])
        self.assertNotIn(self.room,self.rt.records)
    async def test_commands_and_room_mapping_validation(self):
        await self.login()
        for act,cmd in (("start","app_start"),("pause","app_pause"),("stop","app_stop"),("dock","app_charge")):
            await self.rt._command({"address":self.vac,"action":act})
            self.assertEqual(self.n.sent[-1],(DUID,cmd,None))
        await self.rt._command({"address":self.room,"action":"clean"})
        self.assertEqual(self.n.sent[-1],(DUID,"app_segment_clean",[{"segments":[3],"repeat":1}]))
        self.n.map=1
        with self.assertRaisesRegex(UserError,"active map"):
            await self.rt._command({"address":self.room,"action":"clean"})
        self.assertEqual(len(self.n.sent),5)
        self.assertFalse(self.rt.records[self.room]["valid"])
        await self.rt.poll_once()
        self.assertTrue(self.rt.records[next(iter(rooms(1)))]["valid"])
        self.assertIn(self.room,self.rt.records)
        self.assertFalse(self.rt.records[self.room]["valid"])
    async def test_room_reassignment_same_segment_rejected(self):
        await self.login()
        self.n.iot="new-room"
        with self.assertRaisesRegex(UserError,"mapping changed"):
            await self.rt._command({"address":self.room,"action":"clean"})
        self.assertEqual(self.n.sent,[])
    async def test_no_arbitrary_commands(self):
        await self.login()
        with self.assertRaises(UserError):
            await self.rt._command({"address":self.vac,"action":"app_segment_clean"})
        self.assertEqual(self.n.sent,[])
    async def test_authorization_failure_invalidates(self):
        await self.login()
        self.n.unauthorized()
        self.assertTrue(self.rt.status()["auth_required"])
        self.assertTrue(all(not r["valid"] for r in self.rt.records.values()))
        with self.assertRaises(UserError):
            await self.rt._command({"address":self.vac,"action":"start"})

class NativeTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_uses_live_traits(self):
        class Trait:
            def __init__(self,fields):self.__dict__.update(vars(fields));self.refreshes=0
            async def refresh(self):self.refreshes+=1
        class Properties:
            def __init__(self):
                self.status=Trait(status())
                self.rooms=Trait(SimpleNamespace(rooms=[SimpleNamespace(segment_id=3,iot_id=ROOM,raw_name="Corridor")]))
                self.consumables=Trait(maintenance())
                self.command=self
                self.result=["ok"]
            async def start(self):pass
            async def send(self,cmd,params):return self.result
        p=Properties()
        n=Native();n.devices={DUID:SimpleNamespace(v1_properties=p,is_local_connected=True)}
        self.assertEqual((await n.status(DUID))["battery"],50)
        self.assertEqual(set(await n.rooms(DUID,0)),set(rooms()))
        self.assertEqual((await n.consumables(DUID))["dust_collections"],2)
        self.assertEqual(p.status.refreshes,2)
        await n.send(DUID,"app_charge")
        p.result=["bad"]
        with self.assertRaises(UserError):await n.send(DUID,"app_charge")
        p.status.current_map=1
        with self.assertRaises(UserError):await n.rooms(DUID,0)

class WorkerTests(unittest.TestCase):
    def test_worker_lifecycle(self):
        with tempfile.TemporaryDirectory() as td:
            r=Runtime(td,FakeNative())
            r.start()
            try:
                r.submit("request_code",{"email":"test@example.com"})
                r.submit("verify",{"code":"123456"})
                end=time.monotonic()+3
                while time.monotonic()<end:
                    if r.status()["records"].get(address("v",DUID),{}).get("valid"):break
                    time.sleep(.02)
                self.assertTrue(r.status()["records"][address("v",DUID)]["valid"])
                self.assertEqual(r.submit("command",{"address":address("v",DUID),"action":"pause"}),{"ok":True})
            finally:r.stop()
            self.assertFalse(r._thread.is_alive())
