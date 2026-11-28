use std::sync::Mutex;

use tauri::{Manager, RunEvent};
use tauri_plugin_shell::{
    process::{CommandChild, CommandEvent},
    ShellExt,
};

struct SidecarState(Mutex<Option<CommandChild>>);

fn show_error(app: &tauri::AppHandle, message: &str) {
    if let Some(window) = app.get_webview_window("main") {
        let script = format!(
            "document.body.dataset.state='error';document.getElementById('status').textContent={message:?};"
        );
        let _ = window.eval(&script);
    }
}

fn stop_backend(app: &tauri::AppHandle) {
    if let Some(state) = app.try_state::<SidecarState>() {
        if let Some(child) = state.0.lock().unwrap().take() {
            let _ = child.kill();
        }
    }
}

#[tauri::command]
async fn start_model(model: String, port: u16) -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(move || -> Result<(), String> {
        let output = std::process::Command::new("python3")
            .args([
                "-m",
                "skanllm",
                "serve",
                "--detach",
                "--port",
                &port.to_string(),
                "--model",
                &model,
            ])
            .output()
            .map_err(|error| format!("Nie udało się uruchomić modelu: {error}"))?;
        if output.status.success() {
            return Ok(());
        }
        let stdout = String::from_utf8_lossy(&output.stdout);
        let stderr = String::from_utf8_lossy(&output.stderr);
        Err(format!("{stdout}{stderr}").trim().to_string())
    })
    .await
    .map_err(|error| format!("Nie udało się uruchomić modelu: {error}"))?
}

#[tauri::command]
async fn stop_model() -> Result<(), String> {
    tauri::async_runtime::spawn_blocking(|| -> Result<(), String> {
        let output = std::process::Command::new("python3")
            .args(["-m", "skanllm", "stop"])
            .output()
            .map_err(|error| format!("Nie udało się zatrzymać modelu: {error}"))?;
        if output.status.success() {
            return Ok(());
        }
        let stdout = String::from_utf8_lossy(&output.stdout);
        let stderr = String::from_utf8_lossy(&output.stderr);
        Err(format!("{stdout}{stderr}").trim().to_string())
    })
    .await
    .map_err(|error| format!("Nie udało się zatrzymać modelu: {error}"))?
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_fs::init())
        .plugin(tauri_plugin_shell::init())
        .manage(SidecarState(Mutex::new(None)))
        .invoke_handler(tauri::generate_handler![start_model, stop_model])
        .setup(|app| {
            let signal_app = app.handle().clone();
            ctrlc::set_handler(move || {
                stop_backend(&signal_app);
                signal_app.exit(0);
            })?;

            let (mut rx, child) = match app.shell().sidecar("skanllm-web").and_then(|command| {
                command
                    .args(["web", "--port", "0"])
                    .set_process_group(true)
                    .kill_on_drop(true)
                    .spawn()
            }) {
                Ok(child) => child,
                Err(error) => {
                    show_error(
                        app.handle(),
                        &format!("Nie udało się uruchomić silnika OCR: {error}"),
                    );
                    return Ok(());
                }
            };

            *app.state::<SidecarState>().0.lock().unwrap() = Some(child);

            let app_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                let mut ready = false;
                while let Some(event) = rx.recv().await {
                    match event {
                        CommandEvent::Stderr(line) => {
                            eprintln!("{}", String::from_utf8_lossy(&line));
                        }
                        CommandEvent::Stdout(line) => {
                            let line = String::from_utf8_lossy(&line);
                            let Some(port) = line.trim().strip_prefix("SKANLLM_PORT=") else {
                                continue;
                            };
                            let Ok(port) = port.trim().parse::<u16>() else {
                                continue;
                            };
                            if port == 0 {
                                continue;
                            }
                            ready = true;
                            let app = app_handle.clone();
                            let window_app = app.clone();
                            let _ = app.run_on_main_thread(move || {
                                if let Some(window) = window_app.get_webview_window("main") {
                                    let url = format!("http://127.0.0.1:{port}")
                                        .parse()
                                        .expect("valid loopback URL");
                                    let _ = window.navigate(url);
                                }
                            });
                        }
                        _ => {}
                    }
                }
                if !ready {
                    let app = app_handle.clone();
                    let error_app = app.clone();
                    let _ = app.run_on_main_thread(move || {
                        show_error(
                            &error_app,
                            "Silnik OCR zakończył działanie przed uruchomieniem.",
                        );
                    });
                }
            });

            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building Tauri application")
        .run(|app, event| match event {
            RunEvent::ExitRequested { .. } | RunEvent::Exit => stop_backend(app),
            _ => {}
        });
}
