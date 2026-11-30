// TerraForge GIS desktop application.
//
// Starts the bundled Python runtime with `python -m terraforge.desktop` (private PostgreSQL/PostGIS cluster + the
// TerraForge server on 127.0.0.1 with a random per-session token), shows a splash page meanwhile, then navigates the
// window to the local server. Closing the window closes the launcher's standard input, which makes it stop the
// server and PostgreSQL cleanly; a launcher that does not exit within 30 s is killed.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{BufRead, BufReader};
use std::path::PathBuf;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use tauri::webview::DownloadEvent;
use tauri::{Emitter, Manager, RunEvent, WebviewUrl, WebviewWindowBuilder};

#[derive(Default)]
struct Launcher {
    child: Mutex<Option<Child>>,
    stdin: Mutex<Option<ChildStdin>>,
    status: Mutex<(String, bool)>, // (message, is_error) for a splash page that loads after the event was sent
    port: Mutex<Option<u16>>,
}

#[tauri::command]
fn splash_ready(state: tauri::State<Launcher>) -> (String, bool) {
    state.status.lock().unwrap().clone()
}

fn token() -> String {
    let mut b = [0u8; 32];
    getrandom::getrandom(&mut b).expect("random token");
    b.iter().map(|x| format!("{x:02x}")).collect()
}

fn runtime_python(app: &tauri::AppHandle) -> Result<PathBuf, String> {
    if let Ok(p) = std::env::var("TERRAFORGE_DESKTOP_PYTHON") {
        return Ok(PathBuf::from(p)); // development: a Python with the backend installed
    }
    let res = app.path().resource_dir().map_err(|e| e.to_string())?;
    let rt = res.join("runtime");
    let py = if cfg!(windows) { rt.join("python.exe") } else { rt.join("bin").join("python") };
    if py.exists() {
        Ok(py)
    } else {
        Err(format!("The bundled runtime was not found at {}", rt.display()))
    }
}

fn set_status(app: &tauri::AppHandle, msg: &str, error: bool) {
    *app.state::<Launcher>().status.lock().unwrap() = (msg.to_string(), error);
    let _ = app.emit(if error { "launcher-error" } else { "launcher-status" }, msg.to_string());
}

fn start(app: tauri::AppHandle) -> Result<(), String> {
    let py = runtime_python(&app)?;
    let data = match std::env::var("TERRAFORGE_DESKTOP_DATA") {
        Ok(d) => PathBuf::from(d),
        Err(_) => app.path().app_data_dir().map_err(|e| e.to_string())?,
    };
    std::fs::create_dir_all(&data).map_err(|e| format!("Cannot create {}: {e}", data.display()))?;
    let tok = token();
    let mut cmd = Command::new(&py);
    cmd.args(["-m", "terraforge.desktop", "--watch-stdin", "--data-dir"])
        .arg(&data)
        .env("TERRAFORGE_DESKTOP_TOKEN", &tok)
        .env("PYTHONNOUSERSITE", "1")
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null()); // the launcher logs to <data>/logs/launcher.log
    if let Some(rt) = py.parent() {
        // conda layout: DLLs (Windows) and executables next to Python
        let mut paths = vec![rt.to_path_buf(), rt.join("Library").join("bin"), rt.join("Scripts")];
        if let Some(p) = std::env::var_os("PATH") {
            paths.extend(std::env::split_paths(&p));
        }
        if let Ok(joined) = std::env::join_paths(paths) {
            cmd.env("PATH", joined);
        }
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    let mut child = cmd.spawn().map_err(|e| format!("Cannot start {}: {e}", py.display()))?;
    let stdout = child.stdout.take().ok_or("no stdout")?;
    let state = app.state::<Launcher>();
    *state.stdin.lock().unwrap() = child.stdin.take();
    *state.child.lock().unwrap() = Some(child);
    let log = data.join("logs").join("launcher.log");
    std::thread::spawn(move || {
        let mut ready = false;
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            if let Some(url) = line.strip_prefix("TERRAFORGE_READY ") {
                ready = true;
                let port = url::Url::parse(url).ok().and_then(|u| u.port());
                *app.state::<Launcher>().port.lock().unwrap() = port;
                set_status(&app, "Opening TerraForge GIS…", false);
                let target = format!("{url}/desktop/session?token={tok}");
                if let (Some(w), Ok(u)) = (app.get_webview_window("main"), url::Url::parse(&target)) {
                    let _ = w.navigate(u);
                }
            } else if let Some(raw) = line.strip_prefix("TERRAFORGE_ERROR ") {
                let msg = serde_json::from_str::<String>(raw).unwrap_or_else(|_| raw.to_string());
                set_status(&app, &format!("{msg}\n\nLog: {}", log.display()), true);
            }
        }
        if !ready {
            let st = app.state::<Launcher>().status.lock().unwrap().clone();
            if !st.1 {
                set_status(&app, &format!("The local server stopped during start-up.\n\nLog: {}", log.display()), true);
            }
        }
    });
    Ok(())
}

fn stop(app: &tauri::AppHandle) {
    let state = app.state::<Launcher>();
    let stdin = state.stdin.lock().unwrap().take();
    drop(stdin); // closes the pipe: the launcher shuts down cleanly
    let child = state.child.lock().unwrap().take();
    if let Some(mut child) = child {
        let t0 = Instant::now();
        while t0.elapsed() < Duration::from_secs(30) {
            if let Ok(Some(_)) = child.try_wait() {
                return;
            }
            std::thread::sleep(Duration::from_millis(100));
        }
        let _ = child.kill();
        let _ = child.wait();
    }
}

fn allowed(url: &url::Url, port: Option<u16>) -> bool {
    match url.scheme() {
        "tauri" => true,
        "http" | "https" => {
            let host = url.host_str().unwrap_or("");
            host == "tauri.localhost" || (host == "127.0.0.1" && (port.is_none() || url.port() == port))
        }
        "about" | "blob" | "data" => true,
        _ => false,
    }
}

fn main() {
    let app = tauri::Builder::default()
        .manage(Launcher::default())
        .invoke_handler(tauri::generate_handler![splash_ready])
        .setup(|app| {
            let handle = app.handle().clone();
            let nav = app.handle().clone();
            let dl = app.handle().clone();
            WebviewWindowBuilder::new(app, "main", WebviewUrl::App("index.html".into()))
                .title("TerraForge GIS")
                .inner_size(1440.0, 900.0)
                .min_inner_size(900.0, 600.0)
                .disable_drag_drop_handler()
                .on_navigation(move |url| {
                    let port = *nav.state::<Launcher>().port.lock().unwrap();
                    allowed(url, port)
                })
                .on_download(move |_webview, event| {
                    if let DownloadEvent::Requested { url, destination } = event {
                        // save into the user's Downloads folder under the suggested name
                        let name = destination
                            .file_name()
                            .map(|n| n.to_os_string())
                            .or_else(|| url.path_segments().and_then(|mut s| s.next_back()).map(|s| s.into()))
                            .unwrap_or_else(|| "download".into());
                        if let Ok(dir) = dl.path().download_dir() {
                            *destination = dir.join(name);
                        }
                    }
                    true
                })
                .build()?;
            std::thread::spawn(move || {
                set_status(&handle, "Starting the local database and server…", false);
                if let Err(e) = start(handle.clone()) {
                    set_status(&handle, &e, true);
                }
            });
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building the TerraForge GIS application");
    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            stop(handle);
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn navigation_is_limited_to_the_app_and_the_local_server() {
        let ok = |s: &str, p: Option<u16>| allowed(&url::Url::parse(s).unwrap(), p);
        assert!(ok("tauri://localhost/index.html", None));
        assert!(ok("http://tauri.localhost/index.html", None));
        assert!(ok("http://127.0.0.1:8123/desktop/session?token=x", Some(8123)));
        assert!(!ok("http://127.0.0.1:9999/", Some(8123)));
        assert!(!ok("https://example.org/", Some(8123)));
        assert!(!ok("file:///etc/passwd", Some(8123)));
    }

    #[test]
    fn tokens_are_random_and_long() {
        let (a, b) = (token(), token());
        assert_eq!(a.len(), 64);
        assert_ne!(a, b);
    }
}
