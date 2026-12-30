#!/usr/bin/env python3
"""Roborock Control plugin entry point."""
import os
import signal
import threading
from pathlib import Path
import udi_interface
from core import VERSION
from runtime import Runtime
from nodes import NodePublisher
from roborock_web import start_web, PORT
from setup_notices import SetupNotices, local_dashboard_url
from web_security import WebAuth

BASE=Path(__file__).resolve().parent
LOGGER=udi_interface.LOGGER

def main():
    poly=udi_interface.Interface([])
    poly.start(VERSION)
    runtime=Runtime(BASE/"persist",logger=LOGGER)
    auth=WebAuth(BASE/"persist")
    notices=SetupNotices(poly,auth,LOGGER,dashboard_url=local_dashboard_url(PORT),port=PORT)
    lock=threading.RLock()
    stopped=False
    notice_stop=threading.Event()
    exiting=threading.Event()
    notice_thread=None
    web_server=None

    def sync():
        with lock:
            if not stopped and notice_thread is not None:
                notices.sync(runtime.status()["auth_required"],dashboard_running=web_server is not None)

    def notice_loop():
        while not notice_stop.wait(3):
            try:
                sync()
            except Exception as exc:
                LOGGER.warning("Setup notice update failed (%s)",type(exc).__name__)

    def config_done(*args):
        nonlocal notice_thread
        with lock:
            if stopped:
                return
            if runtime.publisher is None:
                try:
                    poly.updateProfile()
                    runtime.publisher=NodePublisher(poly,runtime)
                except Exception as exc:
                    LOGGER.warning("Node initialization failed (%s)",type(exc).__name__)
            if notice_thread is None:
                notice_thread=threading.Thread(target=notice_loop,daemon=True)
                notice_thread.start()
            sync()
            runtime.request_refresh()

    def restart_plugin():
        # Ask the manager to restart this specific plugin, never kill or reboot
        # the system from the web dashboard. Do not call stop() here.
        with lock:
            if stopped:
                raise RuntimeError("Plugin stopping")
            result = poly.restart()
            if result is False:
                raise RuntimeError("Restart request rejected")

    def shutdown(*args):
        nonlocal stopped
        with lock:
            if stopped:
                return
            stopped=True
            notice_stop.set()
            try:
                notices.close()
            except Exception as exc:
                LOGGER.warning("Notice cleanup failed (%s)",type(exc).__name__)
        runtime.stop()
        if web_server is not None:
            web_server.shutdown()
            web_server.server_close()

    def exit_requested(*args):
        if exiting.is_set():
            return
        exiting.set()
        watchdog=threading.Timer(8,os._exit,args=(0,))
        watchdog.daemon=True
        watchdog.start()
        try:
            shutdown()
        finally:
            os._exit(0)

    poly.subscribe(poly.CONFIGDONE,config_done)
    manager_stop_pending = threading.Event()

    def manager_stop(*args):
        if manager_stop_pending.is_set():
            return
        manager_stop_pending.set()
        fallback = threading.Timer(12, exit_requested)
        fallback.daemon = True
        fallback.start()
        notice_stop.set()
        runtime.begin_stop()

    poly.subscribe(poly.STOP,manager_stop)
    signal.signal(signal.SIGTERM,exit_requested)
    signal.signal(signal.SIGINT,exit_requested)
    try:
        web_server,_=start_web(runtime,logger=LOGGER,auth=auth,on_setup_complete=sync,
                               on_restart=restart_plugin if callable(getattr(poly,"restart",None)) else None)
        LOGGER.info("Roborock Control HTTPS listening on port %d",PORT)
    except Exception as exc:
        LOGGER.error("HTTPS dashboard failed to start (%s); check port and TLS files",type(exc).__name__)
    runtime.start()
    poly.ready()
    try:
        poly.runForever()
    finally:
        shutdown()

if __name__=="__main__":
    main()
