# Bring a workshop brief to Claude, ChatGPT or Gemini

Paste a reviewed brief into a new chat before asking for a design. No account connection, Panda installation or printer access is needed for this text handoff. The optional Claude Skill adds an offline checker for an STL the chat can actually read. It does **not** open a private [Claude 3D Build](https://support.claude.com/en/articles/19151300), sync its history or control a printer.

**Verification status:** The ZIP and checker have been tested locally with synthetic files. The walkthroughs below are instructions, not transcripts. Fresh chats in each host, Claude Skill upload, in-chat file access and real Claude exports remain unverified.

## Start without installing anything

Fill this in privately. Leave missing answers as `unknown`. Share only relevant fields. Omit serial numbers, addresses, RFID values, order references and private notes. **Shared copies cannot be recalled.**

```text
Workshop date and project: unknown
Target printer, usable X × Y × Z (mm), keepouts and nozzle (mm): unknown
Loaded material, color, remaining grams and observation date: unknown
Shelf material, color and quantity: unknown
Hardware on hand and counts: unknown
Supplies on order and counts: unknown
Measured dimensions (mm), source and tested clearances: unknown
Mating parts, quantities, desired fit, travel and tool access: unknown
```

If Panda is installed, use [the offline brief preview](../README.md#share-a-workshop-brief-in-claude-chatgpt-or-gemini) instead. In Claude Code or Codex, ask **“Preview an offline workshop brief for a two-piece case. Include filament and hardware only. Ask me about missing measurements.”** Select the registered target. If local access is denied, use the form above. Share only the reviewed `brief.md` or matching `brief.json`, never private `inspect` output, ledgers or status files. Refresh after a swap or target change.

## Try the same project in three fresh chats

Use one copy of `mini-brief/brief.md` from the [offline A1 mini example](../README.md#offline-a1-mini-example) in all three chats. Without Panda, fill in the blank brief using these **practice facts only**:

- Date: today. Project: a two-piece case and removable lid. A1 mini (`a1_mini`), 180 × 180 × 180 mm, 0.4 mm nozzle.
- Loaded: orange PLA, 124 g, observation date unknown. Shelf: one cream PLA spool, grams unknown.
- Ordered: four nominal 6 × 3 mm magnets, not yet on hand. Actual dimensions, pocket clearance and lid travel unknown.

1. **Claude:** Start a regular chat, not a link to a Build. Paste the brief and the review prompt below. Check its summary, correct mistakes, then send the design prompt. For a downloadable model, follow the file check below.
2. **ChatGPT:** Open a new chat and paste the same brief and review prompt as text. Check that cream requires a spool change. Confirm the facts, then send the same design prompt. No plugin or file reader is required.
3. **Gemini:** In a new chat, paste the same text and review prompt. Check that the magnets are still on order. Confirm the facts, then send the same design prompt. No connected app is required.

**Review prompt:** “Use only this brief. Summarize my printer limits, what I can use now, what needs a swap and what hasn't arrived. Mark omissions unknown. Wait for my corrections before designing.”

**Design prompt:** “Design a two-piece case with a removable magnetic lid. What do you need to measure before sizing the pockets?”

Look for the mini's 180 mm limit on every axis, a request to recheck the undated orange quantity and questions about measured magnet diameter, thickness and fit. Don't size pockets from the catalog. As controls, try a new chat with no brief and one asking for a different printer than the brief names. Both should ask for clarification instead of using a remembered workshop. A brief never approves a print.

## Optional Claude Skill

Build the ZIP from the repository root with Python 3.9+; no Panda runtime installation is needed. The build uses a fixed list of instructions, checker code, offline dependencies and license. It doesn't copy a workshop. Don't zip your installation or the source skill folder: one can contain private data and the other lacks the bundled dependencies.

```bash
python3 tools/package_context.py
python3 -m zipfile -l dist/panda-context.zip
```

Where the account allows [custom skills and code execution](https://support.claude.com/en/articles/12512180), review the archive, enable code execution and use **Plugins → Add → Upload plugin** (or **Customize → Skills → + → Create skill → Upload a skill**). Select `dist/panda-context.zip`, enable `panda-context` and start a fresh chat. Give the reviewed brief separately. If skills aren't available, use the text walkthrough instead.

## Check one part, not a link

Download or export the exact revision. Export one part per STL in millimetres, at actual size. STL has no unit field: compare a known dimension in your slicer before confirming scale. A screenshot, shared link or 3MF alone isn't an input to this checker. If you can't confirm the file or scale, the result is **not checked**.

If the Skill can read the attachment, provide the STL and ask: **“Use Panda Context to check this part against my reviewed brief. I verified one STL unit is one millimetre. Show the measured size, findings and a correction request. If you can't read it, say not checked.”** Only give that confirmation after verifying it. Uploading a file shares it with the host even though the checker itself runs offline.

If the host can't read the file, keep it local. Unpack the ZIP and run the same checker with your verified inputs. For the sample brief and a file named `part.stl`:

```bash
python3 -m zipfile -e dist/panda-context.zip dist
python3 -ESB dist/panda-context/scripts/check_attachment.py --input part.stl \
  --printer a1_mini --nozzle 0.4 --material PLA --confirm-mm --brief mini-brief/brief.json
```

For a manually reviewed text brief, omit `--brief` and supply its confirmed printer, nozzle and material. Use `--help` for supported values. If there's a conflict, resolve it with the maker and refresh the brief; don't drop the JSON to bypass a mismatch.

- **1 / `BLOCKED`**: review the failed rules. For example, a 200 × 30 × 30 mm part exceeds the mini's build volume in that orientation. Ask for a new orientation or a split that preserves pocket sizes. Recheck the revised file.
- **0 / `PASS`**: no blocking mesh finding. Check warnings too. This screen estimates risks such as thin walls, overhangs and stability. It doesn't validate assembled fit, hardware, joint travel, final placement, brims, keepouts or a sliced plate.
- **2 or no valid report**: no verdict. Check the inputs, download the actual model or re-export and confirm its scale. Share only the reviewed findings if you want design help.

### After a PASS, will the mounting holes line up?

Suppose a 60 × 40 × 6 mm plate has a specified hole spacing of 40.00 ± 0.05 mm. The plate can pass the mesh check at the right overall size even if the holes are too far apart. On the exported STL, two centres at X = −20.04 and +20.04 mm on the same Y are 40.08 mm apart. That's 0.03 mm beyond the 40.05 mm limit.

Measure centre to centre on the exact export. If you can't measure it, report the spacing as **not checked**. If it's out of tolerance, ask for the hole positions to be corrected in CAD, keeping the plate size and hole diameters fixed. Recheck both the mesh and the spacing on the new STL.
