#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if let Some(pos) = args.iter().position(|arg| arg == "--mpv-plan") {
        let plan_args = &args[pos + 1..];
        let code = match plan_args.len() {
            5..=7 => frelio_desktop_lib::run_mpv_plan(plan_args),
            _ => 2,
        };
        std::process::exit(code);
    }
    frelio_desktop_lib::run();
}
