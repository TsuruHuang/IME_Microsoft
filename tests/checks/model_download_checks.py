"""Exercise custom downloads, validation and the real Tk dialog against a local HTTP server."""
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import struct
import sys
import tempfile
import threading
import time
import tkinter as tk
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from microsoft_pinyin import model_download as models
from microsoft_pinyin.download_ui import DownloadWindow

def fixture(elements):
    def name(word):
        return struct.pack("<Q",len(word))+word
    header=b"GGUF"+struct.pack("<IQQ",3,1,1)
    meta=name(b"general.name")+struct.pack("<I",8)+name(b"example")
    desc=name(b"weight")+struct.pack("<IQIQ",1,elements,0,0)
    prefix=header+meta+desc
    return prefix+b"\0"*(-len(prefix)%32+4*elements)


FIXTURE=fixture(12288)

class Server(BaseHTTPRequestHandler):
    def do_GET(self):
        good = self.path != "/web"
        body = FIXTURE if good else b"not a model webpage"
        if self.path=="/short":body=FIXTURE[:25]
        if self.path=="/truncated":body=FIXTURE[:-1]
        self.send_response(200)
        self.send_header("Content-Length",str(len(body) + (12 if self.path=="/incomplete" else 0)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self,*args):
        pass

class DownloadChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1",0), Server)
        cls.thread=threading.Thread(target=cls.server.serve_forever,daemon=True)
        cls.thread.start()
        cls.base=f"http://127.0.0.1:{cls.server.server_port}"
    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()
    def test_full_and_incomplete_transfers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            def fetch(path,checksum=""):
                return models.download(self.base+path, threading.Event(),lambda *_:None,directory=root,checksum=checksum)
            total=sha256(FIXTURE).hexdigest()
            model=fetch("/fixture.gguf?signature=test",total)
            self.assertEqual(model,root/total/"fixture.gguf")
            with patch.object(models,"urlopen",side_effect=AssertionError("should reuse verified cache")):
                self.assertEqual(model,fetch("/fixture.gguf",total))
            for path,checksum in (("/fixture.gguf","0"*64),("/web",""),("/incomplete",""),("/short",""),("/truncated","")):
                with self.subTest(path=path), self.assertRaises(ValueError):
                    fetch(path,checksum)
            self.assertEqual(model.read_bytes(),FIXTURE)
            self.assertFalse(list(root.glob("*.part")))
    def test_cancel_before_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            stop=threading.Event()
            with self.assertRaises(InterruptedError):
                models.download(self.base+"/fixture.gguf",stop,lambda *_:stop.set(),directory=root)
            self.assertFalse(list(root.iterdir()))
    def test_interrupted_range_transfer_and_server_ignoring_range(self):
        body = fixture(12288+512*1024)
        seen=[]
        class Ranges(Server):
            def do_GET(self):
                value=self.headers.get("Range")
                seen.append((value,self.headers.get("If-Range")))
                start=int(value[6:-1]) if value and self.path=="/range" else 0
                self.send_response(206 if start else 200)
                self.send_header("ETag",'"asset1"')
                self.send_header("Content-Length",str(len(body)-start))
                if start: self.send_header("Content-Range",f"bytes {start}-{len(body)-1}/{len(body)}")
                self.end_headers()
                try: self.wfile.write(body[start:])
                except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError): pass
        server=ThreadingHTTPServer(("127.0.0.1",0),Ranges)
        t=threading.Thread(target=server.serve_forever,daemon=True)
        t.start()
        try:
            for name in ("range","ignore"):
                with tempfile.TemporaryDirectory() as tmp:
                    url=f"http://127.0.0.1:{server.server_port}/{name}"
                    root=Path(tmp)
                    stop=threading.Event()
                    with self.assertRaises(InterruptedError):
                        models.download(url,stop,lambda *_:stop.set(),directory=root)
                    saved=next(root.glob("*.part")).stat().st_size
                    self.assertGreater(saved,0)
                    result=models.download(url,threading.Event(),lambda *_:None,directory=root)
                    self.assertEqual(seen[-1],(f"bytes={saved}-",'"asset1"'))
                    self.assertEqual(result.read_bytes(),body)
                    self.assertFalse(list(root.glob("*.part")))
        finally:
            server.shutdown()
            server.server_close()
            t.join()

    def test_dialog_selects_a_completed_custom_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=tk.Tk()
            root.withdraw()
            selected=[]
            try:
                dlg=DownloadWindow(root, selected.append)
                self.assertEqual(dlg.url.get(),models.DEFAULT_URL)
                dlg.url.set(self.base+"/custom.gguf")
                dlg.checksum.set(sha256(FIXTURE).hexdigest())
                with patch("microsoft_pinyin.download_ui.download",side_effect=lambda *a,**kw:models.download(*a,directory=Path(tmp),**kw)):
                    dlg.button.invoke()
                    deadline=time.monotonic()+5
                    while not selected and time.monotonic()<deadline:
                        root.update()
                        time.sleep(.03)
                self.assertEqual(Path(selected[0]).read_bytes(),FIXTURE)
                self.assertEqual(Path(selected[0]).name,"custom.gguf")
            finally:
                root.destroy()


if __name__ == "__main__":
    unittest.main()
