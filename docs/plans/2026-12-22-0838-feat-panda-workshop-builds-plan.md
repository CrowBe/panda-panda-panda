---
title: Panda Context, Print and Builds - Plan
type: feat
date: 2026-12-22
deepened: 2026-12-22
artifact_contract: ce-unified-plan/v1
product_contract_source: ce-plan-bootstrap
execution: code
---
# Panda Context, Print and Builds - Plan

## Goal Capsule

**Objective:** A maker can start a design in Claude, ChatGPT or Gemini, change assistants without starting over, and build the result with the printer, materials and hardware they own.

**Means:** Give each assistant a workshop brief, check returned files locally and let all three edit one open Panda project through the browser or tools (KTD1–KTD6).

**Execution profile:** Four independently usable releases in four ordered PRs. Ship Context while the Claude launch is fresh. Prove Print with a real export before advertising compatibility. Release the editable workspace before hosted distribution and engineering analysis finish. The full scope includes all four releases.

**Authority:** Product requirements govern user outcomes. Technical decisions govern implementation. Local measurements, printer observations and checked files outrank model suggestions. The maker controls disclosure and physical actions.

**Stop conditions:** Stop the affected operation when evidence is missing, stale or contradictory. Keep viewing and unrelated work available. Never turn a failed check into a successful demo by silently dropping parts, colors or constraints.

**Ownership:** Contributors implement, document and verify each release. The maintainer approves merges, hosting, public submissions and claims. The printer operator approves each physical job.

---

## Product Contract

### Summary

Panda Context tells the designer what is in the workshop. Panda Print checks the exported model against that workshop and returns specific corrections. Panda Builds gives all three assistants an editable 3D workspace with assembly, simulation, engineering analysis and instructions for making the object by hand or printer.

### Problem Frame

[Claude 3D Builds](https://support.claude.com/en/articles/19151300) already lets users select a printer, change dimensions, inspect parts and export files. The missing handoff is personal: which machines are actually available, which colors are loaded, which inserts have arrived, and which fits worked on this machine? A design can look right while its largest part exceeds the bed or its mating parts obstruct each other.

Panda has that knowledge spread across local tools. Its viewer can rebuild trusted Python parts, but a new conversation cannot resume those temporary edits. Neither an STL nor a shared Claude link supplies a portable feature history.

### Key Decisions

**Deliver the whole workflow, starting with workshop context** (session-settled: user-approved — chosen over an import-only release: design constraints matter before the first export). Governs R1, R4, R5, R12, R15, R19, R20.

**Keep the first release independent of vendor approvals.** A maker can inspect what leaves the computer and use it in a regular chat. Governs R3, R4, R16.

### Requirements

**Workshop before design**

- R1. Let the maker register multiple printers, select a target and see bed dimensions, keepouts, enclosure, nozzle sizes, reach and material limits for each of the 11 supported Bambu profiles.
- R2. Distinguish loaded filament, shelf stock, ordered supplies, on-hand hardware, measured dimensions and calibrated fits, with quantity, confidence, source and age where known.
- R3. Generate a dated, previewable, selectively shareable workshop brief with project-specific print guidance, prior relevant fixes and open measurement questions. Offline reads never contact a printer.
- R4. Support the same brief in ordinary Claude, Gemini and ChatGPT chats, the installed Claude Code and Codex workflows, and an uploadable Claude Skill that can check an accessible model without local machine access.

**From an exported design to a physical object**

- R5. Accept real Claude 3D Builds STL and 3MF downloads, including revised exports, and show preserved and missing information before accepting a candidate.
- R6. Check dimensions, walls, overhangs, bridges, bed contact, stability, material risks, hardware fit and multi-part clearances. Return located findings and a correction request the originating assistant can use.
- R7. Propose and preview printer-aware corrections: orientation, supports, brims, resizing around fixed interfaces, part splits with interlocks, and plate layouts. Apply accepted changes as new candidates and recheck them.
- R8. Match intended colors and materials to actual slots and nozzles, suggest swaps and report sliced time, grams, purge waste, cost and remaining filament by plate.
- R9. Require local review and explicit per-job approval for physical dispatch. Preserve manual Studio handoff where automated sending cannot verify the actual job.
- R10. Track job progress, errors, recovery, outcomes and verified fixes, and generate interactive assembly, insert, support and brim-removal guides for the selected build.

**An editable workspace across assistants**

- R11. Create dimensioned designs from a description, sketch, photo or CAD input. Ask for physical scale and critical dimensions rather than treating guesses as measurements.
- R12. Support natural-language edits, exact part parameters, drawing by hand, click or circle to change a region, measurement, rotation, zoom, sections, exploded views and inspection pins in an independent browser workspace.
- R13. Preserve part identities, quantities, colors, constraints and assembly relationships across saves, diffs, restore, sharing, duplication and portable project exchange.
- R14. Import STEP, STL, 3MF, OBJ and planar SVG/DXF references. Export STL, color 3MF and solid STEP where representable, with explicit fidelity limits.
- R15. Continue the same authorized Panda project from ChatGPT, Gemini and Claude through a shared Model Context Protocol (MCP) service, including automatic refresh of committed revisions and opt-in live workshop reads.
- R16. Provide a ChatGPT plugin, Gemini connected app, Claude connector and local tools with a usable browser or file path wherever account, region, permissions or host capabilities limit the experience.
- R17. Share a view-only revision or grant edit access, allow revocation and permit export or duplication only with the corresponding permission.

**Make and test**

- R18. Produce a parts list, missing-hardware shopping list, dimensioned templates, cut lists and illustrated build steps for supported hand-built designs. Mark affected instructions out of date after edits.
- R19. Let makers operate moving assemblies in a physics scene, vary forces and inspect motion, contact and interference separately from static printability.
- R20. Estimate stress and deflection for a supported single part with explicit material, support and loading assumptions. Distinguish estimates from measured performance and safety certification.
- R21. Publish open-source installation and capability documentation, reproducible examples and a launch demonstration showing what actually ran on each platform.

### Actors and Key Flows

- A1. Maker and printer operator chooses what to share and approves prints.
- A2. Assistant or browser editor proposes and saves authorized design changes.
- A3. Local Panda installation owns workshop evidence, preparation and device access.
- A4. Optional project host mediates access between assistants and serves the shared revision.

- F1. A1 selects a printer and shares a brief from A3. A2 asks about missing fit dimensions before proposing geometry (R1–R4, R11).
- F2. A1 returns a download. A3 checks it, A2 revises it, and A1 compares the new file before local preparation and approval (R5–R10).
- F3. A2 saves a design through A4. Another authorized assistant resumes it, the browser shows the change and A1 pulls a named revision into A3 (R12–R17).
- F4. A1 tests a moving part, revises it and chooses printable plates or hand-build instructions from that revision (R18–R20).

### Acceptance Examples

- AE1. Covers R1–R4. A maker selects an A1 mini, has orange PLA loaded, cream on the shelf and magnets still on order. All three chats receive the 180 mm bed limit and the correct availability, without serial numbers or private notes.
- AE2. Covers R5–R8. A 420 × 350 mm organizer exceeds that bed. A proposed 3 × 2 split yields nominal 140 × 175 mm sections. Panda checks actual joint protrusions, brims and spacing before declaring any section viable.
- AE3. Covers R11–R17. ChatGPT creates the organizer, Gemini adds a removable compartment and Claude asks for a fit check. The browser shows the same compartment, dimensions and revision. A stale tab cannot erase the edit.
- AE4. Covers R6, R9, R10, R18. A retro TV charging dock has two identical knobs, a measured puck, a cable channel and an insert pause. Removing one knob or the required pause blocks release and highlights the missing item.
- AE5. Covers R19, R20. Changing a hinge or its load invalidates prior analysis. A passed geometry check alone makes no statement about strength.

### Scope Boundaries

All listed capabilities are in scope. Host-native access means documented integrations where available. No public API for synchronizing Claude's private 3D Builds history was established. Revisit direct synchronization when Anthropic documents access and version semantics. A downloaded mesh is a snapshot, never evidence of an editable feature tree.

Exclude remote execution of supplied code, unattended printing, guaranteed strength and general-purpose conversion of any object into a hand-buildable one. Extend supported operations only when the relevant geometry and validation can be demonstrated. No second inventory database or simultaneous character-by-character collaboration: existing ledgers and conflict-aware revision saves cover the stated workflows.

---

## Planning Contract

### High-Level Technical Design

These sketches define ownership and handoffs. Names describe responsibilities rather than fixed APIs.

| Boundary | Input | Owner and output | What does not cross |
|---|---|---|---|
| Workshop | Selected machine, ledgers, optional live read | Local reader produces a private snapshot | Raw telemetry stays local |
| Share | Reviewed subset | Maker releases dated brief and matching data | No private paths, IDs or credentials |
| Design | Brief, media, edits | Project store commits one revision | No executable source from chat |
| Exchange | File or authorized revision | Importer produces candidate and loss report | No foreign machine commands |
| Preparation | Selected local candidate | Planner produces per-plate evidence | No permission to print |
| Release | Verified job and operator decision | Local adapter sends or hands off | No hosted Send tool |
| Learning | Identified job and confirmed result | Local history informs future briefs | No automatic disclosure |

**Project shape:** Project → revisions → part definitions → named features and instances. Each instance has an assembly frame and independent print placement. The same feature anchors dimensions, joints, analysis and guide callouts. Outputs reference the revision rather than replacing its source.

**Edit protocol:** Read head → preview against base → validate typed edits → commit if base still current → notify clients. On conflict, keep both drafts and show a diff. Restore creates a new head. A detached file offers compare or fork.

**Preparation lifecycle:** Candidate → reviewed geometry → checked plate → verified slice → awaiting operator → dispatched → running → completed or failed. Missing evidence blocks at its stage. Cancellation before dispatch ends the attempt. Ambiguous dispatch requires reconciliation, never a blind retry.

**Choice order:** Missing scale or part identity? Ask. Unsupported representation? Show losses and stop conversion. Geometry conflicts? Offer a correction. Printer unavailable? Keep the checked project for later. No confirmed device or payload? Do not automate Send.

**Client modes:** Offline uses local files. Disconnected chat uses a reviewed copy. Connected chat reads or edits the authorized project. Embedded UI is optional in every connected mode. A local printer session is separate in every case.

**Tool surface:** Discover capabilities and context; read, propose, preview, commit, diff and restore revisions; import, inspect, simulate, prepare and export; check or cancel jobs. Return project, revision, result identity, limitations and next action. Sharing grants and physical approval stay with A1.

**Evidence lifetime:** Geometry edits expire findings, poses whose anchors changed, simulations, guides, slices and approvals. Material or nozzle changes expire dependent checks and preparation. Spool swaps expire mappings, runway and approval. Camera motion and preview playback change none of these.

**Analysis record:** Selected solid or assembly + anchored boundary conditions + units and solver version + revision → result with assumptions, convergence and current, stale, unsupported or inconclusive state.

### Key Technical Decisions

- KTD1. **Compose, never infer ownership.** Read the existing printer, preflight, hardware, spool, measurement and log APIs. Store only workshop aliases and target preferences separately. A configured P2S/0.4 default is not a discovered device. Resolve observed and requested models independently and surface discrepancies (R1–R3).
- KTD2. **Separate instructions from personal facts.** Generate Markdown and versioned JSON from one allowlisted projection with snapshot-local IDs. The reusable Skill contains tools and rules only. [Claude's Skill upload](https://support.claude.com/en/articles/12512180) does not establish access to a 3D Build's internal files (R3–R5).
- KTD3. **Rebuild plates from geometry.** The preview reader assumes millimetres and Bambu metadata for colors. The packer expects STL/NPZ sources, and its audit requires Bambu configuration. Normalize units, instances and properties using the [3MF specifications](https://3mf.io/spec/), then generate fresh local manifests and templates. A generic preview cannot prove a faithful import (R5–R8).
- KTD4. **One authority per project.** Local projects use transactions in standard-library SQLite with immutable, digest-addressed assets under the configured runtime root. An explicitly published project uses one hosted authority and local pinned checkouts. Expected-base writes and request IDs prevent lost edits and duplicate saves. Portable bundles include a versioned manifest, linked revisions, relative asset IDs and digests, never authority or approvals (R13, R15, R17).
- KTD5. **Store intent separately from triangles.** A bounded declarative feature graph contains millimetres, named dimensions, sketches, transforms, booleans, patterns, hardware interfaces and joints. Trusted builders generate geometry. Keep `manifold3d` for existing mesh work and use optional [build123d](https://build123d.readthedocs.io/en/stable/how_to/import_export.html) for solid features and STEP. Do not alternate kernels silently on restore (R11–R14).
- KTD6. **Share tools, not a dependency on identical hosts.** Negotiate Streamable HTTP versions, use [MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview) when supported and return a revision link plus useful text otherwise. Host adapters translate transport and UI differences only. Signed-in browser file exchange works independently of vendor file bridges (R15–R17).
- KTD7. **Separate project access from device authority.** Use an established OAuth provider with PKCE, scoped user grants and server-side project checks. An opt-in local client initiates outbound requests to share approved fields or collect proposed work. No inbound LAN endpoint, shell access, arbitrary file paths or credentials in model context. A remote request never starts a print (R3, R9, R15–R17).
- KTD8. **Bind approval to the final evidence.** Record revision, target device, plate, packed and sliced digests, settings, slot/nozzle map, interventions and review in a local attempt. Require a short-lived single-use operator action, consumed before dispatch. Studio re-slicing ends that approval. Existing `PROCEED` can coexist with unknown filament and does not establish consent (R8–R10).
- KTD9. **Use independent engineering checks.** Reuse static assembly checks, add [MuJoCo](https://mujoco.readthedocs.io/en/stable/overview.html) for rigid bodies and [scikit-fem](https://scikit-fem.readthedocs.io/en/latest/listofexamples.html#example-11-three-dimensional-linear-elasticity) for small-strain elastic estimates. Numerical benchmarks catch unit errors. Printed material depends on layer direction and process, as [NIST reports](https://www.nist.gov/publications/estimations-effective-youngs-modulus-specimens-prepared-fused-filament-fabrication) (R19–R20).

### System-Wide Impact and Alternatives

Keep the current Python 3.9+ standard-library scripts, CLI defaults, twelve existing skill verbs and offline workflows working. Isolate optional CAD, service and solver dependencies in separate environments. Start their compatibility checks on Python 3.12. Pin tested combinations and review [OCCT redistribution terms](https://dev.opencascade.org/resources/licensing) before packaging binaries. Extend `install.sh` for new paths rather than assuming a repository checkout.

The installed `print` workflow currently asks an agent to slice again in Studio, click Send and check for a running printer. That sequence cannot prove the reviewed slice reached the machine. Route Panda candidates through U6 in both Claude Code and Codex. Keep Studio available for operator-controlled printing when the adapter lacks that proof.

An import-only wrapper would leave the first design unconstrained. A connector-first launch would depend on account eligibility and vendor review. Three separate editors would let measurements and history diverge. These documented constraints favor the staged approach without a competing prototype.

### Output Structure

```text
scripts/                  existing runtime plus context, import, preparation and projects
skills/panda-context/     uploadable, workshop-independent Claude Skill
cad_lib/                  existing mesh builders plus solid and repair operations
builds/
  web/                    shared editor and host views
  service/                optional project service and host adapters
  analysis/               optional dynamics and elasticity workers
tests/                    offline contracts, optional engines and browser scenarios
docs/                     examples, compatibility evidence and operating instructions
```

---

## Implementation Units

| Unit | Deliverable | Primary path | Depends on |
|---|---|---|---|
| U1 | Workshop snapshot | `scripts/bambu_context.py` | None |
| U2 | Shareable brief | `scripts/bambu_context.py` | U1 |
| U3 | Claude Skill and chat examples | `skills/panda-context/` | U2 |
| U4 | Reviewed mesh intake | `scripts/bambu_import.py` | U2 |
| U5 | Repair and plate preparation | `scripts/bambu_prepare.py` | U4 |
| U6 | Physical release | `scripts/bambu_release.py` | U5 |
| U7 | Print-specific guides and demo | `scripts/bambu_guide.py` | U6 |
| U8 | Project history | `scripts/bambu_projects.py` | U4, U5 |
| U9 | Editable CAD and exchange | `cad_lib/features.py` | U5, U8 |
| U10 | Visual and conversational editor | `builds/web/editor.js` | U9 |
| U11 | Assembly and hand building | `builds/instructions.py` | U7, U10 |
| U12 | Authenticated project service | `builds/service/projects.py` | U8, U10 |
| U13 | MCP and live context | `builds/service/tools.py` | U11, U12 |
| U14 | Three assistant integrations | `builds/service/hosts.py` | U3, U13 |
| U15 | Physics playground | `builds/analysis/motion.py` | U11, U13 |
| U16 | Stress estimates | `builds/analysis/stress.py` | U9, U13 |
| U17 | Cross-platform release proof | `docs/builds.md` | U14–U16 |

### PR1: Panda Context

Waits on: nothing. Make workshop-aware prompts available during the launch window without requiring a Claude export, a server or a printer connection.

### U1. Read the workshop without changing it

**Goal:** Give makers one inspectable inventory and target selection. **Requirements:** R1, R2, R3. **Dependencies:** None.

**Files:** `scripts/bambu_context.py`, `scripts/bambu_printers.py`, `scripts/bambu_spools.py`, `tests/test_bambu_spools.py`, `tests/test_bambu_context.py`, `tests/test_repo_hygiene.py`.

**Approach:** Follow KTD1 and the locked local file pattern in `scripts/bambu_hardware.py`. Separate explicit registration from read-only inspection. Record provenance per field, including time unknown, measured override versus catalog, calibrated fit by printer/material/nozzle and manual or missed RFID assignments. Read status only on request. Include available tools, relevant alerts, humidity and drying guidance.

Resolve pins and last-known spools by stable local printer ID and bay label in the existing spool ledger. Keep older unbound records intact. Until the maker associates them with a machine, report their location as unknown in Context and preparation.

**Test scenarios:**

- Select one of two identical machines by alias. Both have a bay labeled A1. A pin on the first cannot supply a missing RFID reading on the second. A conflicting live model needs reconciliation and cannot replace the selected target.
- Distinguish a missing ledger, empty stock, zero grams, unknown grams and an overdue order. Offline inspection makes no LAN calls or inventory writes.
- Exercise all profiles, including P1S cutter keepout and H2D shared reach. A PLA fit cannot silently become a PETG fit.

**Verification:** Installed CLI results agree with the underlying records. Fixture tests cover data semantics, not physical connectivity.

### U2. Produce one reviewed brief for any chat

**Goal:** Put the constraints in the first design request. **Requirements:** R2–R4, R21. **Dependencies:** U1.

**Files:** `scripts/bambu_context.py`, `skills/panda-panda-panda/SKILL.md`, `skills/panda-panda-panda/references/workflow.md`, `skills/panda-panda-panda/references/host-adapter.md`, `README.md`, `tests/test_bambu_context.py`.

**Approach:** Apply KTD2 before rendering, including nested errors. Offer copy, save, cancel and refresh. Select only relevant design rules from `skills/panda-panda-panda/references/design-and-cad-rules.md`. Label stale quantities and ask for missing measurements. Warn that shared copies cannot be recalled. Route existing build and concept requests through the same reader.

**Test scenarios:**

- Covers AE1. Compare Markdown and JSON facts and distinct IDs for two similar spools. Refresh after a swap and retain the old snapshot's date.
- Inject private notes, hostnames, paths, order references and RFID values into source and error records. None reach either output. Cancel writes no export.

**Verification:** A reader can identify the feasible palette, unavailable parts and unresolved fit by reading the brief alone. Actual host behavior is checked in U3.

### U3. Ship the Claude Skill and prove the portable path

**Goal:** Make Context useful to non-terminal users. **Requirements:** R3, R4, R6, R16, R21. **Dependencies:** U2.

**Files:** `skills/panda-context/SKILL.md`, `tools/package_context.py`, `install.sh`, `docs/context.md`, `tests/test_context_package.py`, `tests/test_repo_hygiene.py`.

**Approach:** Build a reproducible upload ZIP with only instructions, the offline inspection subset and its local imports. No user inventory. Use accessible attachments only, requiring confirmed STL scale. For inaccessible or ambiguous files, give local export instructions instead of a fabricated verdict. Add three host walkthroughs using the same example brief.

Include a blank brief for makers without a local installation. Ask for the target, loaded and shelf materials, hardware on hand and on order, measurements and multi-part fit constraints. Mark unanswered fields unknown. Let the maker review those facts before asking for a design.

**Test scenarios:**

- Complete AE1 from the blank brief without installing Panda. Verify the chat asks for a missing magnet dimension and imports no sample inventory.
- Smoke-test a clean custom-root install on Python 3.9, 3.10 and 3.12. Inspect the same brief from the installed Claude Code and Codex workflows without the checkout. Unpack the ZIP separately. An oversized STL fails against the mini with no network or Studio.
- Start a new chat without a brief and another with a mismatched one. Neither reuses a previous workshop. An inaccessible artifact triggers the explicit download route.

**Verification:** Package checks prove isolation. Record real clean-chat trials for AE1 in each host and an uploaded Skill trial before claiming in-chat analysis.

### PR2: Panda Print for Claude exports

Waits on: PR1 for merge order only. Release Context before authentic export and printer trials finish so users can design with it immediately.

### U4. Import a model with a fidelity report

**Goal:** Accept a revised export without losing prior work. **Requirements:** R5, R14, R21. **Dependencies:** U2.

**Files:** `scripts/bambu_import.py`, `scripts/bambu_cad_preview.py`, `tests/test_bambu_import.py`, `tests/fixtures/claude/README.md`, `tests/test_repo_hygiene.py`.

**Approach:** Start with consented downloads from Build it and Share → Export. Characterize a single STL, multicolor 3MF, repeated assembly and edited version. Follow KTD3. Preserve originals by digest in fresh run directories. Resolve package relationships, unit scaling, nested transforms, build indices, base materials and face colors. Map to stable local IDs and separate color bodies from independent parts. Bound archive expansion, graph depth and mesh work. Reject external references, unsafe paths, cyclic or ambiguous structures and non-finite geometry. Ignore supplied settings and G-code.

Keep each reviewed candidate under `PPP_HOME` beyond the temporary run. Its immutable, versioned manifest links the source digest, scale decision, instances, transforms and parent candidate. U5 records accepted corrections as children and links plate outputs by digest. U8 adopts these IDs and relationships unchanged.

Ask the maker to confirm the intended parts, counts and insert operations independently of what the file contains. Attach that list to the candidate and carry it forward until the maker changes it. Leave completeness unverified while expectations are unknown.

**Test scenarios:**

- Import a first dock export with one knob and no workshop brief. The maker's two-knob list exposes the shortage before packing. A revised export with both knobs clears it.
- A translated inch model with two instances gives correct millimetre bounds and distinct IDs. An unscaled STL requires confirmation.
- A color group and a Bambu-painted equivalent retain the same labeled regions. Unsupported gradients or mixed triangles require resolution, never slot-one substitution.
- Missing objects, oversized archives and invalid transforms fail before preparation. Resume from a second assistant after clearing temporary files. A same-name revision produces a diff, while a duplicate leaves both candidates intact.

**Verification:** Compare part count, transforms, dimensions and colors with the originating view. Synthetic ZIP tests like `tests/test_bambu_tools.py` cannot substitute for a real export. Document fixture provenance and redistribution permission.

### U5. Turn findings into corrected plates

**Goal:** Let the maker accept a specific fix or send findings back to the designer. **Requirements:** R5–R8. **Dependencies:** U4.

**Files:** `scripts/bambu_prepare.py`, `cad_lib/repairs.py`, `scripts/bambu_3mf_pack.py`, `scripts/bambu_cad_preview.py`, `tests/test_bambu_prepare.py`, `tests/test_layout_and_materials.py`, `tests/test_repo_hygiene.py`.

**Approach:**

1. Compare part counts and inserts against U4's confirmed list, and dimensions and palette against available workshop facts. Run per-part orientation and FDM checks. Include measured versus required values, location and protected features in the return brief.
2. Preview support settings, brim, layout and reversible geometry corrections. Start automated splits with planar cuts and keyed joints outside protected volumes. Use `cad_lib/hardware.py` to resize around cavities only with a verified uncut body, matching cutters and anchors. Request a revised export for an already-cut mesh, even with a known center.
3. Generate one local manifest per plate, following `cad_lib/exporters.py`. Keep zero-based face colors distinct from one-based filament indices and physical slots. Use existing spool and nozzle planning. Audit the final pack, inspect its exact bytes and validate assembled poses across plates.

**Test scenarios:**

- Covers AE2. A joint exceeding the remaining bed margin fails again. A revised layout fits without scaling the puck opening. An already-cut mesh cannot use the cavity-preserving resize.
- A rotated repeated part retains its assembly frame. Missing poses, interference and inconclusive clearance prevent a verified assembly claim.
- A shelf-only color needs a swap. Reject an incompatible nozzle and a stale accepted finding on new geometry before invoking Studio.

**Verification:** Reopen the resulting plates in Studio and compare the assembly and slot map. Geometry fixtures cannot establish physical fit.

### U6. Separate preparing from sending

**Goal:** Review the actual plate and prevent unintended or duplicate prints. **Requirements:** R8–R10. **Dependencies:** U5.

**Files:** `scripts/bambu_release.py`, `scripts/bambu_slice_gate.py`, `scripts/bambu_preflight.py`, `skills/panda-panda-panda/SKILL.md`, `skills/panda-panda-panda/references/workflow.md`, `skills/panda-panda-panda/references/host-adapter.md`, `tests/test_bambu_release.py`, `tests/test_repo_hygiene.py`.

**Approach:** Enforce KTD8. Reject missing CAD or pose evidence before calling Studio. Require a real zero-warning slice. Match the selected plate's preview, instance counts and executable pauses to the archived G-code. Show attended steps, time, grams, purge waste, remaining stock and cost. Label unknown prices. Recheck nozzle and slot identity, sufficient grams with the existing buffer, idle state, alerts and a fresh clear-bed observation immediately before Send.

Reconcile the entire plate set against U4's confirmed list before release. Check each required pause on the plate that takes the insert. Ask the operator to confirm the type and quantity of inserts physically available for that plate. Ordered, insufficient or unconfirmed inserts block readiness, not preparation.

Default to manual handoff. Enable automatic dispatch only for an adapter that sends the reviewed bytes to the selected device and returns an ID that can be matched to the running job. Persist the attempt before sending. If the result is uncertain, suspend retries and usage accounting until the operator reconciles it.

**Test scenarios:**

- With one magnet on hand and one ordered, a two-magnet plate can be sliced but cannot be marked ready.
- Covers AE4. A missing knob, a metadata-only pause, a pause on a different plate, unknown grams, mock success, stale camera or changed slot blocks automatic dispatch.
- Denial, expiry, a second click, an edited file and a GUI re-slice each prevent reuse of approval. A GUI without payload proof ends at manual handoff.
- Concurrent approvals yield at most one send. Restart after a lost acknowledgment with an unrelated same-name job running. Panda neither reports success nor resends or deducts filament.

**Verification:** Fake adapters prove zero calls before approval and one on confirmed success. Require separate operator authorization and evidence on a real supported setup before advertising automatic dispatch.

### U7. Close the loop with a physical demonstration

**Goal:** Show makers how to finish the selected print and retain what worked. **Requirements:** R5, R10, R21. **Dependencies:** U6.

**Files:** `scripts/bambu_guide.py`, `scripts/bambu_log.py`, `docs/claude-3d-builds.md`, `README.md`, `tests/test_bambu_tools.py`, `tests/test_bambu_log.py`.

**Approach:** Bind existing animated HTML/video and offline guides to the reviewed attempt. Use the actual selected plate and explicit assembly roles. Surface HMS recovery, completion, cancellation and confirmed fit feedback through the existing log and measurement workflow. Demonstrate an original retro TV dock, with and without the brief, using measured hardware.

After a manual Studio handoff, let the operator identify the job and supply its final sliced plate. A re-slice invalidates the earlier slice-dependent guide. Recheck the final plate before regenerating instructions. Keep unmatched jobs unverified and distinguish operator reports from automated confirmation.

**Test scenarios:**

- Move an insert pause in Studio. The old guide expires. Show the updated pause only if the final slice still satisfies the insert requirement.
- A spare and a multicolor body do not create glue steps. A selected plate's support and insert instructions match its slice.
- A canceled print never records success. Duplicate completion cannot double-count usage. A confirmed fit appears only in a matching future context.

**Verification:** Record the first failed check, corrected export, review, physical fit and assembly. Until an operator supplies physical evidence, label the demonstration as preparation only.

### PR3: Editable Panda Builds workspace

Waits on: PR2 for merge order only. Ship the verified export workflow while the independent editor is being built.

### U8. Make revisions portable and recoverable

**Goal:** Resume a design outside its original chat. **Requirements:** R5, R13, R17. **Dependencies:** U4, U5.

**Files:** `scripts/bambu_projects.py`, `scripts/bambu_import.py`, `scripts/bambu_prepare.py`, `tests/test_bambu_projects.py`, `tests/test_repo_hygiene.py`.

**Approach:** Implement KTD4. Adopt reviewed runs as initial revisions. Stage assets before committing the head, pin source and generator versions, preserve exact derived geometry and distinguish mesh-only from native features. Expose compare, restore, fork and explicit bundle import/export to local callers. Reject unknown versions without mutation.

**Test scenarios:**

- Concurrent saves against one base yield one commit and one recoverable conflict. Replaying the same request returns its result without a second revision.
- Interrupted writes, altered assets and detached imports leave the original intact. A restore without its generator opens the archived geometry read-only.

**Verification:** Move a bundle between clean installations and compare dimensions, history and hashes. This proves file continuity, not shared live access.

### U9. Build editable parts and exchange solids

**Goal:** Construct useful assemblies from typed design intent. **Requirements:** R7, R11, R13, R14. **Dependencies:** U5, U8.

**Files:** `cad_lib/features.py`, `cad_lib/exchange.py`, `cad_lib/exporters.py`, `requirements-builds.txt`, `tests/test_builds_cad.py`, `tests/test_cad_lib.py`.

**Approach:** Implement KTD5 with validated profiles, extrude, revolve, cut, fillet, mirror and repeat operations. Bind dependent dimensions to named features. Reuse Gridfinity, fastener, magnet, switch and text builders. Import STEP solids as bases, OBJ as mesh and SVG/DXF as scaled planar sketches. Reject unsupported active content and unresolved external resources. Keep dependency-heavy operations outside core imports.

**Test scenarios:**

- Edit a cap and verify its dependent well changes or validation explains why. Preserve a measured magnet cavity through a body resize.
- Round-trip a drilled plate through STEP. Compare solid count, analytic bore radius and volume against the original within declared kernel tolerance. A mesh cannot claim recovered sketches.
- Compare scaled SVG/DXF outlines and OBJ bounds. Missing CAD extras leave STL inspection working.

**Verification:** Reopen solid exports in another CAD reader and printed representations in Studio. Kernel tests alone miss downstream interoperability.

### U10. Edit the same model by pointing, drawing or asking

**Goal:** Give makers an interactive browser editor with a visible revision and unsaved draft. **Requirements:** R6, R11–R14, R16. **Dependencies:** U9.

**Files:** `scripts/bambu_viewer.py`, `builds/web/editor.js`, `builds/web/editor.css`, `builds/web/index.html`, `builds/editor.py`, `install.sh`, `tests/test_bambu_tools.py`, `tests/browser/editor.spec.ts`, `tests/browser/package.json`.

**Approach:** Extract reusable rendering from the WebGL2 viewer. Preserve triangle-to-part and feature selection. Add touch, keyboard, parts tree, dimension handles, free sketch planes, region annotations, measure, section, history and side-by-side change previews. Keep legacy trusted scripts local. Recheck saved receipt identity and discard inherited acceptance counts after edits.

Before connectors exist, let the maker copy a reviewed edit request into any chat and paste back a proposal or clarification question. Include the base revision, draft ID, selected instance and feature, sketch plane, coordinates, confirmed scale and protected dimensions. For a new design, start with a blank draft. Preview the selection and any image crop before sharing. Omit photo metadata and unrelated geometry. Validate the proposed U9 operations against the current draft before preview or save. U13 uses the same format and rechecks permissions on return.

**Test scenarios:**

- Circle one of two identical openings and ask for 2 mm more width. Only the selected opening changes. Undo, reapply, save and reload. A delayed response shows a diff and preserves the newer draft.
- Cancel photo sharing and verify no export or transfer. Repeat with a cropped sketch and confirm the assistant sees only the reviewed selection.
- A photo without scale asks for a reference. An unsupported proposal preserves the last good mesh and exposes the unresolved operation.
- Without WebGL, use static views, text findings and accessible revision controls. A changed mesh with the same finding count receives fresh checks.

**Verification:** Exercise actual drawing, pointing, history and download paths on desktop and touch layouts. Browser fixtures do not establish assistant comprehension.

### U11. Assemble parts and make a hand-build kit

**Goal:** Show how parts fit and how to make them with or without a printer. **Requirements:** R6, R10, R12, R18. **Dependencies:** U7, U10.

**Files:** `builds/instructions.py`, `builds/web/assembly.js`, `scripts/bambu_guide.py`, `scripts/bambu_cad_preview.py`, `tests/test_builds_assembly.py`, `tests/browser/assembly.spec.ts`.

**Approach:** Derive assembled, exploded and step poses from the same instance frames. Reconcile distinct printed quantities with the bill of materials. Compare hardware needs with the selected workshop snapshot. List on-hand, pending and still-to-buy quantities separately and flag unknown counts for confirmation. Generate dimensioned 1:1 tiled patterns with a scale mark, kerf allowances, tools, cut list and illustrated steps for planar stock. For curved objects propose a separately reviewed panelized design. Provide Update after edits.

**Test scenarios:**

- Covers AE4. Reorder plates, rotate the case and keep both knob positions fixed. Removing a copy creates a shortage.
- A shelf needs six screws. With two on hand and three ordered, the shopping list requests one more and notes that four are still missing today.
- A small shelf yields a material list and printable patterns. A thickness change invalidates the cut list and steps. A curved part never produces an unverified flat pattern.

**Verification:** Measure a printed calibration mark and dry-fit the example. Automated checks validate counts and transforms, not printer scaling or assembly by hand.

### PR4: Connected assistants and engineering tools

Waits on: PR3 for merge order only. Release the local editor before online account trials, directory reviews and optional solver validation finish.

### U12. Share a project with revocable permissions

**Goal:** Let authorized clients resume the same saved revision. **Requirements:** R13, R15, R17. **Dependencies:** U8, U10.

**Files:** `builds/service/projects.py`, `builds/service/auth.py`, `builds/web/share.js`, `requirements-service.txt`, `tests/test_project_service.py`.

**Approach:** Start with a single persistent service instance using KTD4 and KTD7. Publish only after a disclosure preview. Limit a pinned grant to its revision and authorized assets. Refresh clean clients only when authorized to follow the project. Check revision scope for history, job and asset reads, including permitted exports and forks. Preserve unsaved drafts on conflict. Document export, unpublish, deletion, retention and restore before enabling external accounts.

**Test scenarios:**

- Share only revision two, then save revision three. The recipient still sees two. An allowed copy contains neither the first nor the third revision or their private assets.
- Two accounts guess each other's asset and job IDs and receive no data. View-only grants cannot edit, export or fork without permission.
- Revoke during an edit and deny the save. Disconnect, reconnect and recover the draft against the latest head. Downloaded copies remain independent.

**Verification:** Use isolated clients and a restored backup. Service tests cover authorization, not external identity-provider configuration.

### U13. Expose shared actions and fresh workshop facts

**Goal:** Make assistant operations match browser operations without giving assistants device control. **Requirements:** R3, R9, R13, R15–R17. **Dependencies:** U11, U12.

**Files:** `builds/service/tools.py`, `builds/service/worker.py`, `builds/bridge.py`, `tests/test_builds_tools.py`, `tests/test_workshop_bridge.py`.

**Approach:** Implement the tool surface with local stdio and optional authenticated HTTPS using KTD6–KTD7. Scope live reads by project, allowed fields and expiry. The local client refreshes within that grant and accepts local preparation requests only after operator selection. Isolate costly geometry jobs with time and memory budgets. Persist input identity, cancellation, terminal results and interrupted state. Resume only matching work.

**Test scenarios:**

- Disconnect the bridge and show last observation time rather than a live label. Revoke a grant and prevent further reads or queued work.
- A stale patch, replayed save, timed-out worker and canceled preparation preserve the last committed revision. No tool can approve or dispatch.

**Verification:** Compare a browser edit, local tool call and remote tool call on the same fixture. Protocol tests miss real host limits.

### U14. Connect Claude, ChatGPT and Gemini

**Goal:** Give each assistant a tested path to the same design. **Requirements:** R4, R5, R15–R17, R21. **Dependencies:** U3, U13.

**Files:** `builds/service/hosts.py`, `builds/web/host.js`, `docs/connectors.md`, `tests/test_builds_hosts.py`, `tests/browser/hosts.spec.ts`.

**Approach:**

1. Bundle the viewer as an MCP App and implement the [ChatGPT plugin bridge](https://developers.openai.com/plugins/reference). Detect file helpers rather than assuming CAD support.
2. Support [Gemini's negotiated protocol and schemas](https://developers.google.com/connected-apps/mcp/server-optimization) with a text result and revision link even when UI is ignored. Document [US, English, adult personal-account and History limits](https://support.google.com/gemini/answer/17209137?hl=en).
3. Support Claude custom tools and [inline views](https://claude.com/docs/connectors/building/mcp-apps/getting-started). Add [directory file transfers](https://claude.com/docs/connectors/building/files) only on eligible negotiated connections. Provide explicit upload when a transfer is absent. Prepare submission assets and review instructions for each directory.

**Test scenarios:**

- Covers AE3. Commit in ChatGPT, modify the same ID in Gemini and reopen in Claude. Verify actual geometry and selected revision, not just chat responses.
- In each host, create the same sketch and repeat U10's two-opening edit by copy-and-return, then through tools with embedded views disabled. Reopen and compare dimensions, protected features, instance IDs and saved revision in each case.
- Exercise a client limited to MCP 2025-11-25 and a file-capable 2026-07-28 client. Disabled views, expired downloads and missing permissions leave clear recovery paths without escalating access.

**Verification:** Run each eligible host separately and record actual feature availability. A browser fallback proves availability of that fallback only.

### U15. Operate a moving assembly

**Goal:** Try a mechanism before fabrication. **Requirements:** R12, R19. **Dependencies:** U11, U13.

**Files:** `builds/analysis/motion.py`, `builds/web/motion.js`, `builds/service/tools.py`, `requirements-analysis.txt`, `tests/test_builds_motion.py`.

**Approach:** Start with hinge and slider anchors, limits and swept samples. Offer play, scrub, push, gravity and reset. For dynamic runs require mass, inertia, contact assumptions and timestep. Convert CAD millimetres and degrees at the solver boundary. Disclose approximate collision shapes, especially concavities. Preserve static checks separately per KTD9.

**Test scenarios:**

- Rotate a 40 mm arm 90° about Z. The tip moves from positive X to positive Y with the pivot fixed. Reject excess travel.
- A frictionless drop from rest at 9.81 m/s² converges to 49.05 mm after 0.1 s as the timestep shrinks. A removed anchor makes the old run stale.

**Verification:** Match plotted frames to the independent reference within 1% at the refined step. This does not certify collision-free hardware.

### U16. Estimate load response on a selected part

**Goal:** Compare two design revisions under the same declared load. **Requirements:** R20. **Dependencies:** U9, U13.

**Files:** `builds/analysis/stress.py`, `builds/web/stress.js`, `builds/service/tools.py`, `requirements-analysis.txt`, `tests/test_builds_stress.py`.

**Approach:** Select a solid, restrained face, loaded region, force, elastic modulus and Poisson ratio. Validate a volume mesh, distribute total load and refine before displaying displacement and stress maps with units. Start with structured prisms, then support manifold solids through a tested tetrahedral mesher. Reject unsupported meshes, unstable constraints and nonconvergence. Show omitted layer, infill, joint and impact effects beside results.

**Test scenarios:**

- For a 100 × 10 × 5 mm ideal cantilever, 2,000 MPa modulus and 0.5 N transverse tip load, expect 0.80 mm deflection and 0.60 MPa nominal outer-fiber stress at midspan. Check reaction balance, not the clamp-edge peak.
- Covers AE5. Double bending depth and expect roughly one eighth the deflection. A new load, material or unresolved face invalidates the old result.

**Verification:** Require reaction error under 1%, refinement change under 2% and reference displacement and midspan stress within 5%. Compare a non-prismatic example against an independent solver before enabling it. No load rating follows from these benchmarks.

### U17. Prove the complete cross-assistant build

**Goal:** Publish a reproducible capability matrix and walkthrough. **Requirements:** R1–R21. **Dependencies:** U14, U15, U16.

**Files:** `README.md`, `docs/builds.md`, `docs/connectors.md`, `.github/workflows/ci.yml`, `tests/test_builds_journey.py`, `tests/browser/journey.spec.ts`.

**Approach:** Use an original organizer with removable hinged compartment to connect AE1–AE3 and AE5. Preserve the project, permitted fixtures, edit history, validation reports, fallback route and exact host versions. Record the real dock build separately. Distinguish installable, host-tested, directory-approved and physically printed capabilities.

**Test scenarios:**

- A fresh machine restores the example, repeats the edit and produces equivalent geometry, palette, parts and findings. A disconnected machine can still inspect the portable version.
- Changing a measured interface invalidates derived outputs across clients. Rebuilding cannot resurrect prior consent. Removing optional packages leaves the core CLI operational.

**Verification:** Have a second maker reproduce the documented path with their own printer selection. CI fixtures do not count as host, catalog or physical proof.

---

## Verification Contract

| Evidence | Applies to | Passing signal |
|---|---|---|
| Core CI | Every PR | Existing `python3 -m pytest -v` jobs on Python 3.10 and 3.12 pass without optional dependencies. Include new core scripts in hygiene checks. |
| Install and agent behavior | U1–U3, U6, U14 | Clean custom-root install, fresh chats, offline and denied-access controls. No inherited workshop or approval. |
| Exchange and slicing | U4–U7 | Real export samples plus synthetic failures. Compare with a recorded Bambu Studio version, using 2.9.2.62 as the repository baseline where available. |
| Existing media and CAD lanes | U5–U11 | Existing CI jobs exercise FFmpeg/Pillow guides and `tests/test_cad_lib.py` with `requirements-cad.txt`. No silent skips in the relevant optional job. |
| Browser and host | U10–U17 | Add a pinned browser test runner and real host smoke records. Capture edits, conflicts, stale results, degraded views, keyboard and touch use. |
| Worker and physical boundaries | U6, U12–U17 | Cancel, revoke, restart, expire and reconcile attempts with disposable data and fake devices. Keep any live printer trial operator-controlled. |
| Engineering | U15–U16 | Dedicated optional jobs execute the numerical references, unsupported cases and stale-input checks on pinned versions. |

### Risks and Release Gates

- The launch posts establish demand and examples, not file compatibility. No real Claude export was present in the checkout. Obtain authorized samples during U4 before claiming fidelity. This does not block Context.
- Native account eligibility, directory acceptance and file support are external gates. Use [OpenAI review](https://developers.openai.com/plugins/deploy/app-review), [Google Developer Mode](https://developers.google.com/connected-apps/mcp/dev-mode) and Anthropic's connector requirements before release. Seek approval before operating a public endpoint, submitting or publishing.
- Recheck dependencies, licenses and target-platform wheels before distributing optional engines. If a worker or host fails, disable that capability and preserve local inspection, exact saved assets and export. Restore backups into an isolated instance before switching authority.
- Logs should identify stage, revision and error class without raw workshop data. Verify retention, grant revocation, removal and recovery with disposable projects before storing other people's designs.

---

## Definition of Done

Each unit meets its verification line and relevant contract checks, with evidence tied to the reviewed revision. Every PR leaves a usable installation, documents unavailable capabilities and removes experimental code and private fixtures.

Context is independently releasable when AE1 works without a connector. Print requires a real Claude round trip and operator-reviewed evidence for advertised device actions. Builds requires saved edits that survive a change of assistant, both assembly and hand-build outputs, and validated motion and stress examples. The full project is complete only when all five acceptance examples and R1–R21 are demonstrated. Record any blocked native or physical trial as outstanding rather than counting a fallback as a pass.
