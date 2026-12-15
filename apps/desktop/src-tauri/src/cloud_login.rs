use crate::SidecarState;
use serde::Deserialize;
use serde_json::{json, Value};
use std::{collections::HashMap, sync::LazyLock, time::Duration};
use tauri::{
    webview::NewWindowResponse, Manager, State, Url, WebviewUrl, WebviewWindow,
    WebviewWindowBuilder,
};
use uuid::Uuid;

#[derive(Deserialize)]
struct LoginSite {
    url: Url,
    session: Option<SiteSession>,
}

#[derive(Deserialize)]
struct SiteSession {
    url: Url,
    domains: Vec<String>,
    cookies: Vec<String>,
}

static SITES: LazyLock<HashMap<String, LoginSite>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../cloud-login-sites.json")).expect("网盘登录站点配置无效")
});

/// 只接受主窗口发起的登录，窗口标识绑定平台与单次登录编号。
fn login_target(
    caller: &WebviewWindow,
    platform: &str,
    login_id: &str,
) -> Result<(&'static LoginSite, &'static SiteSession, String), String> {
    if caller.label() != "main" {
        return Err("请从主窗口的网盘设置登录。".into());
    }
    let site = SITES.get(platform).ok_or("未知网盘平台。")?;
    let session = site
        .session
        .as_ref()
        .ok_or("此平台需要在设置中填写访问凭证。")?;
    let id = Uuid::parse_str(login_id).map_err(|_| "本次登录已失效，请重新打开登录页。")?;
    Ok((site, session, format!("cloud-login-{platform}-{id}")))
}

/// 仅允许在官方 HTTPS 站点及其登录服务间跳转。
fn allowed_navigation(url: &Url, session: &SiteSession) -> bool {
    url.scheme() == "https"
        && url.host_str().is_some_and(|host| {
            session.domains.iter().any(|domain| {
                host == domain
                    || host
                        .strip_suffix(domain.as_str())
                        .is_some_and(|prefix| prefix.ends_with('.'))
            })
        })
}

/// 以专用无痕窗口登录官网，重复打开时回到同一次登录。
#[tauri::command]
pub async fn open_cloud_login(
    window: WebviewWindow,
    platform: String,
    login_id: String,
) -> Result<(), String> {
    let (site, session, label) = login_target(&window, &platform, &login_id)?;
    let app = window.app_handle();
    if let Some(existing) = app.get_webview_window(&label) {
        existing
            .show()
            .and_then(|_| existing.set_focus())
            .map_err(|_| "无法显示登录窗口。")?;
        return Ok(());
    }
    let directory = app
        .path()
        .app_local_data_dir()
        .map_err(|_| "无法打开登录窗口的数据目录。")?
        .join("cloud-login")
        .join(&platform);
    let host = site.url.host_str().unwrap_or_default();
    let popup_app = app.clone();
    let popup_label = label.clone();
    WebviewWindowBuilder::new(app, label, WebviewUrl::External(site.url.clone()))
        .title(format!("网盘登录 · {host} · 完成后关闭此窗口并返回设置"))
        .inner_size(960.0, 720.0)
        .center()
        .incognito(true)
        .data_directory(directory)
        .on_navigation(move |url| allowed_navigation(url, session))
        .on_new_window(move |url, _| {
            if allowed_navigation(&url, session) {
                if let Some(page) = popup_app.get_webview_window(&popup_label) {
                    let _ = page.navigate(url);
                }
            }
            NewWindowResponse::Deny
        })
        .build()
        .map_err(|_| "无法打开网盘登录窗口。请重试或手动填写凭证。")?;
    Ok(())
}

/// 用户确认后，仅将本次窗口中该网盘需要的会话交给本机验证，前端只收到账号名称。
#[tauri::command]
pub async fn finish_cloud_login(
    window: WebviewWindow,
    state: State<'_, SidecarState>,
    platform: String,
    login_id: String,
    name: String,
    is_default: bool,
) -> Result<String, String> {
    let (_, session, label) = login_target(&window, &platform, &login_id)?;
    let page = window
        .app_handle()
        .get_webview_window(&label)
        .ok_or("登录窗口已关闭，请重新打开登录页。")?;
    let cookies = page
        .cookies_for_url(session.url.clone())
        .map_err(|_| "无法读取这次登录，请重试或手动填写凭证。")?;
    let credential = cookies
        .iter()
        .filter(|cookie| {
            !cookie.value().is_empty()
                && session
                    .cookies
                    .iter()
                    .any(|name| name.eq_ignore_ascii_case(cookie.name()))
        })
        .map(|cookie| format!("{}={}", cookie.name(), cookie.value()))
        .collect::<Vec<_>>()
        .join("; ");
    if credential.is_empty() {
        return Err("尚未取得登录会话。请打开登录页完成登录，再点一键登录。".into());
    }
    let client = reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(45))
        .build()
        .map_err(|_| "无法连接本地服务。")?;
    let sidecar = state.info();
    let endpoint = format!(
        "http://127.0.0.1:{}/api/cloud/accounts/login",
        sidecar.port
    );
    let response = client
        .post(endpoint)
        .header("X-ED-Token", &sidecar.token)
        .json(&json!({
            "login_id": login_id,
            "platform": platform,
            "credential": credential,
            "name": name,
            "is_default": is_default,
        }))
        .send()
        .await
        .map_err(|_| "本地服务尚未返回登录结果，请重试。")?;
    let ok = response.status().is_success();
    let result: Value = response
        .json()
        .await
        .map_err(|_| "无法读取登录结果，请重试。")?;
    if !ok {
        return Err(result["detail"]
            .as_str()
            .unwrap_or("网盘登录验证失败，请重新登录。")
            .to_owned());
    }
    let name = result["name"]
        .as_str()
        .ok_or("本地服务未返回账号名称，请重试。")?;
    let _ = page.destroy();
    Ok(name.to_owned())
}

/// 放弃本次登录时销毁独立窗口及无痕会话。
#[tauri::command]
pub async fn cancel_cloud_login(
    window: WebviewWindow,
    platform: String,
    login_id: String,
) -> Result<(), String> {
    let (_, _, label) = login_target(&window, &platform, &login_id)?;
    if let Some(page) = window.app_handle().get_webview_window(&label) {
        page.destroy().map_err(|_| "无法关闭登录窗口。")?;
    }
    Ok(())
}
