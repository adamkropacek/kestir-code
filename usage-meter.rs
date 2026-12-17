#[path = "meter/kestir_usage.rs"]
mod kestir_usage;

fn main() {
    if let Some(home) = std::env::home_dir() {
        println!("{}", kestir_usage::snapshot(&home));
    } else {
        println!("{{}}");
    }
}
