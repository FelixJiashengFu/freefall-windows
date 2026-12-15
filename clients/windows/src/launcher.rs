//! Safe Windows app and folder launcher resolution (`open "Name"`).
//! Pure Rust and OS-neutral so every rule is unit-tested on any OS.

use std::path::{Path, PathBuf};

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum LaunchTarget {
    App { executable: String },
    Folder { path: String },
}

const METACHARS: &[char] = &['&', '|', ';', '>', '<', '^', '%', '$', '`', '\r', '\n'];

fn friendly_exe(name_lower: &str) -> Option<&'static str> {
    match name_lower {
        "notepad" | "记事本" => Some("notepad.exe"),
        "calc" | "calculator" | "计算器" => Some("calc.exe"),
        "paint" | "mspaint" | "画图" => Some("mspaint.exe"),
        "explorer" | "file explorer" | "files" | "文件资源管理器" | "资源管理器" => Some("explorer.exe"),
        "terminal" | "windows terminal" | "wt" | "终端" => Some("wt.exe"),
        "powershell" | "windows powershell" => Some("powershell.exe"),
        "cmd" | "command prompt" | "命令提示符" => Some("cmd.exe"),
        "edge" | "microsoft edge" | "msedge" => Some("msedge.exe"),
        "chrome" | "google chrome" => Some("chrome.exe"),
        "firefox" | "mozilla firefox" => Some("firefox.exe"),
        "vscode" | "visual studio code" | "vs code" | "code" => Some("code.cmd"),
        "task manager" | "taskmgr" | "任务管理器" => Some("taskmgr.exe"),
        "snipping tool" | "snippingtool" | "截图工具" => Some("SnippingTool.exe"),
        "wordpad" => Some("wordpad.exe"),
        _ => None,
    }
}

fn known_folder(name_lower: &str, home: Option<&Path>) -> Option<PathBuf> {
    let h = home?;
    let sub = match name_lower {
        "home" | "主目录" => return Some(h.to_path_buf()),
        "desktop" | "桌面" => "Desktop",
        "downloads" | "download" | "下载" => "Downloads",
        "documents" | "docs" | "文档" => "Documents",
        "pictures" | "photos" | "图片" => "Pictures",
        "music" | "音乐" => "Music",
        "videos" | "视频" => "Videos",
        _ => return None,
    };
    Some(h.join(sub))
}

fn reject_unsafe(raw: &str) -> Result<(), String> {
    let s = raw.trim();
    if s.is_empty() {
        return Err("open needs an app or folder name".into());
    }
    if s.chars().any(|c| c.is_control() || METACHARS.contains(&c)) {
        return Err("open refuses shell metacharacters or control chars".into());
    }
    let lower = s.to_ascii_lowercase();
    if lower.contains("://")
        || lower.starts_with("ms-")
        || lower.starts_with("javascript:")
        || lower.starts_with("vbscript:")
        || lower.starts_with("shell:")
        || lower.starts_with("\\\\")
    {
        return Err("open refuses URLs, UNC paths, and protocol schemes".into());
    }
    Ok(())
}

/// Resolve `"Notepad"`, `"Downloads"`, `"~/Projects"`, or `"calc.exe"` safely.
pub fn resolve(raw: &str, home: Option<&Path>, is_dir: impl Fn(&Path) -> bool) -> Result<LaunchTarget, String> {
    reject_unsafe(raw)?;
    let trimmed = raw.trim();
    let lower = trimmed.to_lowercase();

    if let Some(exe) = friendly_exe(&lower) {
        return Ok(LaunchTarget::App {
            executable: exe.to_string(),
        });
    }

    if let Some(folder) = known_folder(&lower, home)
        && is_dir(&folder)
    {
        return Ok(LaunchTarget::Folder {
            path: folder.to_string_lossy().into_owned(),
        });
    }

    if let Some(rest) = trimmed.strip_prefix("~/").or_else(|| trimmed.strip_prefix("~\\")) {
        let Some(h) = home else {
            return Err("open_not_found".into());
        };
        let p = h.join(rest);
        if is_dir(&p) {
            return Ok(LaunchTarget::Folder {
                path: p.to_string_lossy().into_owned(),
            });
        }
        return Err("open_not_found".into());
    }
    if trimmed == "~"
        && let Some(h) = home
        && is_dir(h)
    {
        return Ok(LaunchTarget::Folder {
            path: h.to_string_lossy().into_owned(),
        });
    }

    let p = Path::new(trimmed);
    if (trimmed.contains('\\') || trimmed.contains('/') || trimmed.contains(':')) && is_dir(p) {
        return Ok(LaunchTarget::Folder {
            path: trimmed.to_string(),
        });
    }

    // Bare executable name (`notepad.exe`, `myapp.exe`) or plain app token (`notepad`).
    if !trimmed.contains('\\') && !trimmed.contains('/') && !trimmed.contains(':') {
        let exe = if lower.ends_with(".exe") {
            trimmed.to_string()
        } else {
            format!("{trimmed}.exe")
        };
        return Ok(LaunchTarget::App { executable: exe });
    }

    Err("open_not_found".into())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn resolves_friendly_apps_and_known_folders() {
        let home = PathBuf::from(r"C:\Users\runneradmin");
        let is_dir = |p: &Path| {
            p == Path::new(r"C:\Users\runneradmin\Downloads") || p == Path::new(r"C:\Users\runneradmin\Projects")
        };
        assert_eq!(
            resolve("Notepad", Some(&home), is_dir).unwrap(),
            LaunchTarget::App {
                executable: "notepad.exe".into()
            }
        );
        assert_eq!(
            resolve("Calculator", Some(&home), is_dir).unwrap(),
            LaunchTarget::App {
                executable: "calc.exe".into()
            }
        );
        assert_eq!(
            resolve("Downloads", Some(&home), is_dir).unwrap(),
            LaunchTarget::Folder {
                path: r"C:\Users\runneradmin\Downloads".into()
            }
        );
        assert_eq!(
            resolve("~/Projects", Some(&home), is_dir).unwrap(),
            LaunchTarget::Folder {
                path: r"C:\Users\runneradmin\Projects".into()
            }
        );
    }

    #[test]
    fn refuses_urls_unc_and_shell_metacharacters() {
        let home = PathBuf::from(r"C:\Users\runneradmin");
        for bad in [
            "",
            "https://example.com",
            "file:///C:/Windows",
            "ms-msdt:/id",
            r"\\server\share",
            "notepad & calc",
            "cmd | whoami",
            "a\nb",
        ] {
            assert!(resolve(bad, Some(&home), |_| false).is_err(), "{bad:?}");
        }
    }
}
