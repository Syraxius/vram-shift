"""Exercise the installed guardian, Lean policy and real receive gate with a fake driver."""

import http.client
import json
import os
import shlex
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DRIVER = r"""
#include <stdio.h>
#include <stdint.h>
static int owner, state[2], pid[2], next, fail = 1;
static int *entry(int p) {
    for (int i=0; i<next; i++) if(pid[i]==p) return &state[i];
    if (next==2 || owner) return NULL;
    owner=p; pid[next]=p;
    return &state[next++];
}
#include <stdlib.h>
#include <string.h>
#include <assert.h>
typedef struct {void *address; size_t size; void *stream;} Mapping;
typedef struct {void *handle; Mapping *devices; unsigned count;} Info;
static unsigned char gpu[(6<<20)+3];
static Mapping mapping = {gpu, sizeof gpu, &mapping};
static Info info = {&mapping,&mapping,1};
static int active, clears, outstanding;
int cuDeviceGetCount(int *n){*n=1;return 0;}
int cuDriverGetVersion(int *v){*v=13050;return 0;}
int cuDeviceGet(int *d,int n){*d=0;return n;}
int cuDevicePrimaryCtxRetain(void **p,int d){*p=&mapping;return d;}
int cuDevicePrimaryCtxRelease_v2(int d){return d;}
int cuCtxPushCurrent_v2(void *p){return p!=&mapping;}
int cuCtxPopCurrent_v2(void **p){*p=&mapping;return 0;}
int cuMemAllocHost_v2(void **p,size_t n){*p=malloc(n);return !*p;}
int cuMemFreeHost(void *p){free(p);return 0;}
int cuEventCreate(void **p,unsigned flags){*p=calloc(1,1);return flags!=2;}
int cuEventDestroy_v2(void *p){free(p);return 0;}
int cuEventRecord(unsigned char *p,void *s){
    assert(!*p && s==&mapping && outstanding<2);
    *p=1; outstanding++; return 0;
}
int cuEventSynchronize(unsigned char *p){assert(*p==1); *p=0; outstanding--; return 0;}
int cuStreamSynchronize(void *s){return s!=&mapping;}
int cuMemcpyDtoHAsync_v2(void *dst,void *src,size_t n,void *s){
    memcpy(dst,src,n); return s!=&mapping;
}
int cuMemcpyHtoDAsync_v2(void *dst,void *src,size_t n,void *s){
    memcpy(dst,src,n); return s!=&mapping;
}
int cuMemsetD8Async(void *dst,unsigned char value,size_t n,void *s){
    assert(!value); clears++; memset(dst,value,n); return s!=&mapping;
}
static void sample(int p) {
    memset(gpu,0,sizeof gpu);
    gpu[0]=1; gpu[(2<<20)-1]=2;
    gpu[sizeof gpu-1]=(unsigned char)(p|1);
}
static int begin(int p,void *args,int restore) {
    size_t offset=restore?16:0;
    for(size_t i=0;i<64;i++)
        if(i<offset || i>=offset+8) assert(!((char*)args)[i]);
    Info **out=*(Info***)((char*)args+offset);
    assert(!*out && !active);
    *out=&info; active=p; clears=0;
    if(restore) memset(gpu,0xab,sizeof gpu); else sample(p);
    *entry(p)=restore?5:4;
    return 0;
}
int cuCheckpointOperationComplete(void *h){
    assert(h==info.handle && active && !outstanding);
    int *s=entry(active);
    assert(*s==4 || *s==5);
    if(*s==4){ *s=2; owner=0; }
    else {
        assert(clears==2 && gpu[0]==1 && gpu[(2<<20)-1]==2);
        assert(gpu[sizeof gpu-1]==(unsigned char)(active|1));
        for(size_t i=2<<20;i<(6<<20);i++)assert(!gpu[i]);
        *s=1; owner=active;
    }
    active=0;
    return 0;
}
int cuInit(unsigned flags) { return flags; }
int cuCheckpointProcessGetState(int p, int *out) {
    int *s=entry(p);
    if (!s) return 1;
    *out=*s; return 0;
}
int cuCheckpointProcessLock(int p, uint32_t *args) {
    if (p!=owner || *entry(p)!=0 || !args || args[0]!=1800) return 1;
    for (int i=1; i<16; i++) if (args[i]) return 1;
    if (next==2 && fail) { fail=0; return 909; }
    *entry(p)=1; return 0;
}
int cuCheckpointProcessCheckpoint(int p, void *args) {
    if (p!=owner || *entry(p)!=1) return 1;
    if(args)return begin(p,args,0);
    *entry(p)=2; owner=0; return 0;
}
int cuCheckpointProcessRestore(int p, void *args) {
    if (owner || *entry(p)!=2) return 1;
    if(args)return begin(p,args,1);
    *entry(p)=1; owner=p; return 0;
}
int cuCheckpointProcessUnlock(int p, void *args) {
    if (p!=owner || *entry(p)!=1) return 1;
    *entry(p)=0; return 0;
}
"""


def serve(port):
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            payload = json.dumps(
                {
                    "/system_stats": {"devices": [{"type": "cuda"}]},
                    "/queue": {
                        "queue_running": [1] if Path("render").exists() else [],
                        "queue_pending": [],
                    },
                    "/slots": [{"is_processing": Path("writing").exists()}],
                }.get(self.path, {})
            ).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    HTTPServer(("127.0.0.1", port), Handler).serve_forever()


def test(kit, work, custom):
    subprocess.run(
        ["cc", "-shared", "-fPIC", "-x", "c", "-", "-o", work / "libcuda.so.1"],
        input=DRIVER.encode(),
        check=True,
    )
    smi = work / "nvidia-smi"
    smi.write_text("#!/bin/sh\necho fixture,0,128,128,0\n")
    smi.chmod(0o700)
    env = dict(
        os.environ,
        XDG_CONFIG_HOME=str(work),
        LD_LIBRARY_PATH=str(work),
        PATH=str(work) + os.pathsep + os.environ["PATH"],
    )

    def cli(*args, ok=True, payload=None):
        p = subprocess.run(
            [kit / "vramshiftctl", *args],
            env=env,
            capture_output=True,
            input=json.dumps(payload).encode(),
            timeout=15,
        )
        assert (p.returncode == 0) == ok, (args[0], p.stdout, p.stderr)
        return json.loads(p.stdout)["result" if ok else "error"]

    def status():
        return {r["id"]: r for r in cli("status")["rows"]}

    def wait_for(predicate):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if predicate(status()):
                return
            time.sleep(0.05)
        raise RuntimeError("No automatic handoff")

    with socket.socket() as s1, socket.socket() as s2:
        for sock in (s1, s2):
            sock.bind(("127.0.0.1", 0))
        ports = [s.getsockname()[1] for s in (s1, s2)]
    rows = [
        dict(
            Name=mode,
            File=sys.executable,
            Folder=str(work),
            Rank=str(3 - i),
            Adapter=mode,
            Arguments=shlex.join(["-B", str(Path(__file__).resolve()), "--port", str(ports[i])]),
        )
        for i, mode in enumerate(("llama", "comfy"))
    ]
    if custom:
        for row in rows:
            row["Variables"] = "VRAMSHIFT_CHECKPOINT=stream"
    rows[1]["LinuxPreempt"] = "true"
    plan = cli("preview", "-", payload=rows)
    applied = cli("apply", "-", "--preview", plan["preview"], payload=rows)
    a, b = [r["id"] for r in applied["changes"]]
    live = {}
    try:
        for row in (a, b):
            live[row] = cli("start", row, "--revision", applied["revision"])["instance_id"]
        (work / "render").touch()
        for _ in range(3):
            (work / "writing").touch()
            conn = http.client.HTTPConnection("127.0.0.1", ports[0], timeout=8)
            conn.request("GET", "/completion")
            assert conn.getresponse().read() == b"{}"
            conn.close()
            wait_for(lambda rows: rows[a]["owner"] and rows[b]["resume_pending"])
            assert "interrupted" in cli("stop", b, "--instance", live[b], ok=False)
            (work / "writing").unlink()
            # Query the controller only. An HTTP probe to the renderer would
            # itself generate demand and hide a stuck resume.
            wait_for(lambda rows: rows[b]["owner"] and not rows[b]["resume_pending"])
            assert {k: r["instance_id"] for k, r in status().items()} == live
        assert "busy" in cli("stop", b, "--instance", live[b], ok=False)
    finally:
        for name in ("render", "writing"):
            (work / name).unlink(missing_ok=True)
        for row in live:
            cli("stop", row, "--instance", live[row])
    print("PASS simulated Linux driver timeout, three automatic resumes and busy stops")


if __name__ == "__main__":
    if sys.argv[-2] == "--port":
        serve(int(sys.argv[-1]))
    else:
        for custom in (False, True):
            with tempfile.TemporaryDirectory() as directory:
                test(Path(sys.argv[1]).resolve(), Path(directory), custom)
        print("PASS driver and stream storage, double buffering, zero fill and partial final tile")
