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
struct MusicLoginSite {
    url: Url,
    session: MusicSiteSession,
}

#[derive(Deserialize)]
struct MusicSiteSession {
    url: Url,
    endpoint: String,
    domains: Vec<String>,
    cookies: Vec<String>,
}

static MUSIC_SITES: LazyLock<HashMap<String, MusicLoginSite>> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../music-login-sites.json"))
        .expect("音乐登录站点配置无效")
});

/// 只接受主窗口发起的音乐登录，窗口标识绑定平台与单次登录编号。
fn music_login_target(
    caller: &WebviewWindow,
    platform: &str,
    login_id: &str,
) -> Result<(&'static MusicLoginSite, String), String> {
    if caller.label() != "main" {
        return Err("请从主窗口的音乐账号设置发起登录。".into());
    }
    let site = MUSIC_SITES
        .get(platform)
        .ok_or("暂不支持该音乐平台的内置网页登录。")?;
    let id = Uuid::parse_str(login_id).map_err(|_| "本次登录会话已失效，请重新打开登录页。")?;
    Ok((site, format!("music-login-{platform}-{id}")))
}

/// 仅允许在官方 HTTPS 音乐站点及其统一认证域间跳转。
fn allowed_music_navigation(url: &Url, session: &MusicSiteSession) -> bool {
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

/// 打开独立无痕窗口供用户在官网完成网易云或 QQ 音乐登录。
#[tauri::command]
pub async fn open_music_login(
    window: WebviewWindow,
    platform: String,
    login_id: String,
) -> Result<(), String> {
    let (site, label) = music_login_target(&window, &platform, &login_id)?;
    let app = window.app_handle();
    if let Some(existing) = app.get_webview_window(&label) {
        existing
            .show()
            .and_then(|_| existing.set_focus())
            .map_err(|_| "无法显示音乐登录窗口。")?;
        return Ok(());
    }
    let directory = app
        .path()
        .app_local_data_dir()
        .map_err(|_| "无法打开登录窗口的数据目录。")?
        .join("music-login")
        .join(&platform);
    let host = site.url.host_str().unwrap_or_default();
    let popup_app = app.clone();
    let popup_label = label.clone();
    let session = &site.session;
    WebviewWindowBuilder::new(app, label, WebviewUrl::External(site.url.clone()))
        .title(format!(
            "音乐登录 · {host} · 登录后保持此窗口打开，回设置点击「完成登录」"
        ))
        .inner_size(980.0, 740.0)
        .center()
        .incognito(true)
        .data_directory(directory)
        .on_navigation(move |url| allowed_music_navigation(url, session))
        .on_new_window(move |url, _| {
            if allowed_music_navigation(&url, session) {
                if let Some(page) = popup_app.get_webview_window(&popup_label) {
                    let _ = page.navigate(url);
                }
            }
            NewWindowResponse::Deny
        })
        .build()
        .map_err(|_| "无法打开音乐登录窗口。请重试或改用手动导入 Cookie。")?;
    Ok(())
}

/// 从音乐登录窗口提取受控 Cookie 并交由本地 Sidecar 核验与 DPAPI 加密保存。
#[tauri::command]
pub async fn finish_music_login(
    window: WebviewWindow,
    state: State<'_, SidecarState>,
    platform: String,
    login_id: String,
) -> Result<String, String> {
    let (site, label) = music_login_target(&window, &platform, &login_id)?;
    let page = window
        .app_handle()
        .get_webview_window(&label)
        .ok_or("登录窗口已关闭，请重新打开登录窗口完成登录后再点击「完成登录」。")?;

    let mut cookie_map: HashMap<String, String> = HashMap::new();
    for target_url in [site.url.clone(), site.session.url.clone()] {
        let cookies = page
            .cookies_for_url(target_url)
            .map_err(|_| "无法读取这次登录的网页凭证，请重试或改用导入 Cookie。")?;
        for cookie in cookies {
            if cookie.value().is_empty() {
                continue;
            }
            if let Some(canonical) = site
                .session
                .cookies
                .iter()
                .find(|name| name.eq_ignore_ascii_case(cookie.name()))
            {
                cookie_map.insert(canonical.clone(), cookie.value().to_owned());
            }
        }
    }

    let credential = site
        .session
        .cookies
        .iter()
        .filter_map(|name| cookie_map.get(name).map(|val| format!("{name}={val}")))
        .collect::<Vec<_>>()
        .join("; ");
    if credential.is_empty() {
        return Err("尚未检测到已登录的音乐账号凭证，请先在打开的网页内完成登录再点「完成登录」。".into());
    }

    let client = reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_secs(30))
        .build()
        .map_err(|_| "无法连接本地服务。")?;
    let sidecar = state.info();
    let endpoint = format!("http://127.0.0.1:{}{}", sidecar.port, site.session.endpoint);
    let response = client
        .post(endpoint)
        .header("X-ED-Token", &sidecar.token)
        .json(&json!({ "credential": credential }))
        .send()
        .await
        .map_err(|_| "本地服务尚未返回音乐登录验证结果，请重试。")?;
    let ok = response.status().is_success();
    let result: Value = response
        .json()
        .await
        .map_err(|_| "无法解析音乐登录验证结果，请重试。")?;
    if !ok {
        return Err(result["detail"]
            .as_str()
            .unwrap_or("音乐登录验证失败，请确认已完成账号登录后再试。")
            .to_owned());
    }
    let nickname = result["nickname"].as_str().unwrap_or("已登录").to_owned();
    let _ = page.destroy();
    Ok(nickname)
}

/// 关闭并清理音乐网页登录窗口及无痕会话。
#[tauri::command]
pub async fn cancel_music_login(
    window: WebviewWindow,
    platform: String,
    login_id: String,
) -> Result<(), String> {
    let (_, label) = music_login_target(&window, &platform, &login_id)?;
    if let Some(page) = window.app_handle().get_webview_window(&label) {
        page.destroy().map_err(|_| "无法关闭音乐登录窗口。")?;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn music_login_sites_and_domains_valid() {
        assert!(MUSIC_SITES.contains_key("netease"));
        assert!(MUSIC_SITES.contains_key("qqmusic"));
        let netease = &MUSIC_SITES["netease"];
        let qq = &MUSIC_SITES["qqmusic"];
        assert!(allowed_music_navigation(
            &Url::parse("https://music.163.com/login").unwrap(),
            &netease.session
        ));
        assert!(!allowed_music_navigation(
            &Url::parse("https://evil.example.com/").unwrap(),
            &netease.session
        ));
        assert!(allowed_music_navigation(
            &Url::parse("https://graph.qq.com/oauth2.0/show").unwrap(),
            &qq.session
        ));
        assert!(allowed_music_navigation(
            &Url::parse("https://open.weixin.qq.com/connect/qrconnect").unwrap(),
            &qq.session
        ));
    }
}
