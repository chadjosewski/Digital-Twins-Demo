# Unreal Engine — Version Reference

| Field | Value |
|-------|-------|
| **Engine Version** | Unreal Engine 5.8 (5.8.3) |
| **Installed at pin time** | 5.8.3 (build 5.8.3-58210709) at `C:/Program Files/Epic Games/UE_5.8` — probed 2026-10-14 via the Epic launcher manifest and the running editor; matches the pin |
| **Release Date** | 5.8: 2026-06-17 (gamefromscratch, secondary — Epic's release notes do not state it); 5.8.3 hotfix: 2026-09-22 (Epic forum) |
| **Project Pinned** | 2026-10-14 |
| **Last Docs Verified** | 2026-10-14 |
| **LLM Knowledge Cutoff** | Template baseline May 2025; the model that ran this pin (Claude Sonnet 5.5) states June 2026 |
| **Risk Level** | HIGH — 5.8 released at the edge of the stated cutoff; 5.8.x hotfixes and plugin internals beyond it |

## Knowledge Gap Warning

The template baseline assumes training data covers Unreal Engine up to ~5.3, so
5.4–5.8 must be treated as unknown to the model. Even a model with a mid-2026
cutoff will not know the 5.8.x hotfixes or the internals of Experimental plugins
(MQTT, Unreal MCP). Always cross-reference this directory — and for plugin
behaviour, the installed engine source — before suggesting Unreal API calls.

## Installed-Version Gap Warning

The warning above is one-directional — it covers the **model** knowing less than
this pin. The reverse gap is real and `/setup-engine` §3 creates it deliberately
("pin the newer one and upgrade later"): this reference can sit **ahead of the
installed editor**, and an agent citing it correctly then emits APIs that do not
compile locally. **Check `Installed at pin time` above before trusting a
version-qualified claim** — `NOT DETERMINED` means the gap is unknown, not absent.

## Post-Cutoff Version Timeline

| Version | Release | Risk Level | Key Theme |
|---------|---------|------------|-----------|
| 5.4 | ~Mid 2025 | HIGH | Motion Design tools, animation improvements, PCG enhancements |
| 5.5 | ~Sep 2025 | HIGH | Megalights (millions of lights), animation authoring, MegaCity demo |
| 5.6 | ~Oct 2025 | MEDIUM | Performance optimizations, bug fixes |
| 5.7 | Nov 2025 | HIGH | PCG production-ready, Substrate production-ready, AI assistant |
| 5.8 | 2026-06-17 | HIGH | Movie Render Graph and MegaLights production-ready; USD (Interchange) production-ready for asset import; experimental Unreal MCP plugin; Windows audio default WASAPI; Zen cooked store default |

## Major Changes from UE 5.7 to UE 5.8

See the `## 5.7 → 5.8` sections appended to `breaking-changes.md`,
`deprecated-apis.md` and `current-best-practices.md` (sourced 2026-10-14 from the
5.8 release notes, the 5.8.3 hotfix post and the installed 5.8.3 engine source).

## Major Changes from UE 5.3 to UE 5.7

### Breaking Changes
- **Substrate Material System**: New material framework (replaces legacy materials)
- **PCG (Procedural Content Generation)**: Production-ready, major API changes
- **Megalights**: New lighting system (millions of dynamic lights)
- **Animation Authoring**: New rigging and animation tools
- **AI Assistant**: In-editor AI guidance (experimental)

### New Features (Post-Cutoff)
- **Megalights**: Dynamic lighting at massive scale (millions of lights)
- **Substrate Materials**: Production-ready modular material system
- **PCG Framework**: Procedural world generation (production-ready in 5.7)
- **Enhanced Virtual Production**: MetaHuman integration, deeper VP workflows
- **Animation Improvements**: Better rigging, blending, procedural animation
- **AI Assistant**: In-editor AI help (experimental)

### Deprecated Systems
- **Legacy Material System**: Migrate to Substrate for new projects
- **Old PCG API**: Use new production-ready PCG API (5.7+)

## Verified Sources

- Official docs: https://docs.unrealengine.com/5.7/
- UE 5.7 release notes: https://dev.epicgames.com/documentation/en-us/unreal-engine/unreal-engine-5-7-release-notes
- What's new in 5.7: https://dev.epicgames.com/documentation/en-us/unreal-engine/whats-new
- UE 5.7 announcement: https://www.unrealengine.com/en-US/news/unreal-engine-5-7-is-now-available
- UE 5.5 blog: https://www.unrealengine.com/en-US/blog/unreal-engine-5-5-is-now-available
- Migration guides: https://docs.unrealengine.com/5.7/en-US/upgrading-projects/
- UE 5.8 release notes (fetched 2026-10-14): https://dev.epicgames.com/documentation/en-us/unreal-engine/unreal-engine-5-8-release-notes
- UE 5.8.3 hotfix (fetched 2026-10-14): https://forums.unrealengine.com/t/5-8-3-hotfix-released/2833315
- UE 5.8 release date (secondary, fetched 2026-10-14): https://gamefromscratch.com/unreal-engine-5-8-released/
- Installed engine source, `C:/Program Files/Epic Games/UE_5.8` (5.8.3-58210709) — cited by file:line in the 5.7 → 5.8 sections
