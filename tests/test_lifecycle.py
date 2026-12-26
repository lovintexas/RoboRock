"""STOP must exit even if the SDK keeps a non-daemon thread alive."""
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

class LifecycleTests(unittest.TestCase):
    def test_stop_exits_without_sdk_reconnect(self):
        script=textwrap.dedent("""
            import logging, sys, threading, types
            sdk=types.ModuleType("udi_interface")
            sdk.LOGGER=logging.getLogger("test")
            sdk.Node=object
            class Interface:
                CONFIGDONE,STOP=range(2)
                def __init__(self,args):self.callbacks={}
                def start(self,version):pass
                def subscribe(self,event,callback):self.callbacks[event]=callback
                def ready(self):pass
                def restart(self):print("manager restart requested",flush=True)
                def stop(self):raise AssertionError("SDK stop must not reconnect")
                def runForever(self):
                    threading.Thread(target=self.callbacks[self.STOP]).start()
                    threading.Event().wait(60)
            sdk.Interface=Interface
            sys.modules["udi_interface"]=sdk
            import main
            class Runtime:
                def __init__(self,*a,**k):pass
                def start(self):pass
                def stop(self):print("runtime stopped",flush=True)
            class Server:
                def shutdown(self):print("web stopped",flush=True)
                def server_close(self):pass
            main.Runtime=Runtime
            main.WebAuth=lambda *a:object()
            def start_web(*a,**k):
                k["on_restart"]()
                return Server(),None
            main.start_web=start_web
            main.main()
        """)
        result=subprocess.run([sys.executable,"-c",script],text=True,capture_output=True,
                              cwd=Path(__file__).resolve().parents[1],timeout=12)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn("manager restart requested",result.stdout)
        self.assertIn("runtime stopped",result.stdout)
        self.assertIn("web stopped",result.stdout)
