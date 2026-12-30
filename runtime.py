"""A dedicated asyncio loop owns all Roborock objects; IoX and HTTPS use bounded calls."""
import asyncio
import copy
import logging
import re
import threading
import time
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path
from core import ACTIONS, VERSION, UserError, address, atomic_json, read_json
from native import Native

POLL = 30
SLOW_POLL = 300
MAX_DEVICES = 16
MAX_RECORDS = 512
EMPTY_RETRY_LIMIT = 3

class Runtime:
    def __init__(self, directory, native=None, logger=None):
        self.directory = Path(directory)
        self.account_path = self.directory / "roborock_account.json"
        self.registry_path = self.directory / "nodes.json"
        self.account = read_json(self.account_path, None)
        self.registry = read_json(self.registry_path, {})
        self.native = native or Native()
        self.logger = logger or logging.getLogger(__name__)
        self.publisher = None
        self.lock = threading.RLock()
        self.records = {a:{**r,"valid":False,"data":{}} for a,r in self.registry.items()}
        self._health = "Connect your Roborock account." if not self.account else "Connecting to Roborock."
        self._authorized = bool(self.account)
        self._auth_required = not self.account
        self._published = False
        self._last = None
        self._command_result = ""
        self._status = {}
        self._connected = False
        self._next_connect = 0
        self._connect_delay = 30
        self._discovery = "discovering" if self.account else "unconfigured"
        self._discovered_count = 0
        self._empty_attempts = 0
        self._slow_due = {}
        self._login_email = None
        self._login_until = 0
        self._last_code_request = -1e9
        self._code_attempts = 0
        self._stopping = False
        self._ready = threading.Event()
        self._loop = None
        self._thread = None
        self._snapshot()

    def _snapshot(self):
        with self.lock:
            self._status = {"version":VERSION, "authorized":self._authorized,
                "auth_required":bool(self._auth_required), "health":self._health,
                "discovery":self._discovery, "discovered_count":self._discovered_count,
                "last_refresh":self._last, "command_result":self._command_result,
                "nodes_reported":self._published, "records":{
                    a:{**{k:copy.deepcopy(v) for k,v in r.items() if k not in ("device_id","iot_id")},
                       "device":address("v",r["device_id"])} for a,r in self.records.items()}}
        # Never include authentication material in the status snapshot.

    def status(self):
        with self.lock:
            return copy.deepcopy(self._status)

    def _publish(self):
        if self.publisher:
            try:
                self.publisher.publish(self.records, self._authorized and not self._auth_required)
                self._published = True
            except Exception as exc:
                self._published = False
                self.logger.warning("IoX publication failed (%s)",type(exc).__name__)
        self._snapshot()

    def start(self):
        self._thread = threading.Thread(target=self._run,daemon=True,name="RoborockAsync")
        self._thread.start()
        if not self._ready.wait(5):
            raise RuntimeError("Roborock worker failed to start")

    def _run(self):
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        loop.set_exception_handler(lambda _,ctx:self.logger.warning(
            "Async Roborock background error (%s)",type(ctx.get("exception")).__name__))
        self._loop = loop
        self._op_lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self._ready.set()
        try:
            loop.run_until_complete(self._poll_loop())
        finally:
            try:
                loop.run_until_complete(asyncio.wait_for(self.native.close(),6))
            except Exception:
                pass
            tasks = asyncio.all_tasks(loop)
            for task in tasks:
                task.cancel()
            if tasks:
                loop.run_until_complete(asyncio.gather(*tasks,return_exceptions=True))
            loop.close()

    def begin_stop(self):
        self._stopping = True
        self.request_refresh()

    def stop(self):
        self.begin_stop()
        if self._thread:
            self._thread.join(timeout=3)

    def request_refresh(self):
        if self._loop and not self._loop.is_closed():
            try:
                self._loop.call_soon_threadsafe(self._wake.set)
            except RuntimeError:
                pass

    async def _poll_loop(self):
        self._publish()
        while not self._stopping:
            self._wake.clear()
            async with self._op_lock:
                try:
                    await self.poll_once()
                except Exception as exc:
                    self.logger.warning("Refresh failed (%s)",type(exc).__name__)
                    self._invalidate()
                    self._health = "Refresh failed. Last values retained; data invalid."
                    if self._discovery == "discovering":
                        self._discovery = "retrying"
                    self._publish()
            try:
                await asyncio.wait_for(self._wake.wait(),POLL)
            except TimeoutError:
                pass

    def _invalidate(self, duid=None, kinds=None):
        for r in self.records.values():
            if (duid is None or r["device_id"] == duid) and (kinds is None or r["kind"] in kinds):
                r["valid"] = False

    def _register(self, addr, rec):
        if addr not in self.registry and len(self.registry) >= MAX_RECORDS:
            raise UserError("Node limit reached; remove unused devices before adding more.")
        if self.registry.get(addr) != rec:
            updated = {**self.registry,addr:rec}
            atomic_json(self.registry_path,updated)
            self.registry = updated
        existing = self.records.get(addr,{})
        self.records[addr] = {**rec,"valid":existing.get("valid",False),"data":existing.get("data",{})}
        return self.records[addr]

    def _unauthorized(self):
        self._auth_required = True
        self._discovery = "authorization_required"
        self._discovered_count = 0
        self._invalidate()
        self._health = "Roborock authorization needs attention. Reconnect your account in the dashboard."
        self._snapshot()

    async def _connect(self):
        if self._connected:
            return True
        if time.monotonic() < self._next_connect:
            return False
        self._discovery = "discovering"
        self._health = "Discovering Roborock vacuums…"
        self._snapshot()
        try:
            async with asyncio.timeout(60):
                await self.native.connect(self.account,self._unauthorized)
            if self._auth_required:
                return False
            self._discovered_count = min(MAX_DEVICES,len(self.native.devices))
            if not self._discovered_count:
                self._empty_attempts += 1
                if self._empty_attempts < EMPTY_RETRY_LIMIT:
                    self._discovery = "retrying"
                    self._health = "No vacuums returned yet. Discovery will retry automatically."
                    self._next_connect = time.monotonic() + 30*self._empty_attempts
                    return False
                self._discovery = "empty"
                self._health = "No supported V1 vacuums found. Verify the account and try Discover devices or Restart plugin."
            else:
                self._empty_attempts = 0
                self._discovery = "complete"
                self._health = "Vacuums discovered. Checking device status…"
                self._snapshot()
            self._connected = True
            self._connect_delay = 30
        except Exception as exc:
            self.logger.warning("Roborock connection failed (%s)",type(exc).__name__)
            if type(exc).__name__ == "RoborockInvalidCredentials":
                self._unauthorized()
            if not self._auth_required:
                self._discovery = "retrying"
                self._health = "Roborock connection failed; retrying."
            else:
                self._health = "Reconnect your Roborock account."
            self._next_connect = time.monotonic()+self._connect_delay
            self._connect_delay = min(900,self._connect_delay*2)
        return self._connected

    async def poll_once(self):
        if not self.account or self._auth_required:
            self._invalidate()
            self._publish()
            return
        if not await self._connect() or self._auth_required:
            self._invalidate()
            self._publish()
            return
        devices = list(self.native.devices.items())[:MAX_DEVICES]
        active = {d for d,_ in devices}
        for r in self.records.values():
            if r["device_id"] not in active:
                r["valid"] = False
        good = 0
        for duid, device in devices:
            if self._stopping or self._auth_required:
                break
            base = {"device_id":duid,"name":str(device.name)[:100]}
            vac = self._register(address("v",duid),{**base,"kind":"vacuum"})
            dock = self._register(address("d",duid),{**base,"kind":"dock","name":base["name"]+" Dock"})
            maintenance = self._register(address("m",duid),{**base,"kind":"maintenance","name":base["name"]+" Maintenance"})
            old_map = vac["data"].get("map",-1)
            try:
                async with asyncio.timeout(25):
                    values = await self.native.status(duid)
                if values["state"] == 101:
                    raise UserError("Device offline")
                vac.update(valid=True,data=values)
                # A fresh response can include some dock fields but omit
                # others. Publish unknown for the missing ones, not stale OK.
                dock.update(valid=any(values[k]>=0 for k in ("dock_error","drying","washing"))
                            or values["washing_state"] in (1,2),data=values.copy())
                good += 1
                self._last=time.time()
                self._health=f"{good} of {len(devices)} vacuum(s) responding."
                if values["map"] != old_map:
                    self._invalidate(duid,{"room"})
                self._snapshot()
            except Exception as exc:
                self.logger.warning("Vacuum status unavailable (%s)",type(exc).__name__)
                self._invalidate(duid)
                self._slow_due.pop(duid,None)
                continue
            map_id=values["map"]
            if map_id != old_map:
                self._invalidate(duid,{"room"})
                self._slow_due.pop(duid,None)
            if time.monotonic() >= self._slow_due.get(duid,0):
                self._slow_due[duid] = time.monotonic()+SLOW_POLL
                self._invalidate(duid,{"room","maintenance"})
                try:
                    async with asyncio.timeout(25):
                        rooms = await self.native.rooms(duid,map_id)
                    for addr,r in rooms.items():
                        node = self._register(addr,r)
                        node.update(valid=True,data={})
                except Exception as exc:
                    self.logger.info("Room discovery unavailable (%s)",type(exc).__name__)
                try:
                    async with asyncio.timeout(20):
                        data = await self.native.consumables(duid)
                    maintenance.update(valid=any(v>=0 for v in data.values()),data=data)
                except Exception as exc:
                    self.logger.info("Consumables unavailable (%s)",type(exc).__name__)
        if self._auth_required:
            self._invalidate()
        elif devices:
            self._health = (f"{good} of {len(devices)} vacuum(s) responding." if good else
                            "No vacuum status available. Check network and device connectivity.")
        if good:
            self._last = time.time()
        self._publish()

    async def _serialized(self, name, body, timeout):
        try:
            async with asyncio.timeout(timeout):
                async with self._op_lock:
                    if self._stopping:
                        raise UserError("Plugin stopping.")
                    return await self._operation(name,body)
        except TimeoutError:
            if name == "command":
                self._command_result = "Command timed out; outcome unknown. Check the vacuum before retrying."
                self._snapshot()
                self.request_refresh()
            raise UserError("Operation timed out. Check status before retrying.") from None
        except UserError:
            raise
        except Exception as exc:
            self.logger.warning("Roborock operation %s failed (%s)",name,type(exc).__name__)
            msg = {"request_code":"Could not send email code. Verify account and try again later.",
                   "verify":"Authorization failed. Verify the code or request a new one.",
                   "command":"Command not confirmed. Check the vacuum before retrying."}.get(name,"Operation failed. Check plugin log.")
            raise UserError(msg) from None

    def submit(self,name,body,wait=True):
        if self._stopping or not self._loop or self._loop.is_closed():
            raise UserError("Roborock worker is unavailable.")
        timeout=35 if name=="command" else 65
        future=asyncio.run_coroutine_threadsafe(self._serialized(name,body,timeout),self._loop)
        if not wait:
            def completed(f):
                try:
                    f.result()
                except Exception as exc:
                    msg = str(exc) if isinstance(exc,UserError) else "Command failed."
                    self.logger.warning("IoX command: %s",msg)
            future.add_done_callback(completed)
            return
        try:
            return future.result(timeout=timeout+3)
        except FutureTimeout:
            future.cancel()
            raise UserError("Operation timed out; check status before retrying.") from None

    async def _operation(self,name,body):
        if name=="request_code":
            email=body.get("email")
            if not isinstance(email,str) or len(email)>254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+",email.strip()):
                raise UserError("Enter a valid email address.")
            now=time.monotonic()
            if now-self._last_code_request<60:
                raise UserError("Wait one minute before requesting another code.")
            self._last_code_request=now
            self._login_email=None
            await self.native.request_code(email.strip())
            self._login_email=email.strip()
            self._login_until=time.monotonic()+600
            self._code_attempts=0
            return {"ok":True}
        if name=="verify":
            code=body.get("code")
            if not self._login_email or time.monotonic()>=self._login_until or self._code_attempts>=5:
                raise UserError("Request a new email verification code.")
            if not isinstance(code,str) or not re.fullmatch(r"[0-9]{4,8}",code):
                raise UserError("Enter the verification code from your email.")
            self._code_attempts+=1
            user=await self.native.verify(code)
            account={"email":self._login_email,"user_data":user}
            atomic_json(self.account_path,account)
            try:
                await self.native.close()
            except Exception as exc:
                self.logger.warning("Old connection cleanup failed (%s)",type(exc).__name__)
            self.account=account
            self._login_email=None
            self._invalidate()
            self._connected=False
            self._next_connect=0
            self._slow_due.clear()
            self._auth_required=False
            self._authorized=True
            self._empty_attempts=0
            self._connect_delay=30
            self._discovered_count=0
            self._discovery="discovering"
            self._health="Account authorized. Discovering vacuums…"
            self._publish()
            self.request_refresh()
            return {"ok":True}
        if name=="discover":
            if not self.account or self._auth_required:
                raise UserError("Authorize your Roborock account first.")
            self._connected=False
            self._next_connect=0
            self._connect_delay=30
            self._empty_attempts=0
            self._discovered_count=0
            self._discovery="discovering"
            self._health="Discovering Roborock vacuums…"
            self._slow_due.clear()
            self._invalidate()
            self._publish()
            self.request_refresh()
            return {"ok":True}
        if name=="command":
            return await self._command(body)
        raise UserError("Unknown operation.")

    async def _command(self,body):
        addr=body.get("address")
        action=body.get("action")
        r=self.records.get(addr) if isinstance(addr,str) else None
        if not r or not self.account or self._auth_required or not self._connected or not r["valid"]:
            raise UserError("Node is unavailable; refresh its status first.")
        duid=r["device_id"]
        if duid not in self.native.devices:
            raise UserError("Vacuum is unavailable.")
        try:
            if r["kind"]=="room" and action=="clean":
                values=await self.native.status(duid)
                if values["map"]!=r["map"]:
                    self._invalidate(duid,{"room"})
                    raise UserError("This room is not on the active map.")
                rooms=await self.native.rooms(duid,r["map"])
                if addr not in rooms or rooms[addr]["iot_id"]!=r["iot_id"]:
                    self._invalidate(duid,{"room"})
                    raise UserError("Room mapping changed. Refresh before cleaning.")
                if self._auth_required:
                    raise UserError("Roborock account authorization required.")
                await self.native.send(duid,"app_segment_clean",[{"segments":[r["segment"]],"repeat":1}])
            elif r["kind"]=="vacuum" and isinstance(action,str) and action in ACTIONS:
                await self.native.send(duid,ACTIONS[action])
            else:
                raise UserError("Command not supported by this node.")
            self._command_result="Command accepted by vacuum."
            return {"ok":True}
        except Exception:
            self._command_result="Command not confirmed; check the actual vacuum status."
            raise
        finally:
            self._snapshot()
            self.request_refresh()
