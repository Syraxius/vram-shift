#![cfg_attr(windows, windows_subsystem = "windows")]

use serde_json::{json, Value};
use std::{
    env,
    io::Write,
    process::{Command, Stdio},
};
use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    Manager, WindowEvent,
};

fn show(app: &tauri::AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

fn bridge(request: Value) -> Result<Value, String> {
    let exe = env::current_exe().map_err(|e| e.to_string())?;
    let root = exe.parent().ok_or("Cannot locate runtime")?;
    #[cfg(windows)]
    let mut cmd = {
        use std::os::windows::process::CommandExt;
        let mut command = Command::new(root.join("vramshiftctl.exe"));
        command.creation_flags(0x08000000);
        command
    };
    #[cfg(not(windows))]
    let mut cmd = Command::new(root.join("vramshiftctl"));
    let bytes = serde_json::to_vec(&request).map_err(|e| e.to_string())?;
    if bytes.len() > 1048576 {
        return Err("Request exceeds 1 MiB".into());
    }
    let mut child = cmd
        .current_dir(root)
        .arg("--desktop")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .map_err(|e| format!("Cannot launch the local controller. {e}"))?;
    child
        .stdin
        .take()
        .unwrap()
        .write_all(&bytes)
        .map_err(|e| e.to_string())?;
    let output = child.wait_with_output().map_err(|e| e.to_string())?;
    let value: Value = serde_json::from_slice(&output.stdout)
        .map_err(|_| "Controller failed. Check the installation of vramshiftctl.")?;
    if let Some(error) = value["error"].as_str() {
        return Err(error.into());
    }
    Ok(value["result"].clone())
}

#[tauri::command]
async fn operation(request: Value) -> Result<Value, String> {
    tauri::async_runtime::spawn_blocking(move || bridge(request))
        .await
        .map_err(|e| e.to_string())?
}

#[tauri::command]
fn browse(folder: bool) -> Option<String> {
    let dialog = rfd::FileDialog::new();
    let path = if folder {
        dialog.pick_folder()
    } else {
        dialog.pick_file()
    };
    path.map(|p| p.to_string_lossy().into_owned())
}

#[tauri::command]
fn visit(address: String) -> Result<(), String> {
    let url = url::Url::parse(&address).map_err(|_| "Invalid URL")?;
    if !matches!(url.scheme(), "http" | "https")
        || !url.username().is_empty()
        || url.password().is_some()
    {
        return Err("Choose an HTTP or HTTPS address without credentials.".into());
    }
    open::that_detached(url.as_str()).map_err(|e| e.to_string())
}

fn flag(name: &str) -> bool {
    env::args_os().any(|a| a == name)
}

#[tauri::command]
fn ready(app: tauri::AppHandle, ok: bool) {
    if flag("--check-ui") {
        app.exit(if ok { 0 } else { 2 });
    }
}

#[cfg(windows)]
fn watch_upgrade(app: tauri::AppHandle) {
    #[link(name = "kernel32")]
    extern "system" {
        fn CreateEventW(sa: usize, manual: i32, initial: i32, name: *const u16) -> usize;
        fn WaitForSingleObject(handle: usize, ms: u32) -> u32;
        fn CloseHandle(handle: usize) -> i32;
    }
    let name: Vec<u16> = "Local\\NVSwitchboard.Upgrade.v1\0".encode_utf16().collect();
    let event = unsafe { CreateEventW(0, 0, 0, name.as_ptr()) };
    if event != 0 {
        std::thread::spawn(move || unsafe {
            if WaitForSingleObject(event, u32::MAX) == 0 {
                app.exit(0);
            }
            CloseHandle(event);
        });
    }
}

fn main() {
    if flag("--check-controller") {
        std::process::exit(if bridge(json!({"op":"list"})).is_ok() {
            0
        } else {
            2
        });
    }
    let mut builder = tauri::Builder::default();
    if !flag("--check-ui") {
        builder = builder.plugin(tauri_plugin_single_instance::init(|app, _, _| show(app)));
    }
    builder
        .invoke_handler(tauri::generate_handler![operation, browse, visit, ready])
        .setup(|app| {
            if flag("--check-ui") {
                let handle = app.handle().clone();
                std::thread::spawn(move || {
                    std::thread::sleep(std::time::Duration::from_secs(25));
                    handle.exit(3);
                });
                return Ok(());
            }
            let title = app
                .config()
                .product_name
                .as_deref()
                .unwrap_or("VRAMShift Unified Memory");
            let open = MenuItem::with_id(app, "show", format!("Open {title}"), true, None::<&str>)?;
            let quit = MenuItem::with_id(app, "quit", "Quit launcher", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&open, &quit])?;
            TrayIconBuilder::new()
                .icon(app.default_window_icon().unwrap().clone())
                .tooltip(title)
                .menu(&menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "show" => show(app),
                    "quit" => app.exit(0),
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if matches!(
                        event,
                        TrayIconEvent::Click {
                            button: MouseButton::Left,
                            button_state: MouseButtonState::Up,
                            ..
                        }
                    ) {
                        show(tray.app_handle());
                    }
                })
                .build(app)?;
            #[cfg(windows)]
            watch_upgrade(app.handle().clone());
            if !flag("--tray") {
                show(app.handle());
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .run(tauri::generate_context!())
        .expect("Unable to start VRAMShift Unified Memory");
}
