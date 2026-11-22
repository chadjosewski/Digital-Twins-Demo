# Unreal Engine 5.7 — Breaking Changes

**Last verified:** 2026-02-13

This document tracks breaking API changes and behavioral differences between Unreal Engine 5.3
(likely in model training) and Unreal Engine 5.7 (current version). Organized by risk level.

## HIGH RISK — Will Break Existing Code

### Substrate Material System (Production-Ready in 5.7)
**Versions:** UE 5.5+ (experimental), 5.7 (production-ready)

Substrate replaces the legacy material system with a modular, physically accurate framework.

```cpp
// ❌ OLD: Legacy material nodes (still work but deprecated)
// Standard material graph with Base Color, Metallic, Roughness, etc.

// ✅ NEW: Substrate material layers
// Use Substrate nodes: Substrate Slab, Substrate Blend, etc.
// Modular material authoring with true physical accuracy
```

**Migration:** Enable Substrate in `Project Settings > Engine > Substrate` and rebuild materials using Substrate nodes.

---

### PCG (Procedural Content Generation) API Overhaul
**Versions:** UE 5.7 (production-ready)

PCG framework reached production-ready status with major API changes.

```cpp
// ❌ OLD: Experimental PCG API (pre-5.7)
// Old node types, unstable API

// ✅ NEW: Production PCG API (5.7+)
// Use FPCGContext, IPCGElement, new node types
// Stable API, production-ready workflow
```

**Migration:** Follow PCG migration guide in 5.7 docs. Expect significant refactoring for experimental PCG code.

---

### Megalights Rendering System
**Versions:** UE 5.5+

New lighting system supports millions of dynamic lights.

```cpp
// ❌ OLD: Limited dynamic lights (clustered forward shading)
// Max ~100-200 dynamic lights before performance degrades

// ✅ NEW: Megalights (5.5+)
// Millions of dynamic lights with minimal performance cost
// Enable: Project Settings > Engine > Rendering > Megalights
```

**Migration:** No code changes needed, but lighting behavior may differ. Test scenes after enabling.

---

## MEDIUM RISK — Behavioral Changes

### Enhanced Input System (Now Default)
**Versions:** UE 5.1+ (recommended), 5.7 (default)

Enhanced Input is now the default input system.

```cpp
// ❌ OLD: Legacy input bindings (deprecated)
InputComponent->BindAction("Jump", IE_Pressed, this, &ACharacter::Jump);

// ✅ NEW: Enhanced Input
SetupPlayerInputComponent(UInputComponent* PlayerInputComponent) {
    UEnhancedInputComponent* EIC = Cast<UEnhancedInputComponent>(PlayerInputComponent);
    EIC->BindAction(JumpAction, ETriggerEvent::Started, this, &ACharacter::Jump);
}
```

**Migration:** Replace legacy input bindings with Enhanced Input actions.

---

### Nanite Default Enabled
**Versions:** UE 5.0+ (optional), 5.7 (encouraged)

Nanite virtualized geometry is now the recommended workflow for static meshes.

```cpp
// Enable Nanite on static mesh:
// Static Mesh Editor > Details > Nanite Settings > Enable Nanite Support
```

**Migration:** Convert high-poly meshes to Nanite. Test performance on target platforms.

---

## LOW RISK — Deprecations (Still Functional)

### Legacy Material System
**Status:** Deprecated but supported
**Replacement:** Substrate Material System

Legacy materials still work, but Substrate is recommended for new projects.

---

### Old World Partition (UE4 Style)
**Status:** Deprecated
**Replacement:** World Partition (UE5+)

Use UE5's World Partition system for large worlds.

---

## Platform-Specific Breaking Changes

### Windows
- **UE 5.7**: DirectX 12 is now default (was DX11 in older versions)
- Update shaders for DX12 compatibility

### macOS
- **UE 5.5+**: Metal 3 required (minimum macOS 13)

### Mobile
- **UE 5.7**: Minimum Android API level raised to 26 (Android 8.0)
- Minimum iOS deployment target raised to iOS 14

---

## Migration Checklist

When upgrading from UE 5.3 to UE 5.7:

- [ ] Review Substrate materials (convert if ready for new system)
- [ ] Audit PCG usage (update to production API if using experimental)
- [ ] Test Megalights performance (enable and benchmark)
- [ ] Migrate legacy input to Enhanced Input
- [ ] Convert high-poly meshes to Nanite
- [ ] Update shaders for DX12 (Windows) or Metal 3 (macOS)
- [ ] Verify minimum platform versions (Android 8.0, iOS 14)
- [ ] Test Lumen and Nanite performance on target hardware

---

**Sources:**
- https://dev.epicgames.com/documentation/en-us/unreal-engine/unreal-engine-5-7-release-notes
- https://dev.epicgames.com/documentation/en-us/unreal-engine/upgrading-projects-to-newer-versions-of-unreal-engine

---

## 5.7 → 5.8

**Last verified:** 2026-10-14 · Installed at pin time: 5.8.3 (5.8.3-58210709)

Sources: **[R]** UE 5.8 release notes · **[H]** 5.8.3 hotfix post · **[S]** installed
5.8.3 engine source (`C:/Program Files/Epic Games/UE_5.8`), cited by file:line.

### From the 5.8 release notes [R]

- **Zen storage:** config key `AllowRemoteNetworkService` renamed `RemoteNetworkService`;
  it now takes `None`, `Unsecured` or `GeneratedStaticKey` instead of true/false.
  Zenserver is enabled by default as the cooked output store — projects that disabled
  Zen must enable it manually; for professional use set `LimitProcessLifetime=false`
  in the `Zen.AutoLaunch` section of `DefaultEngine.ini`.
- **Windows audio backend:** default switches from XAudio2 to WASAPI ("No changes are
  required"). Revert with `[Audio] AudioMixerModuleName=AudioMixerXAudio2` in
  `Config/Windows/WindowsEngine.ini`.
- **MetaSound:** `FNodeClassMetadata::DefaultInterface` now accepts `FClassInterface`
  (replacing `FVertexInterface`); deprecated input/output node creation helpers were
  removed from `IDataTypeRegistry`.
- **Audio sections (Sequencer):** "Looping" renamed "Repeating"; sections no longer
  auto-expand when keys are added outside their bounds.
- **FastGeoStreaming:** `FastGeoStreaming.ini` → `DefaultFastGeoStreaming.ini`;
  `EProxyCreationState::Pending` and `UFastGeoComponentEditorProxy` removed.
- **Mobile renderer:** multi-pass deferred is the default path across mobile platforms;
  forward rendering is opt-in.
- **Stereo layers:** fixed draw order replaced by layer priority (existing projects keep
  working). Restore the old order with `xr.OpenXRSortFaceLockedLayersAboveOtherLayers=1`
  and `xr.OpenXRProjectionLayerPriority` below all layer priorities.
- **Movie Render Graph:** "going forward, new features will be graph-only"; legacy
  Movie Render Queue presets remain usable.

### Plugin behaviour that breaks naive use — verified in installed source [S]

Not covered by the release notes.

- **MQTT (Experimental) delegates run off the game thread.** Incoming messages are
  dispatched with `Async(EAsyncExecution::TaskGraph, ...)`
  (`Plugins/Protocols/MQTT/Source/MQTTCore/Private/MQTTClient.cpp:367`), so a Blueprint
  `SetOnMessageHandler` callback runs on a worker thread. Marshal to the game thread in C++.
- **MQTT QoS > 0 is never acknowledged** — `MQTTConnection.cpp:739`
  `// @todo: if qos > 0, setup response chain`. Subscribe at QoS 0.
- **MQTT protocol is 3.1.1 only** (`MQTTOperations.cpp:198`); no automatic reconnect after
  a refused connection (`MQTTConnection.cpp:464`: "Don't attempt again unless explicit
  Connect call").
- **Movie Render Graph null player controller:**
  `GetWorld()->GetFirstPlayerController()->PlayerCameraManager` with no null check at
  `Plugins/MovieScene/MovieRenderPipeline/Source/MovieRenderPipelineCore/Private/Graph/MovieGraphCoreTimeStep.cpp:785`
  (same pattern in legacy `MoviePipeline.cpp:1430`). A render driven against an editor
  world without a player controller crashes — render through the queue with the PIE or
  New Process executor.
- **Custom stencil is off by default:** `r.CustomDepth` defaults to 1 ("texture is created
  on demand", no stencil writes) — `Engine/Source/Runtime/Engine/Private/SceneUtils.cpp:17`.
  Set `r.CustomDepth=3` for `SceneTexture:CustomStencil`.

### 5.8.3 hotfix highlights [H] (posted 2026-09-22)

- Sequencer crash fixes (resolving bindings after the playback client is destroyed;
  section easing handles after section removal; creating a camera with no viewport open).
- Movie Render Pipeline: naming tokens needing the active Cine Assembly; alpha with
  Accumulation DOF + Spectral Lateral Chromatic Aberration.
- Take Recorder: crash opening a sequence after clearing the pending take.
- Animation: invalid state stack reallocation for state machines with 5+ entries (a cvar
  restores old behaviour).
- No MQTT, MP4, USD or Scene Capture fixes are listed.

NOT SOURCEABLE — 5.8.1 and 5.8.2 hotfix contents, not stated at the 5.8.3 hotfix post.

**Sources:**
- https://dev.epicgames.com/documentation/en-us/unreal-engine/unreal-engine-5-8-release-notes (first 100k characters read; later sections not reviewed)
- https://forums.unrealengine.com/t/5-8-3-hotfix-released/2833315
