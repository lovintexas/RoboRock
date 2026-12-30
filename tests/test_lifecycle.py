"""STOP must exit even if the SDK keeps a non-daemon thread alive."""
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

class LifecycleTests(unittest.TestCase):
    def test_stop_exits_without_sdk_reconnect(self):
        script=textwrap.dedent("""
            import logging, os, signal, sys, threading, types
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
                    worker=threading.Thread(target=self.callbacks[self.STOP])
                    worker.start()
                    worker.join(timeout=2)
                    assert not worker.is_alive()
                    print('STOP callback returned',flush=True)
                    if sys.argv[1]=='signal':
                        threading.Event().wait(0.25)
                        print('Sending SIGTERM',flush=True)
                        os.kill(os.getpid(),signal.SIGTERM)
                    threading.Event().wait(60)
            sdk.Interface=Interface
            sys.modules["udi_interface"]=sdk
            import main
            class Runtime:
                def __init__(self,*a,**k):pass
                def start(self):pass
                def begin_stop(self):print("runtime quiesced",flush=True)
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
        for mode in ("signal","fallback"):
            with self.subTest(mode=mode):
                result=subprocess.run(
                    [sys.executable,"-c",script,mode],
                    text=True,capture_output=True,
                    cwd=Path(__file__).resolve().parents[1],timeout=24)
                self.assertEqual(result.returncode,0,result.stderr)
                self.assertIn("manager restart requested",result.stdout)
                self.assertIn("runtime quiesced",result.stdout)
                self.assertIn("STOP callback returned",result.stdout)
                if mode=="signal":
                    self.assertIn("Sending SIGTERM",result.stdout)
                self.assertIn("runtime stopped",result.stdout)
                self.assertIn("web stopped",result.stdout)
