mod cloud_login;
mod music_login;

use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::fs::{self, OpenOptions};
use std::io::{self, BufRead, BufReader, Read, Write};
use std::net::TcpListener;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{mpsc, Arc, Condvar, Mutex};
use std::time::{Duration, Instant};
use tauri::{
    menu::{Menu, MenuItem, PredefinedMenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    AppHandle, DragDropEvent, Emitter, Manager, PhysicalPosition, PhysicalSize, RunEvent, State,
    WebviewWindow, WindowEvent,
};

#[cfg(windows)]
use std::os::windows::process::CommandExt;

#[cfg(windows)]
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const MAIN_TRAY_ID: &str = "main-tray";
const DEFAULT_TRAY_TOOLTIP: &str = "Every Downloader";
const FIRST_HIDE_TRAY_TOOLTIP: &str = "Every Downloader（已在系统托盘运行，点击恢复窗口）";
const BOUNDS_DEBOUNCE_DELAY: Duration = Duration::from_millis(500);
const SIDECAR_READY_TIMEOUT: Duration = Duration::from_secs(18);
const SIDECAR_WAIT_TIMEOUT: Duration = Duration::from_secs(19);
const MAX_STDERR_LOG_BYTES: u64 = 5 * 1024 * 1024;
const MAX_TRAY_TOOLTIP_CHARS: usize = 120;
const MAX_UPDATE_MSI_BYTES: u64 = 512 * 1024 * 1024;
const MSI_OLE_MAGIC: [u8; 8] = [0xD0, 0xCF, 0x11, 0xE0, 0xA1, 0xB1, 0x1A, 0xE1];
const MAX_DROPPED_DIR_DEPTH: usize = 3;
const MAX_DROPPED_MEDIA_FILES: usize = 200;
const DROPPED_MEDIA_EXTENSIONS: &[&str] = &[
    "mp4", "mkv", "webm", "mov", "avi", "flv", "wmv", "m4v", "ts", "m2ts", "mpg", "mpeg", "3gp",
    "ogv", "mp3", "flac", "wav", "m4a", "aac", "ogg", "opus", "wma", "aiff", "aif", "alac", "ape",
    "wv", "mka",
];
const DROPPED_FORBIDDEN_EXTENSIONS: &[&str] = &[
    "exe", "bat", "cmd", "ps1", "lnk", "vbs", "msi", "dll", "scr",
];

/// 原生拖拽进入主窗口事件载荷
#[derive(Clone, Debug, Serialize)]
struct FileDragEnterPayload {
    count: usize,
}

/// 原生拖拽放下事件载荷（已展开目录并过滤危险后缀）
#[derive(Clone, Debug, PartialEq, Eq, Serialize)]
struct FileDropPayload {
    paths: Vec<String>,
    ignored: usize,
}

fn path_ext_lower(path: &Path) -> String {
    path.extension()
        .and_then(|ext| ext.to_str())
        .map(|s| s.to_ascii_lowercase())
        .unwrap_or_default()
}

fn push_unique_path(path: &Path, seen: &mut HashSet<String>, out: &mut Vec<String>) {
    let text = path.to_string_lossy().to_string();
    if text.is_empty() {
        return;
    }
    #[cfg(windows)]
    let key = text.to_ascii_lowercase();
    #[cfg(not(windows))]
    let key = text.clone();
    if seen.insert(key) {
        out.push(text);
    }
}

/// 递归扫描拖入的目录，收集常见音视频文件并限制深度与数量。
fn scan_dropped_dir(
    dir: &Path,
    depth: usize,
    seen: &mut HashSet<String>,
    out: &mut Vec<String>,
) -> usize {
    if depth > MAX_DROPPED_DIR_DEPTH || out.len() >= MAX_DROPPED_MEDIA_FILES {
        return 0;
    }
    let Ok(entries) = fs::read_dir(dir) else {
        return 0;
    };
    let mut found = 0usize;
    for entry in entries.flatten() {
        if out.len() >= MAX_DROPPED_MEDIA_FILES {
            break;
        }
        let Ok(file_type) = entry.file_type() else {
            continue;
        };
        if file_type.is_symlink() {
            continue;
        }
        let path = entry.path();
        if file_type.is_dir() {
            found += scan_dropped_dir(&path, depth + 1, seen, out);
        } else if file_type.is_file() {
            let ext = path_ext_lower(&path);
            if DROPPED_MEDIA_EXTENSIONS.contains(&ext.as_str()) {
                let before = out.len();
                push_unique_path(&path, seen, out);
                if out.len() > before {
                    found += 1;
                }
            }
        }
    }
    found
}

/// 整理拖入主窗口的文件或目录列表：直接文件拦截危险后缀，目录自动展开音视频文件。
fn collect_dropped_media_paths(raw_paths: &[PathBuf]) -> FileDropPayload {
    let mut paths = Vec::new();
    let mut seen = HashSet::new();
    let mut ignored = 0usize;

    for raw in raw_paths {
        let Ok(meta) = fs::symlink_metadata(raw) else {
            ignored += 1;
            continue;
        };
        if meta.file_type().is_symlink() {
            ignored += 1;
            continue;
        }
        if meta.is_file() {
            let ext = path_ext_lower(raw);
            if DROPPED_FORBIDDEN_EXTENSIONS.contains(&ext.as_str()) {
                ignored += 1;
            } else {
                push_unique_path(raw, &mut seen, &mut paths);
            }
        } else if meta.is_dir() {
            let added = scan_dropped_dir(raw, 0, &mut seen, &mut paths);
            if added == 0 {
                ignored += 1;
            }
        } else {
            ignored += 1;
        }
    }

    FileDropPayload { paths, ignored }
}

/// 暴露给前端 WebView 的 Sidecar 运行时连接信息
#[derive(Clone, Debug, Serialize)]
pub struct SidecarInfo {
    pub port: u16,
    pub token: String,
}

/// 持久化窗口几何状态（大小、坐标、最大化）
#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
struct WindowBounds {
    width: u32,
    height: u32,
    x: i32,
    y: i32,
    maximized: bool,
}

struct DebounceControl {
    dirty: Option<(WindowBounds, Instant)>,
    shutdown: bool,
}

type BoundsWriterFn = Arc<dyn Fn(&WindowBounds) + Send + Sync>;

/// 带 500ms 防抖与关闭刷盘的窗口几何状态管理器
struct WindowBoundsState {
    bounds: Mutex<WindowBounds>,
    pending: Arc<(Mutex<DebounceControl>, Condvar)>,
    write_lock: Arc<Mutex<()>>,
    writer: BoundsWriterFn,
    worker: Mutex<Option<std::thread::JoinHandle<()>>>,
}

impl WindowBoundsState {
    fn new(initial: WindowBounds) -> Self {
        Self::with_writer(initial, Arc::new(save_window_bounds))
    }

    fn with_writer(initial: WindowBounds, writer: BoundsWriterFn) -> Self {
        let pending = Arc::new((
            Mutex::new(DebounceControl {
                dirty: None,
                shutdown: false,
            }),
            Condvar::new(),
        ));
        let write_lock = Arc::new(Mutex::new(()));
        let thread_pending = Arc::clone(&pending);
        let thread_lock = Arc::clone(&write_lock);
        let thread_writer = Arc::clone(&writer);

        let handle = std::thread::Builder::new()
            .name("ed-bounds-writer".into())
            .spawn(move || {
                let (lock, cvar) = &*thread_pending;
                let Ok(mut guard) = lock.lock() else {
                    return;
                };
                loop {
                    match guard.dirty.clone() {
                        None => {
                            if guard.shutdown {
                                break;
                            }
                            let Ok(next) = cvar.wait(guard) else {
                                break;
                            };
                            guard = next;
                        }
                        Some((snapshot, deadline)) => {
                            let now = Instant::now();
                            if guard.shutdown || now >= deadline {
                                guard.dirty = None;
                                let is_shutdown = guard.shutdown;
                                drop(guard);
                                if let Ok(_io_guard) = thread_lock.lock() {
                                    // 持写锁期间若没有被更晚的 flush 覆盖，则将最新几何状态落盘
                                    let still_clean = lock
                                        .lock()
                                        .map(|g| g.dirty.is_none())
                                        .unwrap_or(true);
                                    if still_clean {
                                        thread_writer(&snapshot);
                                    }
                                }
                                if is_shutdown {
                                    break;
                                }
                                let Ok(next) = lock.lock() else {
                                    break;
                                };
                                guard = next;
                            } else {
                                let wait_for = deadline.saturating_duration_since(now);
                                let Ok((next, _)) = cvar.wait_timeout(guard, wait_for) else {
                                    break;
                                };
                                guard = next;
                            }
                        }
                    }
                }
            })
            .ok();

        Self {
            bounds: Mutex::new(initial),
            pending,
            write_lock,
            writer,
            worker: Mutex::new(handle),
        }
    }

    fn schedule_save(&self, next: WindowBounds) {
        if let Ok(mut guard) = self.bounds.lock() {
            if *guard == next {
                return;
            }
            *guard = next.clone();
        }
        let (lock, cvar) = &*self.pending;
        if let Ok(mut ctrl) = lock.lock() {
            ctrl.dirty = Some((next, Instant::now() + BOUNDS_DEBOUNCE_DELAY));
            cvar.notify_all();
        }
    }

    fn flush(&self, latest: Option<WindowBounds>) {
        let snapshot = {
            let Ok(mut guard) = self.bounds.lock() else {
                return;
            };
            if let Some(next) = latest {
                *guard = next;
            }
            guard.clone()
        };

        let Ok(_io_guard) = self.write_lock.lock() else {
            return;
        };
        let (lock, _) = &*self.pending;
        if let Ok(mut ctrl) = lock.lock() {
            ctrl.dirty = None;
        }
        (self.writer)(&snapshot);
    }

    fn shutdown(&self) {
        let (lock, cvar) = &*self.pending;
        if let Ok(mut ctrl) = lock.lock() {
            ctrl.shutdown = true;
            cvar.notify_all();
        }
        if let Ok(mut guard) = self.worker.lock() {
            if let Some(handle) = guard.take() {
                let _ = handle.join();
            }
        }
    }
}

/// 统一管理托盘自定义提示词与首次最小化提示状态
struct TrayState {
    custom_tooltip: Mutex<Option<String>>,
    hint_shown: AtomicBool,
}

impl TrayState {
    fn load() -> Self {
        let shown = tray_hint_flag_path().is_some_and(|p| p.is_file());
        Self {
            custom_tooltip: Mutex::new(None),
            hint_shown: AtomicBool::new(shown),
        }
    }
}

#[derive(Clone, Serialize)]
#[serde(rename_all = "camelCase")]
struct TrayMinimizeHintPayload {
    first_time: bool,
    title: &'static str,
    message: &'static str,
}

fn app_data_root() -> Option<PathBuf> {
    std::env::var("APPDATA")
        .ok()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
        .map(|appdata| PathBuf::from(appdata).join("EveryDownloader"))
}

fn window_state_path() -> Option<PathBuf> {
    app_data_root().map(|dir| dir.join("window-state.json"))
}

fn sidecar_stderr_log_path() -> Option<PathBuf> {
    app_data_root().map(|dir| dir.join("logs").join("sidecar-stderr.log"))
}

fn tray_hint_flag_path() -> Option<PathBuf> {
    app_data_root().map(|dir| dir.join("tray-hint-shown"))
}

fn updates_dir() -> Option<PathBuf> {
    app_data_root().map(|dir| dir.join("updates"))
}

fn strip_windows_verbatim_prefix(path: &Path) -> String {
    let raw = path.to_string_lossy();
    raw.strip_prefix(r"\\?\").unwrap_or(&raw).to_string()
}

/// 严格校验待安装 MSI 位于允许的 updates 目录内、拒绝 UNC/穿越并检查 OLE 文件头。
fn validate_update_msi_path(raw: &str, allowed_dir: &Path) -> Result<PathBuf, String> {
    let trimmed = raw.trim();
    if trimmed.is_empty()
        || trimmed.chars().any(|ch| ch.is_control())
        || trimmed.starts_with(r"\\")
        || trimmed.starts_with("//")
    {
        return Err("更新安装包路径无效".to_string());
    }
    let input_path = Path::new(trimmed);
    if input_path
        .components()
        .any(|comp| matches!(comp, std::path::Component::ParentDir))
    {
        return Err("更新安装包路径包含非法目录跳转".to_string());
    }
    let canonical_dir = fs::canonicalize(allowed_dir).map_err(|_| "更新目录尚未初始化".to_string())?;
    let canonical_target = fs::canonicalize(input_path).map_err(|_| "未找到待安装的更新文件".to_string())?;
    if !canonical_target.starts_with(&canonical_dir) {
        return Err("更新安装包路径超出安全目录范围".to_string());
    }
    let is_msi = canonical_target
        .extension()
        .and_then(|ext| ext.to_str())
        .is_some_and(|ext| ext.eq_ignore_ascii_case("msi"));
    if !is_msi {
        return Err("更新文件必须为 .msi 安装包".to_string());
    }
    let meta = fs::metadata(&canonical_target).map_err(|_| "无法读取安装包元数据".to_string())?;
    if !meta.is_file() || meta.len() <= MSI_OLE_MAGIC.len() as u64 || meta.len() > MAX_UPDATE_MSI_BYTES {
        return Err("更新安装包文件无效或体积异常".to_string());
    }
    let mut file = fs::File::open(&canonical_target).map_err(|_| "无法打开更新安装包".to_string())?;
    let mut header = [0u8; 8];
    file.read_exact(&mut header)
        .map_err(|_| "更新安装包文件头损坏".to_string())?;
    if header != MSI_OLE_MAGIC {
        return Err("更新文件不是有效的 Windows MSI 安装包".to_string());
    }
    Ok(canonical_target)
}

#[tauri::command]
fn install_update_msi(app: AppHandle, msi_path: String) -> Result<bool, String> {
    let allowed_dir = updates_dir().ok_or_else(|| "无法定位应用数据目录".to_string())?;
    let validated = validate_update_msi_path(&msi_path, &allowed_dir)?;
    let exec_target = strip_windows_verbatim_prefix(&validated);

    #[cfg(windows)]
    {
        Command::new("msiexec.exe")
            .args(["/i", &exec_target])
            .spawn()
            .map_err(|e| format!("无法启动 Windows 安装程序：{e}"))?;
    }
    #[cfg(not(windows))]
    {
        let _ = exec_target;
        return Err("当前平台不支持运行 MSI 安装包".to_string());
    }

    if let (Some(win), Some(bounds)) = (
        app.get_webview_window("main"),
        app.try_state::<WindowBoundsState>(),
    ) {
        flush_window_bounds(&win, &bounds);
        bounds.shutdown();
    }
    stop_sidecar(&app);

    let exit_handle = app.clone();
    let _ = std::thread::Builder::new()
        .name("ed-update-exit".into())
        .spawn(move || {
            std::thread::sleep(Duration::from_millis(250));
            exit_handle.exit(0);
        });

    Ok(true)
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

fn snapshot_window_bounds(win: &WebviewWindow, state: &WindowBoundsState) -> Option<WindowBounds> {
    if win.is_minimized().unwrap_or(false) {
        return None;
    }
    let is_max = win.is_maximized().unwrap_or(false);
    let mut current = state.bounds.lock().ok()?.clone();
    current.maximized = is_max;
    if !is_max {
        if let Ok(size) = win.inner_size() {
            if size.width >= 900 && size.height >= 620 {
                current.width = size.width;
                current.height = size.height;
            }
        }
        if let Ok(pos) = win.outer_position() {
            if pos.x > -10000 && pos.y > -10000 {
                current.x = pos.x;
                current.y = pos.y;
            }
        }
    }
    Some(current)
}

fn capture_window_bounds_debounced(win: &WebviewWindow, state: &WindowBoundsState) {
    if let Some(snapshot) = snapshot_window_bounds(win, state) {
        state.schedule_save(snapshot);
    }
}

fn flush_window_bounds(win: &WebviewWindow, state: &WindowBoundsState) {
    let latest = snapshot_window_bounds(win, state);
    state.flush(latest);
}

/// 持有 Sidecar 运行时信息、就绪信号和子进程句柄以便退出时可靠回收
#[derive(Clone)]
pub struct SidecarState {
    info: Arc<Mutex<SidecarInfo>>,
    ready: Arc<(Mutex<bool>, Condvar)>,
    child: Arc<Mutex<Option<Child>>>,
    shutting_down: Arc<AtomicBool>,
}

impl SidecarState {
    pub fn info(&self) -> SidecarInfo {
        self.info
            .lock()
            .map(|guard| guard.clone())
            .unwrap_or(SidecarInfo {
                port: 18765,
                token: String::new(),
            })
    }

    fn mark_ready(&self) {
        let (lock, cvar) = &*self.ready;
        if let Ok(mut ready) = lock.lock() {
            *ready = true;
            cvar.notify_all();
        }
    }
}

#[tauri::command]
async fn get_sidecar_info(state: State<'_, SidecarState>) -> Result<SidecarInfo, String> {
    let ready = Arc::clone(&state.ready);
    let _ = tauri::async_runtime::spawn_blocking(move || {
        let (lock, cvar) = &*ready;
        if let Ok(guard) = lock.lock() {
            let _ = cvar.wait_timeout_while(guard, SIDECAR_WAIT_TIMEOUT, |is_ready| !*is_ready);
        }
    })
    .await;
    Ok(state.info())
}

fn sanitize_tray_tooltip(raw: &str) -> String {
    let mut cleaned = String::with_capacity(raw.len().min(MAX_TRAY_TOOLTIP_CHARS));
    let mut last_was_space = false;
    for ch in raw.chars() {
        let normalized = if ch.is_control() {
            if matches!(ch, '\n' | '\r' | '\t') {
                ' '
            } else {
                continue;
            }
        } else {
            ch
        };
        if normalized.is_whitespace() {
            if !cleaned.is_empty() && !last_was_space {
                cleaned.push(' ');
                last_was_space = true;
            }
        } else {
            cleaned.push(normalized);
            last_was_space = false;
        }
        if cleaned.chars().count() >= MAX_TRAY_TOOLTIP_CHARS {
            break;
        }
    }
    let trimmed = cleaned.trim();
    if trimmed.is_empty() {
        DEFAULT_TRAY_TOOLTIP.to_string()
    } else {
        trimmed.to_string()
    }
}

#[tauri::command]
fn update_tray_tooltip(
    app: AppHandle,
    state: State<'_, TrayState>,
    tooltip: String,
) -> bool {
    let sanitized = sanitize_tray_tooltip(&tooltip);
    if let Ok(mut guard) = state.custom_tooltip.lock() {
        *guard = if sanitized == DEFAULT_TRAY_TOOLTIP {
            None
        } else {
            Some(sanitized.clone())
        };
    }
    if let Some(tray) = app.tray_by_id(MAIN_TRAY_ID) {
        return tray.set_tooltip(Some(sanitized.as_str())).is_ok();
    }
    false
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
    if let Some(tray_state) = app.try_state::<TrayState>() {
        let has_custom = tray_state
            .custom_tooltip
            .lock()
            .map(|g| g.is_some())
            .unwrap_or(false);
        if !has_custom {
            if let Some(tray) = app.tray_by_id(MAIN_TRAY_ID) {
                let _ = tray.set_tooltip(Some(DEFAULT_TRAY_TOOLTIP));
            }
        }
    }
}

/// 将主窗口最小化至系统托盘，并在首次触发时给出友好提示与一次性持久化标记。
fn hide_main_window_to_tray(app: &AppHandle) {
    if let (Some(win), Some(bounds)) = (
        app.get_webview_window("main"),
        app.try_state::<WindowBoundsState>(),
    ) {
        flush_window_bounds(&win, &bounds);
        let _ = win.hide();
    }

    let first_time = app
        .try_state::<TrayState>()
        .map(|state| !state.hint_shown.swap(true, Ordering::SeqCst))
        .unwrap_or(false);

    if first_time {
        if let Some(flag_path) = tray_hint_flag_path() {
            std::thread::Builder::new()
                .name("ed-tray-hint-flag".into())
                .spawn(move || {
                    if let Some(parent) = flag_path.parent() {
                        let _ = fs::create_dir_all(parent);
                    }
                    let _ = fs::write(flag_path, b"1");
                })
                .ok();
        }
        let has_custom = app
            .try_state::<TrayState>()
            .and_then(|state| state.custom_tooltip.lock().ok().map(|g| g.is_some()))
            .unwrap_or(false);
        if !has_custom {
            if let Some(tray) = app.tray_by_id(MAIN_TRAY_ID) {
                let _ = tray.set_tooltip(Some(FIRST_HIDE_TRAY_TOOLTIP));
            }
        }
    }

    let _ = app.emit(
        "tray://minimized-to-tray",
        TrayMinimizeHintPayload {
            first_time,
            title: "已最小化到系统托盘",
            message: "Every Downloader 仍在后台运行，单击托盘图标可随时恢复主窗口，右键可控制任务或退出软件。",
        },
    );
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
    hide_main_window_to_tray(&app);
}

fn open_directory_in_explorer(dir: &Path) -> bool {
    if !dir.is_dir() {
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

fn default_download_dir_fallback() -> Option<PathBuf> {
    let home = std::env::var("USERPROFILE")
        .ok()
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())?;
    let downloads = PathBuf::from(home).join("Downloads");
    let app_downloads = downloads.join("EveryDownloader");
    if app_downloads.is_dir() {
        Some(app_downloads)
    } else if downloads.is_dir() {
        Some(downloads)
    } else {
        None
    }
}

fn open_download_directory_from_tray(app: &AppHandle) {
    let info = app.try_state::<SidecarState>().map(|s| s.info());
    tauri::async_runtime::spawn(async move {
        if let Some(info) = info {
            if info.port > 0 {
                if let Ok(client) = reqwest::Client::builder()
                    .no_proxy()
                    .timeout(Duration::from_secs(4))
                    .build()
                {
                    let endpoint = format!("http://127.0.0.1:{}/api/system/open", info.port);
                    let mut req = client.post(endpoint).json(&serde_json::json!({
                        "target_type": "download_dir",
                        "target": ""
                    }));
                    if !info.token.is_empty() {
                        req = req.header("X-ED-Token", &info.token);
                    }
                    if let Ok(resp) = req.send().await {
                        if resp.status().is_success() {
                            if let Ok(body) = resp.json::<serde_json::Value>().await {
                                if body.get("ok").and_then(|v| v.as_bool()) == Some(true) {
                                    return;
                                }
                            }
                        }
                    }
                }
            }
        }
        if let Some(fallback) = default_download_dir_fallback() {
            let _ = open_directory_in_explorer(&fallback);
        }
    });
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

/// 组装 Sidecar 启动命令：仅通过环境变量 ED_SESSION_TOKEN 传递会话令牌，不暴露于命令行参数。
fn build_sidecar_command(port: u16, token: &str) -> Option<Command> {
    let port_arg = port.to_string();
    let mut cmd = if let Some(bin) = locate_bundled_sidecar() {
        let mut c = Command::new(bin);
        c.args(["--port", &port_arg]);
        c
    } else {
        let core_dir = PathBuf::from("../../core");
        if !core_dir.exists() {
            return None;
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
            &port_arg,
        ]);
        c
    };

    cmd.arg("--exit-with-parent")
        .env("ED_SESSION_TOKEN", token)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());

    #[cfg(windows)]
    cmd.creation_flags(CREATE_NO_WINDOW);

    Some(cmd)
}

/// 持续读取 Sidecar stdout：识别 READY:<port> 后继续抽干剩余输出直至进程退出，避免 broken pipe。
fn pump_sidecar_stdout<R: Read>(stdout: R, ready_tx: mpsc::Sender<u16>) {
    let mut reader = BufReader::new(stdout);
    let mut line = Vec::new();
    loop {
        line.clear();
        match reader.read_until(b'\n', &mut line) {
            Ok(0) | Err(_) => return,
            Ok(_) => {
                let text = String::from_utf8_lossy(&line);
                if let Some(raw) = text.trim().strip_prefix("READY:") {
                    if let Ok(port) = raw.parse::<u16>() {
                        let _ = ready_tx.send(port);
                        break;
                    }
                }
            }
        }
    }
    let _ = io::copy(&mut reader, &mut io::sink());
}

fn open_truncated_log(path: &Path) -> io::Result<fs::File> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    OpenOptions::new()
        .create(true)
        .write(true)
        .truncate(true)
        .open(path)
}

/// 将 Sidecar stderr 写入日志文件（启动时覆盖截断，并在运行期限制单文件体积，超限后轮转至 .1.log）。
fn write_capped_log<R: Read>(mut reader: R, log_path: Option<&Path>, max_bytes: u64) {
    let mut file = log_path.and_then(|p| open_truncated_log(p).ok());
    let mut written: u64 = 0;
    let mut buf = [0u8; 8192];

    loop {
        let Ok(n) = reader.read(&mut buf) else {
            break;
        };
        if n == 0 {
            break;
        }
        let chunk = &buf[..n];
        if let (Some(path), Some(f)) = (log_path, file.as_mut()) {
            if max_bytes > 0 && written.saturating_add(n as u64) > max_bytes {
                let _ = f.flush();
                drop(file.take());
                let backup = path.with_extension("1.log");
                let _ = fs::remove_file(&backup);
                let _ = fs::rename(path, &backup);
                file = open_truncated_log(path).ok();
                written = 0;
            }
            if let Some(active) = file.as_mut() {
                let slice = if max_bytes > 0 && (chunk.len() as u64) > max_bytes {
                    &chunk[chunk.len() - max_bytes as usize..]
                } else {
                    chunk
                };
                if active.write_all(slice).is_ok() {
                    written = written.saturating_add(slice.len() as u64);
                }
            }
        }
    }
    if let Some(mut f) = file {
        let _ = f.flush();
    }
}

fn terminate_child(child: &mut Child) {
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

/// 优雅回收 Sidecar 子进程，避免 Windows 僵尸进程残留
fn stop_sidecar(app: &AppHandle) {
    let Some(state) = app.try_state::<SidecarState>() else {
        return;
    };
    state.shutting_down.store(true, Ordering::SeqCst);
    state.mark_ready();
    let child = state
        .child
        .lock()
        .ok()
        .and_then(|mut guard| guard.take());
    if let Some(mut child) = child {
        terminate_child(&mut child);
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

/// 异步拉起本地 FastAPI Sidecar，避免阻塞主窗口初始化与首屏渲染。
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

    let should_spawn = !cfg!(debug_assertions) && std::env::var("ED_EXTERNAL_BACKEND").is_err();
    let state = SidecarState {
        info: Arc::new(Mutex::new(SidecarInfo {
            port: initial_port,
            token: token.clone(),
        })),
        ready: Arc::new((Mutex::new(!should_spawn), Condvar::new())),
        child: Arc::new(Mutex::new(None)),
        shutting_down: Arc::new(AtomicBool::new(false)),
    };

    if should_spawn {
        let launcher_state = state.clone();
        std::thread::Builder::new()
            .name("ed-sidecar-launcher".into())
            .spawn(move || {
                let Some(mut cmd) = build_sidecar_command(initial_port, &token) else {
                    launcher_state.mark_ready();
                    return;
                };
                let Ok(mut child) = cmd.spawn() else {
                    launcher_state.mark_ready();
                    return;
                };

                if let Some(stderr) = child.stderr.take() {
                    let log_path = sidecar_stderr_log_path();
                    let _ = std::thread::Builder::new()
                        .name("ed-sidecar-stderr".into())
                        .spawn(move || {
                            write_capped_log(stderr, log_path.as_deref(), MAX_STDERR_LOG_BYTES);
                        });
                }

                let rx = child.stdout.take().map(|stdout| {
                    let (tx, rx) = mpsc::channel::<u16>();
                    let _ = std::thread::Builder::new()
                        .name("ed-sidecar-stdout".into())
                        .spawn(move || pump_sidecar_stdout(stdout, tx));
                    rx
                });

                {
                    let Ok(mut child_guard) = launcher_state.child.lock() else {
                        terminate_child(&mut child);
                        launcher_state.mark_ready();
                        return;
                    };
                    if launcher_state.shutting_down.load(Ordering::SeqCst) {
                        drop(child_guard);
                        terminate_child(&mut child);
                        launcher_state.mark_ready();
                        return;
                    }
                    *child_guard = Some(child);
                }

                if let Some(rx) = rx {
                    if let Ok(ready_port) = rx.recv_timeout(SIDECAR_READY_TIMEOUT) {
                        if let Ok(mut info) = launcher_state.info.lock() {
                            info.port = ready_port;
                        }
                    }
                }
                launcher_state.mark_ready();
            })
            .ok();
    }

    state
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let initial_bounds = load_window_bounds();
    let bounds_state = WindowBoundsState::new(initial_bounds.clone().unwrap_or(WindowBounds {
        width: 1280,
        height: 820,
        x: 120,
        y: 80,
        maximized: false,
    }));
    let tray_state = TrayState::load();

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
        .manage(tray_state)
        .invoke_handler(tauri::generate_handler![
            get_sidecar_info,
            update_tray_tooltip,
            cloud_login::open_cloud_login,
            cloud_login::finish_cloud_login,
            cloud_login::cancel_cloud_login,
            music_login::open_music_login,
            music_login::finish_music_login,
            music_login::cancel_music_login,
            window_minimize,
            window_toggle_maximize,
            window_is_maximized,
            window_start_dragging,
            window_hide_to_tray,
            install_update_msi
        ])
        .setup(move |app| {
            let show_item = MenuItem::with_id(app, "show", "显示主窗口", true, None::<&str>)?;
            let open_dir_item =
                MenuItem::with_id(app, "open_download_dir", "打开下载目录", true, None::<&str>)?;
            let sep_top = PredefinedMenuItem::separator(app)?;
            let pause_all_item =
                MenuItem::with_id(app, "pause_all", "全部暂停", true, None::<&str>)?;
            let resume_all_item =
                MenuItem::with_id(app, "resume_all", "全部恢复", true, None::<&str>)?;
            let toggle_clip_item = MenuItem::with_id(
                app,
                "toggle_clipboard_sniff",
                "切换剪贴板监听",
                true,
                None::<&str>,
            )?;
            let sep_bottom = PredefinedMenuItem::separator(app)?;
            let quit_item = MenuItem::with_id(app, "quit", "退出软件", true, None::<&str>)?;
            let menu = Menu::with_items(
                app,
                &[
                    &show_item,
                    &open_dir_item,
                    &sep_top,
                    &pause_all_item,
                    &resume_all_item,
                    &toggle_clip_item,
                    &sep_bottom,
                    &quit_item,
                ],
            )?;

            let mut tray_builder = TrayIconBuilder::with_id(MAIN_TRAY_ID)
                .menu(&menu)
                .tooltip(DEFAULT_TRAY_TOOLTIP)
                .on_menu_event(|app, event| match event.id.as_ref() {
                    "show" => {
                        show_main_window(app);
                        let _ = app.emit("tray://show-main", ());
                    }
                    "open_download_dir" => open_download_directory_from_tray(app),
                    "pause_all" => {
                        let _ = app.emit("tray://pause-all", ());
                    }
                    "resume_all" => {
                        let _ = app.emit("tray://resume-all", ());
                    }
                    "toggle_clipboard_sniff" => {
                        let _ = app.emit("tray://toggle-clipboard-sniff", ());
                    }
                    "quit" => {
                        if let (Some(win), Some(bounds)) = (
                            app.get_webview_window("main"),
                            app.try_state::<WindowBoundsState>(),
                        ) {
                            flush_window_bounds(&win, &bounds);
                            bounds.shutdown();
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
                    capture_window_bounds_debounced(&win, &bounds);
                }
            }
            WindowEvent::CloseRequested { api, .. } if window.label().starts_with("cloud-login-") => {
                // 登录完成后允许关窗返回设置，等用户确认或取消时再销毁会话。
                api.prevent_close();
                let _ = window.hide();
                show_main_window(window.app_handle());
            }
            WindowEvent::CloseRequested { api, .. } if window.label() == "main" => {
                // 默认关闭按钮最小化到系统托盘，保持后台下载
                api.prevent_close();
                hide_main_window_to_tray(window.app_handle());
            }
            WindowEvent::DragDrop(DragDropEvent::Enter { paths, .. })
                if window.label() == "main" =>
            {
                let _ = window.app_handle().emit(
                    "desktop://file-drag-enter",
                    FileDragEnterPayload { count: paths.len() },
                );
            }
            WindowEvent::DragDrop(DragDropEvent::Leave) if window.label() == "main" => {
                let _ = window.app_handle().emit("desktop://file-drag-leave", ());
            }
            WindowEvent::DragDrop(DragDropEvent::Drop { paths, .. })
                if window.label() == "main" =>
            {
                let _ = window
                    .app_handle()
                    .emit("desktop://file-drop", collect_dropped_media_paths(paths));
            }
            WindowEvent::DragDrop(_) => {}
            _ => {}
        })
        .build(tauri::generate_context!())
        .expect("启动 Every Downloader 桌面壳失败");

    // 单实例插件在 build 阶段完成判定，首次窗口在 run 阶段创建；Sidecar 异步启动不阻塞渲染。
    app.manage(start_sidecar());
    app.run(|app_handle, event| {
        if let RunEvent::ExitRequested { .. } | RunEvent::Exit = event {
            if let (Some(win), Some(bounds)) = (
                app_handle.get_webview_window("main"),
                app_handle.try_state::<WindowBoundsState>(),
            ) {
                flush_window_bounds(&win, &bounds);
                bounds.shutdown();
            }
            stop_sidecar(app_handle);
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    fn sample_bounds(width: u32) -> WindowBounds {
        WindowBounds {
            width,
            height: 820,
            x: 100,
            y: 80,
            maximized: false,
        }
    }

    #[test]
    fn sidecar_command_uses_env_token_not_cli_arg() {
        // 如果测试所在目录存在 ../../core（仓库结构），可验证参数与环境变量契约
        if !Path::new("../../core").exists() && locate_bundled_sidecar().is_none() {
            return;
        }
        let cmd = build_sidecar_command(19999, "secret-token-xyz")
            .expect("should build sidecar command in workspace");
        let args: Vec<String> = cmd
            .get_args()
            .map(|a| a.to_string_lossy().into_owned())
            .collect();
        assert!(!args.iter().any(|a| a == "--token" || a == "secret-token-xyz"));
        assert!(args.iter().any(|a| a == "--port"));
        assert!(args.iter().any(|a| a == "19999"));
        assert!(args.iter().any(|a| a == "--exit-with-parent"));

        let envs: Vec<(String, Option<String>)> = cmd
            .get_envs()
            .map(|(k, v)| {
                (
                    k.to_string_lossy().into_owned(),
                    v.map(|val| val.to_string_lossy().into_owned()),
                )
            })
            .collect();
        assert!(envs
            .iter()
            .any(|(k, v)| k == "ED_SESSION_TOKEN" && v.as_deref() == Some("secret-token-xyz")));
    }

    #[test]
    fn stdout_pump_emits_ready_port_and_drains_remaining_output() {
        let payload = b"booting...\nREADY:24567\nINFO: request 1\nINFO: request 2\n";
        let mut cursor = Cursor::new(&payload[..]);
        let (tx, rx) = mpsc::channel();
        pump_sidecar_stdout(&mut cursor, tx);
        assert_eq!(rx.recv_timeout(Duration::from_secs(1)).unwrap(), 24567);
        assert_eq!(cursor.position() as usize, payload.len());
    }

    #[test]
    fn stderr_log_truncates_on_start_and_rotates_at_limit() {
        let temp_dir = std::env::temp_dir().join(format!("ed-tauri-test-{}", uuid::Uuid::new_v4()));
        fs::create_dir_all(&temp_dir).unwrap();
        let log_path = temp_dir.join("sidecar-stderr.log");
        let backup_path = temp_dir.join("sidecar-stderr.1.log");

        // 先写入旧日志，确认下次启动会覆盖截断
        fs::write(&log_path, b"stale old log content").unwrap();
        let short_data = Cursor::new(b"fresh-line\n");
        write_capped_log(short_data, Some(&log_path), 1024);
        assert_eq!(fs::read(&log_path).unwrap(), b"fresh-line\n");

        // 超出上限时应轮转到 .1.log，保持当前日志不超过上限
        let large_data = vec![b'A'; 150];
        write_capped_log(Cursor::new(large_data), Some(&log_path), 100);
        assert!(backup_path.is_file());
        assert!(fs::metadata(&log_path).unwrap().len() <= 100);

        let _ = fs::remove_dir_all(&temp_dir);
    }

    #[test]
    fn window_bounds_debounce_coalesces_writes_and_flushes_immediately() {
        let writes: Arc<Mutex<Vec<WindowBounds>>> = Arc::new(Mutex::new(Vec::new()));
        let writes_ref = Arc::clone(&writes);
        let state = WindowBoundsState::with_writer(
            sample_bounds(1280),
            Arc::new(move |b| {
                writes_ref.lock().unwrap().push(b.clone());
            }),
        );

        state.schedule_save(sample_bounds(1300));
        state.schedule_save(sample_bounds(1320));
        state.schedule_save(sample_bounds(1360));
        // 防抖窗口内尚未落盘
        std::thread::sleep(Duration::from_millis(80));
        assert!(writes.lock().unwrap().is_empty());

        // 超过 500ms 后仅写入最后一次尺寸
        std::thread::sleep(Duration::from_millis(550));
        {
            let recorded = writes.lock().unwrap();
            assert_eq!(recorded.len(), 1);
            assert_eq!(recorded[0].width, 1360);
        }

        // 关闭时立即 flush 最新状态，不等待防抖定时器
        state.schedule_save(sample_bounds(1440));
        state.flush(Some(sample_bounds(1500)));
        {
            let recorded = writes.lock().unwrap();
            assert_eq!(recorded.len(), 2);
            assert_eq!(recorded[1].width, 1500);
        }
        state.shutdown();
    }

    #[test]
    fn sanitize_tray_tooltip_strips_controls_and_truncates() {
        assert_eq!(sanitize_tray_tooltip("   \n\t  "), DEFAULT_TRAY_TOOLTIP);
        assert_eq!(
            sanitize_tray_tooltip("Every\nDownloader\x07  ·  2 项下载中"),
            "Every Downloader · 2 项下载中"
        );
        let long = "x".repeat(200);
        assert_eq!(sanitize_tray_tooltip(&long).chars().count(), MAX_TRAY_TOOLTIP_CHARS);
    }

    #[test]
    fn validate_update_msi_path_enforces_dir_bounds_and_magic() {
        let base = std::env::temp_dir().join(format!("ed-update-test-{}", uuid::Uuid::new_v4()));
        let updates = base.join("updates");
        let outside = base.join("outside");
        fs::create_dir_all(&updates).unwrap();
        fs::create_dir_all(&outside).unwrap();

        let valid_msi = updates.join("EveryDownloader_1.1.0_x64.msi");
        let mut payload = MSI_OLE_MAGIC.to_vec();
        payload.extend_from_slice(&[0u8; 64]);
        fs::write(&valid_msi, &payload).unwrap();

        assert!(validate_update_msi_path(&valid_msi.to_string_lossy(), &updates).is_ok());

        let bad_magic = updates.join("bad.msi");
        fs::write(&bad_magic, b"NOT_AN_MSI_PAYLOAD").unwrap();
        assert!(validate_update_msi_path(&bad_magic.to_string_lossy(), &updates).is_err());

        let wrong_ext = updates.join("script.exe");
        fs::write(&wrong_ext, &payload).unwrap();
        assert!(validate_update_msi_path(&wrong_ext.to_string_lossy(), &updates).is_err());

        let outside_msi = outside.join("evil.msi");
        fs::write(&outside_msi, &payload).unwrap();
        assert!(validate_update_msi_path(&outside_msi.to_string_lossy(), &updates).is_err());

        let traversal = format!("{}\\..\\outside\\evil.msi", updates.to_string_lossy());
        assert!(validate_update_msi_path(&traversal, &updates).is_err());
        assert!(validate_update_msi_path(r"\\evil-server\share\update.msi", &updates).is_err());

        let _ = fs::remove_dir_all(&base);
    }

    #[test]
    fn collect_dropped_media_paths_filters_files_and_expands_folders() {
        let base = std::env::temp_dir().join(format!("ed-drop-test-{}", uuid::Uuid::new_v4()));
        let media_dir = base.join("album");
        let empty_dir = base.join("empty");
        let nested_dir = media_dir.join("sub");
        fs::create_dir_all(&nested_dir).unwrap();
        fs::create_dir_all(&empty_dir).unwrap();

        let video = base.join("demo.mp4");
        let exe = base.join("setup.exe");
        let lnk = base.join("shortcut.lnk");
        let audio = media_dir.join("track.FLAC");
        let nested_mkv = nested_dir.join("clip.mkv");
        let note = media_dir.join("readme.txt");
        let empty_note = empty_dir.join("notes.md");

        for p in [&video, &exe, &lnk, &audio, &nested_mkv, &note, &empty_note] {
            fs::write(p, b"test").unwrap();
        }

        let payload = collect_dropped_media_paths(&[
            video.clone(),
            video.clone(),
            exe,
            lnk,
            media_dir,
            empty_dir,
            base.join("missing.mp4"),
        ]);

        assert_eq!(payload.paths.len(), 3);
        assert!(payload.paths.contains(&video.to_string_lossy().to_string()));
        assert!(payload.paths.contains(&audio.to_string_lossy().to_string()));
        assert!(payload.paths.contains(&nested_mkv.to_string_lossy().to_string()));
        // exe、lnk、空媒体目录、不存在路径 各计 1 次忽略
        assert_eq!(payload.ignored, 4);

        let _ = fs::remove_dir_all(&base);
    }
}
