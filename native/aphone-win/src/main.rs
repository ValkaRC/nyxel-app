// The smallest thing that proves the build path: a real Windows program,
// cross-compiled from this Linux machine, that prints one JSON object.
use std::io::Write;

fn main() {
    let cores = std::thread::available_parallelism().map(|n| n.get()).unwrap_or(0);
    let arch = std::env::consts::ARCH;
    let os = std::env::consts::OS;
    let body = format!(
        "{{\"ok\":true,\"os\":\"{}\",\"arch\":\"{}\",\"cores\":{},\"exe\":\"{}\"}}\n",
        os,
        arch,
        cores,
        std::env::current_exe().map(|p| p.display().to_string()).unwrap_or_default()
    );
    let out = std::io::stdout();
    let mut lock = out.lock();
    let _ = lock.write_all(body.as_bytes());
    let _ = lock.flush();
}
