//! Readiness checks only. The client continues to talk to each app directly.
use super::*;
use catalog::{port, App};
use std::io::{BufRead, BufReader};
use std::net::{Ipv4Addr, SocketAddr, TcpStream};
pub struct Server {
    pub pid: u32,
    pub mode: String,
    port: u16,
    addr: Ipv4Addr,
    key: String,
    args: String,
}
impl Server {
    pub fn new(a: &App, pid: u32) -> Result<Self> {
        let vars = catalog::env_vars(a, true)?;
        let name = if a["Adapter"] == "basalt" {
            "BASALT_API_KEY"
        } else {
            "LLAMA_API_KEY"
        };
        #[allow(unused_mut)]
        let mut key = vars
            .get(name)
            .cloned()
            .or_else(|| env::var(name).ok())
            .unwrap_or_default();
        #[allow(unused_mut)]
        let mut addr = Ipv4Addr::LOCALHOST;
        #[cfg(windows)]
        if a["Adapter"] == "basalt" {
            key = fs::read_to_string(data()?.parent().unwrap().join("Qwen4-Basalt/basalt.key"))?
                .trim()
                .to_owned();
            ensure!(!key.is_empty(), "Missing Basalt API key");
            if !a["Arguments"].split_whitespace().any(|w| w == "--loopback") {
                let tf = Path::new(&a["Folder"])
                    .ancestors()
                    .nth(2)
                    .context("Expected a local Basalt installation")?;
                let v = read_json(&tf.join("models/basalt_config.json"))?;
                ensure!(
                    !tf.join("config/lan-client").exists() && v["server"]["port"] == 8090,
                    "Use the local Basalt server."
                );
                addr = v["server"]["host"]
                    .as_str()
                    .context("Missing host")?
                    .parse()?;
                // A non-local address cannot be bound by this machine.
                let _local = std::net::UdpSocket::bind((addr, 0))?;
            }
        }
        ensure!(!key.contains(['\r', '\n']), "Invalid service key.");
        Ok(Self {
            pid,
            mode: a["Adapter"].clone(),
            port: port(a)?,
            addr,
            key,
            args: a["Arguments"].clone(),
        })
    }
    pub fn history(pid: u32, port: u16, prompt: &str) -> Result<V> {
        let server = Self {
            pid,
            port,
            addr: Ipv4Addr::LOCALHOST,
            mode: "comfy".into(),
            key: String::new(),
            args: String::new(),
        };
        server.api(&format!("/history/{prompt}"), None)
    }
    fn api(&self, path: &str, body: Option<&str>) -> Result<V> {
        ensure!(
            host::owns(self.pid, self.port, self.addr)?,
            "Server listener changed."
        );
        let target = SocketAddr::from((self.addr, self.port));
        let mut socket = TcpStream::connect_timeout(&target, Duration::from_secs(2))?;
        socket.set_read_timeout(Some(Duration::from_secs(if body.is_some() {
            300
        } else {
            5
        })))?;
        socket.set_write_timeout(Some(Duration::from_secs(3)))?;
        let (method, body) = body.map_or(("GET", ""), |b| ("POST", b));
        // Send the idle probe together. The managed gate conservatively
        // retries if it observes a fragmented probe or competing traffic.
        let mut request = Vec::new();
        write!(
            request,
            "{method} {path} HTTP/1.1\r\nHost: {target}\r\nConnection: close\r\n"
        )?;
        if !self.key.is_empty() {
            write!(request, "Authorization: Bearer {}\r\n", self.key)?;
        }
        write!(
            request,
            "Content-Type: application/json\r\nContent-Length: {}\r\n\r\n{body}",
            body.len()
        )?;
        socket.write_all(&request)?;
        let mut r = BufReader::new(socket.take((LIMIT * 8) as u64));
        let mut line = String::new();
        r.read_line(&mut line)?;
        let code = line
            .split_whitespace()
            .nth(1)
            .and_then(|v| v.parse::<u16>().ok())
            .context("Invalid HTTP reply")?;
        ensure!(code != 503, "Warming up");
        ensure!(code == 200, "Local service returned HTTP {code}.");
        let mut length = None;
        let mut chunked = false;
        loop {
            line.clear();
            ensure!(r.read_line(&mut line)? > 0, "Incomplete HTTP headers");
            if line.trim().is_empty() {
                break;
            }
            if let Some((k, v)) = line.trim().split_once(':') {
                if k.eq_ignore_ascii_case("Content-Length") {
                    length = Some(v.trim().parse::<u64>()?)
                }
                if k.eq_ignore_ascii_case("Transfer-Encoding") {
                    chunked = v.trim().eq_ignore_ascii_case("chunked")
                }
            }
        }
        let mut bytes = vec![];
        if chunked {
            loop {
                line.clear();
                r.read_line(&mut line)?;
                let size = u64::from_str_radix(line.trim().split(';').next().unwrap(), 16)?;
                if size == 0 {
                    break;
                }
                ensure!(
                    r.by_ref().take(size).read_to_end(&mut bytes)? as u64 == size,
                    "Truncated HTTP response."
                );
                let mut crlf = [0u8; 2];
                r.read_exact(&mut crlf)?;
                ensure!(crlf == *b"\r\n", "Invalid response chunk.");
            }
        } else {
            let n = r.take(length.unwrap_or(u64::MAX)).read_to_end(&mut bytes)?;
            ensure!(
                length.is_none_or(|v| v == n as u64),
                "Truncated HTTP response."
            );
        }
        serde_json::from_slice(&bytes).context("Invalid local service response.")
    }
    pub fn ready(&self) -> Result<()> {
        let start = Instant::now();
        let alias = Regex::new(r"(?:^|\s)--model\s+([\w.-]+)(?:\s|$)")?
            .captures(&self.args)
            .map(|c| c[1].to_string());
        let mut loaded = false;
        while start.elapsed().as_secs() < 300 {
            ensure!(
                host::started(self.pid).is_some(),
                "Server exited during startup."
            );
            if !host::owns(self.pid, self.port, self.addr)? {
                std::thread::sleep(Duration::from_millis(100));
                continue;
            }
            if cfg!(windows) && self.mode == "basalt" && !loaded {
                self.api(
                    "/v1/load",
                    Some(
                        &json!({"model":alias.as_ref().context("Specify a Basalt model.")?})
                            .to_string(),
                    ),
                )?;
                loaded = true;
            }
            match self.api(
                if self.mode == "comfy" {
                    "/system_stats"
                } else {
                    "/health"
                },
                None,
            ) {
                Err(e) if e.is::<std::io::Error>() || e.to_string() == "Warming up" => (),
                Err(e) => return Err(e),
                Ok(info) => match self.mode.as_str() {
                    "comfy" => {
                        ensure!(
                            info["devices"]
                                .as_array()
                                .is_some_and(|a| a.iter().any(|x| x["type"] == "cuda")),
                            "Expected CUDA ComfyUI."
                        );
                        return Ok(());
                    }
                    "basalt" => {
                        if info["loaded"] == true {
                            ensure!(
                                if cfg!(windows) {
                                    info["model"] == json!(alias)
                                } else {
                                    info["service"] == "basalt"
                                },
                                "Unexpected Basalt model or server."
                            );
                            return Ok(());
                        }
                    }
                    "llama" => {
                        if cfg!(windows) {
                            let props = self.api("/props", None)?;
                            if let Some(n) = Regex::new(r"(?:^|\s)(?:-c|--ctx-size)(?:=|\s+)(\d+)")?
                                .captures(&self.args)
                            {
                                let size = n[1].parse::<u64>()?;
                                ensure!(
                                    size == 0
                                        || props["default_generation_settings"]["n_ctx"] == size,
                                    "Unexpected context size."
                                );
                            }
                            if self.args.contains("--mmproj") {
                                ensure!(
                                    props["modalities"]["vision"] == true,
                                    "Vision unavailable."
                                );
                            }
                            if let Some(m) = Regex::new(r#"(?:^|\s)--lora\s+(?:"([^"]+)"|(\S+))"#)?
                                .captures(&self.args)
                            {
                                let filename =
                                    Path::new(m.get(1).or_else(|| m.get(2)).unwrap().as_str())
                                        .file_name();
                                let scale = if self.args.contains("--lora-init-without-apply") {
                                    0.
                                } else {
                                    1.
                                };
                                ensure!(
                                    self.api("/lora-adapters", None)?
                                        .as_array()
                                        .is_some_and(|a| a.iter().any(|v| v["path"]
                                            .as_str()
                                            .and_then(|s| Path::new(s).file_name())
                                            == filename
                                            && v["scale"].as_f64() == Some(scale))),
                                    "Requested adapter unavailable."
                                );
                            }
                        }
                        return Ok(());
                    }
                    _ => bail!("Unknown integration"),
                },
            }
            std::thread::sleep(Duration::from_millis(200));
        }
        bail!("Server readiness timed out.")
    }
    pub fn idle(&self) -> Result<bool> {
        Ok(match self.mode.as_str() {
            "llama" => self
                .api("/slots", None)?
                .as_array()
                .is_some_and(|v| !v.is_empty() && v.iter().all(|s| s["is_processing"] == false)),
            "comfy" => {
                let q = self.api("/queue", None)?;
                let running = q["queue_running"]
                    .as_array()
                    .context("Invalid running queue.")?;
                let pending = q["queue_pending"]
                    .as_array()
                    .context("Invalid pending queue.")?;
                running.is_empty() && pending.is_empty()
            }
            "basalt" => {
                let v = self.api("/status", None)?;
                v["busy"] == false && v["queued"] == 0
            }
            _ => false,
        })
    }
}
