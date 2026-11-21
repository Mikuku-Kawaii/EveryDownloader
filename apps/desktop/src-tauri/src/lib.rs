use serde::Serialize;
use std::io::{BufRead, BufReader};
use std::net::TcpListener;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{mpsc, Mutex};
use std::time::Duration;
use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Manager, State, WindowEvent,
};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

/// 暴露给前端 WebView 的 Sidecar 运行时连接信息
#[derive(Clone, Serialize)]
pub struct SidecarInfo {
    pub port: u16,
    pub token: String,
}

/// 持有 Sidecar 子进程句柄以便退出时可靠回收
struct SidecarState {
    info: SidecarInfo,
    child: Mutex<Option<Child>>,
}

#[tauri::command]
fn get_sidecar_info(state: State<'_, SidecarState>) -> SidecarInfo {
    state.info.clone()
}

#[tauri::command]
fn window_minimize(app: AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.minimize();
    }
}

#[tauri::command]
fn window_toggle_maximize(app: AppHandle) -> bool {
    if let Some(win) = app.get_webview_window("main") {
        if win.is_maximized().unwrap_or(false) {
            let _ = win.unmaximize();
            return false;
        } else {
            let _ = win.maximize();
            return true;
        }
    }
    false
}

#[tauri::command]
fn window_is_maximized(app: AppHandle) -> bool {
    app.get_webview_window("main")
        .and_then(|win| win.is_maximized().ok())
        .unwrap_or(false)
}

#[tauri::command]
fn window_start_dragging(app: AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.start_dragging();
    }
}

#[tauri::command]
fn window_hide_to_tray(app: AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.hide();
    }
}

#[tauri::command]
fn open_path_in_explorer(path: String) -> bool {
    let target = PathBuf::from(&path);
    let dir = if target.is_file() {
        target.parent().map(PathBuf::from).unwrap_or(target)
    } else {
        target
    };
    if !dir.exists() {
        return false;
    }
    #[cfg(windows)]
    {
        return Command::new("explorer").arg(dir).spawn().is_ok();
    }
    #[cfg(not(windows))]
    {
        let _ = dir;
        false
    }
}

/// 分配一个本机空闲端口（若显式设置 ED_PORT 则复用指定端口）
fn pick_port() -> u16 {
    if let Ok(raw) = std::env::var("ED_PORT") {
        if let Ok(port) = raw.parse::<u16>() {
            return port;
        }
    }
    TcpListener::bind("127.0.0.1:0")
        .and_then(|listener| listener.local_addr())
        .map(|addr| addr.port())
        .unwrap_or(18765)
}

/// 查找已打包的独立 Sidecar 可执行文件
fn locate_bundled_sidecar() -> Option<PathBuf> {
    let exe_dir = std::env::current_exe().ok()?.parent()?.to_path_buf();
    let candidates = [
        exe_dir.join("everydownloader-core.exe"),
        exe_dir.join("everydownloader-core-x86_64-pc-windows-msvc.exe"),
        exe_dir.join("binaries").join("everydownloader-core.exe"),
        exe_dir
            .join("binaries")
            .join("everydownloader-core-x86_64-pc-windows-msvc.exe"),
    ];
    candidates.into_iter().find(|p| p.is_file())
}

/// 拉起本地 FastAPI Sidecar 并短暂等待 READY:<port> 就绪信号
fn spawn_sidecar_if_needed(port: u16, token: &str) -> (u16, Option<Child>) {
    if std::env::var("ED_EXTERNAL_BACKEND").is_ok() {
        return (port, None);
    }

    let mut cmd = if let Some(bin) = locate_bundled_sidecar() {
        let mut c = Command::new(bin);
        c.args(["--port", &port.to_string(), "--token", token]);
        c
    } else {
        let core_dir = PathBuf::from("../../core");
        if !core_dir.exists() {
            return (port, None);
        }
        let mut c = Command::new("uv");
        c.args([
            "run",
            "--directory",
            &core_dir.to_string_lossy(),
            "python",
            "-m",
            "app.main",
            "--port",
            &port.to_string(),
            "--token",
            token,
        ]);
        c
    };

    cmd.stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());

    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    let Ok(mut child) = cmd.spawn() else {
        return (port, None);
    };

    // 异步读取 READY:<port>，最多等待 6 秒避免阻塞窗口弹出
    let mut ready_port = port;
    if let Some(stdout) = child.stdout.take() {
        let (tx, rx) = mpsc::channel::<u16>();
        std::thread::spawn(move || {
            let reader = BufReader::new(stdout);
            for line in reader.lines().map_while(Result::ok) {
                if let Some(raw) = line.trim().strip_prefix("READY:") {
                    if let Ok(p) = raw.parse::<u16>() {
                        let _ = tx.send(p);
                        break;
                    }
                }
            }
        });
        if let Ok(p) = rx.recv_timeout(Duration::from_secs(6)) {
            ready_port = p;
        }
    }

    (ready_port, Some(child))
}

/// 优雅回收 Sidecar 子进程，避免 Windows 僵尸进程残留
fn stop_sidecar(app: &AppHandle) {
    if let Some(state) = app.try_state::<SidecarState>() {
        if let Ok(mut guard) = state.child.lock() {
            if let Some(mut child) = guard.take() {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
    }
}

/// 生成高熵本地会话 Token（发布模式防止本机其他进程未授权访问控制面）
fn generate_session_token() -> String {
    format!(
        "{}{}",
        uuid::Uuid::new_v4().simple(),
        uuid::Uuid::new_v4().simple()
    )
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let initial_port = if cfg!(debug_assertions) {
        18765
    } else {
        pick_port()
    };
    let token = std::env::var("ED_SESSION_TOKEN")
        .ok()
        .filter(|s| !s.trim().is_empty())
        .unwrap_or_else(|| {
            if cfg!(debug_assertions) {
                String::new()
            } else {
                generate_session_token()
            }
        });
    let (port, child) = if cfg!(debug_assertions) {
        (initial_port, None)
    } else {
        spawn_sidecar_if_needed(initial_port, &token)
    };

    let sidecar_state = SidecarState {
        info: SidecarInfo { port, token },
        child: Mutex::new(child),
    };

    tauri::Builder::default()
        .manage(sidecar_state)
        .invoke_handler(tauri::generate_handler![
            get_sidecar_info,
            window_minimize,
            window_toggle_maximize,
            window_is_maximized,
            window_start_dragging,
            window_hide_to_tray,
            open_path_in_explorer
        ])
        .setup(|app| {
            let show_item =
                MenuItem::with_id(app, "show", "显示 EveryDownloader", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(
                app,
                "quit",
                "完全退出（暂停任务并关闭引擎）",
                true,
                None::<&str>,
            )?;
            let menu = Menu::with_items(app, &[&show_item, &quit_item])?;

            let mut tray_builder = TrayIconBuilder::new()
                .menu(&menu)
                .tooltip("EveryDownloader — 后台传输中")
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "show" => {
                        if let Some(win) = app.get_webview_window("main") {
                            let _ = win.show();
                            let _ = win.set_focus();
                        }
                    }
                    "quit" => {
                        stop_sidecar(app);
                        app.exit(0);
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
                        let app = tray.app_handle();
                        if let Some(win) = app.get_webview_window("main") {
                            let _ = win.show();
                            let _ = win.set_focus();
                        }
                    }
                });
            if let Some(icon) = app.default_window_icon().cloned() {
                tray_builder = tray_builder.icon(icon);
            }
            let _tray = tray_builder.build(app)?;

            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                // 默认关闭按钮最小化到系统托盘，保持后台下载
                api.prevent_close();
                let _ = window.hide();
            }
        })
        .run(tauri::generate_context!())
        .expect("启动 EveryDownloader 桌面壳失败");
}
