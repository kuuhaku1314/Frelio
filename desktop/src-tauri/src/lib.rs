use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Child, ChildStdin, ChildStdout, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use tauri::menu::{Menu, MenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Emitter, Manager, State, WebviewWindow, WindowEvent};
use winreg::enums::{HKEY_CURRENT_USER, KEY_READ, KEY_WRITE};
use winreg::RegKey;

const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const RUN_SUBKEY: &str = r"Software\Microsoft\Windows\CurrentVersion\Run";
const STARTUP_VALUE_NAME: &str = "Frelio";

// A portable release must never pick up another installation's scripts or userdata.
fn project_root(exe_dir: &Path, development: bool) -> PathBuf {
    if development {
        let cwd = std::env::current_dir().ok();
        for start in std::iter::once(exe_dir).chain(cwd.as_deref()) {
            for dir in start.ancestors() {
                if dir.join("frelio/desktop_bridge.py").is_file()
                    && dir.join("config/rules.json").is_file()
                {
                    return dir.to_path_buf();
                }
            }
        }
    }
    exe_dir.to_path_buf()
}

fn resolve_project_root() -> Result<PathBuf, String> {
    let exe = std::env::current_exe().map_err(|e| format!("无法定位 Frelio.exe（{e}）"))?;
    let dir = exe.parent().ok_or("无法定位 Frelio.exe 所在目录")?;
    Ok(project_root(dir, cfg!(debug_assertions)))
}

fn require_file(path: PathBuf) -> Result<PathBuf, String> {
    if path.is_file() {
        return Ok(path);
    }
    Err(format!(
        "请完整解压发行包，勿单独移动 Frelio.exe。需要从桌面启动时，请创建快捷方式。\n缺少文件：{}",
        path.display()
    ))
}

fn resolve_python_exe(root: &Path, development: bool) -> Result<PathBuf, String> {
    let bundled = root.join("runtime").join("vapoursynth").join("python.exe");
    if development && !bundled.is_file() {
        return Ok(PathBuf::from("python"));
    }
    require_file(bundled)
}

fn bridge_script(root: &Path) -> Result<PathBuf, String> {
    let script = require_file(root.join("frelio/desktop_bridge.py"))?;
    // Only files imported at startup belong here. Optional playback components
    // have their own diagnostics and must not block the desktop.
    for file in [
        "config/rules.json",
        "frelio/engine.py",
        "frelio/policy.py",
        "frelio/animejanai.py",
        "frelio/mpv_direct.py",
        "frelio/config.py",
        r"potplayer\setup.py",
        r"potplayer\telemetry.py",
    ] {
        require_file(root.join(file))?;
    }
    Ok(script)
}

/// Headless entrypoint for `mpv/frelio.lua` (`--mpv-plan SESSION W H FPS HZ [PIXEL_FORMAT [HARDWARE]]`).
pub fn run_mpv_plan(plan_args: &[String]) -> i32 {
    let Ok(root) = resolve_project_root() else {
        return 1;
    };
    let Ok(python) = resolve_python_exe(&root, cfg!(debug_assertions)) else {
        return 1;
    };
    let script = r#"import sys; sys.path.insert(0, sys.argv[1]); from frelio.mpv_direct import write_plan; write_plan(*sys.argv[2:])"#;
    let status = Command::new(python)
        .creation_flags(CREATE_NO_WINDOW)
        .current_dir(&root)
        .arg("-c")
        .arg(script)
        .arg(&root)
        .args(plan_args)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status();

    match status {
        Ok(s) => s.code().unwrap_or(1),
        Err(_) => 1,
    }
}

struct BridgeProcess {
    child: Child,
    stdin: ChildStdin,
    stdout: BufReader<ChildStdout>,
}

struct PythonBridge {
    next_id: u64,
    proc: Option<BridgeProcess>,
}

impl PythonBridge {
    fn new() -> Self {
        Self {
            next_id: 1,
            proc: None,
        }
    }

    fn ensure_started(&mut self) -> Result<(), String> {
        if let Some(p) = self.proc.as_mut() {
            if let Ok(None) = p.child.try_wait() {
                return Ok(());
            }
        }
        self.proc = None;
        let root = resolve_project_root()?;
        let script = bridge_script(&root)?;
        let python = resolve_python_exe(&root, cfg!(debug_assertions))?;

        let mut child = Command::new(&python)
            .creation_flags(CREATE_NO_WINDOW)
            .current_dir(&root)
            .arg("-u")
            .arg(&script)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|e| format!("无法启动 Python 引擎 ({})：{}", python.display(), e))?;

        let stdin = child.stdin.take().ok_or("无法打开 Python 引擎输入管道")?;
        let stdout = child.stdout.take().ok_or("无法打开 Python 引擎输出管道")?;
        self.proc = Some(BridgeProcess {
            child,
            stdin,
            stdout: BufReader::new(stdout),
        });
        Ok(())
    }

    fn call_once(&mut self, method: &str, params: &Value) -> Result<Value, String> {
        self.ensure_started()?;
        let id = self.next_id;
        self.next_id += 1;

        let proc = self.proc.as_mut().ok_or("Python 引擎未就绪")?;
        let payload = json!({
            "id": id,
            "method": method,
            "params": params,
        });
        let mut line = serde_json::to_string(&payload).map_err(|e| e.to_string())?;
        line.push('\n');
        proc.stdin
            .write_all(line.as_bytes())
            .and_then(|_| proc.stdin.flush())
            .map_err(|e| format!("发送到引擎失败：{}", e))?;

        let mut resp_line = String::new();
        let n = proc
            .stdout
            .read_line(&mut resp_line)
            .map_err(|e| format!("读取引擎响应失败：{}", e))?;
        if n == 0 {
            return Err("Python 引擎意外退出".to_string());
        }
        let resp: Value = serde_json::from_str(&resp_line)
            .map_err(|e| format!("引擎响应解析失败：{}", e))?;
        if resp.get("ok").and_then(Value::as_bool).unwrap_or(false) {
            Ok(resp.get("result").cloned().unwrap_or(Value::Null))
        } else {
            Err(resp
                .get("error")
                .and_then(Value::as_str)
                .unwrap_or("引擎返回未知错误")
                .to_string())
        }
    }

    fn call(&mut self, method: &str, params: Value) -> Result<Value, String> {
        match self.call_once(method, &params) {
            Ok(val) => Ok(val),
            Err(first_err) => {
                // If process crashed mid-call, restart cleanly once
                if let Some(p) = self.proc.as_mut() {
                    if !matches!(p.child.try_wait(), Ok(None)) {
                        self.proc = None;
                        return self.call_once(method, &params);
                    }
                }
                Err(first_err)
            }
        }
    }

    fn shutdown(&mut self) {
        if let Some(mut p) = self.proc.take() {
            drop(p.stdin);
            let _ = p.child.kill();
            let _ = p.child.wait();
        }
    }
}

struct AppState {
    bridge: Arc<Mutex<PythonBridge>>,
    close_listener_ready: AtomicBool,
}

fn startup_command() -> Result<String, String> {
    let exe = std::env::current_exe().map_err(|e| e.to_string())?;
    Ok(format!("\"{}\" --tray", exe.display()))
}

#[tauri::command]
async fn bridge_call(
    state: State<'_, AppState>,
    method: String,
    params: Option<Value>,
) -> Result<Value, String> {
    let bridge = Arc::clone(&state.bridge);
    let args = params.unwrap_or_else(|| json!({}));
    tauri::async_runtime::spawn_blocking(move || {
        let mut guard = bridge.lock().map_err(|_| "引擎锁异常".to_string())?;
        guard.call(&method, args)
    })
    .await
    .map_err(|e| format!("后台任务失败：{}", e))?
}

#[tauri::command]
fn get_startup_enabled() -> Result<bool, String> {
    let expected = startup_command()?;
    let hkcu = RegKey::predef(HKEY_CURRENT_USER);
    match hkcu.open_subkey_with_flags(RUN_SUBKEY, KEY_READ) {
        Ok(key) => {
            let val: Result<String, _> = key.get_value(STARTUP_VALUE_NAME);
            Ok(matches!(val, Ok(v) if v == expected))
        }
        Err(_) => Ok(false),
    }
}

#[tauri::command]
fn set_startup_enabled(enabled: bool) -> Result<bool, String> {
    let hkcu = RegKey::predef(HKEY_CURRENT_USER);
    if enabled {
        let (key, _) = hkcu
            .create_subkey_with_flags(RUN_SUBKEY, KEY_WRITE)
            .map_err(|e| format!("无法打开注册表启动项：{}", e))?;
        let cmd = startup_command()?;
        key.set_value(STARTUP_VALUE_NAME, &cmd)
            .map_err(|e| format!("无法写入开机自启：{}", e))?;
        Ok(true)
    } else {
        let result = hkcu
            .open_subkey_with_flags(RUN_SUBKEY, KEY_WRITE)
            .and_then(|key| key.delete_value(STARTUP_VALUE_NAME));
        if let Err(error) = result {
            if error.kind() != std::io::ErrorKind::NotFound {
                return Err(format!("无法移除开机自启：{}", error));
            }
        }
        Ok(false)
    }
}

#[tauri::command]
fn open_local_path(app: AppHandle, path: String) -> Result<(), String> {
    use tauri_plugin_opener::OpenerExt;
    app.opener()
        .open_path(path, None::<&str>)
        .map_err(|e| format!("无法打开路径：{}", e))
}

#[tauri::command]
fn get_window_hwnd(window: WebviewWindow) -> Result<isize, String> {
    window
        .hwnd()
        .map(|h| h.0 as isize)
        .map_err(|e| format!("无法获取窗口句柄：{}", e))
}

#[tauri::command]
fn show_main_window(app: AppHandle) {
    reveal_window(&app);
}

#[tauri::command]
fn close_listener_ready(state: State<'_, AppState>) {
    state.close_listener_ready.store(true, Ordering::Release);
}

#[tauri::command]
fn hide_to_tray(app: AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.hide();
    }
}

#[tauri::command]
fn exit_app(app: AppHandle, state: State<'_, AppState>) {
    if let Ok(mut guard) = state.bridge.lock() {
        guard.shutdown();
    }
    app.exit(0);
}

fn reveal_window(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.unminimize();
        let _ = win.show();
        let _ = win.set_focus();
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let start_hidden = std::env::args().any(|arg| arg == "--tray");
    let bridge = Arc::new(Mutex::new(PythonBridge::new()));
    let bridge_warmup = Arc::clone(&bridge);

    // Pre-warm Python bridge off the UI thread so first bootstrap is instant
    std::thread::spawn(move || {
        if let Ok(mut guard) = bridge_warmup.lock() {
            let _ = guard.ensure_started();
        }
    });

    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_single_instance::init(|app, argv, _cwd| {
            if !argv.iter().any(|arg| arg == "--tray") {
                reveal_window(app);
            }
        }))
        .manage(AppState {
            bridge,
            close_listener_ready: AtomicBool::new(false),
        })
        .invoke_handler(tauri::generate_handler![
            bridge_call,
            get_startup_enabled,
            set_startup_enabled,
            open_local_path,
            get_window_hwnd,
            show_main_window,
            close_listener_ready,
            hide_to_tray,
            exit_app,
        ])
        .setup(move |app| {
            let open_item = MenuItem::with_id(app, "open", "打开 Frelio", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "退出", true, None::<&str>)?;
            let tray_menu = Menu::with_items(app, &[&open_item, &quit_item])?;

            let mut tray_builder = TrayIconBuilder::with_id("frelio-tray")
                .tooltip("Frelio · 本地视频增强")
                .menu(&tray_menu)
                .show_menu_on_left_click(false)
                .on_menu_event(|app, event| match event.id().as_ref() {
                    "open" => reveal_window(app),
                    "quit" => {
                        let state = app.state::<AppState>();
                        if state.close_listener_ready.load(Ordering::Acquire) {
                            if let Some(win) = app.get_webview_window("main") {
                                if win.emit("frelio://request-close", ()).is_ok() {
                                    return;
                                }
                            }
                        }
                        exit_app(app.clone(), state);
                    }
                    _ => {}
                })
                .on_tray_icon_event(|tray, event| {
                    if let TrayIconEvent::Click {
                        button: MouseButton::Left,
                        button_state: MouseButtonState::Up,
                        ..
                    } = event
                    {
                        reveal_window(tray.app_handle());
                    }
                });

            if let Some(icon) = app.default_window_icon() {
                tray_builder = tray_builder.icon(icon.clone());
            }
            let _ = tray_builder.build(app)?;

            if !start_hidden {
                reveal_window(app.handle());
            }

            Ok(())
        })
        .on_window_event(|window, event| {
            if window.label() != "main" {
                return;
            }
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                let _ = window.emit("frelio://request-close", ());
            }
        })
        .run(tauri::generate_context!())
        .expect("error while running Frelio desktop");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn release_stays_beside_exe_while_debug_can_find_sources() {
        let nested = Path::new(env!("CARGO_MANIFEST_DIR"));
        let repo = nested.parent().unwrap().parent().unwrap();
        assert_eq!(project_root(nested, false), nested);
        assert_eq!(project_root(nested, true), repo);
        assert_eq!(
            bridge_script(repo).unwrap(),
            repo.join("frelio/desktop_bridge.py")
        );
    }

    #[test]
    fn incomplete_installation_reports_the_missing_path_and_recovery() {
        let dir = std::env::temp_dir().join(format!("Frelio 测试 {}", std::process::id()));
        std::fs::create_dir(&dir).unwrap();
        let bridge = bridge_script(&dir).unwrap_err();
        let script = dir.join("frelio/desktop_bridge.py");
        std::fs::create_dir(dir.join("frelio")).unwrap();
        std::fs::write(&script, "").unwrap();
        let rules = bridge_script(&dir).unwrap_err();
        let python = resolve_python_exe(&dir, false).unwrap_err();
        let fallback = resolve_python_exe(&dir, true).unwrap();
        std::fs::remove_file(&script).unwrap();
        std::fs::remove_dir(dir.join("frelio")).unwrap();
        std::fs::remove_dir(&dir).unwrap();

        assert!(bridge.contains(&script.display().to_string()));
        assert!(bridge.contains("完整解压") && bridge.contains("快捷方式"));
        assert!(rules.contains("rules.json"));
        assert!(python.contains(r"runtime\vapoursynth\python.exe"));
        assert_eq!(fallback, Path::new("python"));
    }
}
