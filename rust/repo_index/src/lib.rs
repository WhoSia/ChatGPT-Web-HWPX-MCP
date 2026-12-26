//! repo-index: a zero-dependency, token-frugal structural index of a repository.
//!
//! `build` walks source and documentation files, splits them into line-numbered
//! chunks (Markdown by heading, code by bounded windows), extracts symbol
//! definitions and stores the whole thing in one compact binary file. `search`,
//! `symbols`, `stats`, `checkpoint` and `check_fresh` read only that store, so
//! an agent can answer "where is X" from a few hundred bytes instead of
//! reading whole files. It never writes into the indexed repository.

use std::collections::{BTreeMap, HashMap, HashSet};
use std::fs;
use std::io;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

pub const STORE_MAGIC: &[u8; 8] = b"RIDX1\0\0\0";
pub const STORE_VERSION: u32 = 1;
pub const DEFAULT_MAX_CHUNK_BYTES: usize = 1800;
pub const MAX_INDEXED_FILE_BYTES: u64 = 2_000_000;
pub const CHECKPOINT_BUDGET_BYTES: usize = 2048;
pub const MAX_SNIPPET_BYTES: usize = 320;

const SKIP_DIRS: &[&str] = &[
    ".git", ".tmp", "target", "node_modules", "__pycache__", ".venv", "venv",
    ".pytest_cache", ".mypy_cache", ".cache", ".dotnet", "dist", "build",
    "browser", "tool-results", ".idea", ".vscode",
];
const CODE_EXTENSIONS: &[&str] = &[
    "py", "rs", "ts", "tsx", "js", "jsx", "mjs", "cjs", "go", "c", "h", "cpp",
    "hpp", "java", "kt", "rb", "cs", "sh", "ps1",
];
const DOC_EXTENSIONS: &[&str] = &["md", "markdown", "txt", "rst"];
const WORKFLOW_EXTENSIONS: &[&str] = &["yml", "yaml"];
const JSON_EXTENSIONS: &[&str] = &["json"];
const OTHER_EXTENSIONS: &[&str] = &["toml", "sql", "cfg", "ini", "lock"];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FileKind {
    Code = 0,
    Doc = 1,
    Workflow = 2,
    Json = 3,
    Other = 4,
}

impl FileKind {
    pub fn as_str(self) -> &'static str {
        match self {
            FileKind::Code => "code",
            FileKind::Doc => "doc",
            FileKind::Workflow => "workflow",
            FileKind::Json => "json",
            FileKind::Other => "other",
        }
    }

    fn from_byte(byte: u8) -> Result<Self, String> {
        match byte {
            0 => Ok(FileKind::Code),
            1 => Ok(FileKind::Doc),
            2 => Ok(FileKind::Workflow),
            3 => Ok(FileKind::Json),
            4 => Ok(FileKind::Other),
            other => Err(format!("repo-index: unknown file kind {other}")),
        }
    }

    fn window_lines(self) -> usize {
        match self {
            FileKind::Code => 60,
            FileKind::Workflow | FileKind::Json => 40,
            FileKind::Doc => 200,
            FileKind::Other => 80,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SymbolKind {
    Def = 0,
    Class = 1,
    Function = 2,
    Fn = 3,
    Struct = 4,
    Enum = 5,
    Trait = 6,
    Type = 7,
    Interface = 8,
    Const = 9,
}

const SYMBOL_KINDS: &[&str] = &[
    "def", "class", "function", "fn", "struct", "enum", "trait", "type",
    "interface", "const",
];

impl SymbolKind {
    pub fn as_str(self) -> &'static str {
        SYMBOL_KINDS[self as usize]
    }

    fn from_byte(byte: u8) -> Result<Self, String> {
        match byte {
            0 => Ok(SymbolKind::Def),
            1 => Ok(SymbolKind::Class),
            2 => Ok(SymbolKind::Function),
            3 => Ok(SymbolKind::Fn),
            4 => Ok(SymbolKind::Struct),
            5 => Ok(SymbolKind::Enum),
            6 => Ok(SymbolKind::Trait),
            7 => Ok(SymbolKind::Type),
            8 => Ok(SymbolKind::Interface),
            9 => Ok(SymbolKind::Const),
            other => Err(format!("repo-index: unknown symbol kind {other}")),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FileEntry {
    pub path: String,
    pub kind: FileKind,
    pub bytes: u64,
    pub mtime: i64,
    pub hash: u64,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Chunk {
    pub file: u32,
    pub line: u32,
    pub text: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Symbol {
    pub file: u32,
    pub line: u32,
    pub name: String,
    pub kind: SymbolKind,
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct Index {
    pub created: u64,
    pub files: Vec<FileEntry>,
    pub chunks: Vec<Chunk>,
    pub symbols: Vec<Symbol>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct SearchHit {
    pub path: String,
    pub line: u32,
    pub score: f64,
    pub snippet: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct SearchOutcome {
    pub hits: Vec<SearchHit>,
    pub bytes_out: usize,
    pub full_bytes: u64,
    pub matched_chunks: usize,
}

#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct FreshReport {
    pub fresh: usize,
    pub touched: Vec<String>,
    pub stale: Vec<String>,
    pub new_files: Vec<String>,
    pub missing: Vec<String>,
}

impl FreshReport {
    pub fn needs_reindex(&self) -> bool {
        !self.stale.is_empty() || !self.new_files.is_empty() || !self.missing.is_empty()
    }
}

pub fn unix_now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

/// FNV-1a 64-bit: small, deterministic content fingerprint for change detection.
pub fn fnv1a64(bytes: &[u8]) -> u64 {
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for byte in bytes {
        hash ^= u64::from(*byte);
        hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
    }
    hash
}

fn extension_of(name: &str) -> String {
    Path::new(name)
        .extension()
        .map(|ext| ext.to_string_lossy().to_ascii_lowercase())
        .unwrap_or_default()
}

fn classify_name(name: &str) -> Option<FileKind> {
    let ext = extension_of(name);
    if CODE_EXTENSIONS.contains(&ext.as_str()) {
        Some(FileKind::Code)
    } else if DOC_EXTENSIONS.contains(&ext.as_str()) {
        Some(FileKind::Doc)
    } else if WORKFLOW_EXTENSIONS.contains(&ext.as_str()) {
        Some(FileKind::Workflow)
    } else if JSON_EXTENSIONS.contains(&ext.as_str()) {
        Some(FileKind::Json)
    } else if OTHER_EXTENSIONS.contains(&ext.as_str()) {
        Some(FileKind::Other)
    } else {
        None
    }
}

/// Deterministic walk of indexable files under `root` (skips build and VCS dirs).
pub fn collect_files(root: &Path) -> io::Result<Vec<PathBuf>> {
    let mut out = Vec::new();
    let mut stack = vec![root.to_path_buf()];
    while let Some(dir) = stack.pop() {
        let entries = fs::read_dir(&dir)?;
        for entry in entries { // code-rigor: ignore[G1_NESTED_SCAN] each path visited once: O(files + dirs)
            let entry = entry?;
            let name = entry.file_name().to_string_lossy().to_string();
            let file_type = entry.file_type()?;
            if file_type.is_dir() {
                if !SKIP_DIRS.contains(&name.as_str()) {
                    stack.push(entry.path());
                }
            } else if file_type.is_file() && classify_name(&name).is_some() {
                out.push(entry.path());
            }
        }
    }
    out.sort();
    Ok(out)
}

fn relative_path(root: &Path, path: &Path) -> String {
    path.strip_prefix(root)
        .unwrap_or(path)
        .to_string_lossy()
        .replace('\\', "/")
}

fn modified_secs(metadata: &fs::Metadata) -> i64 {
    metadata
        .modified()
        .ok()
        .and_then(|time| time.duration_since(UNIX_EPOCH).ok())
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
}

fn heading_level(line: &str) -> Option<usize> {
    let trimmed = line.trim_start();
    if !trimmed.starts_with('#') {
        return None;
    }
    let level = trimmed.chars().take_while(|c| *c == '#').count();
    let rest = trimmed[level..].chars().next();
    if level <= 6 && matches!(rest, Some(' ') | None) {
        Some(level)
    } else {
        None
    }
}

fn doc_section_end(lines: &[&str], start: usize) -> usize {
    let mut end = start + 1;
    while end < lines.len() {
        if matches!(heading_level(lines[end]), Some(level) if level <= 2) {
            break;
        }
        end += 1;
    }
    end
}

fn push_lines(out: &mut Vec<(u32, String)>, lines: &[&str], start_line: u32, max_bytes: usize) {
    let mut buffer = String::new();
    let mut buffer_start = start_line;
    for (offset, line) in lines.iter().enumerate() {
        if !buffer.is_empty() && buffer.len() + line.len() + 1 > max_bytes {
            out.push((buffer_start, std::mem::take(&mut buffer)));
            buffer_start = start_line + offset as u32;
        }
        if !buffer.is_empty() {
            buffer.push('\n');
        }
        buffer.push_str(line);
    }
    if !buffer.is_empty() {
        out.push((buffer_start, buffer));
    }
}

/// Split text into `(start_line, chunk_text)` pairs. Markdown chunks follow
/// headings; code and data files use bounded line windows.
pub fn chunk_text(text: &str, kind: FileKind, max_bytes: usize) -> Vec<(u32, String)> {
    let limit = max_bytes.max(256);
    let lines: Vec<&str> = text.lines().collect();
    let mut out = Vec::new();
    let mut start = 0;
    while start < lines.len() {
        let end = match kind {
            FileKind::Doc => doc_section_end(&lines, start),
            _ => (start + kind.window_lines()).min(lines.len()),
        };
        push_lines(&mut out, &lines[start..end], start as u32 + 1, limit);
        start = end.max(start + 1);
    }
    out
}

fn python_symbol(line: &str) -> Option<(&'static str, String)> {
    if line.starts_with("def ") || line.starts_with("async def ") {
        let marker = if line.starts_with("async ") { "async def " } else { "def " };
        let rest = line.strip_prefix(marker)?.trim_start();
        let name: String = rest.chars().take_while(|c| c.is_alphanumeric() || *c == '_').collect();
        if !name.is_empty() {
            return Some(("def", name));
        }
    } else if let Some(rest) = line.strip_prefix("class ") {
        let name: String = rest.chars().take_while(|c| c.is_alphanumeric() || *c == '_').collect();
        if !name.is_empty() {
            return Some(("class", name));
        }
    }
    None
}

fn rust_symbol(line: &str) -> Option<(SymbolKind, String)> {
    let rest = line.strip_prefix("pub ").unwrap_or(line);
    let rest = rest.trim_start();
    let table: &[(&str, SymbolKind)] = &[
        ("fn ", SymbolKind::Fn),
        ("struct ", SymbolKind::Struct),
        ("enum ", SymbolKind::Enum),
        ("trait ", SymbolKind::Trait),
        ("type ", SymbolKind::Type),
        ("const ", SymbolKind::Const),
    ];
    for (marker, kind) in table {
        if let Some(after) = rest.strip_prefix(marker) {
            let name: String = after
                .trim_start()
                .chars()
                .take_while(|c| c.is_alphanumeric() || *c == '_')
                .collect();
            if !name.is_empty() {
                return Some((*kind, name));
            }
        }
    }
    None
}

fn typescript_symbol(line: &str, indented: bool) -> Option<(SymbolKind, String)> {
    let rest = line.strip_prefix("export ").unwrap_or(line).trim_start();
    let table: &[(&str, SymbolKind)] = &[
        ("async function ", SymbolKind::Function),
        ("function ", SymbolKind::Function),
        ("interface ", SymbolKind::Interface),
        ("type ", SymbolKind::Type),
        ("class ", SymbolKind::Class),
        ("const ", SymbolKind::Const),
    ];
    for (marker, kind) in table {
        if indented && *kind == SymbolKind::Const {
            continue;
        }
        if let Some(after) = rest.strip_prefix(marker) {
            let name: String = after
                .trim_start()
                .chars()
                .take_while(|c| c.is_alphanumeric() || *c == '_')
                .collect();
            if !name.is_empty() {
                return Some((*kind, name));
            }
        }
    }
    None
}

/// Extract symbol definitions from one file's text (nested `def`/`fn` included).
pub fn extract_symbols(rel_path: &str, text: &str) -> Vec<(u32, String, &'static str)> {
    let ext = extension_of(rel_path);
    let mut out = Vec::new();
    for (index, raw_line) in text.lines().enumerate() {
        let line = raw_line.trim_start();
        if line.is_empty() {
            continue;
        }
        let indented = line.len() != raw_line.len();
        let found: Option<(String, &'static str)> = match ext.as_str() {
            "py" => python_symbol(line).map(|(kind, name)| (name, kind)),
            "rs" => rust_symbol(line).map(|(kind, name)| (name, kind.as_str())),
            "ts" | "tsx" | "js" | "jsx" | "mjs" | "cjs" => {
                typescript_symbol(line, indented).map(|(kind, name)| (name, kind.as_str()))
            }
            _ => None,
        };
        if let Some((name, kind)) = found {
            out.push((index as u32 + 1, name, kind));
        }
    }
    out
}

fn kind_from_str(kind: &str) -> SymbolKind {
    match kind {
        "def" => SymbolKind::Def,
        "class" => SymbolKind::Class,
        "function" => SymbolKind::Function,
        "fn" => SymbolKind::Fn,
        "struct" => SymbolKind::Struct,
        "enum" => SymbolKind::Enum,
        "trait" => SymbolKind::Trait,
        "type" => SymbolKind::Type,
        "interface" => SymbolKind::Interface,
        _ => SymbolKind::Const,
    }
}

/// Build an index of the working tree at `root` (one pass, read-only).
pub fn build_index(root: &Path, max_chunk_bytes: usize) -> Result<Index, String> {
    let root = root.canonicalize().unwrap_or_else(|_| root.to_path_buf());
    let paths = collect_files(&root).map_err(|e| format!("repo-index: walk failed: {e}"))?;
    let mut index = Index { created: unix_now(), ..Index::default() };
    for path in paths {
        let metadata = match fs::metadata(&path) {
            Ok(metadata) => metadata,
            Err(_) => continue,
        };
        if metadata.len() > MAX_INDEXED_FILE_BYTES {
            continue;
        }
        let raw = match fs::read(&path) {
            Ok(raw) => raw,
            Err(_) => continue,
        };
        let rel = relative_path(&root, &path);
        let kind = classify_name(&rel).unwrap_or(FileKind::Other);
        let file_id = index.files.len() as u32;
        index.files.push(FileEntry {
            path: rel.clone(),
            kind,
            bytes: metadata.len(),
            mtime: modified_secs(&metadata),
            hash: fnv1a64(&raw),
        });
        let text = String::from_utf8_lossy(&raw).into_owned();
        for (line, chunk) in chunk_text(&text, kind, max_chunk_bytes) {
            index.chunks.push(Chunk { file: file_id, line, text: chunk });
        }
        for (line, name, kind_name) in extract_symbols(&rel, &text) {
            index.symbols.push(Symbol {
                file: file_id,
                line,
                name,
                kind: kind_from_str(kind_name),
            });
        }
    }
    Ok(index)
}

/// Lowercased alphanumeric/underscore tokens.
pub fn tokenize(text: &str) -> Vec<String> {
    let mut tokens = Vec::new();
    let mut current = String::new();
    for ch in text.chars() {
        if ch.is_alphanumeric() || ch == '_' {
            for lower in ch.to_lowercase() { // code-rigor: ignore[G1_NESTED_SCAN] one pass over chars: O(text)
                current.push(lower);
            }
        } else if !current.is_empty() {
            tokens.push(std::mem::take(&mut current));
        }
    }
    if !current.is_empty() {
        tokens.push(current);
    }
    tokens
}

fn query_terms(query: &str) -> Vec<String> {
    let mut seen = HashSet::new();
    let mut terms = Vec::new();
    for token in tokenize(query) {
        if seen.insert(token.clone()) {
            terms.push(token);
        }
    }
    terms
}

fn score_chunks(index: &Index, terms: &[String]) -> Vec<(usize, f64)> {
    let term_set: HashSet<&str> = terms.iter().map(String::as_str).collect();
    let mut doc_freq: HashMap<&str, usize> = HashMap::new();
    let mut lengths = Vec::with_capacity(index.chunks.len());
    let mut term_freqs: Vec<HashMap<&str, usize>> = Vec::with_capacity(index.chunks.len());
    for chunk in &index.chunks {
        let tokens = tokenize(&chunk.text);
        let mut tf: HashMap<&str, usize> = HashMap::new();
        for token in &tokens { // code-rigor: ignore[G1_NESTED_SCAN] single pass over chunk tokens
            if let Some(key) = term_set.get(token.as_str()) {
                *tf.entry(*key).or_insert(0) += 1;
            }
        }
        for key in tf.keys() {
            *doc_freq.entry(*key).or_insert(0) += 1;
        }
        lengths.push(tokens.len());
        term_freqs.push(tf);
    }
    let total = index.chunks.len().max(1) as f64;
    let avg_len = lengths.iter().sum::<usize>() as f64 / total;
    let avg_len = if avg_len <= 0.0 { 1.0 } else { avg_len };
    let mut scored = Vec::new();
    for (idx, tf) in term_freqs.iter().enumerate() {
        if tf.is_empty() {
            continue;
        }
        let mut score = 0.0;
        for (term, &freq) in tf {
            let df = *doc_freq.get(term).unwrap_or(&0) as f64;
            let idf = (1.0 + (total - df + 0.5) / (df + 0.5)).ln();
            let freq = freq as f64;
            let norm = 1.0 - 0.75 + 0.75 * (lengths[idx] as f64) / avg_len;
            score += idf * (freq * 2.2) / (freq + 1.2 * norm);
        }
        if score > 0.0 {
            scored.push((idx, score));
        }
    }
    scored.sort_by(|a, b| {
        b.1.partial_cmp(&a.1)
            .unwrap_or(std::cmp::Ordering::Equal)
            .then_with(|| a.0.cmp(&b.0))
    });
    scored
}

fn snap_start(text: &str, mut byte_index: usize) -> usize {
    while byte_index > 0 && !text.is_char_boundary(byte_index) {
        byte_index -= 1;
    }
    byte_index
}

fn snap_end(text: &str, byte_index: usize) -> usize {
    let len = text.len();
    let mut index = byte_index.min(len);
    while index < len && !text.is_char_boundary(index) {
        index += 1;
    }
    index
}

fn make_snippet(text: &str, terms: &[String], max_chars: usize) -> String {
    let lower = text.to_lowercase();
    let first = terms
        .iter()
        .filter_map(|term| lower.find(term.as_str()))
        .min()
        .unwrap_or(0);
    let start = snap_start(text, first.min(text.len()).saturating_sub(80));
    let end = snap_end(text, (start + max_chars.max(32) * 2).min(text.len()));
    let slice = &text[start..end.max(start)];
    let collapsed = slice.split_whitespace().collect::<Vec<_>>().join(" ");
    let prefix = if start > 0 { "…" } else { "" };
    let suffix = if end < text.len() { "…" } else { "" };
    let room = max_chars.saturating_sub(prefix.len() + suffix.len()).max(1);
    let body: String = collapsed.chars().take(room).collect();
    format!("{prefix}{body}{suffix}")
}

/// Rank chunks with BM25 and return at most `max_hits` snippets within `budget_bytes`.
pub fn search(index: &Index, query: &str, max_hits: usize, budget_bytes: usize) -> SearchOutcome {
    let terms = query_terms(query);
    if terms.is_empty() {
        return SearchOutcome { hits: Vec::new(), bytes_out: 0, full_bytes: 0, matched_chunks: 0 };
    }
    let scored = score_chunks(index, &terms);
    let matched = scored.len();
    let mut hits = Vec::new();
    let mut used = 0usize;
    let mut seen_files: HashSet<u32> = HashSet::new();
    let mut full_bytes = 0u64;
    for (chunk_index, score) in scored.into_iter().take(max_hits) {
        let chunk = &index.chunks[chunk_index];
        let header = format!("{}:{}", index.files[chunk.file as usize].path, chunk.line);
        let reserved = header.len() + 16;
        if used + reserved + 32 > budget_bytes {
            break;
        }
        let room = (budget_bytes - used - reserved).min(MAX_SNIPPET_BYTES);
        let snippet = make_snippet(&chunk.text, &terms, room);
        used += reserved + snippet.len();
        if seen_files.insert(chunk.file) {
            full_bytes += index.files[chunk.file as usize].bytes;
        }
        hits.push(SearchHit {
            path: index.files[chunk.file as usize].path.clone(),
            line: chunk.line,
            score,
            snippet,
        });
    }
    SearchOutcome { hits, bytes_out: used, full_bytes, matched_chunks: matched }
}

/// Find symbol definitions named `name` (exact) in the index.
pub fn find_symbols(index: &Index, name: &str, limit: usize) -> Vec<Symbol> {
    let mut found: Vec<Symbol> = index
        .symbols
        .iter()
        .filter(|symbol| symbol.name == name)
        .cloned()
        .collect();
    found.sort_by(|a, b| a.file.cmp(&b.file).then_with(|| a.line.cmp(&b.line)));
    found.truncate(limit);
    found
}

/// Compare the working tree at `root` with the indexed (size, mtime) fingerprints.
pub fn check_fresh(root: &Path, index: &Index) -> Result<FreshReport, String> {
    let root = root.canonicalize().unwrap_or_else(|_| root.to_path_buf());
    let paths = collect_files(&root).map_err(|e| format!("repo-index: walk failed: {e}"))?;
    let indexed: BTreeMap<&str, &FileEntry> =
        index.files.iter().map(|entry| (entry.path.as_str(), entry)).collect();
    let mut seen: HashSet<String> = HashSet::new();
    let mut report = FreshReport::default();
    for path in paths {
        let rel = relative_path(&root, &path);
        let metadata = match fs::metadata(&path) {
            Ok(metadata) => metadata,
            Err(_) => continue,
        };
        seen.insert(rel.clone());
        match indexed.get(rel.as_str()) {
            None => report.new_files.push(rel),
            Some(entry) => {
                let same_stat = entry.bytes == metadata.len()
                    && entry.mtime == modified_secs(&metadata);
                if same_stat {
                    report.fresh += 1;
                } else {
                    let raw = fs::read(&path).map_err(|e| format!("repo-index: read failed: {e}"))?;
                    if fnv1a64(&raw) == entry.hash {
                        report.touched.push(rel);
                    } else {
                        report.stale.push(rel);
                    }
                }
            }
        }
    }
    for entry in &index.files {
        if !seen.contains(&entry.path) {
            report.missing.push(entry.path.clone());
        }
    }
    Ok(report)
}

/// Summary counts per file kind: `(kind, file_count, total_bytes)`.
pub fn kind_stats(index: &Index) -> Vec<(FileKind, usize, u64)> {
    let kinds = [FileKind::Code, FileKind::Doc, FileKind::Workflow, FileKind::Json, FileKind::Other];
    kinds
        .iter()
        .map(|kind| {
            let entries: Vec<&FileEntry> = index.files.iter().filter(|f| f.kind == *kind).collect();
            (*kind, entries.len(), entries.iter().map(|f| f.bytes).sum())
        })
        .collect()
}

/// A < 2 KB resume card that replaces a prose summary of the repository.
pub fn checkpoint_text(index: &Index, store_path: &str) -> String {
    let mut lines = Vec::new();
    lines.push("repo-index checkpoint".to_string());
    lines.push(format!("store: {store_path}"));
    lines.push(format!(
        "indexed: {} files / {} chunks / {} symbols (created {})",
        index.files.len(),
        index.chunks.len(),
        index.symbols.len(),
        index.created
    ));
    let kinds: Vec<String> = kind_stats(index)
        .iter()
        .filter(|(_, count, _)| *count > 0)
        .map(|(kind, count, bytes)| format!("{} {count} ({} B)", kind.as_str(), bytes))
        .collect();
    lines.push(format!("kinds: {}", kinds.join(" · ")));
    if let Some(largest) = index.files.iter().max_by_key(|f| f.bytes) {
        lines.push(format!("largest: {} ({} B)", largest.path, largest.bytes));
    }
    lines.push("resume: repo-index search \"<query>\" --store <store> -k 3 --budget 4096".to_string());
    lines.push("rules: read only the top hits; run check-fresh before quoting; keep the store outside the repo.".to_string());
    let mut text = lines.join("\n");
    if text.len() > CHECKPOINT_BUDGET_BYTES {
        let cut = snap_start(&text, CHECKPOINT_BUDGET_BYTES.saturating_sub(4));
        text.truncate(cut);
        text.push_str("\n…");
    }
    text
}

fn write_u32(out: &mut Vec<u8>, value: u32) {
    out.extend_from_slice(&value.to_le_bytes());
}

fn write_u64(out: &mut Vec<u8>, value: u64) {
    out.extend_from_slice(&value.to_le_bytes());
}

fn write_i64(out: &mut Vec<u8>, value: i64) {
    out.extend_from_slice(&value.to_le_bytes());
}

fn write_str(out: &mut Vec<u8>, value: &str) {
    write_u32(out, value.len() as u32);
    out.extend_from_slice(value.as_bytes());
}

/// Encode the index into the portable binary store format.
pub fn encode_store(index: &Index) -> Vec<u8> {
    let mut out = Vec::new();
    out.extend_from_slice(STORE_MAGIC);
    write_u32(&mut out, STORE_VERSION);
    write_u64(&mut out, index.created);
    write_u32(&mut out, index.files.len() as u32);
    for file in &index.files {
        write_str(&mut out, &file.path);
        out.push(file.kind as u8);
        write_u64(&mut out, file.bytes);
        write_i64(&mut out, file.mtime);
        write_u64(&mut out, file.hash);
    }
    write_u32(&mut out, index.chunks.len() as u32);
    for chunk in &index.chunks {
        write_u32(&mut out, chunk.file);
        write_u32(&mut out, chunk.line);
        write_str(&mut out, &chunk.text);
    }
    write_u32(&mut out, index.symbols.len() as u32);
    for symbol in &index.symbols {
        write_u32(&mut out, symbol.file);
        write_u32(&mut out, symbol.line);
        write_str(&mut out, &symbol.name);
        out.push(symbol.kind as u8);
    }
    out
}

struct Cursor<'a> {
    bytes: &'a [u8],
    at: usize,
}

impl<'a> Cursor<'a> {
    fn take(&mut self, count: usize) -> Result<&'a [u8], String> {
        let end = self.at.checked_add(count).ok_or_else(|| "repo-index: store overflow".to_string())?;
        if end > self.bytes.len() {
            return Err("repo-index: truncated store".to_string());
        }
        let slice = &self.bytes[self.at..end];
        self.at = end;
        Ok(slice)
    }

    fn u8(&mut self) -> Result<u8, String> {
        Ok(self.take(1)?[0])
    }

    fn u32(&mut self) -> Result<u32, String> {
        let raw = self.take(4)?;
        Ok(u32::from_le_bytes([raw[0], raw[1], raw[2], raw[3]]))
    }

    fn u64(&mut self) -> Result<u64, String> {
        let raw = self.take(8)?;
        let mut buf = [0u8; 8];
        buf.copy_from_slice(raw);
        Ok(u64::from_le_bytes(buf))
    }

    fn i64(&mut self) -> Result<i64, String> {
        Ok(self.u64()? as i64)
    }

    fn string(&mut self) -> Result<String, String> {
        let len = self.u32()? as usize;
        let raw = self.take(len)?;
        String::from_utf8(raw.to_vec()).map_err(|_| "repo-index: store text is not UTF-8".to_string())
    }
}

/// Decode a store produced by `encode_store`.
pub fn decode_store(bytes: &[u8]) -> Result<Index, String> {
    let mut cursor = Cursor { bytes, at: 0 };
    if cursor.take(8)? != STORE_MAGIC.as_slice() {
        return Err("repo-index: bad store magic".to_string());
    }
    if cursor.u32()? != STORE_VERSION {
        return Err("repo-index: unsupported store version".to_string());
    }
    let mut index = Index { created: cursor.u64()?, ..Index::default() };
    let file_count = cursor.u32()? as usize;
    for _ in 0..file_count {
        let path = cursor.string()?;
        let kind = FileKind::from_byte(cursor.u8()?)?;
        let bytes = cursor.u64()?;
        let mtime = cursor.i64()?;
        let hash = cursor.u64()?;
        index.files.push(FileEntry { path, kind, bytes, mtime, hash });
    }
    let chunk_count = cursor.u32()? as usize;
    for _ in 0..chunk_count {
        let file = cursor.u32()?;
        let line = cursor.u32()?;
        let text = cursor.string()?;
        index.chunks.push(Chunk { file, line, text });
    }
    let symbol_count = cursor.u32()? as usize;
    for _ in 0..symbol_count {
        let file = cursor.u32()?;
        let line = cursor.u32()?;
        let name = cursor.string()?;
        let kind = SymbolKind::from_byte(cursor.u8()?)?;
        index.symbols.push(Symbol { file, line, name, kind });
    }
    Ok(index)
}

pub fn save_store(path: &Path, index: &Index) -> Result<usize, String> {
    let bytes = encode_store(index);
    fs::write(path, &bytes).map_err(|e| format!("repo-index: cannot write store: {e}"))?;
    Ok(bytes.len())
}

pub fn load_store(path: &Path) -> Result<Index, String> {
    let bytes = fs::read(path).map_err(|e| format!("repo-index: cannot read store: {e}"))?;
    decode_store(&bytes)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample_index() -> Index {
        let mut index = Index { created: 42, ..Index::default() };
        index.files.push(FileEntry {
            path: "docs/guide.md".to_string(),
            kind: FileKind::Doc,
            bytes: 1200,
            mtime: 7,
            hash: fnv1a64(b"# Guide"),
        });
        index.files.push(FileEntry {
            path: "pkg/patch_tool.py".to_string(),
            kind: FileKind::Code,
            bytes: 9000,
            mtime: 8,
            hash: 99,
        });
        index.chunks.push(Chunk {
            file: 0,
            line: 1,
            text: "# Guide\n\nThe hwpx_patch tool applies edits atomically.".to_string(),
        });
        index.chunks.push(Chunk {
            file: 1,
            line: 10,
            text: "def hwpx_patch(document, edits):\n    return edits".to_string(),
        });
        index.chunks.push(Chunk {
            file: 1,
            line: 40,
            text: "def unrelated_helper():\n    return 1".to_string(),
        });
        index.symbols.push(Symbol { file: 1, line: 10, name: "hwpx_patch".to_string(), kind: SymbolKind::Def });
        index
    }

    #[test]
    fn tokenizes_identifiers_and_dots() {
        assert_eq!(tokenize("hwpx_patch P4.26"), vec!["hwpx_patch", "p4", "26"]);
        assert!(tokenize("   ").is_empty());
    }

    #[test]
    fn chunks_markdown_by_heading_and_code_by_window() {
        let doc = "# A\nintro\n## B\nbody\nmore\n## C\nlast";
        let chunks = chunk_text(doc, FileKind::Doc, 400);
        assert_eq!(chunks.len(), 3);
        assert_eq!(chunks[0], (1, "# A\nintro".to_string()));
        assert_eq!(chunks[1], (3, "## B\nbody\nmore".to_string()));
        assert_eq!(chunks[2], (6, "## C\nlast".to_string()));

        let code: String = (0..130).map(|i| format!("line {i}\n")).collect();
        let windows = chunk_text(&code, FileKind::Code, 100_000);
        assert_eq!(windows.len(), 3);
        assert_eq!(windows[1].0, 61);
        assert_eq!(windows[2].0, 121);
    }

    #[test]
    fn oversized_chunk_splits_on_line_boundaries() {
        let doc = "# Big\n".to_string()
            + &(0..5).map(|i| format!("{}", char::from(b'a' + i)).repeat(100)).collect::<Vec<_>>().join("\n");
        let chunks = chunk_text(&doc, FileKind::Doc, 256);
        assert_eq!(chunks.len(), 3);
        assert_eq!(chunks[0].0, 1);
        assert_eq!(chunks[1].0, 4);
        for (_, text) in &chunks {
            assert!(text.len() <= 256, "chunk exceeded budget: {}", text.len());
        }
    }

    #[test]
    fn extracts_python_rust_and_typescript_symbols() {
        let py = "class Widget:\n    def hidden(self):\n        pass\n\ndef hwpx_patch(doc):\n    pass\nasync def hwpx_find(q):\n    pass\n";
        let names: Vec<String> = extract_symbols("a.py", py).iter().map(|(_, n, _)| n.clone()).collect();
        assert_eq!(names, vec!["Widget", "hidden", "hwpx_patch", "hwpx_find"]);

        let rs = "pub fn build_index(x: u8) {}\nfn hidden() {}\nstruct Index {}\n";
        let rs_names: Vec<(String, &str)> =
            extract_symbols("a.rs", rs).iter().map(|(_, n, k)| (n.clone(), *k)).collect();
        assert_eq!(
            rs_names,
            vec![
                ("build_index".to_string(), "fn"),
                ("hidden".to_string(), "fn"),
                ("Index".to_string(), "struct"),
            ]
        );

        let ts = "export interface PinHit {}\nexport function findPins() {}\nconst TOP = 1;\nfunction inner() {\n  const local = 1;\n}\n";
        let ts_names: Vec<String> = extract_symbols("a.ts", ts).iter().map(|(_, n, _)| n.clone()).collect();
        assert_eq!(ts_names, vec!["PinHit", "findPins", "TOP", "inner"]);
    }

    #[test]
    fn store_roundtrip_is_exact() {
        let index = sample_index();
        let decoded = decode_store(&encode_store(&index)).expect("decode");
        assert_eq!(decoded, index);
    }

    #[test]
    fn decode_rejects_bad_magic_and_truncation() {
        assert!(decode_store(b"not a store").is_err());
        let bytes = encode_store(&sample_index());
        assert!(decode_store(&bytes[..bytes.len() - 5]).is_err());
    }

    #[test]
    fn search_ranks_exact_tool_and_respects_budget() {
        let index = sample_index();
        let outcome = search(&index, "hwpx_patch", 3, 4096);
        assert_eq!(outcome.hits.len(), 2);
        assert_eq!(outcome.hits[0].path, "pkg/patch_tool.py");
        assert!(outcome.bytes_out <= 4096);
        assert!(outcome.full_bytes >= 9000);

        let tiny = search(&index, "hwpx_patch", 3, 120);
        assert!(tiny.hits.len() < 2);
        assert!(tiny.bytes_out <= 120);
    }

    #[test]
    fn search_with_no_match_is_empty() {
        let outcome = search(&sample_index(), "zzz_missing", 3, 4096);
        assert!(outcome.hits.is_empty());
        assert_eq!(outcome.matched_chunks, 0);
    }

    #[test]
    fn find_symbols_matches_exact_name() {
        let found = find_symbols(&sample_index(), "hwpx_patch", 5);
        assert_eq!(found.len(), 1);
        assert_eq!(found[0].line, 10);
        assert!(find_symbols(&sample_index(), "patch", 5).is_empty());
    }

    #[test]
    fn checkpoint_stays_within_budget() {
        let index = sample_index();
        let text = checkpoint_text(&index, "/tmp/repo.idx");
        assert!(text.len() <= CHECKPOINT_BUDGET_BYTES);
        assert!(text.contains("2 files / 3 chunks / 1 symbols"));
        assert!(text.contains("largest: pkg/patch_tool.py"));
    }

    #[test]
    fn kind_stats_counts_code_and_docs() {
        let stats = kind_stats(&sample_index());
        assert!(stats.contains(&(FileKind::Code, 1, 9000)));
        assert!(stats.contains(&(FileKind::Doc, 1, 1200)));
    }
}
