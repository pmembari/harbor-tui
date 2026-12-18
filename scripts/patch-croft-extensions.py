#!/usr/bin/env python3
"""Patch the pinned Croft Rust Extensions widget; fail if upstream changes."""
from pathlib import Path
import sys

def one(text, before, after):
    n=text.count(before)
    if n!=1:
        raise RuntimeError(f"Croft v0.2.258 layout mismatch ({n}): {before[:80]}")
    return text.replace(before,after,1)

def patch(root):
    path=root/"src/widgets/extensions.rs"
    text=path.read_text()
    if "TUI_PLATFORM_EXTENSIONS_V1" in text: return
    text=one(text,"const ROW_H: u16 = 2;", "const ROW_H: u16 = 3; // TUI_PLATFORM_EXTENSIONS_V1")
    text=one(text,"const SWITCH_ZONE: u16 = 6;", "const SWITCH_ZONE: u16 = 4;")
    text=one(text,"let mut desc_style = Style::default().fg(DESC_FG).add_modifier(Modifier::ITALIC);","let mut desc_style = Style::default().fg(DESC_FG);")
    text=one(text,'"Filter extensions\\u{2026}"','"Search extensions\\u{2026}"')
    text=one(text,'"FROM VS CODE",','"MARKETPLACE",')
    text=one(text,'put_clipped(buf, sw_x, y, right, "+Add", add_style);',
             'put_clipped(buf, sw_x, y, right, "Add", add_style);')
    text=one(text,"draw_switch(buf, sw_x, y, item.enabled, row_bg, &pal);",
        r'''put_clipped(buf, sw_x + 1, y, right, "\u{2699}",
                    Style::default().fg(if item.enabled { pal.accent } else { DESC_FG })
                    .bg(row_bg.unwrap_or(Color::Reset)));''')
    text=one(text,'''            // Line 2: the blurb.
            let line2_y = y + 1;
            put_clipped(
                buf,
                area.x + 3,
                line2_y,
                right,
                &item.description,
                desc_style,
            );

            self.row_hits.push((y, vis_idx));''',
        '''            // VS Code-like 3-line card with real Marketplace identity.
            put_clipped(buf, area.x + 3, y + 1, right.saturating_sub(1),
                        &item.description, desc_style);
            put_clipped(buf, area.x + 3, y + 2, right.saturating_sub(1),
                        &marketplace_caption(item, marketplace_metadata.as_ref()),
                        Style::default().fg(cx.theme.ui(DESC_FG))
                        .bg(row_bg.unwrap_or(Color::Reset)));
            self.row_hits.push((y, vis_idx));''')
    text=one(text,'let pal = Palette::for_theme(cx.theme);\n\n        // Header caption.',
             'let pal = Palette::for_theme(cx.theme);\n        ensure_native_marketplace_metadata();\n        self.refresh_marketplace_cache();\n        let marketplace_metadata = std::fs::read_to_string(marketplace_config_dir().join("extension_metadata.json")).ok().and_then(|raw| serde_json::from_str::<serde_json::Value>(&raw).ok());\n\n        // Header caption.')
    text=one(text,'    caret_cell: Option<(u16, u16)>,\n}',
             '    caret_cell: Option<(u16, u16)>,\n    last_marketplace_query: String,\n}')
    text=one(text,'            caret_cell: None,\n        }\n    }',
             '            caret_cell: None,\n            last_marketplace_query: String::new(),\n        }\n    }')
    text=one(text,'        if self.filter.is_empty() {\n            return true;\n        }\n        let q = self.filter.to_lowercase();',
        '        if self.filter.is_empty() || item.id.starts_with("marketplace:") {\n            return true;\n        }\n        let q = self.filter.to_lowercase();')
    text=one(text,
        'v.sort_by_key(|&i| self.items[i].group_rank()); // BUILT-IN, INSTALLED, AVAILABLE',
        'v.sort_by_key(|&i| { let it = &self.items[i]; '
        'if !self.filter.is_empty() && it.id.starts_with("marketplace:") '
        '{ (0u8, 0u8) } else { (1u8, it.group_rank()) } });')
    text=one(text,'            self.clamp();\n        }\n    }\n\n    pub fn backspace_filter',
             '            self.request_marketplace_search();\n            self.clamp();\n        }\n    }\n\n    pub fn backspace_filter')
    text=one(text,'            self.clamp();\n        }\n    }\n\n    /// Clear the filter',
             '            self.request_marketplace_search();\n            self.clamp();\n        }\n    }\n\n    /// Clear the filter')
    text=one(text,'        self.filter.clear();\n        self.filter_caret = None;\n        self.clamp();',
             '        self.filter.clear();\n        self.filter_caret = None;\n        self.last_marketplace_query.clear();\n        MARKETPLACE_SEARCH_GENERATION.fetch_add(1, std::sync::atomic::Ordering::SeqCst);\n        self.clamp();')
    methods=r'''
    fn request_marketplace_search(&mut self) {
        let q = self.filter.trim().to_string();
        if q.chars().count() < 3 || q == self.last_marketplace_query { return; }
        self.last_marketplace_query = q.clone();
        let generation = MARKETPLACE_SEARCH_GENERATION.fetch_add(1,
            std::sync::atomic::Ordering::SeqCst) + 1;
        std::thread::spawn(move || {
            std::thread::sleep(std::time::Duration::from_millis(450));
            if MARKETPLACE_SEARCH_GENERATION.load(std::sync::atomic::Ordering::SeqCst) != generation {
                return;
            }
            let _ = std::process::Command::new("tui-platform-extensions")
                .arg("--search").arg(&q)
                .stdout(std::process::Stdio::null())
                .stderr(std::process::Stdio::null())
                .status();
        });
    }

    fn refresh_marketplace_cache(&mut self) {
        self.items.retain(|i| !i.id.starts_with("marketplace:"));
        if self.filter.trim().chars().count() < 3 { self.clamp(); return; }
        let path = marketplace_config_dir().join("extension_search.json");
        let Ok(raw) = std::fs::read_to_string(path) else { return };
        let Ok(doc) = serde_json::from_str::<serde_json::Value>(&raw) else { return };
        if doc.get("query").and_then(|v| v.as_str()) != Some(self.filter.trim()) {
            return;
        }
        let Some(results) = doc.get("results").and_then(|v| v.as_array()) else { return };
        let mut used = std::collections::BTreeSet::new();
        for row in results.iter().take(30) {
            let Some(id) = row.get("id").and_then(|v| v.as_str()) else { continue };
            if !id.contains('.') || !used.insert(id.to_string()) { continue; }
            let name = row.get("name").and_then(|v| v.as_str()).unwrap_or(id);
            let desc = row.get("description").and_then(|v| v.as_str()).unwrap_or("");
            let kind = row.get("compatibility").and_then(|v| v.as_str()).unwrap_or("");
            let install = row.get("croft_target").and_then(|v| v.as_str())
                .map(str::to_string);
            self.items.push(ExtensionItem {
                id: format!("marketplace:{id}"),
                name: name.to_string(),
                description: format!("{desc} · {}", match kind {
                    "native" => "Available in Croft",
                    "installable" => "Install native Croft equivalent",
                    "theme" => "Import via Croft Themes",
                    _ => "VS Code runtime not supported",
                }),
                builtin: false,
                enabled: false,
                available: kind == "installable" && install.is_some(),
                removable: false,
                vscode: true,
                install,
            });
        }
        self.clamp();
    }

'''
    text=one(text,"    pub fn filter_caret(&self) -> usize {",
             methods+"    pub fn filter_caret(&self) -> usize {")
    helper=r'''
static MARKETPLACE_SEARCH_GENERATION: std::sync::atomic::AtomicU64 =
    std::sync::atomic::AtomicU64::new(0);
static MARKETPLACE_SYNC_STARTED: std::sync::OnceLock<()> = std::sync::OnceLock::new();

fn ensure_native_marketplace_metadata() {
    MARKETPLACE_SYNC_STARTED.get_or_init(|| {
        std::thread::spawn(|| {
            let _ = std::process::Command::new("tui-platform-extensions")
                .arg("--sync-native")
                .stdout(std::process::Stdio::null())
                .stderr(std::process::Stdio::null())
                .status();
        });
    });
}

fn marketplace_config_dir() -> std::path::PathBuf {
    if let Some(home) = std::env::var_os("XDG_CONFIG_HOME") {
        return std::path::PathBuf::from(home).join("croft");
    }
    std::path::PathBuf::from(std::env::var_os("HOME").unwrap_or_default())
        .join(".config/croft")
}

fn marketplace_caption(item: &ExtensionItem, metadata: Option<&serde_json::Value>) -> String {
    let id = item.id.strip_prefix("marketplace:").unwrap_or(&item.id);
    let meta = metadata.and_then(|doc| doc.get(id));
    if let Some(publisher) = meta.and_then(|m| m.get("publisher"))
        .and_then(|v| v.as_str())
    {
        let attribution = if item.vscode { publisher.to_string() }
            else { format!("Croft native · VS Code: {publisher}") };
        let count = meta.and_then(|m| m.get("installs"))
            .and_then(|v| v.as_u64()).unwrap_or(0);
        let rating = meta.and_then(|m| m.get("rating"))
            .and_then(|v| v.as_f64()).unwrap_or(0.0);
        return format!("{attribution}{}{}",
            if count > 0 { format!(" · {count} installs") } else { String::new() },
            if rating > 0.0 { format!(" · {rating:.1}/5") } else { String::new() });
    }
    if item.vscode { return String::from("Marketplace extension") }
    if item.builtin { return String::from("Croft · Built-in native") }
    if item.available { return String::from("Croft · Available") }
    String::from("Croft · Installed")
}

'''
    text=one(text,"impl Default for ExtensionsPanel {",
             helper+"impl Default for ExtensionsPanel {")
    path.write_text(text)
    # The stock 32-cell sidebar from upstream clips names and metadata.
    # Widen only when users first visit Extensions at the unmodified default;
    # explicitly resized sidebars remain untouched.
    workbench = root / "src/app/workbench.rs"
    layout = workbench.read_text()
    layout = one(layout,
        "            SidebarView::Extensions => {\n                self.refresh_extensions();",
        "            SidebarView::Extensions => {\n"
        "                if self.sidebar_width == SIDEBAR_WIDTH_DEFAULT {\n"
        "                    self.sidebar_width = 46;\n"
        "                }\n"
        "                self.refresh_extensions();")
    workbench.write_text(layout)
    print("Applied native VS Code-like Extensions patch to pinned Croft")

if __name__=="__main__":
    if len(sys.argv)!=2: raise SystemExit("usage: patch-croft-extensions.py CROFT_ROOT")
    patch(Path(sys.argv[1]).resolve())
