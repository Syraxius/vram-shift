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
#ifdef ADAPTIVE
    if (next==2) return NULL;
#else
    if (next==2 || owner) return NULL;
#endif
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
static int active, clears, outstanding, short_runs;
int cuDeviceGetCount(int *n){*n=1;return 0;}
#ifdef MANAGED
int cuDeviceGetAttribute(int *out,int attr,int device){
    assert(attr==89 && !device); *out=1; return 0;
}
int cuCtxGetCurrent(void **out){*out=&mapping;return 0;}
int cuCtxSynchronize(void){return 0;}
int cudaMallocManaged(void **out,size_t bytes,unsigned flags){
    assert(bytes==sizeof gpu && flags==1); *out=gpu; return 0;
}
#endif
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
    static int injected;
    if(n==(64<<10)) {
        assert(dst==gpu || dst==gpu+(2<<20)-(64<<10));
        short_runs++;
    }
    memcpy(dst,src,n);
#ifdef PERSISTENT
    if (n) ((unsigned char*)dst)[n-1]^=1;
#else
    if (!injected++ && n) ((unsigned char*)dst)[n-1]^=1;
#endif
    return s!=&mapping;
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
    *out=&info; active=p; clears=short_runs=0;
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
        // Two entirely zero tiles, plus the sparse tile cleared before
        // uploading its first and last 64 KiB. Verify every resulting byte.
        assert(clears==3 && short_runs==2 && gpu[0]==1 && gpu[(2<<20)-1]==2);
        for(size_t i=1;i<(2<<20)-1;i++)assert(!gpu[i]);
        assert(!gpu[6<<20] && !gpu[(6<<20)+1]);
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
#ifdef ADAPTIVE
    owner=p;
#endif
    if (p!=owner || *entry(p)!=0 || !args || args[0]!=1800) return 1;
    for (int i=1; i<16; i++) if (args[i]) return 1;
    if (next==2 && fail) { fail=0; return 909; }
#ifdef MANAGED
    if (p==pid[0]) owner=0;
#endif
    *entry(p)=1; return 0;
}
int cuCheckpointProcessCheckpoint(int p, void *args) {
#ifdef MANAGED
    assert(p!=pid[0]);
#endif
    if (p!=owner || *entry(p)!=1) return 1;
    if(args)return begin(p,args,0);
    *entry(p)=2; owner=0; return 0;
}
int cuCheckpointProcessRestore(int p, void *args) {
#ifdef MANAGED
    assert(p!=pid[0]);
#endif
    if (owner || *entry(p)!=2) return 1;
    if(args)return begin(p,args,1);
    *entry(p)=1; owner=p; return 0;
}
int cuCheckpointProcessUnlock(int p, void *args) {
#ifdef MANAGED
    if (p==pid[0]) {assert(!owner && !args); owner=p;}
#endif
    if (p!=owner || *entry(p)!=1) return 1;
    *entry(p)=0; return 0;
}
"""


A = "GPU-00000000-0000-0000-0000-000000000001"
B = "GPU-00000000-0000-0000-0000-000000000002"

GROUP_DRIVER = r"""
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <assert.h>
#include <signal.h>
static int pid[3], mask[3], state[3], n, active;
int cuInit(unsigned flags){return flags;}
int cuDeviceGetCount(int *n){*n=2;return 0;}
int cuDeviceGet(int *d,int i){*d=i;return 0;}
int cuDeviceGetUuid_v2(unsigned char *u,int d){
    memset(u,0,16);
    u[15]=(unsigned char)(getenv("CUDA_VISIBLE_DEVICES") ? d+1 : 2-d);
    return 0;
}
static int entry(int p){
    for(int i=0;i<n;i++) if(pid[i]==p) return i;
    assert(n<3);
    char path[64],line[65536];
    snprintf(path,sizeof path,"/proc/%d/environ",p);
    FILE *f=fopen(path,"rb");
    assert(f);
    size_t len=fread(line,1,sizeof line,f);
    fclose(f);
    const char *key="CUDA_VISIBLE_DEVICES=";
    char *value=NULL;
    for(size_t i=0;i<len;i+=strlen(line+i)+1)
        if(!strncmp(line+i,key,strlen(key)))value=line+i+strlen(key);
    const char *order[]={"@A@","@B@","@B@,@A@"};
    assert(value && !strcmp(value,order[n]));
    mask[n]=n+1;
    assert(!(active&mask[n]));
    active|=mask[n];pid[n]=p;
    return n++;
}
int cuCheckpointProcessGetState(int p,int *out){*out=state[entry(p)];return 0;}
int cuCheckpointProcessLock(int p,uint32_t *args){
    int i=entry(p);assert(args[0]==1800 && state[i]==0);
    state[i]=1;return 0;
}
int cuCheckpointProcessCheckpoint(int p,void *args){
    int i=entry(p);assert(!args && state[i]==1 && (active&mask[i])==mask[i]);
    state[i]=2;active&=~mask[i];return 0;
}
int cuCheckpointProcessRestore(int p,void *args){
    for(int j=0;j<n;j++)if(state[j]==0 && kill(pid[j],0)!=0) {active&=~mask[j];state[j]=-1;}
    int i=entry(p);assert(!args && state[i]==2 && !(active&mask[i]));
    active|=mask[i];state[i]=1;return 0;
}
int cuCheckpointProcessUnlock(int p,void *args){
    int i=entry(p);assert(!args && state[i]==1);
    state[i]=0;return 0;
}
""".replace("@A@", A).replace("@B@", B)


def serve(port):
    from http.server import BaseHTTPRequestHandler, HTTPServer

    if os.getenv("GGML_CUDA_ENABLE_UNIFIED_MEMORY") == "1":
        import ctypes as c
        driver = c.CDLL("libcuda.so.1", mode=c.RTLD_GLOBAL)
        ptr = c.c_void_p()
        assert c.CDLL(None).cudaMallocManaged(c.byref(ptr), c.c_size_t((6 << 20) + 3), 1) == 0
        assert driver and ptr.value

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


def test(kit, work, custom, groups=False, managed=False, adaptive=False, persistent=False):
    subprocess.run(
        ["cc", "-shared", "-fPIC", "-x", "c", "-", "-o", work / "libcuda.so.1"],
        input=(GROUP_DRIVER if groups else ("#define PERSISTENT\n" if persistent else "#define MANAGED\n" if managed else "#define ADAPTIVE\n" if adaptive else "") + DRIVER).encode(),
        check=True,
    )
    smi = work / "nvidia-smi"
    smi.write_text(f"#!/bin/sh\necho {A},fixture,0,128,128,0\n" +
                   (f"echo {B},fixture,0,256,256,0\n" if groups else ""))
    if adaptive:
        smi.write_text(f'#!/bin/sh\nfree=8192\n[ -f "{work}/low" ] && free=230\necho {A},fixture,0,8192,$free,0\n')
    smi.chmod(0o700)
    env = dict(
        os.environ,
        XDG_CONFIG_HOME=str(work),
        LD_LIBRARY_PATH=str(work),
        PATH=str(work) + os.pathsep + os.environ["PATH"],
    )

    env.pop("CUDA_VISIBLE_DEVICES", None)
    env.pop("GGML_CUDA_ENABLE_UNIFIED_MEMORY", None)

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

    with socket.socket() as s1, socket.socket() as s2, socket.socket() as s3:
        for sock in (s1, s2, s3):
            sock.bind(("127.0.0.1", 0))
        ports = [s.getsockname()[1] for s in (s1, s2, s3)]
    rows = [
        dict(
            Name=mode,
            File=sys.executable,
            Folder=str(work),
            Rank=str(3 - i),
            Adapter=mode,
            Arguments=shlex.join(["-B", str(Path(__file__).resolve()), "--port", str(ports[i])]),
        )
        for i, mode in enumerate(("llama", "comfy", "llama") if groups else ("llama","comfy"))
    ]
    if adaptive:
        for row in rows:
            row["Variables"] = "VRAMSHIFT_WORKING_SET_MIB=3400"
    if custom:
        for row in rows:
            row["Variables"] = "VRAMSHIFT_CHECKPOINT=stream"
    if managed:
        rows[0]["Variables"] = "VRAMSHIFT_CHECKPOINT=managed"
    if groups:
        rows[0]["Variables"] = "CUDA_VISIBLE_DEVICES=" + A
        rows[1]["Variables"] = "CUDA_VISIBLE_DEVICES=" + B
        rows[2].update(Name="Split", Rank="3")  # Probe returns reverse order
    rows[1]["LinuxPreempt"] = "true"
    plan = cli("preview", "-", payload=rows)
    applied = cli("apply", "-", "--preview", plan["preview"], payload=rows)
    a, b, *others = [r["id"] for r in applied["changes"]]
    live = {}
    try:
        for row in (a, b):
            live[row] = cli("start", row, "--revision", applied["revision"])["instance_id"]
        assert status()[a]["managed_memory"] == managed and not status()[b]["managed_memory"]
        if persistent:
            # Leave the request outstanding on the closed gate. A second
            # corrupted readback must never publish an owner or be replayed.
            with socket.create_connection(("127.0.0.1", ports[0]), timeout=5) as sock:
                sock.sendall(b"GET /completion HTTP/1.0\r\n\r\n")
                wait_for(lambda rows: rows[a]["status"] == "Restore unconfirmed")
                s = cli("status")
                assert s["recovery"]["active"]["app:"+a]["code"]=="restore_unconfirmed"
                assert not any(r["owner"] for r in s["rows"])
                from recovery_smoke import interrupt_scheduler
                interrupt_scheduler(kit/"vramshiftctl", work/"vramshift/runtime.json")
                assert not any(r["owner"] for r in status().values())
                assert {k:r["instance_id"] for k,r in status().items()}==live
            # An agent watching the other parked app must learn that the
            # original job is unconfirmed when that exact process goes away.
            instance = live[b]
            with subprocess.Popen([kit / "vramshiftctl", "watch", b, "--instance", instance,
                                   "--prompt", "original-job", "--timeout", "9"],
                                  env=env, stdout=subprocess.PIPE) as watcher:
                # The watcher creates its deadline thread after binding.
                deadline = time.monotonic() + 5
                while len(list(Path(f"/proc/{watcher.pid}/task").glob("*"))) < 2:
                    assert watcher.poll() is None and time.monotonic() < deadline
                    time.sleep(.02)
                cli("stop", b, "--instance", instance)
                live.pop(b)
                result, _ = watcher.communicate(timeout=6)
                assert watcher.returncode == 0
                assert json.loads(result)["result"] == dict(event="unconfirmed", id=b,
                    instance_id=instance, prompt_id="original-job")
            print("PASS persistent corruption stays fenced across restart and a lost job stays unconfirmed")
            return
        if adaptive:
            wait_for(lambda rows: rows[a]["owner"] and rows[b]["owner"])
            assert cli("status")["adaptive"]["mode"] == "concurrent"
            (work / "low").touch()
            wait_for(lambda rows: rows[a]["owner"] and not rows[b]["owner"])
            (work / "low").unlink()
            assert cli("status")["adaptive"] == dict(mode="exclusive", low_samples=2)
            conn = http.client.HTTPConnection("127.0.0.1", ports[1], timeout=8)
            conn.request("GET", "/queue")
            assert conn.getresponse().status == 200
            conn.close()
            wait_for(lambda rows: rows[b]["owner"] and not rows[a]["owner"])
            assert {k: r["instance_id"] for k, r in status().items()} == live
            print("PASS Linux joint admission, sustained pressure, latched exclusive resume")
            return
        if groups:
            c = others[0]
            def owners():
                return {k for k,r in status().items() if r["owner"]}
            def query(i):
                conn = http.client.HTTPConnection("127.0.0.1",ports[i],timeout=8)
                conn.request("GET", "/completion")
                assert conn.getresponse().read() == b"{}"
                conn.close()
            assert owners() == {a,b}
            (work / "render").touch()
            assert "idle" in cli("start", c, "--revision", applied["revision"], ok=False)
            assert owners() == {a,b}
            (work / "render").unlink()
            live[c] = cli("start", c, "--revision", applied["revision"])["instance_id"]
            assert owners() == {c} and status()[c]["gpu_uuids"] == [B,A]
            for _ in range(2):
                query(0)
                query(1)
                wait_for(lambda rows: rows[a]["owner"] and rows[b]["owner"] and not rows[c]["owner"])
                query(2)
                wait_for(lambda rows: rows[c]["owner"] and not rows[a]["owner"] and not rows[b]["owner"])
            # The split LLM needs both devices. One owner is busy, and
            # remains pending after its allowed higher-priority interruption.
            query(0)
            query(1)
            wait_for(lambda rows: rows[a]["owner"] and rows[b]["owner"])
            (work / "render").touch()
            query(2)
            wait_for(lambda rows: rows[c]["owner"] and rows[b]["resume_pending"])
            wait_for(lambda rows: rows[b]["owner"] and not rows[b]["resume_pending"])
            (work / "render").unlink()
            assert {k:r["instance_id"] for k,r in status().items()} == live
            print("PASS simulated Linux independent GPUs, busy refusal, reverse order, atomic checkpoint and resume")
            return
        (work / "render").touch()
        for _ in range(3):
            (work / "writing").touch()
            conn = http.client.HTTPConnection("127.0.0.1", ports[0], timeout=8)
            conn.request("GET", "/completion")
            assert conn.getresponse().read() == b"{}"
            conn.close()
            wait_for(lambda rows: rows[a]["owner"] and rows[b]["resume_pending"])
            if _ == 0:
                from recovery_smoke import interrupt_scheduler
                assert len({r["guardian_pid"] for r in status().values()}) == 2
                interrupt_scheduler(kit/"vramshiftctl", work/"vramshift/runtime.json")
            assert "interrupted" in cli("stop", b, "--instance", live[b], ok=False)
            (work / "writing").unlink()
            # Query the controller only. An HTTP probe to the renderer would
            # itself generate demand and hide a stuck resume.
            wait_for(lambda rows: rows[b]["owner"] and not rows[b]["resume_pending"])
            assert {k: r["instance_id"] for k, r in status().items()} == live
        if custom:
            events = json.loads((work/"vramshift/runtime.json").read_text())["recovery"]["events"]
            assert any(e["code"]=="verification_repaired" for e in events), events
            print("PASS one corrupt upload repaired before admission")
        assert "busy" in cli("stop", b, "--instance", live[b], ok=False)
    finally:
        for name in ("render", "writing"):
            (work / name).unlink(missing_ok=True)
        for row in live:
            worker = status()[row]
            cli("stop", row, "--instance", live[row])
            for pid in (worker["pid"], worker["guardian_pid"]):
                assert not Path(f"/proc/{pid}").exists(), "Stop left an unreaped process"
    print("PASS simulated Linux driver timeout, three automatic resumes and busy stops")


if __name__ == "__main__":
    if sys.argv[-2] == "--port":
        serve(int(sys.argv[-1]))
    else:
        with tempfile.TemporaryDirectory() as directory:
            test(Path(sys.argv[1]).resolve(), Path(directory), False, adaptive=True)
        with tempfile.TemporaryDirectory() as directory:
            test(Path(sys.argv[1]).resolve(), Path(directory), True, persistent=True)
        for custom in (False, True):
            with tempfile.TemporaryDirectory() as directory:
                test(Path(sys.argv[1]).resolve(), Path(directory), custom)
        with tempfile.TemporaryDirectory() as directory:
            test(Path(sys.argv[1]).resolve(),Path(directory),False,True)
        with tempfile.TemporaryDirectory() as directory:
            test(Path(sys.argv[1]).resolve(), Path(directory), False, managed=True)
        print("PASS managed llama.cpp locks, renderer checkpoints and three automatic resumes")
        print("PASS driver and stream storage, double buffering, zero fill and partial final tile")
