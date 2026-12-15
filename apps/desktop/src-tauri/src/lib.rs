mod cloud_login;

use serde::{Deserialize, Serialize};
use std::fs;
use std::io::{BufRead, BufReader};
use std::net::TcpListener;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant};
use tauri::{
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, Manager, PhysicalPosition, PhysicalSize, State, WebviewWindow, WindowEvent,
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

/// 持久化窗口几何状态（大小、坐标、最大化）
#[derive(Clone, Debug, Serialize, Deserialize)]
struct WindowBounds {
    width: u32,
    height: u32,
    x: i32,
    y: i32,
    maximized: bool,
}

struct WindowBoundsState(Mutex<WindowBounds>);

fn window_state_path() -> Option<PathBuf> {
    if let Ok(appdata) = std::env::var("APPDATA") {
        if !appdata.trim().is_empty() {
            return Some(PathBuf::from(appdata).join("EveryDownloader").join("window-state.json"));
        }
    }
    None
}

fn load_window_bounds() -> Option<WindowBounds> {
    let path = window_state_path()?;
    let raw = fs::read_to_string(path).ok()?;
    let bounds: WindowBounds = serde_json::from_str(&raw).ok()?;
    if bounds.width < 900 || bounds.height < 620 || bounds.width > 7680 || bounds.height > 4320 {
        return None;
    }
    Some(bounds)
}

fn save_window_bounds(bounds: &WindowBounds) {
    if let Some(path) = window_state_path() {
        if let Some(parent) = path.parent() {
            let _ = fs::create_dir_all(parent);
        }
        if let Ok(json) = serde_json::to_string_pretty(bounds) {
            let _ = fs::write(path, json);
        }
    }
}

fn position_visible_on_monitors(win: &WebviewWindow, bounds: &WindowBounds) -> bool {
    let Ok(monitors) = win.available_monitors() else {
        return false;
    };
    let cx = bounds.x + (bounds.width as i32) / 2;
    let cy = bounds.y + 40;
    monitors.iter().any(|m| {
        let pos = m.position();
        let size = m.size();
        cx >= pos.x
            && cx < pos.x + size.width as i32
            && cy >= pos.y
            && cy < pos.y + size.height as i32
    })
}

fn capture_window_bounds(win: &WebviewWindow, state: &WindowBoundsState) {
    if win.is_minimized().unwrap_or(false) {
        return;
    }
    let is_max = win.is_maximized().unwrap_or(false);
    if let Ok(mut guard) = state.0.lock() {
        guard.maximized = is_max;
        if !is_max {
            if let Ok(size) = win.inner_size() {
                if size.width >= 900 && size.height >= 620 {
                    guard.width = size.width;
                    guard.height = size.height;
                }
            }
            if let Ok(pos) = win.outer_position() {
                if pos.x > -10000 && pos.y > -10000 {
                    guard.x = pos.x;
                    guard.y = pos.y;
                }
            }
        }
        save_window_bounds(&guard);
    }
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

/// 再次启动或点击托盘时，恢复已有的主窗口并将键盘焦点交还给它。
fn show_main_window(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        if win.is_minimized().unwrap_or(false) {
            let _ = win.unminimize();
        }
        let _ = win.show();
        let _ = win.set_focus();
    }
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

    cmd.arg("--exit-with-parent")
        .stdin(Stdio::piped())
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
    let Some(mut child) = app
        .try_state::<SidecarState>()
        .and_then(|state| state.child.lock().ok()?.take())
    else {
        return;
    };
    // 管道由桌面进程独占，正常退出和意外退出都能通知实际提供服务的子进程。
    drop(child.stdin.take());
    let deadline = Instant::now() + Duration::from_secs(10);
    while let Ok(None) = child.try_wait() {
        if Instant::now() >= deadline {
            // PyInstaller 启动器与服务分属两个进程，超时才回收本次启动的进程树。
            #[cfg(windows)]
            if let Some(root) = std::env::var_os("SystemRoot") {
                let _ = Command::new(PathBuf::from(root).join("System32").join("taskkill.exe"))
                    .args(["/PID", &child.id().to_string(), "/T", "/F"])
                    .creation_flags(CREATE_NO_WINDOW)
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .status();
            }
            let _ = child.kill();
            let _ = child.wait();
            return;
        }
        std::thread::sleep(Duration::from_millis(50));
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

/// 只为取得单实例锁的桌面进程准备下载服务。
fn start_sidecar() -> SidecarState {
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

    SidecarState {
        info: SidecarInfo { port, token },
        child: Mutex::new(child),
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let initial_bounds = load_window_bounds();
    let bounds_state = WindowBoundsState(Mutex::new(initial_bounds.clone().unwrap_or(WindowBounds {
        width: 1280,
        height: 820,
        x: 120,
        y: 80,
        maximized: false,
    })));

    let wake_on_ready = Arc::new(AtomicBool::new(false));
    let builder = tauri::Builder::default();
    #[cfg(desktop)]
    let builder = builder.plugin(tauri_plugin_single_instance::init({
        let wake_on_ready = Arc::clone(&wake_on_ready);
        move |app, _, _| {
            // 冷启动期间也能收到唤醒消息，此时主窗口可能尚未注册。
            wake_on_ready.store(true, Ordering::Relaxed);
            show_main_window(app);
        }
    }));

    let app = builder
        .manage(bounds_state)
        .invoke_handler(tauri::generate_handler![
            get_sidecar_info,
            cloud_login::open_cloud_login,
            cloud_login::finish_cloud_login,
            cloud_login::cancel_cloud_login,
            window_minimize,
            window_toggle_maximize,
            window_is_maximized,
            window_start_dragging,
            window_hide_to_tray,
            open_path_in_explorer
        ])
        .setup(move |app| {
            let show_item =
                MenuItem::with_id(app, "show", "显示 Every Downloader", true, None::<&str>)?;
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
                .tooltip("Every Downloader — 后台传输中")
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "show" => show_main_window(app),
                    "quit" => {
                        if let (Some(win), Some(bounds)) = (
                            app.get_webview_window("main"),
                            app.try_state::<WindowBoundsState>(),
                        ) {
                            capture_window_bounds(&win, &bounds);
                        }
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
                        show_main_window(tray.app_handle());
                    }
                });
            let resolved_icon = app
                .default_window_icon()
                .cloned()
                .or_else(|| {
                    tauri::image::Image::from_bytes(include_bytes!("../icons/128x128.png")).ok()
                });
            if let Some(win) = app.get_webview_window("main") {
                if let Some(icon) = resolved_icon.clone() {
                    let _ = win.set_icon(icon);
                }
                if let Some(bounds) = initial_bounds.as_ref() {
                    let _ = win.set_size(PhysicalSize::new(bounds.width, bounds.height));
                    if position_visible_on_monitors(&win, bounds) {
                        let _ = win.set_position(PhysicalPosition::new(bounds.x, bounds.y));
                    } else {
                        let _ = win.center();
                    }
                    if bounds.maximized {
                        let _ = win.maximize();
                    }
                }
            }
            if let Some(icon) = resolved_icon {
                tray_builder = tray_builder.icon(icon);
            }
            let _tray = tray_builder.build(app)?;
            if wake_on_ready.load(Ordering::Relaxed) {
                show_main_window(app.handle());
            }

            Ok(())
        })
        .on_window_event(|window, event| match event {
            WindowEvent::Resized(_) | WindowEvent::Moved(_) if window.label() == "main" => {
                if let (Some(win), Some(bounds)) = (
                    window.app_handle().get_webview_window(window.label()),
                    window.app_handle().try_state::<WindowBoundsState>(),
                ) {
                    capture_window_bounds(&win, &bounds);
                }
            }
            WindowEvent::CloseRequested { api, .. } if window.label().starts_with("cloud-login-") => {
                // 登录完成后允许关窗返回设置，等用户确认或取消时再销毁会话。
                api.prevent_close();
                let _ = window.hide();
                show_main_window(window.app_handle());
            }
            WindowEvent::CloseRequested { api, .. } if window.label() == "main" => {
                if let (Some(win), Some(bounds)) = (
                    window.app_handle().get_webview_window(window.label()),
                    window.app_handle().try_state::<WindowBoundsState>(),
                ) {
                    capture_window_bounds(&win, &bounds);
                }
                // 默认关闭按钮最小化到系统托盘，保持后台下载
                api.prevent_close();
                let _ = window.hide();
            }
            _ => {}
        })
        .build(tauri::generate_context!())
        .expect("启动 Every Downloader 桌面壳失败");

    // 单实例插件在 build 阶段完成判定，首次窗口在 run 阶段创建。
    app.manage(start_sidecar());
    app.run(|_, _| {});
}
