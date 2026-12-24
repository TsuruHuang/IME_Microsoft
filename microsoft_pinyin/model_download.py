"""Download GGUF weights on explicit request. Publish only completed files."""
from hashlib import sha256
import os
from pathlib import Path
import re
import struct
from urllib.error import HTTPError

import win32event
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen

from .resources import MODELS

DEFAULT_FILE = "Qwen3.5-2B-Q4_K_M.gguf"
DEFAULT_URL = ("https://huggingface.co/unsloth/Qwen3.5-2B-GGUF/resolve/"
               "f6d5376be1edb4d416d56da11e5397a961aca8ae/" + DEFAULT_FILE)
DEFAULT_SHA256 = "aaf42c8b7c3cab2bf3d69c355048d4a0ee9973d48f16c731c0520ee914699223"
DEFAULT_SIZE = 1280835840

def validate_header(header):
    if len(header)!=24 or header[:4]!=b"GGUF":
        raise ValueError("下载内容不是 GGUF，请检查是否误填了网页地址")
    version,tensors,metadata=struct.unpack("<IQQ",header[4:])
    if version not in (2,3) or not tensors or not metadata:
        raise ValueError("GGUF 模型文件头无效")


def validate_layout(path,active):
    """Bounded GGUF v2/v3 little-endian reader for unsigned custom downloads.
    Validate the offsets before publication. Model compatibility still needs a load.
    """
    widths={0:1,1:1,2:2,3:2,4:4,5:4,6:4,7:1,10:8,11:8,12:8}
    # ggml type -> elements and bytes per block. Other formats need a pinned digest.
    blocks={0:(1,4),1:(1,2),2:(32,18),3:(32,20),6:(32,22),7:(32,24),8:(32,34),
            9:(32,40),10:(256,84),11:(256,110),12:(256,144),13:(256,176),
            14:(256,210),15:(256,292),24:(1,1),25:(1,2),26:(1,4),27:(1,8),
            28:(1,8),30:(1,2)}
    size=path.stat().st_size
    def require(valid):
        if not valid:
            raise ValueError("GGUF 模型结构无效或数据被截断")
    with path.open("rb") as src:
        def number(n):
            data=src.read(n)
            require(len(data)==n)
            return int.from_bytes(data,"little")
        def skip(n):
            require(n<=size-src.tell())
            src.seek(n,1)
        def name():
            n=number(8)
            require(0<n<=1024 and n<=size-src.tell())
            return src.read(n)
        def skip_values(kind,count):
            if kind==8:
                require(count<=5_000_000)
                for i in range(count):
                    if i%4096==0:active()
                    skip(number(8))
            else:
                require(kind in widths)
                skip(widths[kind]*count)
        header=src.read(24)
        validate_header(header)
        tensors,metadata=struct.unpack("<QQ",header[8:])
        require(tensors<=1_000_000 and metadata<=1_000_000)
        align=32
        for _ in range(metadata):
            active()
            key,kind=name(),number(4)
            if key==b"general.alignment":
                require(kind==4)
                align=number(4)
                require(align>0 and not align&(align-1))
            elif kind==9:
                skip_values(number(4),number(8))
            else:
                skip_values(kind,1)
        spans=[]
        for _ in range(tensors):
            active()
            name()
            dims=number(4)
            require(1<=dims<=4)
            first=elements=number(8)
            for _ in range(dims-1):
                elements*=number(8)
            kind,offset=number(4),number(8)
            if kind not in blocks:
                raise ValueError("该张量格式暂不支持结构校验，请填写发布方提供的 SHA-256")
            block,width=blocks[kind]
            require(elements>0 and first%block==0 and offset%align==0)
            spans.append((offset,offset+elements//block*width))
        start=(src.tell()+align-1)//align*align
        last=0
        for offset,end in sorted(spans):
            require(offset>=last and start+end<=size)
            last=end


def download(url, cancel, progress, *, directory=MODELS, checksum=""):
    url = url.strip()
    parsed = urlsplit(url)
    if parsed.scheme not in ("https", "http") or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("请输入 HTTP 或 HTTPS 的 GGUF 文件直链")
    checksum = checksum.strip().lower()
    if url.split("?")[0] == DEFAULT_URL:
        if checksum and checksum != DEFAULT_SHA256:
            raise ValueError("校验值与默认模型不一致")
        checksum = DEFAULT_SHA256
    if checksum and not re.fullmatch("[a-f0-9]{64}", checksum):
        raise ValueError("SHA-256 应为 64 位十六进制字符")
    filename = Path(unquote(parsed.path)).name
    if (not filename.lower().endswith(".gguf") or len(filename)>125 or Path(filename).is_reserved()
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', filename)):
        filename = "model.gguf"
    directory.mkdir(parents=True, exist_ok=True)
    def active():
        if cancel.is_set():
            raise InterruptedError("已取消下载")
    active()
    if checksum:
        existing = directory / checksum / filename
        if existing.is_file():
            digest = sha256()
            with existing.open("rb") as stream:
                for chunk in iter(lambda:stream.read(1024*1024), b""):
                    active()
                    digest.update(chunk)
            if digest.hexdigest() == checksum:
                return existing
    # The cache key never stores signed URLs in plaintext. Serialize writers
    # across dialogs/processes. Windows releases the mutex if the owner exits.
    key = sha256((str(directory.resolve()).casefold()+"\n"+url+"\n"+checksum).encode()).hexdigest()
    lock = win32event.CreateMutex(None,False,"Local\\MicrosoftPinyinDownload-"+key)
    if win32event.WaitForSingleObject(lock,0) not in (0,0x80):
        lock.Close()
        raise ValueError("同一模型正在下载")
    partial = directory/("."+key+".part")
    tag = partial.with_suffix(".etag")
    reusable = False
    try:
        size = partial.stat().st_size if partial.exists() else 0
        etag = tag.read_text("utf8") if tag.exists() else ""
        reusable = bool(checksum or etag)
        offset = size if reusable else 0
        headers = {"User-Agent":"MicrosoftPinyinAssistant/1","Accept-Encoding":"identity"}
        if offset:
            headers["Range"]=f"bytes={offset}-"
            if etag:
                headers["If-Range"]=etag
        try:
            response=urlopen(Request(url,headers=headers),timeout=30)
        except HTTPError as exc:
            if not offset or exc.code!=416:
                raise
            exc.close()
            response=urlopen(Request(url,headers={"Accept-Encoding":"identity"}),timeout=30)
        with response:
            length = int(response.headers.get("Content-Length") or 0)
            validator = response.headers.get("ETag","")
            known = DEFAULT_SIZE if checksum == DEFAULT_SHA256 else 0
            if response.status==206 and offset:
                span=re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)",response.headers.get("Content-Range",""))
                if not span:
                    reusable=False
                    raise ValueError("服务器返回了无效的续传范围")
                start,end,total=map(int,span.groups())
                if (start!=offset or end!=total-1 or start>end or (length and length!=total-offset)
                        or (etag and validator and validator!=etag)):
                    reusable=False
                    raise ValueError("模型或续传范围已变化，请重新下载")
                mode="ab"
            elif response.status==200:
                mode,offset,total="wb",0,length
            else:
                raise ValueError("服务器没有返回可用的模型文件")
            if known and total and known!=total:
                reusable=False
                raise ValueError("服务器返回的模型大小不符")
            with partial.open(mode) as output:
                if mode=="wb":
                    tag.unlink(missing_ok=True)
                    if re.fullmatch(r'"[^"\r\n]+"',validator):
                        tag.write_text(validator,"utf8")
                    reusable=False
                    header=response.read(24)
                    validate_header(header)
                    output.write(header)
                    offset=len(header)
                    reusable=bool(checksum or tag.exists())
                count=offset
                while True:
                    active()
                    chunk=response.read(1024*1024)
                    if not chunk: break
                    output.write(chunk)
                    count+=len(chunk)
                    progress(count,total or known)
        active()
        if (total and count!=total) or (known and count!=known):
            raise ValueError("模型文件未下载完整")
        reusable=False
        with partial.open("rb") as stream:
            header=stream.read(24)
            validate_header(header)
            if count<=24:
                raise ValueError("模型文件未下载完整")
            digest=sha256(header)
            reusable=bool(checksum or tag.exists())
            for chunk in iter(lambda:stream.read(1024*1024),b""):
                active()
                digest.update(chunk)
        actual=digest.hexdigest()
        if checksum and actual!=checksum:
            reusable=False
            raise ValueError("模型 SHA-256 校验失败")
        if not checksum:
            reusable=False
            validate_layout(partial,active)
        active()
        target=directory/actual/filename
        target.parent.mkdir(exist_ok=True)
        os.replace(partial,target)
        reusable=False
        return target
    finally:
        try:
            if not reusable:
                partial.unlink(missing_ok=True)
                tag.unlink(missing_ok=True)
        finally:
            win32event.ReleaseMutex(lock)
            lock.Close()
