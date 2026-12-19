# Nina: reaching local apps — TypeWhisper and Mac automation surfaces

Date: 2026-12-19. Read-only survey (no installs, no edits besides this file, no secrets read).

## Result

- **TypeWhisper 1.8.3 is installed** (`/Applications/TypeWhisper.app`) and **running** (PID 789) with its **local HTTP API enabled on `127.0.0.1:8978`** and **auth currently OFF** (`apiServerRequiresAuthentication = 0`). [verified]
- Best route for Nina: **TypeWhisper's own local HTTP API (`/v1/dictionary/terms`, `/v1/dictionary/corrections`, `/v1/settings/audio`, `/v1/dictation/*`, `/v1/workflows`)**, reading port+token from `~/Library/Application Support/TypeWhisper/api-discovery.json`. Bundled `typewhisper-cli` wraps the same API and does settings export/import. [API verified live for GETs; writes documented in official source, not exercised this session]
- **Do not edit TypeWhisper's SQLite stores directly** (`dictionary.store` etc. are Core Data with WAL). Use the API, or CLI export→edit JSON→import. [danger assessment unverified-by-test; store format verified]
- Other apps on this Mac mostly reach Nina through **bundled CLIs** (Orca, cmux, ego-browser, Obsidian CLI, Booya, jarvis-say), **URL schemes** (obsidian, slack, tg, whatsapp, viber, orca, ego, typewhisper), **plist configs** (SoundSource, Maccy, etc.) or **Shortcuts** (`/usr/bin/shortcuts`). Few have AppleScript dictionaries; UI automation is the last resort.
- Ranked reach options: (1) app CLI/API > (2) MCP server (thin wrapper over #1) > (3) documented config file while closed > (4) AppleScript/Shortcuts > (5) Accessibility UI control.

## TypeWhisper — verified facts

- App: `/Applications/TypeWhisper.app`, CFBundleIdentifier `com.typewhisper.mac`, version `1.8.3` (1628), `LSUIElement=1`, URL scheme `typewhisper` registered in Info.plist. No `.sdef`/AppleScript dictionary in bundle. [verified]
- Running: `/Applications/TypeWhisper.app/Contents/MacOS/TypeWhisper` (PID 789); listens `127.0.0.1:8978` (IPv4 only). [verified]
- Defaults (`defaults read com.typewhisper.mac`, 123 lines, keys only inspected): `apiServerEnabled=1`, `apiServerRequiresAuthentication=0`, `selectedEngine=parakeet`, `selectedLanguage=auto`, `plugin.com.typewhisper.parakeet.vocabularyBoostingEnabled=1`, plugin/hotkey/recovery keys, sync/device IDs. No secret values printed. [verified]
- Discovery file: `~/Library/Application Support/TypeWhisper/api-discovery.json` = `{port: 8978, token: <43 chars, masked>, version: 1}`; `api-port` contains `8978`. File is owner-only (`-rw-------`). Never log or echo the token. [verified]
- Data dir `~/Library/Application Support/TypeWhisper/`:
  - `dictionary.store` (+ `-shm`, `-wal`): Core Data SQLite, table `ZDICTIONARYENTRY` (73 rows: 39 `term`, 34 `correction`; 38 enabled terms, 34 enabled corrections). Columns: `ZORIGINAL`, `ZREPLACEMENT`, `ZENTRYTYPE`, `ZISENABLED`, `ZCASESENSITIVE`, `ZISREGEX`, `ZUSAGECOUNT`, timestamps, `ZID` BLOB. [verified schema + counts]
  - Other stores: `profiles.store`, `snippets.store`, `prompt-actions.store`, `workflows.store`, `history.store`, `usage-statistics.store` (all SQLite/WAL). [verified listing]
  - `PluginData/com.typewhisper.{filler-words,obsidian,parakeet,speaker-diarization,speechanalyzer}/` (mostly empty), `Plugins/`, `MarketplaceCache/plugins-community-v1.json`, `dictation-recovery/*.m4a` (recent audio), `error-log.json`, `VoiceProfiles/`. [verified]
- Bundled CLI: `/Applications/TypeWhisper.app/Contents/MacOS/typewhisper-cli --help` [verified]. Commands: `transcribe <file>`, `status`, `models [list|load|unload|delete]`, `export <file>`, `import <file> [--replace]`, `audio`, `audio set <file>`, `completions <shell>`. Global opts: `--port`, `--api-token`, `--dev`, `--json`. **No dictionary command in the CLI** — use HTTP API for terms/corrections. `typewhisper-cli status --json` returned ready/parakeet/`parakeet-tdt-0.6b-v3`/api_version 1.2. [verified]
- Official docs (GitHub `TypeWhisper/typewhisper-mac` README + `Services/HTTPServer/APIHandlers.swift` on `main`, fetched 2026-12-19): [verified read]
  - API binds `127.0.0.1` only, disabled by default, default port 8978. Official README says every endpoint except `GET /v1/status` needs bearer token (`Authorization: Bearer …` or `X-TypeWhisper-API-Token`); this 1.8.3 install has auth off, so unauthenticated GETs returned 200. Future versions may enforce the token — always send it from the discovery file. [verified discrepancy]
  - Dictionary: `GET /v1/dictionary/terms`; `PUT /v1/dictionary/terms {"terms":[...],"replace":false}` (merge, or replace all); `DELETE /v1/dictionary/terms {"term":"..."}`. `GET /v1/dictionary/corrections`; `PUT /v1/dictionary/corrections {"original","replacement","caseSensitive":false,"isRegex":false}` (upsert by original); `DELETE /v1/dictionary/corrections {"original","isRegex":false}`. Invalid regex → 400. [documented in official source]
  - Audio settings: `GET /v1/settings/audio`; `PATCH /v1/settings/audio` (input_priority, audio_ducking_enabled, audio_ducking_level, pause_media_during_recording, sound_feedback_enabled; 409 while recording). [documented; GET returned 200]
  - Settings backup: `GET /v1/settings/export`; `POST /v1/settings/import[?mode=replace]` (merge/replace workflows/profiles/prompt actions; never deletes; skips hotkeys/plugins/update channel). CLI `export`/`import` use same schema. [documented]
  - Dictation/recorder: `POST /v1/dictation/start|stop`, `GET /v1/dictation/status|transcription?id=`, `POST /v1/recorder/start|stop`, `GET /v1/recorder/status`. Workflows: `GET /v1/rules`, `PUT /v1/rules/toggle?id=`, `GET /v1/workflows`, `POST /v1/workflows/run`. History search, models list/load/unload, transcribe (`/v1/transcribe`, `/v1/transcribe/local-file`), `GET /v1/llm/models`, `POST /v1/llm/process`. [documented; GETs on models/audio/workflows/llm models returned 200]
- Live read-only API checks this session [verified]: `GET /v1/status` 200 (ready, parakeet-tdt-0.6b-v3, capabilities transcribe/llm/workflows, remote_writing_allowed=false); `GET /v1/dictionary/terms` 200 count 38 (e.g. "Nina", "Orca", "TypeWhisper"); `GET /v1/dictionary/corrections` 200 count 34 (e.g. `cloud→claude`, `igor→yegor`, `APA→API`); `GET /v1/models|settings/audio|workflows|llm/models` all 200 without auth. No writes were attempted.
- Owner's vault page `~/memory-vault/pages/typewhisper-dictation.md` (2026-12-17) claims `PUT /v1/dictionary/terms` worked, corrections PUT rejected all body shapes, and working write path is `typewhisper-cli export f.json` → add `dictionaryEntries` items `{type:"correction",original,replacement,isEnabled:true,isRegex:false,caseSensitive:false,source:"manual"}` → `typewhisper-cli import f.json` (full export required). [vault claim, NOT re-verified this session]
- URL scheme: `typewhisper://` declared in Info.plist; routes not extracted — unverified. No App Intents/Shortcut files found in repo tree listing — unverified.
- Official MCP server: `TypeWhisper/typewhisper-mcp` on GitHub, npm `@typewhisper/mcp` v0.1.2 [verified via `npm view`]; requires Node 20+, API server enabled; tools: status, list_models, transcribe_file, search_history, list/upsert/delete dictionary terms, list/upsert/delete dictionary corrections. **Not installed on this Mac** (`typewhisper-mcp` not in PATH; global npm has only `exa-mcp-server`, `mcporter`). [verified]

## Other installed apps / local automation surfaces (installed list only)

| App / tool | Verified surface | Recommended route |
|---|---|---|
| Orca (`/Applications/Orca.app`) | `orca` CLI in PATH (`Contents/Resources/bin/orca`); `orca status` showed appRunning/runtime ready; `orca://` scheme; `orca mcp list`, `agent-context`, terminal/agent/plugin commands; GUI app | CLI (`orca status` etc.) [verified] |
| cmux (`/Applications/cmux.app`) | `/opt/homebrew/bin/cmux` socket CLI; password auth via `CMUX_SOCKET_PASSWORD`/Settings; config `~/.config/cmux/cmux.json` (+`cmux-next.json`); `cmux reload-config`, `cmux settings path` | CLI; edit cmux.json only with backup [verified] |
| ego lite | CLI `~/.local/bin/ego-browser` (v2.3.1 skill), `scripting.sdef` (standard app/window commands), `ego://` scheme, drives Chromium via nodejs script | CLI (`ego-browser`) [verified] |
| Obsidian | `md.obsidian`, `obsidian://`; vaults: `~/memory-vault` (open), `~/Documents/Obsidian Vault`; bundled `/Applications/Obsidian.app/Contents/MacOS/obsidian-cli` printed "unable to find Obsidian" (app not running; only QuickLook extension seen) | Plain Markdown file edits for notes; `obsidian-cli` when app running [verified] |
| Browsers: Brave, Chrome, Dia, Safari | `.sdef` present for all four (Chrome/Brave/Dia `scripting.sdef`); ego-browser drives Chromium; Chrome DevTools MCP npm `chrome-devtools-mcp` 1.17.0 exists (not installed) | ego-browser CLI for web; AppleScript only for simple tab/URL control [verified files; MCP version npm-verified] |
| Shortcuts (system) | `/usr/bin/shortcuts`; `shortcuts list` = "Turn Text Into Audio", "Shorten URL"; `shortcuts run <name> [--input-path …]` | `shortcuts run` for existing shortcuts [verified] |
| SoundSource | `/Applications/SoundSource.app`; prefs `com.rogueamoeba.soundsource`; `~/Library/Application Support/SoundSource/{Models,Presets}.v2.plist`; no extra CLI binary, **no `.sdef`** | Closed-file plist edit (unverified schema) or Accessibility UI; no API found [verified absence] |
| Maccy | `org.p0deje.Maccy` defaults keys (hotkeys, historySize, pinTo, pasteByDefault…); `Storage.sqlite` (Core Data `ZHISTORYITEM`) in `~/Library/Containers/org.p0deje.Maccy/.../Maccy/`; no CLI/sdef | UI/keystroke only; don't touch history SQLite [verified] |
| Slack | `slack://` scheme; binary `/Applications/Slack.app/Contents/MacOS/Slack`; no sdef/CLI found | URL scheme / UI only [verified] |
| Telegram, WhatsApp, Viber | URL schemes `tg`/`telegram`, `whatsapp`, `viber`; no sdef/CLI | URL scheme / UI only [verified plist] |
| Xcode | `.sdef` present, `xcodebuild` standard; not a config target here | AppleScript/xcodebuild if needed [verified file] |
| Booya | CLI `~/.local/bin/booya` (screen recorder: `sources`, `record`, `doctor`); prefs domain `dev.booya.app` | CLI [verified] |
| jarvis voice tools | `~/.local/bin/jarvis-say` (Piper TTS→afplay pipeline; env `JARVIS_VOICE`, `JARVIS_MUTE_FILE` default `~/.cache/jarvis_muted`), `jarvis-mute`/`jarvis-unmute` (reported muted) | CLI [verified] |
| No-CLI small apps | Hidden Note (`local.hiddennote`), QuickShade (`jp.questbeat.Shade`), Interview Practice (`local.interview.practice`), Stats, AppCleaner, CamPhoto, Antigravity, Windows App, Lingonberry Router (retired): none in `/Applications` `.sdef` find or PATH | `defaults read` inspection; UI only [verified absence] |
| System dictation | `/System/Library/Input Methods/DictationIM.app` exists; not investigated | out of scope [unverified] |
| MCP tooling on Mac | `mcporter` 0.17.1 and `exa-mcp-server` 3.2.1 global npm; npm registry has `@typewhisper/mcp` 0.1.2, `obsidian-mcp` 2.0.1, `mcp-obsidian` 1.0.0, `chrome-devtools-mcp` 1.17.0, `@steipete/macos-automator-mcp` 0.4.7, `apple-mcp` 1.0.0 | Prefer app API/CLI directly; add MCP only where a client needs it [versions verified] |

## Reach options compared (safety / reliability)

1. **App's own CLI / local API** — highest. Typed JSON, stable contract, no UI state or focus needed; supports read-back and backups. TypeWhisper API is loopback-only, token-capable; Orca/cmux/ego/obsidian/booya CLI are first-party. Needs: server/CLI running (and token if enabled).
2. **MCP server** — same safety as #1 because it wraps the API; adds dependency (Node/npx, supply chain, token in config). Only worth it if Nina's host consumes MCP; otherwise plain HTTP/CLI is simpler and one less moving part. Needs: install + token/port config (ask owner before installing).
3. **Editing config files while closed** — moderate. Fine for documented plists/JSON (e.g. `defaults write`, SoundSource presets, cmux.json), with backup + app-closed + read-back. **Unsafe for undocumented Core Data SQLite stores with WAL** (TypeWhisper `dictionary.store`, Maccy `Storage.sqlite`): schema, WAL/transactions and checksums can corrupt state; use app API/export-import instead. Needs: app closed, backup, exact schema knowledge.
4. **AppleScript / Shortcuts** — moderate. Good where `.sdef` exists (Chrome/Brave/Dia, ego lite, Xcode) or for `shortcuts run`; needs per-app Automation permission (TCC prompt once, owner must approve) and Accessibility for System Events UI scripting. Fragile on apps with no dictionary (SoundSource, Maccy, Slack, TypeWhisper).
5. **Accessibility UI control** — lowest. Screen coordinates, focus, window state and app updates break it; requires Accessibility permission; race conditions with dictation/hotkeys. Keep as fallback only.

## Recommendations per app + what the owner must do

- **TypeWhisper (dictation/dictionary)**: use HTTP API or `typewhisper-cli`. Owner: (a) keep API server enabled in Settings > Advanced (already on); (b) turn authentication ON when available/upgrade installs it — currently `apiServerRequiresAuthentication=0`, any local process can write terms; (c) optionally install CLI symlink (`Settings > Advanced > CLI Tool > Install` → `/usr/local/bin/typewhisper`) so PATH calls work without full path; (d) if API writes for corrections fail on 1.8.3, use `export → edit JSON → import` (vault-documented). No Accessibility needed. Safety: always export backup before dictionary writes; use `PUT ... {"terms":[...],"replace":false}` to merge rather than replace unless intended.
- **Orca**: `orca` CLI (already in PATH, runtime ready). No owner action.
- **cmux**: `cmux` CLI; owner owns socket password if set (don't read it). Changes via CLI or `cmux.json` + `reload-config` with `.bak`.
- **Obsidian**: treat `~/memory-vault` as files for notes; `obsidian-cli` only when Obsidian running. No owner action beyond launching Obsidian if CLI needed.
- **Browsers**: `ego-browser` CLI (ego lite) is the primary; AppleScript for simple control only after owner grants Automation permission.
- **Shortcuts**: `shortcuts run "Turn Text Into Audio"` (or add dedicated Shortcut) — owner creates the shortcut; no installs.
- **SoundSource / Maccy / Slack / Telegram / WhatsApp / Viber / small apps**: no CLI/API found. Prefer URL schemes for chat apps; for config, `defaults read` inspection first, and flag UI automation as fallback requiring Accessibility permission from owner.

## First safe live checks for Nina (read-only)

```bash
# TypeWhisper: discovery (never print token), status, counts only
PORT=$(python3 -c "import json;print(json.load(open('$HOME/Library/Application Support/TypeWhisper/api-discovery.json'))['port'])")
TOKEN=$(python3 -c "import json;print(json.load(open('$HOME/Library/Application Support/TypeWhisper/api-discovery.json'))['token'])")
curl -sS "http://127.0.0.1:$PORT/v1/status"
curl -sS -H "Authorization: Bearer $TOKEN" "http://127.0.0.1:$PORT/v1/dictionary/terms" | python3 -c "import sys,json;d=json.load(sys.stdin);print('terms',d['count'])"
/Applications/TypeWhisper.app/Contents/MacOS/typewhisper-cli status --json
# Orca / cmux / Shortcuts / Obsidian
orca status
cmux settings path
shortcuts list
/Applications/Obsidian.app/Contents/MacOS/obsidian-cli --help   # only if Obsidian is running
# TypeWhisper prefs keys only (no values): defaults read com.typewhisper.mac | head
```

## Verified vs unverified summary

- Verified this session: installs, bundle metadata/scheme, no TypeWhisper sdef, running process/port, defaults flags, discovery file shape, data-dir files, dictionary.store schema/counts, CLI help/status, read-only GET endpoints and response shapes, official README + APIHandlers.swift routes, npm MCP availability, other apps' CLIs/sdefs/schemes/config paths, shortcuts list, vault paths.
- Unverified: TypeWhisper API write calls (PUT/DELETE/PATCH/import) this session; `typewhisper://` routes; AppleScript UI fallback viability; SoundSource/Maccy plist write schemas; MCP servers' actual runtime behavior; macOS TCC prompts not triggered.
