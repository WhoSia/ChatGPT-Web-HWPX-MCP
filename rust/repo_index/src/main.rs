//! CLI for repo-index. See `repo_index::` for the index format.

use repo_index::{
    build_index, check_fresh, checkpoint_text, encode_store, find_symbols, kind_stats, load_store,
    save_store, search, Index, DEFAULT_MAX_CHUNK_BYTES,
};
use std::path::Path;
use std::process::ExitCode;
use std::time::Instant;

const USAGE: &str = "repo-index — zero-dependency, token-frugal repository index

usage:
  repo-index index <repo> --store <file> [--max-chunk 1800]
  repo-index search <query> --store <file> [-k 5] [--budget 4096] [--json]
  repo-index symbols <name> --store <file> [--limit 10] [--json]
  repo-index stats --store <file> [--json]
  repo-index check-fresh <repo> --store <file> [--json]
  repo-index checkpoint --store <file>
";

fn json_escape(value: &str) -> String {
    let mut out = String::with_capacity(value.len() + 2);
    out.push('"');
    for ch in value.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

struct Args {
    positional: Vec<String>,
    store: Option<String>,
    hits: usize,
    limit: usize,
    budget: usize,
    max_chunk: usize,
    json: bool,
}

fn take_value(raw: &[String], index: &mut usize, flag: &str) -> Result<String, String> {
    *index += 1;
    raw.get(*index).cloned().ok_or_else(|| format!("repo-index: missing value for {flag}"))
}

fn parse_args(raw: &[String]) -> Result<Args, String> {
    let mut args = Args {
        positional: Vec::new(),
        store: None,
        hits: 5,
        limit: 10,
        budget: 4096,
        max_chunk: DEFAULT_MAX_CHUNK_BYTES,
        json: false,
    };
    let mut index = 0;
    while index < raw.len() {
        let token = raw[index].clone();
        match token.as_str() {
            "--store" => args.store = Some(take_value(raw, &mut index, &token)?),
            "-k" | "--hits" => args.hits = take_value(raw, &mut index, &token)?.parse().map_err(|_| "repo-index: bad -k".to_string())?,
            "--limit" => args.limit = take_value(raw, &mut index, &token)?.parse().map_err(|_| "repo-index: bad --limit".to_string())?,
            "--budget" => args.budget = take_value(raw, &mut index, &token)?.parse().map_err(|_| "repo-index: bad --budget".to_string())?,
            "--max-chunk" => args.max_chunk = take_value(raw, &mut index, &token)?.parse().map_err(|_| "repo-index: bad --max-chunk".to_string())?,
            "--json" => args.json = true,
            "-h" | "--help" => return Err("help".to_string()),
            other if other.starts_with('-') => return Err(format!("repo-index: unknown flag {other}")),
            other => args.positional.push(other.to_string()),
        }
        index += 1;
    }
    Ok(args)
}

fn require_store(args: &Args) -> Result<&str, String> {
    args.store.as_deref().ok_or_else(|| "repo-index: --store is required".to_string())
}

fn load_or_error(args: &Args) -> Result<Index, String> {
    load_store(Path::new(require_store(args)?))
}

fn cmd_index(args: &Args) -> Result<u8, String> {
    let repo = args.positional.first().ok_or_else(|| "repo-index: repo path is required".to_string())?;
    let started = Instant::now();
    let index = build_index(Path::new(repo), args.max_chunk)?;
    let written = save_store(Path::new(require_store(args)?), &index)?;
    let bytes: u64 = index.files.iter().map(|f| f.bytes).sum();
    println!(
        "indexed {} files ({} B) -> {} chunks, {} symbols · store {} ({} B) · {} ms",
        index.files.len(),
        bytes,
        index.chunks.len(),
        index.symbols.len(),
        require_store(args)?,
        written,
        started.elapsed().as_millis()
    );
    Ok(0)
}

fn cmd_search(args: &Args) -> Result<u8, String> {
    let query = args.positional.first().ok_or_else(|| "repo-index: query is required".to_string())?;
    let index = load_or_error(args)?;
    let started = Instant::now();
    let outcome = search(&index, query, args.hits, args.budget);
    let saved = if outcome.full_bytes > 0 {
        (1.0 - outcome.bytes_out as f64 / outcome.full_bytes as f64) * 100.0
    } else {
        0.0
    };
    if args.json {
        let hits: Vec<String> = outcome
            .hits
            .iter()
            .map(|hit| {
                format!(
                    "{{\"path\":{},\"line\":{},\"score\":{:.3},\"snippet\":{}}}",
                    json_escape(&hit.path),
                    hit.line,
                    hit.score,
                    json_escape(&hit.snippet)
                )
            })
            .collect();
        println!(
            "{{\"query\":{},\"hits\":[{}],\"bytes_out\":{},\"full_bytes\":{},\"matched_chunks\":{},\"elapsed_ms\":{}}}",
            json_escape(query),
            hits.join(","),
            outcome.bytes_out,
            outcome.full_bytes,
            outcome.matched_chunks,
            started.elapsed().as_millis()
        );
        return Ok(0);
    }
    println!(
        "{} hits · {} B out (vs {} B full files → {:.1}% saved) · {} ms",
        outcome.hits.len(),
        outcome.bytes_out,
        outcome.full_bytes,
        saved,
        started.elapsed().as_millis()
    );
    for hit in &outcome.hits {
        println!("{}:{} [{:.2}] {}", hit.path, hit.line, hit.score, hit.snippet);
    }
    Ok(0)
}

fn cmd_symbols(args: &Args) -> Result<u8, String> {
    let name = args.positional.first().ok_or_else(|| "repo-index: symbol name is required".to_string())?;
    let index = load_or_error(args)?;
    let found = find_symbols(&index, name, args.limit);
    if args.json {
        let rows: Vec<String> = found
            .iter()
            .map(|symbol| {
                format!(
                    "{{\"path\":{},\"line\":{},\"kind\":{}}}",
                    json_escape(&index.files[symbol.file as usize].path),
                    symbol.line,
                    json_escape(symbol.kind.as_str())
                )
            })
            .collect();
        println!("{{\"name\":{},\"symbols\":[{}]}}", json_escape(name), rows.join(","));
        return Ok(0);
    }
    println!("{} symbols named {}", found.len(), name);
    for symbol in &found {
        println!("{}:{} [{}]", index.files[symbol.file as usize].path, symbol.line, symbol.kind.as_str());
    }
    Ok(0)
}

fn cmd_stats(args: &Args) -> Result<u8, String> {
    let index = load_or_error(args)?;
    let store_bytes = encode_store(&index).len();
    if args.json {
        let kinds: Vec<String> = kind_stats(&index)
            .iter()
            .map(|(kind, count, bytes)| {
                format!("{}:{{\"files\":{},\"bytes\":{}}}", json_escape(kind.as_str()), count, bytes)
            })
            .collect();
        println!(
            "{{\"files\":{},\"chunks\":{},\"symbols\":{},\"store_bytes\":{},\"kinds\":{{{}}}}}",
            index.files.len(),
            index.chunks.len(),
            index.symbols.len(),
            store_bytes,
            kinds.join(",")
        );
        return Ok(0);
    }
    println!(
        "{} files · {} chunks · {} symbols · store {} B",
        index.files.len(),
        index.chunks.len(),
        index.symbols.len(),
        store_bytes
    );
    for (kind, count, bytes) in kind_stats(&index) {
        println!("  {:8} {:5} files {:>10} B", kind.as_str(), count, bytes);
    }
    Ok(0)
}

fn cmd_check_fresh(args: &Args) -> Result<u8, String> {
    let repo = args.positional.first().ok_or_else(|| "repo-index: repo path is required".to_string())?;
    let index = load_or_error(args)?;
    let report = check_fresh(Path::new(repo), &index)?;
    let code = u8::from(report.needs_reindex());
    if args.json {
        let join = |items: &[String]| {
            items.iter().map(|item| json_escape(item)).collect::<Vec<_>>().join(",")
        };
        println!(
            "{{\"fresh\":{},\"touched\":[{}],\"stale\":[{}],\"new\":[{}],\"missing\":[{}],\"needs_reindex\":{}}}",
            report.fresh,
            join(&report.touched),
            join(&report.stale),
            join(&report.new_files),
            join(&report.missing),
            report.needs_reindex()
        );
        return Ok(code);
    }
    println!(
        "fresh {} · touched {} · stale {} · new {} · missing {}",
        report.fresh,
        report.touched.len(),
        report.stale.len(),
        report.new_files.len(),
        report.missing.len()
    );
    for path in report.stale.iter().take(20) {
        println!("  stale {path}");
    }
    for path in report.new_files.iter().take(20) {
        println!("  new   {path}");
    }
    for path in report.missing.iter().take(20) {
        println!("  gone  {path}");
    }
    Ok(code)
}

fn cmd_checkpoint(args: &Args) -> Result<u8, String> {
    let index = load_or_error(args)?;
    println!("{}", checkpoint_text(&index, require_store(args)?));
    Ok(0)
}

fn run(raw: &[String]) -> Result<u8, String> {
    let args = parse_args(raw)?;
    let Some(command) = args.positional.first().cloned() else {
        return Err("help".to_string());
    };
    let rest = Args { positional: args.positional[1..].to_vec(), ..args };
    match command.as_str() {
        "index" => cmd_index(&rest),
        "search" => cmd_search(&rest),
        "symbols" => cmd_symbols(&rest),
        "stats" => cmd_stats(&rest),
        "check-fresh" => cmd_check_fresh(&rest),
        "checkpoint" => cmd_checkpoint(&rest),
        other => Err(format!("repo-index: unknown command {other}")),
    }
}

fn main() -> ExitCode {
    let raw: Vec<String> = std::env::args().skip(1).collect();
    match run(&raw) {
        Ok(code) => ExitCode::from(code),
        Err(message) if message == "help" => {
            print!("{USAGE}");
            ExitCode::from(2)
        }
        Err(message) => {
            eprintln!("{message}");
            ExitCode::from(2)
        }
    }
}
