# Pandy slicer plugin protocol, version 1

The Android plugin is `io.github.gccammelli.pandy.slicer` (append `.testbed` for testbed builds). Bind explicitly to its `io.github.gccammelli.pandy.slicer.BIND_V1` service. Its `<applicationId>.permission.SLICE` permission has signature protection; Pandy must request that permission and be signed by the same key. Neither the editor nor printer credentials are part of the service.

Messages use Android `Messenger`. Each request must have `replyTo` and a `request_id` string (1–256 characters, no control characters). The same ID is returned in every response. Only one operation is active at a time. The codes are:

| Request | Code | Data |
| --- | --- | --- |
| Capabilities | 1 | none; returns supported server settings, engine SHA-256, and resource version |
| Slice | 2 | `mode`, `request_json`, `input` and `output` |
| Cancel | 3 | ID of the operation to cancel |
| Resources | 4 | `output` |

`input` and `output` are read- and write-capable `ParcelFileDescriptor`s supplied by the caller. The caller owns the files. Model and result files are limited to 100 MB; requests are limited to 128,000 characters. The service closes its descriptors and removes engine scratch files. Progress (100), success (101), and error (102) replies contain a `text` string; a cancelled operation reports an error. The caller must reject mismatched IDs and verify results before printing.

For `mode=server`, `request_json` is the version-1 original-project request documented in Pandy's integration notes. The service validates the request and the project, prepares it with the server-compatible rules, verifies the generated plate and applied settings, and replies with the version-1 plate metadata. Its `warnings` list is the same as in `mode=editor` below; plugins up to 0.1.9 leave it out in this mode.

A `mode=server` request may name the loaded spools in `filaments`: one entry per project filament, `null` to keep the project's own, for example `[null,{"type":"PETG","id":"GFG99","color":"#FFFFFF"}]`. Each named filament is sliced with Bambu Studio's own preset for that filament ID on the requested printer, or for the material when the ID is unknown, never with the designer's. The result lists them in `applied_filaments`, with the `preset` used. A material without a preset for the printer is an error. The list holds at most 32 entries. A list with only `null` entries counts as not sent, and the result then has no `applied_filaments`. When a named spool is another filament or colour than the project's, in a project with several filaments, the purge volumes are calculated again. Plugins that support this answer `"filaments": true` in their capabilities; the caller must not send the field to others, and must check `applied_filaments` before printing.

When conversion creates an external process preset, the plugin resolves its full trusted system profile before invoking the CLI. The CLI can otherwise silently use generic process defaults for an inherit-only preset; this correction intentionally goes beyond the older server's input preparation.

For `mode=editor`, the JSON contains `version`, `printer`, `process`, `filaments`, `process_overrides`, `filament_overrides`, and `printer_includes`. Overrides and includes map setting keys to strings or arrays of strings. `filament_overrides` is one such map for every filament, or an array with one map per filament, in the order of `filaments` (`{}` for a filament without changes); plugins up to 0.1.13 refuse the array as invalid settings. A list in a filament preset has one value, or one for each nozzle variant in its `filament_extruder_variant`: an override replaces the whole list, so send all of its entries. An optional `nozzle_volume_type` array gives the printer's nozzle flow type for each extruder, left first: exactly one entry per extruder of the printer preset, each one of `Standard`, `High Flow`, `TPU High Flow` or `E3D High Flow`. The plugin passes it to the engine as `--nozzle-volume-type` (it is not a preset key), so the engine slices with that extruder variant's settings and records the type in the sliced file, which the printer compares with its nozzles. Without it both engines slice for Standard nozzles. Plugins up to 0.1.4 reject the field as an unsupported editor job field. Two more optional arrays have one entry per filament. `filament_colors` gives each one's colour as `#RRGGBB`; the plugin passes it as `--filament-colour`, and the engines work out from it how much a change of filament flushes. Send it whenever there is more than one filament: Bambu Studio refuses a plate that changes filaments without it. `filament_map` gives the nozzle each filament is printed with, `"1"` for the left and `"2"` for the right one (`--filament-map-mode Manual --filament-map`). It is refused for a printer with one nozzle; without it the engine chooses, and `filament_maps` in the sliced file says what it chose. Plugins up to 0.1.13 reject both as unsupported editor job fields. An object's filament is its `extruder` in the 3MF's `Metadata/model_settings.config`, counted from 1. The 3MF is one plate without a `Metadata/project_settings.config`, and no object in it may set a blocked option; anything else is refused. Preset names refer to the plugin's profiles. The includes must match the plugin's printer profile, so its start/end G-code cannot be substituted by an IPC caller. The generated job uses `SliceJob.resolvedFiles()` and `SliceJob.arguments()`; complete trusted machine, process and filament profiles are resolved before overrides are applied. The plate is sliced as the caller laid it out: objects are neither moved nor turned, and the slice fails when they overlap, stand too close for printing by object, are partly or completely off the plate, or are in a part of it that the printer keeps free. A prime tower, when the settings need one, stands at the back left (`Placement.place()`). The engines make it deeper the taller the print is, so it stands further from the back edge on a tall plate, or with a large brim or long ribs (`PrimeTower`). It also stands further in the more filaments there are, the thinner the layers and the more each one primes the nozzle with. The place assumes that all of them are changed on one layer. A tower that doesn't fit after all is refused with a message that names it; plugins up to 0.1.13 gave every tower the room of two filaments, so they can refuse three or more. Plugins 0.1.9 to 0.1.11 gave every tower 36 mm, so they refuse tall plates that need one: from about 126 to 181 mm, depending on the printer and the engine. Plugins up to 0.1.8 let the engine rearrange the plate, so the sliced file may not match the caller's layout. The success text is `{"version":1,"warnings":[...]}`; the 3MF is written to the output descriptor. `warnings` lists, in the slicer's own words, what it warned about a plate it did slice, such as floating regions without supports (empty when there was nothing). They don't make the slice fail: the caller shows them and lets the user decide. The field is left out when the slicer's log could not be read to its end and nothing was found, and by plugins up to 0.1.5, so its absence means "not known", not "no warnings".

Resources writes the plugin's engine resource ZIP to the output descriptor and replies with `{"version":1,"sha256":"..."}`, the SHA-256 of those exact ZIP bytes. The caller should check the digest, bound extraction, and reject unsafe paths before using the profiles. The archive is provided by the AGPL plugin at runtime and is not linked into Pandy.

## Engine selection

`CAPABILITIES`, `RESOURCES`, and `SLICE` accept `engine_id`: `bambu` or `orca`.
Omission means Bambu for existing version-1 clients. Unknown or uninstalled
engines are errors; there is no fallback to a different engine. Capabilities
include an `engines` array of installed engines (`id`, `name`, `version`,
`supported_modes`), plus the selected `engine_id`, `engine_version`,
`supported_modes`, and `profile_root`. Bambu supports `editor` and `server`;
Orca currently supports `editor` for BBL printers. Orca's server settings list is
empty and server requests are rejected before reading the model.

Each resources reply includes `engine_id`, `resource_version`, and `profile_root`
as well as the ZIP's `sha256`. Read preset paths relative to `profile_root`
(`resources` for Bambu, `pandy/editor` for Orca). Schema and layout remain at
`pandy/schema.json` and `pandy/layout.json`. Orca's official CLI uses binary `.opc`
profiles; its separate editor JSON comes from the pinned matching source.

Orca slice requests **must** include the `resource_version` returned by its
capabilities/resources reply. A mismatch is rejected. Bambu also checks the
version if supplied, while retaining compatibility with older clients that omit
it. Cache profiles and settings by both engine ID and resource version; switching
engines requires reloading presets and clearing previous overrides and results.
Successful slice metadata includes `engine_id` and `engine_version`.

Orca jobs retain the selected presets' inheritance, register their complete user
presets in a fresh data directory, and run without `--strict`: that flag fails the
run for every warning about the model (floating regions, for instance), which the
plugin returns in `warnings` instead, as it does for Bambu. The plugin still
rejects a successful exit whose result.json lists any other class of warning, such
as a substituted config value, which `--strict` alone does not reject.
