//! Read only the providers' local usage reports. Never forward a source object or an I/O error.
use serde_json::{json, Value};
use std::{
    fs::{self, OpenOptions},
    io::{Read, Seek, SeekFrom},
    os::unix::fs::OpenOptionsExt,
    path::{Path, PathBuf},
};

// At most 1 MiB of rollout tails per refresh plus one small Claude history.
// A missing report stays unknown, even when an older report had both windows.
const TAIL_BYTES: u64 = 128 * 1024;
const MAX_ROLLOUTS: usize = 8;

pub(crate) fn snapshot(home: &Path) -> Value {
    json!({
        "codex": codex(&home.join(".codex/sessions")),
        "claude": claude(&home.join("Library/Application Support/Claude/plan-usage-history.json")),
    })
}

fn read_local(path: &Path, tail: bool) -> Option<Vec<u8>> {
    // Darwin <sys/fcntl.h>. Reject symlinks in *any* path component at open time
    // and don't let a FIFO block the worker before we can check its type.
    const O_NOFOLLOW_ANY: i32 = 0x20000000;
    const O_NONBLOCK: i32 = 0x00000004;
    let mut file = OpenOptions::new()
        .read(true)
        .custom_flags(O_NOFOLLOW_ANY | O_NONBLOCK)
        .open(path)
        .ok()?;
    let meta = file.metadata().ok()?;
    if !meta.is_file() || (!tail && meta.len() > TAIL_BYTES) {
        return None;
    }
    let start = meta.len().saturating_sub(TAIL_BYTES);
    file.seek(SeekFrom::Start(start)).ok()?;
    let mut bytes = vec![0; (meta.len() - start) as usize];
    file.read_exact(&mut bytes).ok()?;
    if start > 0 {
        // A tail can start inside a message. Accept only complete JSONL records.
        let first = bytes.iter().position(|&b| b == b'\n')?;
        bytes.drain(..=first);
    }
    Some(bytes)
}

fn window(percent: &Value, reset_seconds: Option<u64>) -> Option<Value> {
    if !(0.0..=100.0).contains(&percent.as_f64()?) {
        return None;
    }
    let reset_ms = reset_seconds
        .filter(|v| (1..=8_640_000_000_000).contains(v))
        .map(|v| v * 1000);
    Some(json!({"usedPct": percent, "resetAtMs": reset_ms}))
}

fn claude(path: &Path) -> Option<Value> {
    let history: Value = serde_json::from_slice(&read_local(path, false)?).ok()?;
    if !matches!(history["version"].as_u64(), Some(1 | 2)) {
        return None;
    }
    let sample = history["samples"]
        .as_array()?
        .iter()
        .filter_map(|s| Some((s["t"].as_u64()?, &s["u"])))
        .filter(|(t, _)| (1..=8_640_000_000_000_000).contains(t))
        .max_by_key(|(t, _)| *t)?;
    let (observed, usage) = sample;
    let session = window(&usage["fh"], None);
    let weekly = window(&usage["sd"], None);
    (session.is_some() || weekly.is_some()).then(|| {
        json!({
            "observedAtMs": observed, "session": session, "weekly": weekly, "plan":null
        })
    })
}

// Directory names are zero-padded. Visit only recent day folders, including
// sessions started on a previous date that are still being written to.
fn date_dirs(root: &Path, digits: usize) -> Vec<PathBuf> {
    let mut dirs: Vec<_> = fs::read_dir(root)
        .into_iter()
        .flatten()
        .take(64)
        .flatten()
        .filter(|e| {
            let name = e.file_name();
            name.len() == digits
                && name.as_encoded_bytes().iter().all(u8::is_ascii_digit)
                && e.file_type().is_ok_and(|t| t.is_dir())
        })
        .map(|e| e.path())
        .collect();
    dirs.sort_unstable_by(|a, b| b.cmp(a));
    dirs
}

fn codex(root: &Path) -> Option<Value> {
    if root.is_symlink() || root.parent()?.is_symlink() {
        return None;
    }
    let days = date_dirs(root, 4)
        .into_iter()
        .take(2)
        .flat_map(|year| date_dirs(&year, 2).into_iter().take(2))
        .flat_map(|month| date_dirs(&month, 2))
        .take(3);
    let mut files: Vec<_> = days
        .flat_map(|day| fs::read_dir(day).into_iter().flatten().take(512))
        .flatten()
        .filter_map(|entry| {
            let name = entry.file_name();
            let name = name.to_str()?;
            if !name.starts_with("rollout-")
                || !name.ends_with(".jsonl")
                || !entry.file_type().ok()?.is_file()
            {
                return None;
            }
            Some((entry.metadata().ok()?.modified().ok()?, entry.path()))
        })
        .collect();
    files.sort_unstable_by(|a, b| b.0.cmp(&a.0));
    files
        .into_iter()
        .take(MAX_ROLLOUTS)
        .filter_map(|(_, path)| {
            let bytes = read_local(&path, true)?;
            bytes
                .split(|&b| b == b'\n')
                .filter_map(codex_event)
                .max_by_key(|(t, _)| *t)
        })
        .max_by_key(|(t, _)| *t)
        .map(|(_, value)| value)
}

fn codex_event(line: &[u8]) -> Option<(u64, Value)> {
    let text = std::str::from_utf8(line).ok()?;
    if !text.contains("\"token_count\"") || !text.contains("\"event_msg\"") {
        return None;
    }
    let event: Value = serde_json::from_str(text).ok()?;
    let payload = &event["payload"];
    let limits = &payload["rate_limits"];
    if event["type"] != "event_msg"
        || payload["type"] != "token_count"
        || limits["limit_id"] != "codex"
    {
        return None;
    }
    let observed = utc_millis(event["timestamp"].as_str()?)?;
    let by_duration = |minutes: u64| {
        let w = [&limits["primary"], &limits["secondary"]]
            .into_iter()
            .find(|w| {
                w["window_minutes"]
                    .as_u64()
                    .or_else(|| w["window_duration_mins"].as_u64())
                    == Some(minutes)
            })?;
        window(&w["used_percent"], w["resets_at"].as_u64())
    };
    let session = by_duration(300);
    let weekly = by_duration(10080);
    let plan = limits["plan_type"].as_str().filter(|s| {
        matches!(
            *s,
            "free" | "go" | "plus" | "pro" | "team" | "business" | "enterprise" | "edu"
        )
    });
    let report = (session.is_some() || weekly.is_some()).then(|| {
        json!({
            "observedAtMs":observed, "session":session, "weekly":weekly, "plan":plan
        })
    });
    Some((observed, report.unwrap_or(Value::Null)))
}

// Rollout timestamps use UTC, e.g. 2026-12-16T15:22:30.456Z.
// File mtimes include unrelated activity and must not make an old sample look fresh.
fn utc_millis(text: &str) -> Option<u64> {
    let (date, time) = text.strip_suffix('Z')?.split_once('T')?;
    let (clock, fraction) = time.split_once('.').unwrap_or((time, "000"));
    let number = |s: &str, width| {
        (s.len() == width && s.bytes().all(|b| b.is_ascii_digit()))
            .then(|| s.parse::<u64>().ok())?
    };
    let [y, m, d] = date.split('-').collect::<Vec<_>>().try_into().ok()?;
    let [h, min, s] = clock.split(':').collect::<Vec<_>>().try_into().ok()?;
    let (y, m, d) = (number(y, 4)?, number(m, 2)?, number(d, 2)?);
    let (h, min, s) = (number(h, 2)?, number(min, 2)?, number(s, 2)?);
    if y < 1970
        || !(1..=12).contains(&m)
        || h >= 24
        || min >= 60
        || s >= 60
        || !(1..=9).contains(&fraction.len())
    {
        return None;
    }
    let leap = y % 4 == 0 && (y % 100 != 0 || y % 400 == 0);
    let months = [
        31,
        28 + u64::from(leap),
        31,
        30,
        31,
        30,
        31,
        31,
        30,
        31,
        30,
        31,
    ];
    let month = (m - 1) as usize;
    if !(1..=months[month]).contains(&d) {
        return None;
    }
    let leaps = |year: u64| year / 4 - year / 100 + year / 400;
    let days =
        365 * (y - 1970) + leaps(y - 1) - leaps(1969) + months[..month].iter().sum::<u64>() + d - 1;
    let ms = number(fraction, fraction.len())? * 1000 / 10u64.pow(fraction.len() as u32);
    Some((((days * 24 + h) * 60 + min) * 60 + s) * 1000 + ms)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::{fs, os::unix::fs::symlink};

    struct TempHome(PathBuf);

    impl TempHome {
        fn path(&self) -> &Path {
            &self.0
        }
    }

    impl Drop for TempHome {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn fixture_home() -> TempHome {
        use std::{os::unix::fs::DirBuilderExt, sync::atomic::{AtomicUsize, Ordering}, time::SystemTime};
        static NEXT_HOME: AtomicUsize = AtomicUsize::new(0);
        let id = NEXT_HOME.fetch_add(1, Ordering::Relaxed);
        let stamp = SystemTime::now().duration_since(SystemTime::UNIX_EPOCH).unwrap().as_nanos();
        let base = std::env::temp_dir().canonicalize().unwrap();
        let path = base.join(format!("kestir-usage-{}-{stamp}-{id}", std::process::id()));
        fs::DirBuilder::new().mode(0o700).create(&path).unwrap();
        TempHome(path)
    }

    fn event(timestamp: &str, primary: Value, secondary: Value) -> Value {
        json!({"timestamp":timestamp,"type":"event_msg","payload":{
            "type":"token_count","info":{"private":"hidden"},
            "rate_limits":{"limit_id":"codex","primary":primary,"secondary":secondary,"plan_type":"pro"}
        }})
    }

    #[test]
    fn newest_codex_event_wins_across_files_without_filling_missing_windows() {
        let home = fixture_home();
        let day = home.path().join(".codex/sessions/2026/12/15");
        let later_day = day.with_file_name("16");
        fs::create_dir_all(&day).unwrap();
        fs::create_dir_all(&later_day).unwrap();
        let weekly = json!({"window_minutes":10080,"used_percent":42.5,"resets_at":1797500000});
        let session = json!({"window_minutes":300,"used_percent":90});
        let older = event("2026-12-16T15:22:30.455Z", session, weekly.clone());
        let latest = event("2026-12-16T15:22:30.456Z", weekly, Value::Null);
        let mut unrelated = event(
            "2026-12-16T15:22:31Z",
            json!({"window_minutes":300,"used_percent":1}),
            Value::Null,
        );
        unrelated["payload"]["rate_limits"]["limit_id"] = json!("other");
        let mut message = unrelated.clone();
        message["payload"]["rate_limits"]["limit_id"] = json!("codex");
        message["type"] = json!("response_item");
        fs::write(
            day.join("rollout-old.jsonl"),
            format!("{latest}\n{unrelated}\n{message}\n{{"),
        )
        .unwrap();
        fs::write(later_day.join("rollout-new.jsonl"), older.to_string()).unwrap();
        assert_eq!(
            snapshot(home.path()),
            json!({"codex":{
            "observedAtMs":1797434550456u64, "plan":"pro", "session":null,
            "weekly":{"usedPct":42.5,"resetAtMs":1797500000000u64}
        },"claude":null})
        );
    }

    #[test]
    fn codex_uses_durations_even_when_reversed_and_drops_invalid_values() {
        let home = fixture_home();
        let day = home.path().join(".codex/sessions/2024/02/29");
        fs::create_dir_all(&day).unwrap();
        let mut row = event(
            "2024-02-29T00:00:00Z",
            json!({"window_minutes":10080,"used_percent":101}),
            json!({"window_minutes":300,"used_percent":0,"resets_at":-1}),
        );
        row["payload"]["rate_limits"]["plan_type"] = json!("private@example.invalid");
        fs::write(day.join("rollout-example.jsonl"), row.to_string()).unwrap();
        assert_eq!(
            snapshot(home.path())["codex"],
            json!({
                "observedAtMs":1709164800000u64, "plan":null, "weekly":null,
                "session":{"usedPct":0,"resetAtMs":null}
            })
        );
    }

    #[test]
    fn codex_accepts_explicit_duration_alias_without_assuming_window_order() {
        let session = json!({"window_duration_mins":300,"used_percent":6});
        let weekly = json!({"window_minutes":10080,"used_percent":42});
        let report = event("2026-12-16T15:22:30Z", weekly.clone(), session);
        let (_, usage) = codex_event(report.to_string().as_bytes()).unwrap();
        assert_eq!(usage["session"]["usedPct"], 6);
        assert_eq!(usage["weekly"]["usedPct"], 42);

        for unknown in [
            json!({"used_percent":6}),
            json!({"window_duration_mins":60,"used_percent":6}),
        ] {
            let report = event("2026-12-16T15:22:30Z", unknown, weekly.clone());
            let (_, usage) = codex_event(report.to_string().as_bytes()).unwrap();
            assert_eq!(usage["session"], Value::Null);
            assert_eq!(usage["weekly"]["usedPct"], 42);
        }
    }

    #[test]
    fn claude_selects_one_sample_without_exposing_identity_or_guessing_resets() {
        let home = fixture_home();
        let dir = home.path().join("Library/Application Support/Claude");
        fs::create_dir_all(&dir).unwrap();
        let file = dir.join("plan-usage-history.json");
        for version in [1, 2] {
            let history = json!({"version":version,"samples":[
                {"t":1797040000000u64,"org":"hidden","u":{"fh":23,"sd":35,"private":"hidden"}},
                {"t":1797039999999u64,"org":"other","u":{"fh":17,"sd":98}}
            ]});
            fs::write(&file, history.to_string()).unwrap();
            assert_eq!(
                snapshot(home.path()),
                json!({"codex":null,"claude":{
                    "observedAtMs":1797040000000u64,"plan":null,
                    "session":{"usedPct":23,"resetAtMs":null},"weekly":{"usedPct":35,"resetAtMs":null}
                }})
            );
        }
    }

    #[test]
    fn only_complete_records_inside_the_tail_are_eligible() {
        let home = fixture_home();
        let day = home.path().join(".codex/sessions/2026/12/16");
        fs::create_dir_all(&day).unwrap();
        let file = day.join("rollout-large.jsonl");
        let usage = json!({"window_minutes":300,"used_percent":34});
        let early = event("2026-12-16T15:22:30Z", usage.clone(), Value::Null);
        let latest = event("2026-12-16T15:22:31Z", usage, Value::Null).to_string();
        let fill = "x".repeat(TAIL_BYTES as usize - latest.len() - 1);
        fs::write(&file, format!("{early}\n{fill}x{latest}\n")).unwrap();
        assert_eq!(snapshot(home.path())["codex"], Value::Null);
        fs::write(&file, format!("{early}\n{fill}\n{latest}\n")).unwrap();
        assert_eq!(snapshot(home.path())["codex"]["session"]["usedPct"], 34);
    }

    #[test]
    fn unsupported_or_oversized_claude_history_stays_unknown() {
        let home = fixture_home();
        let dir = home.path().join("Library/Application Support/Claude");
        fs::create_dir_all(&dir).unwrap();
        let file = dir.join("plan-usage-history.json");
        let mut history = json!({"version":3,"samples":[{"t":1797040000000u64,"u":{"fh":77}}]});
        fs::write(&file, history.to_string()).unwrap();
        assert_eq!(snapshot(home.path())["claude"], Value::Null);
        history["version"] = json!(2);
        fs::write(
            &file,
            format!("{history}{}", " ".repeat(TAIL_BYTES as usize)),
        )
        .unwrap();
        assert_eq!(snapshot(home.path())["claude"], Value::Null);
    }

    #[test]
    fn ignores_symlinks_for_files_and_parent_directories() {
        let home = fixture_home();
        let dir = home.path().join("Library/Application Support/Claude");
        fs::create_dir_all(&dir).unwrap();
        let to = home.path().join("redirect");
        fs::write(
            &to,
            r#"{"version":2,"samples":[{"t":1797040000000,"u":{"fh":77}}]}"#,
        )
        .unwrap();
        symlink(to, dir.join("plan-usage-history.json")).unwrap();
        let day = home.path().join("elsewhere/sessions/2026/12/16");
        fs::create_dir_all(&day).unwrap();
        let row = event(
            "2026-12-16T15:22:31Z",
            json!({"window_minutes":300,"used_percent":1}),
            Value::Null,
        );
        fs::write(day.join("rollout-hidden.jsonl"), row.to_string()).unwrap();
        symlink(home.path().join("elsewhere"), home.path().join(".codex")).unwrap();
        assert_eq!(snapshot(home.path()), json!({"codex":null,"claude":null}));
    }
}
