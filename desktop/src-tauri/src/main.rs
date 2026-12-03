#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    let args: Vec<String> = std::env::args().collect();
    if let Some(pos) = args.iter().position(|arg| arg == "--mpv-plan") {
        let plan_args = args.get(pos + 1..pos + 6);
        let code = match plan_args {
            Some(slice) => frelio_desktop_lib::run_mpv_plan(slice),
            None => 2,
        };
        std::process::exit(code);
    }
    frelio_desktop_lib::run();
}
