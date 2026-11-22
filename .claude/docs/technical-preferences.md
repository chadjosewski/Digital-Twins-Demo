# Technical Preferences

<!-- project.yaml at the repo root is the machine-readable source of truth for
     engine, specialists, naming, performance, platform, and testing.framework.
     This file is the human-readable LEGACY FALLBACK: agents and skills resolve
     each key from project.yaml first and fall back here only when the
     project.yaml key is absent. /setup-engine dual-writes both.
     Forbidden patterns and allowed libraries are NOT migrated — they live only
     in this file. Populated by /setup-engine; updated as decisions are made. -->

## Engine & Language

- **Engine**: Unreal Engine 5.8 (5.8.3 installed at `C:/Program Files/Epic Games/UE_5.8`)
- **Language**: Blueprint (primary), C++ where needed (module `SAS_DT_Demo`: MQTT feed marshaling, CSV parsing)
- **Rendering**: Lumen + Nanite (deferred); Substrate enabled (`r.Substrate=True`), hardware ray tracing on
- **Physics**: Chaos

## Input & Platform

<!-- Written by /setup-engine. Read by /ux-design, /ux-review, /test-setup, /team-ui, and /dev-story -->
<!-- to scope interaction specs, test helpers, and implementation to the correct input methods. -->

- **Target Platforms**: PC (Windows)
- **Input Methods**: Keyboard/Mouse
- **Primary Input**: Keyboard/Mouse
- **Gamepad Support**: None (demo has no gameplay input; the platform table's PC-only default is Partial — chosen None deliberately)
- **Touch Support**: None
- **Platform Notes**: Demo/viewer application; only hotkeys (e.g. `C` = synthetic capture toggle) and HUD buttons. See `design/gdd/mini-warehouse-twin.md`.

## Naming Conventions

- **Classes**: Prefixed PascalCase (`A` Actor, `U` UObject, `F` struct, `E` enum, `I` interface), e.g. `UTwinFeedSubsystem`, `FAgvSample`
- **Variables**: PascalCase (e.g., `ReplayTimeSeconds`)
- **Signals/Events**: Delegates as PascalCase `On<Event>` (e.g., `OnSample`, `OnFeedStatusChanged`)
- **Files**: Match class without prefix (e.g., `TwinFeedSubsystem.h`)
- **Scenes/Prefabs**: Levels `Lvl_[Name]`; Blueprints `BP_[Name]`, widgets `WBP_[Name]`, materials `M_`/`MI_`/`MF_`
- **Constants**: UNVERIFIED — not sourceable from `docs/engine-reference/unreal/`; confirm before relying on it
- **Booleans**: `b` prefix (e.g., `bIsLive`)

## Performance Budgets

- **Target Framerate**: 60 fps (PIE, 1080p, RTX 5070 Ti, capture off)
- **Frame Budget**: 16.6 ms
- **Draw Calls**: [TO BE CONFIGURED — no sourced default; measure with `stat RHI`]
- **Memory Ceiling**: [TO BE CONFIGURED — no sourced default]

## Testing

- **Framework**: Unreal Automation tests (simple automation tests / Automation Spec), in `Source/SAS_DT_Demo/Private/Tests/`, named `SAS_DT_Demo.[System].[Scenario]`
- **Minimum Coverage**: [TO BE CONFIGURED]
- **Required Tests**: Feed parsing (CSV, JSON payload), sequence ordering; gameplay systems as added

## Forbidden Patterns

<!-- Add patterns that should never appear in this project's codebase -->
- [None configured yet — add as architectural decisions are made]

## Allowed Libraries / Addons

<!-- Add approved third-party dependencies here -->
- [None configured yet — add as dependencies are approved]

## Architecture Decisions Log

<!-- Quick reference linking to full ADRs in docs/architecture/ -->
- [No ADRs yet — use /architecture-decision to create one]

## Engine Specialists

<!-- Written by /setup-engine when engine is configured. -->
<!-- Read by /code-review, /architecture-decision, /architecture-review, and team skills -->
<!-- to know which specialist to spawn for engine-specific validation. -->

- **Primary**: unreal-specialist
- **Language/Code Specialist**: ue-blueprint-specialist (Blueprint graphs) or unreal-specialist (C++)
- **Shader Specialist**: unreal-specialist (no dedicated shader specialist — primary covers materials)
- **UI Specialist**: ue-umg-specialist (UMG widgets, CommonUI, input routing, widget styling)
- **Additional Specialists**: ue-gas-specialist (Gameplay Ability System, attributes, gameplay effects), ue-replication-specialist (property replication, RPCs, client prediction, netcode)
- **Routing Notes**: Invoke primary for C++ architecture and broad engine decisions. Invoke Blueprint specialist for Blueprint graph architecture and BP/C++ boundary design. Invoke GAS specialist for all ability and attribute code. Invoke replication specialist for any multiplayer or networked systems. Invoke UMG specialist for all UI implementation.

### File Extension Routing

<!-- Skills use this table to select the right specialist per file type. -->
<!-- If a row says [TO BE CONFIGURED], fall back to Primary for that file type. -->

| File Extension / Type | Specialist to Spawn |
|-----------------------|---------------------|
| Game code (.cpp, .h files) | unreal-specialist |
| Shader / material files (.usf, .ush, Material assets) | unreal-specialist |
| UI / screen files (.umg, UMG Widget Blueprints) | ue-umg-specialist |
| Scene / prefab / level files (.umap, .uasset) | unreal-specialist |
| Native extension / plugin files (Plugin .uplugin, modules) | unreal-specialist |
| Blueprint graphs (.uasset BP classes) | ue-blueprint-specialist |
| General architecture review | unreal-specialist |
