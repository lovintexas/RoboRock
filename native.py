"""Adapter for the installed python-roborock 7.41.0 native V1 APIs."""
import asyncio
import logging

from core import UserError, status_values, room_records, consumable_values


def quiet_library_logs():
    # The SDK can log HTTP responses or identifiers, including login material.
    # Keep its internal logs out of plugin logs; our own diagnostics are safe.
    names = ("roborock", "aiohttp", "aiomqtt", "paho", "pyrate_limiter")
    for name in set(names) | set(logging.Logger.manager.loggerDict):
        if any(name == p or name.startswith(p+".") for p in names):
            logger = logging.getLogger(name)
            logger.handlers.clear()
            logger.addHandler(logging.NullHandler())
            logger.propagate = False


class Native:
    def __init__(self):
        self.login_client = None
        self.manager = None
        self.cache = None
        self.session = None
        self.devices = {}

    async def request_code(self, email):
        from roborock.web_api import RoborockApiClient
        quiet_library_logs()
        self.login_client = RoborockApiClient(email)
        await self.login_client.request_code()

    async def verify(self, code):
        quiet_library_logs()
        if self.login_client is None:
            raise UserError("Request an email verification code first.")
        user = await self.login_client.code_login(code)
        return user.as_dict()

    async def connect(self, account, unauthorized):
        import aiohttp
        from roborock.data import UserData
        from roborock.devices.cache import InMemoryCache
        from roborock.devices.device_manager import UserParams, create_device_manager
        quiet_library_logs()
        await self.close()
        self.cache = InMemoryCache()
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25))
        try:
            self.manager = await create_device_manager(
                UserParams(username=account["email"], user_data=UserData.from_dict(account["user_data"])),
                cache=self.cache, session=self.session,
                mqtt_session_unauthorized_hook=unauthorized, prefer_cache=False)
            devices = await self.manager.get_devices()
            self.devices = {d.duid:d for d in devices if d.v1_properties is not None}
            return self.devices
        except BaseException:
            await self.close()
            raise

    async def close(self):
        manager, session = self.manager, self.session
        self.manager = self.session = None
        self.devices = {}
        try:
            if manager:
                await asyncio.wait_for(manager.close(), 5)
        finally:
            if session:
                await session.close()

    async def status(self, duid):
        device = self.devices[duid]
        p = device.v1_properties
        await p.start()
        await p.status.refresh()
        return {**status_values(p.status), "local":bool(device.is_local_connected)}

    async def rooms(self, duid, map_id):
        if map_id < 0:
            return {}
        p = self.devices[duid].v1_properties
        await p.rooms.refresh()
        # Confirm current map after mapping lookup; do not publish a mixed map.
        await p.status.refresh()
        if p.status.current_map != map_id:
            raise UserError("Active map changed; refresh before cleaning.")
        return room_records(p.rooms.rooms, map_id, duid)

    async def consumables(self, duid):
        p = self.devices[duid].v1_properties
        await p.consumables.refresh()
        return consumable_values(p.consumables)

    async def send(self, duid, command, params=None):
        result = await self.devices[duid].v1_properties.command.send(command, params)
        # The tested V1 API returns ["ok"]. Do not report an ambiguous response as success.
        if result != ["ok"] and result != "ok":
            raise UserError("Vacuum did not confirm the command. Check its actual status before retrying.")
