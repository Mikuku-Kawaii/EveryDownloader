use serde::Serialize;
use std::net::TcpListener;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Manager, State, WindowEvent,
};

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
fn window_toggle_maximize(app: AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        if win.is_maximized().unwrap_or(false) {
            let _ = win.unmaximize();
        } else {
            let _ = win.maximize();
        }
    }
}

#[tauri::command]
fn window_hide_to_tray(app: AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.hide();
    }
}

/// 分配一个本机空闲端口（开发模式若设置 ED_PORT 则复用指定端口）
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

/// 尝试在本地工作区拉起 Python FastAPI Sidecar（外部已手动启动时静默跳过）
fn spawn_sidecar_if_needed(port: u16, token: &str) -> Option<Child> {
    if std::env::var("ED_EXTERNAL_BACKEND").is_ok() {
        return None;
    }

    let core_dir = std::path::PathBuf::from("../../core");
    if !core_dir.exists() {
        return None;
    }

    let mut cmd = Command::new("uv");
    cmd.args([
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
    ])
    .stdout(Stdio::inherit())
    .stderr(Stdio::inherit());

    cmd.spawn().ok()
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
    let port = if cfg!(debug_assertions) { 18765 } else { pick_port() };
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
    let child = if cfg!(debug_assertions) {
        None
    } else {
        spawn_sidecar_if_needed(port, &token)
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
            window_hide_to_tray
        ])
        .setup(|app| {
            let show_item = MenuItem::with_id(app, "show", "显示 EveryDownloader", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "完全退出（暂停任务并关闭引擎）", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show_item, &quit_item])?;

            let _tray = TrayIconBuilder::new()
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
                })
                .build(app)?;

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
