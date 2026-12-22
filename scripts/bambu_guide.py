#!/usr/bin/env python3
"""Post-print animated assembly and disconnect guide generator (pure Python 3.9+ stdlib).

Supports:
  - attempt         : Render or check the selected plate of a reviewed Panda print attempt.
  - inspect-steps   : Inspect a .3mf (and optional manifest) for assembly, support, brim, pause-z, or fin steps.
  - build-stopmotion: Compile locked-camera real-life stop-motion photos into a 24fps H.264 MP4 (and optional GIF).
  - render-html     : Wrap looping MP4 video(s) and/or GIF(s), chapters, and callouts in a T3-native HTML card.
  - render-webgl    : Offline zero-dependency fallback rendering real .3mf meshes in a 60fps WebGL2 T3 HTML stage.
  - animate-studio  : Turn a dark-backdrop photorealistic studio render into a 24fps looping HD GIF via ffmpeg.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import html as html_lib
import importlib.util
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import bambu_cad_preview as bcp  # noqa: E402
import bambu_log  # noqa: E402

DEFAULT_SLOT_COLORS: List[Tuple[int, int, int]] = [
    (242, 245, 250),  # A1 White
    (205, 48, 36),    # A2 Red
    (18, 58, 168),    # A3 Blue
    (255, 112, 26),   # A4 Orange
]
DEFAULT_MAX_EMBED_BYTES = 480000
INLINE_VIDEO_LADDER: Tuple[Tuple[int, int], ...] = (
    (640, 26),
    (600, 28),
    (560, 30),
    (480, 32),
)
INLINE_TRANSCODE_TIMEOUT_S = 60


def _hex_to_rgb(hx: str, fallback: Tuple[int, int, int] = (140, 155, 180)) -> Tuple[int, int, int]:
    cleaned = str(hx or "").strip().lstrip("#")
    if len(cleaned) >= 6:
        try:
            return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))
        except ValueError:
            pass
    return fallback


HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
ALLOWED_TIP_TONES = {"cyan", "orange", "green", "warn", "primary"}


def _safe_hex_color(raw: Any, fallback: str = "#41f0dc") -> str:
    s = str(raw or "").strip()
    return s if HEX_COLOR_RE.match(s) else fallback


def _is_disabled_glue(raw: Any) -> bool:
    return (
        raw is False
        or raw is None
        or str(raw).strip().lower() in ("", "false", "none", "no")
    )


def _media_mime_for_path(path: Path, is_video: bool) -> str:
    ext = path.suffix.lower()
    if is_video:
        if ext == ".webm":
            return "video/webm"
        return "video/mp4"
    if ext == ".png":
        return "image/png"
    if ext in (".jpg", ".jpeg"):
        return "image/jpeg"
    if ext == ".webp":
        return "image/webp"
    return "image/gif"


def _safe_json_for_script(obj: Any) -> str:
    """Serialize JSON safe to embed inside an HTML <script> element."""
    return json.dumps(obj, separators=(",", ":")).replace("</", "<\\/")


def _extract_3mf_settings_and_pauses(path: Path) -> Tuple[Dict[str, Any], List[float]]:
    settings: Dict[str, Any] = {}
    pause_zs: List[float] = []
    if path.suffix.lower() != ".3mf" or not path.is_file():
        return settings, pause_zs

    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        if "Metadata/project_settings.config" in names:
            try:
                settings = json.loads(zf.read("Metadata/project_settings.config").decode("utf-8", errors="replace"))
            except Exception:
                settings = {}

        if "Metadata/custom_gcode_per_layer.xml" in names:
            try:
                xml_raw = zf.read("Metadata/custom_gcode_per_layer.xml").decode("utf-8", errors="replace")
                root = ET.fromstring(xml_raw)
                for layer_el in root.iter("layer"):
                    gcode = layer_el.attrib.get("extra", "") or layer_el.attrib.get("gcode", "")
                    is_pause = ("M400 U1" in gcode) or ("M600" in gcode) or (layer_el.attrib.get("type") == "2")
                    if is_pause:
                        z_attr = layer_el.attrib.get("top_z")
                        if z_attr is not None:
                            try:
                                pause_zs.append(round(float(z_attr), 2))
                            except ValueError:
                                pass
            except Exception:
                pass

        for name in sorted(names):
            if name.startswith("Metadata/plate_") and name.endswith(".gcode"):
                try:
                    raw = zf.read(name).decode("utf-8", errors="replace")
                    if "M400 U1" in raw:
                        cur_z: Optional[float] = None
                        for line in raw.splitlines():
                            m_z = re.match(r"^;?\s*Z_HEIGHT:\s*([0-9.]+)", line)
                            if m_z:
                                cur_z = float(m_z.group(1))
                            elif line.startswith("G1 ") and " Z" in line:
                                m_g1 = re.search(r"\bZ([0-9.]+)", line)
                                if m_g1:
                                    cur_z = float(m_g1.group(1))
                            elif "M400 U1" in line and cur_z is not None:
                                z_val = round(cur_z, 2)
                                if z_val not in pause_zs:
                                    pause_zs.append(z_val)
                except Exception:
                    pass

    return settings, sorted(set(pause_zs))


def inspect_steps(input_path: Path, manifest_path: Optional[Path] = None) -> Dict[str, Any]:
    """Detect whether a printed model needs assembly or disconnect guides and generate step metadata."""
    in_path = Path(input_path).resolve()
    if not in_path.is_file():
        raise FileNotFoundError(f"Model file not found: {in_path}")

    scene = bcp._load_scene(in_path)
    objects = scene.get("objects") or []
    obj_names = [str(o.get("name") or f"object_{i + 1}") for i, o in enumerate(objects)]
    settings, pause_zs = _extract_3mf_settings_and_pauses(in_path)

    manifest: Dict[str, Any] = {}
    if manifest_path is not None:
        mpath = Path(manifest_path).resolve()
        if not mpath.is_file():
            raise FileNotFoundError(f"Manifest not found: {mpath}")
        manifest = json.loads(mpath.read_text(encoding="utf-8"))

    for pz in manifest.get("pause_z") or []:
        try:
            z_val = round(float(pz), 2)
            if z_val not in pause_zs:
                pause_zs.append(z_val)
        except (TypeError, ValueError):
            pass
    pause_zs = sorted(set(pause_zs))

    triggers: List[str] = []
    steps: List[Dict[str, Any]] = []

    has_supports = str(settings.get("enable_support", "0")).strip() in ("1", "true", "True")
    brim_type = str(settings.get("brim_type", "no_brim")).strip().lower()
    has_brim = brim_type not in ("", "no_brim", "auto_brim")
    has_multi_part = len(objects) >= 2 or bool(manifest.get("assembly_steps"))
    has_fins = bool(manifest.get("stabilizer_fins")) or any("fin" in n.lower() for n in obj_names)
    has_flexi = bool(manifest.get("flexi_joint")) or any("flexi" in n.lower() for n in obj_names)
    has_bridge = bool(manifest.get("sacrificial_bridge"))

    if pause_zs:
        triggers.append("pause_z")
        z_list = ", ".join(f"{z:g} mm" for z in pause_zs)
        steps.append({
            "kind": "pause_insert",
            "title": f"Mid-print insert at Z = {z_list}",
            "do": f"When the printer pauses (M400 U1) at {z_list}, verify magnet/nut polarity, seat flush below the top layer, and tap Resume.",
            "avoid": "Do not bump the build plate or leave hardware protruding above the paused layer where the nozzle can strike it.",
        })

    if has_multi_part:
        triggers.append("multi_part_assembly")
        custom_steps = manifest.get("assembly_steps") or []
        has_manifest_glue_key = "glue" in manifest
        raw_manifest_glue = manifest.get("glue")
        manifest_glue_disabled = has_manifest_glue_key and _is_disabled_glue(raw_manifest_glue)
        if manifest_glue_disabled:
            glue_spec = ""
        elif raw_manifest_glue is True:
            glue_spec = "gel CA super glue"
        else:
            glue_spec = str(raw_manifest_glue or "").strip()

        if custom_steps:
            for cs in custom_steps:
                if "glue" in cs:
                    raw_step_glue = cs.get("glue")
                    if _is_disabled_glue(raw_step_glue):
                        step_glue = ""
                    elif raw_step_glue is True:
                        step_glue = glue_spec or "gel CA super glue"
                    else:
                        step_glue = str(raw_step_glue).strip()
                else:
                    step_glue = "" if manifest_glue_disabled else glue_spec
                do_text = str(cs.get("do") or "Align mating features and press parts together straight along the insertion axis.")
                if step_glue and "glue" not in do_text.lower():
                    do_text = f"Apply small 2 mm spaced dots of {step_glue} (~10 mm apart, centered on mating edges) first. {do_text}"
                steps.append({
                    "kind": "assembly",
                    "title": str(cs.get("title") or "Assemble printed parts"),
                    "glue": step_glue or None,
                    "do": do_text,
                    "avoid": str(cs.get("avoid") or "Keep super glue away from mechanical switch sockets, cross stems, and moving joints; do not pry flat parts off a hot bed."),
                })
        else:
            joined = ", ".join(obj_names[:6])
            if manifest_glue_disabled:
                steps.append({
                    "kind": "assembly",
                    "title": f"Assemble {len(objects)} printed parts (dry fit)",
                    "glue": None,
                    "do": f"Let the build plate cool below 30 C, remove parts ({joined}), align sockets/pegs straight, and press flush dry with zero glue.",
                    "avoid": "Do not apply glue to dry snap-fit parts, mechanical MX switches, cross stems, or moving flexi joints; do not pry flat tiles off a hot 55 C bed.",
                })
            else:
                glue_hint = (
                    f" Apply small 2 mm spaced dots of {glue_spec} (~10 mm apart, centered on flat mating walls/pockets; never a heavy flood line or on switch sockets/stems)."
                    if glue_spec
                    else " Use small 2 mm spaced dots of gel CA super glue (~10 mm apart, centered on flat inlaid tiles or trim strips; never a flood line); snap mechanical switches and keycaps dry with zero glue."
                )
                steps.append({
                    "kind": "assembly",
                    "title": f"Assemble {len(objects)} printed parts",
                    "glue": glue_spec or "gel CA super glue (flat inlays/trim only)",
                    "do": f"Let the build plate cool below 30 C, remove parts ({joined}), align sockets/pegs straight, and press flush.{glue_hint}",
                    "avoid": "Keep super glue away from mechanical MX switches, cross stems, and moving flexi joints; avoid flood lines that squeeze out and cure foggy white on dark PLA.",
                })

    if has_supports or has_fins:
        if has_supports:
            triggers.append("tree_supports")
        if has_fins:
            triggers.append("stabilizer_fins")
        steps.append({
            "kind": "disconnect_supports",
            "title": "Disconnect standing supports and stabilizer fins",
            "do": "Wait until cool, brace the main print right next to the seam, and fold standing stabilizer fins or tree pillars cleanly outward.",
            "avoid": "Never yank upward or pry sideways against delicate upper domes, ears, or thin limbs. Snip stubborn tips with flush cutters.",
        })

    if has_brim:
        triggers.append("brim")
        steps.append({
            "kind": "disconnect_brim",
            "title": f"Peel {brim_type.replace('_', ' ')} brim",
            "do": "Lift one corner of the outer brim after cooling and peel steadily around the perimeter, trimming any lip with a deburring tool.",
            "avoid": "Do not rip the brim upward against thin wall corners while PLA is still warm.",
        })

    if has_flexi:
        triggers.append("flexi_joint")
        steps.append({
            "kind": "disconnect_flexi",
            "title": "Break free print-in-place flexi joints",
            "do": "Cool completely, score only the Z=0 underside seam lightly, brace the torso behind the joint, and rock strictly along the walking swing axis.",
            "avoid": "Never pull a hinged flexi leg straight outward sideways perpendicular to its internal axle pin.",
        })

    if has_bridge:
        triggers.append("sacrificial_bridge")
        steps.append({
            "kind": "punch_bridge",
            "title": "Punch through two-layer counterbore bridge",
            "do": "Push a hex key or screw straight down along the bore axis to pop the thin 0.4 mm sacrificial membrane out cleanly.",
            "avoid": "Do not pry sideways inside the screw bore or over-drill past the counterbore shelf.",
        })

    filament_hexes = [str(c) for c in (settings.get("filament_colour") or []) if c]
    palette_desc = ", ".join(filament_hexes) if filament_hexes else "loaded AMS PLA colors"
    parts_desc = ", ".join(obj_names) if obj_names else in_path.stem

    studio_prompts: Dict[str, str] = {}
    if has_multi_part or pause_zs:
        studio_prompts["assembly"] = (
            f"Photorealistic 3/4 isometric exploded-view studio render on a smooth dark obsidian-slate backdrop "
            f"of the 3D-printed Bambu PLA parts ({parts_desc}) in {palette_desc}. Separate each mating piece "
            f"cleanly vertically with dark space between parts so each part can be animated downward into place. "
            f"Apple Hardware macro studio lighting, authentic satin PLA micro-layer texture, 16:9 horizontal, "
            f"no text labels, no arrows, no UI overlays."
        )
    if has_supports or has_fins or has_flexi or has_brim or has_bridge:
        removal_items: List[str] = []
        if has_supports:
            removal_items.append("branching amber/gold tree support pillars")
        if has_fins:
            removal_items.append("standing amber/gold breakaway stabilizer fins")
        if has_brim:
            removal_items.append("a thin amber/gold outer brim ring at the base")
        if has_flexi:
            removal_items.append("highlighted print-in-place articulated hinge seams")
        if has_bridge:
            removal_items.append("a thin two-layer sacrificial counterbore membrane ready to punch through")
        removal_desc = ", ".join(removal_items)
        studio_prompts["disconnect"] = (
            f"Photorealistic 3/4 studio macro render on a dark slate workbench of the freshly 3D-printed PLA model "
            f"({parts_desc}) showing {removal_desc} clearly separated from the main body. Dramatic rim lighting "
            f"separating amber removable material from the main print, 16:9 horizontal, no hands, no text, no arrows, no UI overlays."
        )

    if has_multi_part:
        recommended_mode: Optional[str] = "real_life_stopmotion_mp4"
    elif pause_zs:
        recommended_mode = "exploded_studio_gif"
    elif has_supports or has_fins or has_brim or has_flexi or has_bridge:
        recommended_mode = "disconnect_studio_gif"
    else:
        recommended_mode = None

    assembly_steps_list = [s for s in steps if s.get("kind") == "assembly"]
    has_glued_steps = any(bool(s.get("glue")) for s in assembly_steps_list)

    stopmotion_plan: Optional[Dict[str, Any]] = None
    if has_multi_part or pause_zs:
        if has_glued_steps:
            glue_tips = [
                {
                    "title": "Spaced 2 mm Dots (Not a Line)",
                    "body": "Place tiny 2 mm gel CA pearls every ~10 mm down the center of narrow mating walls so joints bond tight with zero squeeze-out.",
                    "tone": "cyan",
                },
                {
                    "title": "3 Micro-Dots on Visible Seams",
                    "body": "On visible peak or outer trim seams, use only 2 to 3 pinhead micro-dots so excess gel never smears or blooms foggy white on dark PLA.",
                    "tone": "orange",
                },
                {
                    "title": "Zero Glue on Moving / Snap Parts",
                    "body": "Keep super glue strictly away from articulated flexi joints, mechanical MX switches, and snap stems; flex print-in-place joints gently once cool.",
                    "tone": "green",
                },
            ]
            glue_rules: Dict[str, Any] = {
                "has_glued_steps": True,
                "dot_diameter_mm": 2.0,
                "dot_spacing_mm": 10.0,
                "visible_seam_micro_dots": 3,
                "technique": "Use spaced 2 mm centered gel CA dots every ~10 mm instead of a heavy flood line to prevent white CA blooming on dark PLA, squeeze-out, and slow cure.",
                "tips": glue_tips,
            }
        else:
            glue_tips = [
                {
                    "title": "Dry Fit - Zero Glue Required",
                    "body": "Cool parts below 30 C before removing from the PEI sheet, then align sockets, pegs, and tabs straight along the mating axis.",
                    "tone": "cyan",
                },
                {
                    "title": "Gravity-Clamped Tabletop Seating",
                    "body": "Rest base pieces flat on a workbench or prop angled surfaces level against a book so each mating part seats evenly without twisting.",
                    "tone": "orange",
                },
                {
                    "title": "Test Moving & Snap Features",
                    "body": "Confirm switches click cleanly and flexi links swing freely before final display; trim any tiny elephant-foot lip with a deburring tool.",
                    "tone": "green",
                },
            ]
            glue_rules = {
                "has_glued_steps": False,
                "dot_diameter_mm": 0.0,
                "dot_spacing_mm": 0.0,
                "visible_seam_micro_dots": 0,
                "technique": "All assembly steps are dry-fit; keep adhesives away from mating sockets, switches, and moving joints.",
                "tips": glue_tips,
            }

        pause_steps_list = [s for s in steps if s.get("kind") == "pause_insert"]
        prep_steps_list = [
            s for s in steps
            if s.get("kind") in ("disconnect_supports", "disconnect_brim", "punch_bridge")
        ]
        flexi_steps_list = [s for s in steps if s.get("kind") == "disconnect_flexi"]

        shot_template: List[Dict[str, Any]] = []
        for p_idx, p_step in enumerate(pause_steps_list, start=1):
            p_title = str(p_step.get("title") or f"Mid-print pause {p_idx}")
            p_do = str(p_step.get("do") or "Drop hardware flush into the open pocket before resuming.")
            shot_template.append({
                "id": f"pause_insert_{p_idx}",
                "kind": "pause_insert",
                "step_kind": "pause_insert",
                "frames": 3,
                "description": f"Mid-print build-plate locked-camera sequence (open pocket -> dropping hardware flush -> confirming below top layer before Resume) for: {p_title}. {p_do}",
            })

        shot_template.append({
            "id": "parts_flatlay",
            "kind": "flatlay",
            "frames": 1,
            "description": f"Overhead 3/4 real-life studio photo on a clean light-oak workbench showing all printed matte PLA pieces ({parts_desc}) in {palette_desc}" + (" beside a capped Loctite Ultra Gel bottle." if has_glued_steps else "."),
        })

        for r_idx, r_step in enumerate(prep_steps_list, start=1):
            r_kind = str(r_step.get("kind") or "disconnect")
            r_title = str(r_step.get("title") or f"Post-print cleanup {r_idx}")
            r_do = str(r_step.get("do") or "Peel or fold removable material cleanly away from the part.")
            shot_template.append({
                "id": f"prep_{r_kind}_{r_idx}",
                "kind": "prep_disconnect",
                "step_kind": r_kind,
                "frames": 3,
                "description": f"Locked-camera pre-assembly cleanup sequence (gripping body steady -> folding/peeling removable material outward -> clean mating edge) for: {r_title}. {r_do}",
            })

        for s_idx, a_step in enumerate(assembly_steps_list, start=1):
            step_title = str(a_step.get("title") or f"Step {s_idx}")
            if a_step.get("glue"):
                shot_template.append({
                    "id": f"step_{s_idx}_glue_sweep",
                    "kind": "glue_sweep",
                    "step_kind": "assembly",
                    "frames": 5,
                    "description": f"Locked-camera 4 to 6 frame sweep showing a real hand applying tiny 2 mm spaced gel dots (~10 mm apart, centered) for: {step_title}.",
                })
            shot_template.append({
                "id": f"step_{s_idx}_piece_drop",
                "kind": "piece_drop",
                "step_kind": "assembly",
                "frames": 5,
                "description": f"Locked-camera 4 to 5 frame gravity-clamped drop (high entry -> mid -> 8 mm -> 3 mm kiss -> seated flush press-and-hold 20s) for: {step_title}.",
            })
            if s_idx < len(assembly_steps_list):
                shot_template.append({
                    "id": f"transition_{s_idx}_to_{s_idx + 1}",
                    "kind": "hand_transition",
                    "frames": 1,
                    "description": f"Real hands re-orienting or propping the assembly on the workbench between Step {s_idx} and Step {s_idx + 1}.",
                })

        for f_idx, f_step in enumerate(flexi_steps_list, start=1):
            f_title = str(f_step.get("title") or f"Loosen flexi joints {f_idx}")
            f_do = str(f_step.get("do") or "Crack each articulated link gently along the hinge axis once cool.")
            shot_template.append({
                "id": f"flexi_loosen_{f_idx}",
                "kind": "flexi_loosen",
                "step_kind": "disconnect_flexi",
                "frames": 3,
                "description": f"Locked-camera fingertip wiggle sequence (dry, zero glue) for: {f_title}. {f_do}",
            })

        shot_template.append({
            "id": "finished_hero",
            "kind": "finished_hero",
            "frames": 4 if has_flexi else 2,
            "description": "Finished assembled playset standing upright on the oak workbench" + (" with 3 to 4 locked-camera frames of a fingertip gently wiggling print-in-place flexi joints." if has_flexi else " after setting upright."),
        })

        stopmotion_plan = {
            "recommended_mode": recommended_mode,
            "target_fps": 24,
            "motion_photo_fps": "4-6 real locked-camera photos per second during sweeps and drops",
            "companion_disconnect_tab": bool(prep_steps_list or flexi_steps_list),
            "orientation_guidance": [
                "Lay hollow shells flat on a solid back or side wall so open mating edges face straight up and gravity clamps the piece down.",
                "If a base rim overhangs the back wall, hang that lip off the edge of a cutting mat or book so the shell sits level.",
                "For angled slopes (such as 43 to 45 deg roofs), prop the house against a hardcover book so the target slope sits horizontal and panels drop straight down with zero sliding.",
            ],
            "glue_rules": glue_rules,
            "shot_template": shot_template,
            "generation_guidance": {
                "pipeline": "CAD angle references -> locked-camera real-life studio photo waves -> bambu_guide.py build-stopmotion -> bambu_guide.py render-html --embed-base64",
                "batch_size": "4-6 parallel image edits per wave to avoid server 503 capacity spikes",
                "no_paid_video_apis": True,
            },
        }

    return {
        "input": str(in_path),
        "needs_guide": bool(triggers),
        "recommended_mode": recommended_mode,
        "triggers": triggers,
        "object_count": len(objects),
        "objects": obj_names,
        "pause_z": pause_zs,
        "enable_support": has_supports,
        "brim_type": brim_type,
        "steps": steps,
        "studio_prompts": studio_prompts,
        "stopmotion_plan": stopmotion_plan,
    }


def _normalize_guide_tabs(spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    raw_tabs = spec.get("tabs")
    if raw_tabs:
        if not isinstance(raw_tabs, list):
            raise ValueError("Guide spec 'tabs' must be a list")
        return list(raw_tabs)
    if spec.get("video"):
        return [{
            "label": str(spec.get("label") or spec.get("title") or "Assembly Video").strip(),
            "video": spec.get("video"),
            "chapters": spec.get("chapters") or [],
            "tips": spec.get("tips") or [],
            "do": spec.get("do") or "",
            "avoid": spec.get("avoid") or "",
            "alt": spec.get("alt") or spec.get("title") or "Assembly Video",
            "tone": spec.get("tone") or "primary",
        }]
    raise ValueError("Guide spec must include at least one entry in 'tabs' or a top-level 'video' path")


def _normalize_chapters(raw_chapters: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not isinstance(raw_chapters, list):
        return out
    for idx, ch in enumerate(raw_chapters):
        if not isinstance(ch, dict):
            continue
        try:
            t_val = max(0.0, float(ch.get("time", 0.0)))
        except (TypeError, ValueError):
            t_val = 0.0
        out.append({
            "time": round(t_val, 3),
            "label": str(ch.get("label") or ch.get("chapter") or f"Step {idx + 1}").strip(),
            "title": str(ch.get("title") or ch.get("label") or f"Step {idx + 1}").strip(),
            "subtitle": str(ch.get("subtitle") or "").strip(),
            "accent": _safe_hex_color(ch.get("accent"), fallback="#41f0dc"),
        })
    return out


def _normalize_tips(raw_tips: Any) -> List[Dict[str, str]]:
    out: List[Dict[str, str]] = []
    if not isinstance(raw_tips, list):
        return out
    for tip in raw_tips:
        if not isinstance(tip, dict):
            continue
        t_title = str(tip.get("title") or "").strip()
        t_body = str(tip.get("body") or "").strip()
        if not t_title and not t_body:
            continue
        tone = str(tip.get("tone") or "cyan").strip().lower()
        if tone not in ALLOWED_TIP_TONES:
            tone = "cyan"
        out.append({"title": t_title, "body": t_body, "tone": tone})
    return out


def _transcode_video_for_inline(
    src_path: Path,
    dst_path: Path,
    ffmpeg_bin: str,
    width: int,
    crf: int,
    timeout_s: int = INLINE_TRANSCODE_TIMEOUT_S,
) -> Optional[str]:
    """Transcode a video into a smaller H.264 MP4 for inline base64 HTML embedding."""
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src_path),
        "-vf",
        f"scale='trunc(min(iw,{int(width)})/2)*2':-2",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        str(int(crf)),
        "-preset",
        "medium",
        "-movflags",
        "+faststart",
        "-an",
        str(dst_path),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s, check=False)
    except subprocess.TimeoutExpired:
        return f"ffmpeg timed out after {timeout_s}s transcoding {src_path.name} ({width}px CRF {crf})"
    except OSError as exc:
        return f"ffmpeg failed to start for {src_path.name}: {exc}"
    if proc.returncode != 0 or not dst_path.is_file() or dst_path.stat().st_size <= 0:
        detail = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
        return f"ffmpeg transcode failed for {src_path.name} ({width}px CRF {crf}): {detail[:200]}"
    return None


def render_html_guide(
    spec: Dict[str, Any],
    out_html: Path,
    embed_base64: bool = False,
    max_embed_bytes: Optional[int] = None,
    ffmpeg_override: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate a T3-native interactive HTML guide embedding looping GIFs and/or MP4/WebM videos.

    When embed_base64=True and max_embed_bytes > 0 (default 480000; <= 0 disables), budgets the
    complete UTF-8 HTML document across all tabs and auto-transcodes unique embedded videos into
    a temporary directory without modifying the original files on disk.
    """
    tabs = _normalize_guide_tabs(spec)
    top_tips = _normalize_tips(spec.get("tips"))
    effective_max_bytes = (
        DEFAULT_MAX_EMBED_BYTES if (embed_base64 and max_embed_bytes is None) else int(max_embed_bytes or 0)
    )
    if effective_max_bytes < 0:
        effective_max_bytes = 0

    tab_entries: List[Dict[str, Any]] = []
    resolved_tabs: List[Dict[str, Any]] = []
    btn_tags: List[str] = []
    has_any_video = False

    for idx, tab in enumerate(tabs):
        if not isinstance(tab, dict):
            raise ValueError(f"Tab {idx} must be a JSON object")
        label = str(tab.get("label") or f"Step {idx + 1}").strip()
        gif_raw = str(tab.get("gif") or "").strip()
        vid_raw = str(tab.get("video") or "").strip()
        if bool(gif_raw) == bool(vid_raw):
            if not gif_raw and not vid_raw:
                raise ValueError(f"Tab {idx} ({label!r}) must specify exactly one of 'gif' or 'video'")
            raise ValueError(f"Tab {idx} ({label!r}) cannot specify both 'gif' and 'video'")

        is_video = bool(vid_raw)
        media_path = Path(vid_raw if is_video else gif_raw).expanduser().resolve()
        if not media_path.is_file():
            kind_lbl = "Video" if is_video else "GIF"
            raise FileNotFoundError(f"{kind_lbl} not found for tab {idx} ({label!r}): {media_path}")

        mime = _media_mime_for_path(media_path, is_video=is_video)
        tone = str(tab.get("tone") or "primary").strip().lower()
        warn_cls = " warn" if tone in ("warn", "warning", "disconnect") else ""
        active_cls = " active" if idx == 0 else ""

        btn_tags.append(
            f'    <button class="tab{warn_cls}{active_cls}" data-idx="{idx}">'
            f'{html_lib.escape(label)}</button>'
        )
        alt_text = str(tab.get("alt") or label)
        if is_video:
            has_any_video = True

        tab_entries.append({
            "idx": idx,
            "is_video": is_video,
            "media_path": media_path,
            "mime": mime,
            "active_cls": active_cls.strip(),
            "alt_text": alt_text,
        })

        tab_tips = _normalize_tips(tab.get("tips")) or top_tips
        resolved_tabs.append({
            "kind": "video" if is_video else "gif",
            "doText": str(tab.get("do") or ""),
            "dontText": str(tab.get("avoid") or ""),
            "chapters": _normalize_chapters(tab.get("chapters")) if is_video else [],
            "tips": tab_tips,
        })

    title = str(spec.get("title") or "Assembly & Disconnect Guide").strip()
    subtitle = str(spec.get("subtitle") or "").strip()
    copy_json = _safe_json_for_script(resolved_tabs)

    header_html = ""
    if subtitle:
        header_html = (
            f'  <div class="head">\n'
            f'    <p class="h-title">{html_lib.escape(title)}</p>\n'
            f'    <p class="h-sub">{html_lib.escape(subtitle)}</p>\n'
            f'  </div>\n'
        )

    tabs_bar_html = ""
    if len(tabs) > 1:
        tabs_bar_html = '  <div class="tabs" role="tablist">\n' + "\n".join(btn_tags) + "\n  </div>\n"

    video_ui_html = ""
    if has_any_video:
        video_ui_html = (
            '    <div class="video-meta" id="video-meta" style="display:none">\n'
            '      <div class="live-cap" id="live-cap" style="display:none">\n'
            '        <div class="live-t" id="live-t"></div>\n'
            '        <div class="live-s" id="live-s"></div>\n'
            '      </div>\n'
            '      <div class="vbar">\n'
            '        <div class="vbtns" id="speed-btns">\n'
            '          <button type="button" class="vbtn" data-rate="0.5">0.5x</button>\n'
            '          <button type="button" class="vbtn active" data-rate="1">1x</button>\n'
            '          <button type="button" class="vbtn" data-rate="1.5">1.5x</button>\n'
            '        </div>\n'
            '        <div class="vbtns" id="chap-btns"></div>\n'
            '      </div>\n'
            '    </div>\n'
        )

    raw_media_cache: Dict[Path, bytes] = {}
    if embed_base64:
        for entry in tab_entries:
            mp = entry["media_path"]
            if mp not in raw_media_cache:
                raw_media_cache[mp] = mp.read_bytes()

    def _assemble_html(media_overrides: Dict[Path, Tuple[bytes, str]]) -> Tuple[bytes, int]:
        media_tags: List[str] = []
        total_media_bytes = 0
        encoded_cache: Dict[Path, Tuple[str, str, int]] = {}
        for entry in tab_entries:
            idx = entry["idx"]
            is_video = entry["is_video"]
            mp = entry["media_path"]
            active_cls = entry["active_cls"]
            alt_text = entry["alt_text"]
            if embed_base64:
                if mp not in encoded_cache:
                    if mp in media_overrides:
                        mbytes, mmime = media_overrides[mp]
                    else:
                        mbytes, mmime = raw_media_cache[mp], entry["mime"]
                    b64 = base64.b64encode(mbytes).decode("ascii")
                    encoded_cache[mp] = (f"data:{mmime};base64,{b64}", mmime, len(mbytes))
                src_val, mime, mlen = encoded_cache[mp]
                total_media_bytes += mlen
            else:
                src_val = str(mp)
                mime = entry["mime"]
            if is_video:
                media_tags.append(
                    f'      <video class="{active_cls}" data-media="{idx}" data-video="{idx}" '
                    f'autoplay loop muted playsinline controls aria-label="{html_lib.escape(alt_text, quote=True)}">'
                    f'<source src="{html_lib.escape(src_val, quote=True)}" type="{html_lib.escape(mime, quote=True)}" />'
                    f'</video>'
                )
            else:
                media_tags.append(
                    f'      <img class="{active_cls}" data-media="{idx}" data-gif="{idx}" '
                    f'src="{html_lib.escape(src_val, quote=True)}" '
                    f'alt="{html_lib.escape(alt_text, quote=True)}" />'
                )

        doc_str = html_prefix + "\n".join(media_tags) + html_suffix
        return doc_str.encode("utf-8"), total_media_bytes

    html_prefix = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>{html_lib.escape(title)}</title>
<style>
  :root {{ color-scheme: light dark; }}
  * {{ box-sizing: border-box; }}
  html, body {{
    margin: 0;
    padding: 0;
    background: transparent;
    color: var(--foreground, #0f172a);
    font-family: var(--font-sans, -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", sans-serif);
  }}
  .wrap {{
    width: 100%;
    max-width: 728px;
    margin: 0 auto;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }}
  .head {{ display: flex; flex-direction: column; gap: 2px; }}
  .h-title {{ margin: 0; font-size: 14px; font-weight: 700; }}
  .h-sub {{ margin: 0; font-size: 12px; color: var(--muted-foreground, #64748b); }}
  .tabs {{ display: flex; gap: 6px; flex-wrap: wrap; }}
  .tab {{
    appearance: none;
    border: 1px solid var(--border, rgba(148,163,184,0.3));
    background: var(--card, rgba(255,255,255,0.06));
    color: var(--foreground, #0f172a);
    font-family: inherit;
    font-size: 12px;
    font-weight: 600;
    padding: 7px 13px;
    border-radius: var(--radius, 9px);
    cursor: pointer;
    transition: all .15s;
  }}
  .tab.active {{
    background: var(--accent, #2563eb);
    color: var(--accent-foreground, #ffffff);
    border-color: transparent;
  }}
  .tab.warn.active {{
    background: var(--warning, #d97706);
    color: #ffffff;
    border-color: transparent;
  }}
  .card {{
    background: var(--card, rgba(255,255,255,0.04));
    border: 1px solid var(--border, rgba(148,163,184,0.24));
    border-radius: var(--radius, 12px);
    padding: 16px;
  }}
  .gif-stage {{
    width: 100%;
    border-radius: 10px;
    overflow: hidden;
    border: 1px solid var(--border, rgba(56,189,248,0.28));
    background: #090e1a;
  }}
  .gif-stage img, .gif-stage video {{ width: 100%; height: auto; display: none; }}
  .gif-stage img.active, .gif-stage video.active {{ display: block; }}
  .video-meta {{ margin-top: 8px; display: flex; flex-direction: column; gap: 8px; }}
  .live-cap {{
    padding: 8px 10px;
    border-radius: 8px;
    background: var(--secondary, rgba(148,163,184,0.10));
    border-left: 3px solid #41f0dc;
  }}
  .live-t {{ font-size: 13px; font-weight: 700; }}
  .live-s {{ font-size: 11px; color: var(--muted-foreground, #94a3b8); margin-top: 2px; }}
  .vbar {{ display: flex; justify-content: space-between; align-items: center; gap: 6px; flex-wrap: wrap; }}
  .vbtns {{ display: flex; gap: 5px; flex-wrap: wrap; }}
  .vbtn {{
    appearance: none;
    cursor: pointer;
    border: 1px solid var(--border, rgba(148,163,184,0.3));
    background: var(--secondary, rgba(148,163,184,0.12));
    color: var(--foreground, #0f172a);
    font-family: inherit;
    font-size: 11px;
    font-weight: 600;
    padding: 5px 9px;
    border-radius: 7px;
  }}
  .vbtn.active {{
    border-color: var(--accent, #0ea5e9);
    background: var(--accent, #0ea5e9);
    color: var(--accent-foreground, #ffffff);
  }}
  .callouts {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
    margin-top: 10px;
  }}
  .do-box {{
    padding: 9px 11px;
    border-radius: 8px;
    font-size: 12px;
    line-height: 1.4;
    background: rgba(34, 197, 94, 0.11);
    border: 1px solid rgba(34, 197, 94, 0.34);
  }}
  .dont-box {{
    padding: 9px 11px;
    border-radius: 8px;
    font-size: 12px;
    line-height: 1.4;
    background: var(--destructive-surface, rgba(239, 68, 68, 0.11));
    border: 1px solid rgba(239, 68, 68, 0.34);
  }}
  .tag {{
    font-family: var(--font-mono, ui-monospace, monospace);
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.05em;
    display: block;
    margin-bottom: 3px;
  }}
  .tag.do {{ color: var(--success, #16a34a); }}
  .tag.dont {{ color: var(--destructive, #dc2626); }}
  .tips {{
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 8px;
  }}
  .tip {{
    background: var(--card, rgba(255,255,255,0.04));
    border: 1px solid var(--border, rgba(148,163,184,0.24));
    border-radius: var(--radius, 10px);
    padding: 10px 12px;
  }}
  .tip-t {{ font-size: 12px; font-weight: 700; margin-bottom: 4px; }}
  .tip.tone-cyan .tip-t {{ color: var(--info, #06b6d4); }}
  .tip.tone-orange .tip-t {{ color: var(--warning, #ea580c); }}
  .tip.tone-green .tip-t {{ color: var(--success, #16a34a); }}
  .tip.tone-warn .tip-t {{ color: var(--destructive, #dc2626); }}
  .tip.tone-primary .tip-t {{ color: var(--accent, #2563eb); }}
  .tip-b {{ font-size: 11px; color: var(--muted-foreground, #64748b); line-height: 1.4; }}
  @media (max-width: 560px) {{
    .callouts, .tips {{ grid-template-columns: 1fr; }}
  }}
</style>
</head>
<body>
<div class="wrap">
{header_html}{tabs_bar_html}  <div class="card">
    <div class="gif-stage">
"""
    html_suffix = f"""
    </div>
{video_ui_html}    <div class="callouts" id="callouts-box">
      <div class="do-box"><span class="tag do">DO THIS</span><span id="do-txt"></span></div>
      <div class="dont-box"><span class="tag dont">AVOID</span><span id="dont-txt"></span></div>
    </div>
  </div>
  <div class="tips" id="tips-box" style="display:none"></div>
</div>
<script>
const COPY = {copy_json};
let activeIdx = 0;
let playbackRate = 1.0;

function getActiveVideo() {{
  return document.querySelector(`video[data-video="${{activeIdx}}"]`);
}}

function syncVideoCaption() {{
  const tab = COPY[activeIdx];
  const capWrap = document.getElementById("live-cap");
  if (!tab || tab.kind !== "video" || !capWrap) return;
  const chaps = tab.chapters || [];
  if (!chaps.length) {{
    capWrap.style.display = "none";
    return;
  }}
  const vid = getActiveVideo();
  const ct = vid ? (vid.currentTime || 0) : 0;
  let cur = chaps[0];
  let curIdx = 0;
  for (let k = 0; k < chaps.length; k++) {{
    if (ct >= chaps[k].time) {{ cur = chaps[k]; curIdx = k; }}
  }}
  capWrap.style.display = "block";
  capWrap.style.borderLeftColor = cur.accent || "#41f0dc";
  const tEl = document.getElementById("live-t");
  const sEl = document.getElementById("live-s");
  tEl.textContent = cur.title || cur.label || "";
  sEl.textContent = cur.subtitle || "";
  const curLbl = cur.label || ("Step " + (curIdx + 1));
  document.querySelectorAll("#chap-btns .vbtn").forEach((b) => {{
    b.classList.toggle("active", b.dataset.label === curLbl);
  }});
}}

function renderTips(tips) {{
  const box = document.getElementById("tips-box");
  box.textContent = "";
  if (!tips || !tips.length) {{
    box.style.display = "none";
    return;
  }}
  box.style.display = "grid";
  tips.forEach((tip) => {{
    const card = document.createElement("div");
    card.className = "tip tone-" + (tip.tone || "cyan");
    const h = document.createElement("div");
    h.className = "tip-t";
    h.textContent = tip.title || "";
    const p = document.createElement("div");
    p.className = "tip-b";
    p.textContent = tip.body || "";
    card.appendChild(h);
    card.appendChild(p);
    box.appendChild(card);
  }});
}}

function renderChapters(chaps) {{
  const wrap = document.getElementById("chap-btns");
  if (!wrap) return;
  wrap.textContent = "";
  const seenLabels = new Set();
  (chaps || []).forEach((ch, idx) => {{
    const lbl = ch.label || ("Step " + (idx + 1));
    if (seenLabels.has(lbl)) return;
    seenLabels.add(lbl);
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "vbtn" + (idx === 0 ? " active" : "");
    btn.dataset.cidx = String(idx);
    btn.dataset.label = lbl;
    btn.textContent = lbl;
    btn.addEventListener("click", () => {{
      const vid = getActiveVideo();
      if (!vid) return;
      vid.currentTime = ch.time || 0;
      syncVideoCaption();
      const pr = vid.play();
      if (pr && typeof pr.catch === "function") pr.catch(() => {{}});
    }});
    wrap.appendChild(btn);
  }});
}}

function selectTab(i) {{
  if (i < 0 || i >= COPY.length) return;
  activeIdx = i;
  document.querySelectorAll(".tab").forEach((b, k) => b.classList.toggle("active", k === i));
  document.querySelectorAll("[data-media]").forEach((el) => {{
    const isAct = Number(el.dataset.media) === i;
    el.classList.toggle("active", isAct);
    if (el.tagName === "VIDEO") {{
      if (isAct) {{
        el.playbackRate = playbackRate;
        const pr = el.play();
        if (pr && typeof pr.catch === "function") pr.catch(() => {{}});
      }} else {{
        el.pause();
      }}
    }}
  }});
  const tab = COPY[i];
  const doTxt = tab.doText || "";
  const dontTxt = tab.dontText || "";
  const cbox = document.getElementById("callouts-box");
  if (doTxt || dontTxt) {{
    cbox.style.display = "grid";
    document.getElementById("do-txt").textContent = doTxt;
    document.getElementById("dont-txt").textContent = dontTxt;
  }} else {{
    cbox.style.display = "none";
  }}
  const vmeta = document.getElementById("video-meta");
  if (vmeta) {{
    if (tab.kind === "video") {{
      vmeta.style.display = "flex";
      renderChapters(tab.chapters);
      syncVideoCaption();
    }} else {{
      vmeta.style.display = "none";
    }}
  }}
  renderTips(tab.tips);
}}

document.querySelectorAll(".tab").forEach(b => b.addEventListener("click", () => selectTab(Number(b.dataset.idx))));
document.querySelectorAll("video[data-video]").forEach((v) => {{
  v.addEventListener("timeupdate", () => {{
    if (Number(v.dataset.video) === activeIdx) syncVideoCaption();
  }});
}});
document.querySelectorAll("#speed-btns .vbtn").forEach((btn) => {{
  btn.addEventListener("click", () => {{
    playbackRate = Number(btn.dataset.rate) || 1.0;
    document.querySelectorAll("#speed-btns .vbtn").forEach(b => b.classList.toggle("active", b === btn));
    const vid = getActiveVideo();
    if (vid) vid.playbackRate = playbackRate;
  }});
}});
selectTab(0);
</script>
</body>
</html>
"""
    original_html_bytes, original_media_bytes = _assemble_html({})
    best_bytes = original_html_bytes
    best_media_bytes = original_media_bytes
    inline_transcoded = False
    warnings: List[str] = []

    if embed_base64 and effective_max_bytes > 0 and len(best_bytes) > effective_max_bytes:
        unique_videos = list(dict.fromkeys(e["media_path"] for e in tab_entries if e["is_video"]))
        if not unique_videos:
            warnings.append(
                f"Embedded HTML ({len(best_bytes)} bytes) exceeds max_embed_bytes ({effective_max_bytes}), "
                "and no video tabs are present to transcode."
            )
        else:
            ffmpeg_bin = ffmpeg_override if ffmpeg_override is not None else shutil.which("ffmpeg")
            if not ffmpeg_bin:
                warnings.append(
                    f"Embedded HTML ({len(best_bytes)} bytes) exceeds max_embed_bytes ({effective_max_bytes}), "
                    "and ffmpeg was not found on PATH for auto-transcoding."
                )
            else:
                with tempfile.TemporaryDirectory(prefix="bambu_guide_inline_") as tmp_dir:
                    tmp_root = Path(tmp_dir)
                    best_video_overrides: Dict[Path, Tuple[bytes, str]] = {}
                    failed_paths: set[Path] = set()
                    for rung_idx, (target_w, crf) in enumerate(INLINE_VIDEO_LADDER):
                        rung_changed = False
                        for v_idx, vpath in enumerate(unique_videos):
                            if vpath in failed_paths:
                                continue
                            dst = tmp_root / f"v{v_idx}_r{rung_idx}.mp4"
                            err = _transcode_video_for_inline(vpath, dst, ffmpeg_bin, target_w, crf)
                            if err is not None:
                                warnings.append(err)
                                failed_paths.add(vpath)
                                continue
                            cand_vbytes = dst.read_bytes()
                            cur_best_vbytes = (
                                best_video_overrides[vpath][0]
                                if vpath in best_video_overrides
                                else raw_media_cache[vpath]
                            )
                            if len(cand_vbytes) < len(cur_best_vbytes):
                                best_video_overrides[vpath] = (cand_vbytes, "video/mp4")
                                rung_changed = True
                        if rung_changed:
                            cand_html_bytes, cand_media_bytes = _assemble_html(best_video_overrides)
                            if len(cand_html_bytes) < len(best_bytes):
                                best_bytes = cand_html_bytes
                                best_media_bytes = cand_media_bytes
                                inline_transcoded = True
                            if len(best_bytes) <= effective_max_bytes:
                                break
                        if len(failed_paths) == len(unique_videos):
                            break
                if len(best_bytes) > effective_max_bytes:
                    warnings.append(
                        f"Embedded HTML ({len(best_bytes)} bytes) still exceeds max_embed_bytes "
                        f"({effective_max_bytes}) after auto-transcoding; keeping smallest valid output."
                    )

    out_path = Path(out_html).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(best_bytes)
    final_size = out_path.stat().st_size
    exceeds_cap = bool(embed_base64 and effective_max_bytes > 0 and final_size > effective_max_bytes)

    res: Dict[str, Any] = {
        "verdict": "OK",
        "out_html": str(out_path),
        "tab_count": len(tabs),
        "has_video": has_any_video,
        "embed_base64": embed_base64,
        "bytes": final_size,
        "inline_transcoded": inline_transcoded,
        "max_embed_bytes": effective_max_bytes if embed_base64 else 0,
        "exceeds_max_embed_bytes": exceeds_cap,
    }
    if embed_base64:
        res["original_media_bytes"] = original_media_bytes
        res["embedded_media_bytes"] = best_media_bytes
    if warnings:
        res["warnings"] = warnings
    return res


def _cluster_reduce_mesh(
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
    tri_slots: Sequence[int],
    target_faces: int,
) -> Tuple[List[Tuple[float, float, float]], List[Tuple[int, int, int]], List[int]]:
    """Surface-preserving Rossignac-Borrel spatial vertex clustering, coarsening the grid until within target_faces."""
    if len(faces) <= target_faces or target_faces <= 0:
        return list(verts), list(faces), list(tri_slots)

    xs = [v[0] for v in verts]
    ys = [v[1] for v in verts]
    zs = [v[2] for v in verts]
    span = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs), 1e-3)
    x0, y0, z0 = min(xs), min(ys), min(zs)

    def cluster_once(grid_n: int) -> Tuple[List[Tuple[float, float, float]], List[Tuple[int, int, int]], List[int]]:
        cell = span / float(max(2, grid_n))
        cell_accum: Dict[Tuple[int, int, int], List[float]] = {}
        cell_id: Dict[Tuple[int, int, int], int] = {}
        v_to_new: List[int] = [0] * len(verts)
        for idx, (vx, vy, vz) in enumerate(verts):
            key = (int((vx - x0) / cell), int((vy - y0) / cell), int((vz - z0) / cell))
            nid = cell_id.get(key)
            if nid is None:
                nid = len(cell_id)
                cell_id[key] = nid
                cell_accum[key] = [vx, vy, vz, 1.0]
            else:
                acc = cell_accum[key]
                acc[0] += vx
                acc[1] += vy
                acc[2] += vz
                acc[3] += 1.0
            v_to_new[idx] = nid

        new_verts: List[Tuple[float, float, float]] = [(0.0, 0.0, 0.0)] * len(cell_id)
        for key, nid in cell_id.items():
            acc = cell_accum[key]
            inv = 1.0 / acc[3]
            new_verts[nid] = (acc[0] * inv, acc[1] * inv, acc[2] * inv)

        new_faces: List[Tuple[int, int, int]] = []
        new_slots: List[int] = []
        for fi, (a, b, c) in enumerate(faces):
            na, nb, nc = v_to_new[a], v_to_new[b], v_to_new[c]
            if na == nb or nb == nc or nc == na:
                continue
            new_faces.append((na, nb, nc))
            new_slots.append(tri_slots[fi] if fi < len(tri_slots) else 1)
        return new_verts, new_faces, new_slots

    grid_n = max(4, int(round(math.sqrt(max(12, target_faces) * 0.55))))
    best_v, best_f, best_s = list(verts), list(faces), list(tri_slots)
    for _ in range(10):
        nv, nf, ns = cluster_once(grid_n)
        if nf:
            best_v, best_f, best_s = nv, nf, ns
            if len(nf) <= target_faces:
                return best_v, best_f, best_s
        if grid_n <= 2:
            break
        # Coarsen proportionally to overage ratio so we converge within a few passes
        ratio = math.sqrt(target_faces / float(max(len(nf), target_faces + 1))) if nf else 0.7
        next_n = max(2, min(grid_n - 1, int(round(grid_n * max(0.45, min(0.85, ratio))))))
        grid_n = next_n
    return best_v, best_f, best_s


def _pack_slot_chunks(
    verts: Sequence[Tuple[float, float, float]],
    faces: Sequence[Tuple[int, int, int]],
    cx: float,
    cy: float,
    zmin: float,
    quant_scale: float,
    col: Tuple[int, int, int],
) -> List[Dict[str, Any]]:
    """Pack triangles into one or more uint16-safe WebGL draw chunks without dropping any faces."""
    chunks: List[Dict[str, Any]] = []
    v_map: Dict[int, int] = {}
    compact_v: List[Tuple[float, float, float]] = []
    compact_f: List[Tuple[int, int, int]] = []

    def flush() -> None:
        if not compact_f:
            return
        v_bytes = bytearray()
        for vx, vy, vz in compact_v:
            qx = max(-32767, min(32767, int(round(vx * quant_scale))))
            qy = max(-32767, min(32767, int(round(vy * quant_scale))))
            qz = max(-32767, min(32767, int(round(vz * quant_scale))))
            v_bytes.extend(struct.pack("<hhh", qx, qy, qz))
        f_bytes = bytearray()
        for a, b, c in compact_f:
            f_bytes.extend(struct.pack("<HHH", a, b, c))
        chunks.append({
            "v": base64.b64encode(bytes(v_bytes)).decode("ascii"),
            "f": base64.b64encode(bytes(f_bytes)).decode("ascii"),
            "c": list(col),
        })

    for f0, f1, f2 in faces:
        if len(compact_v) >= 60000:
            flush()
            v_map.clear()
            compact_v.clear()
            compact_f.clear()
        tri: List[int] = []
        for vi in (f0, f1, f2):
            ni = v_map.get(vi)
            if ni is None:
                ni = len(compact_v)
                v_map[vi] = ni
                vx, vy, vz = verts[vi]
                compact_v.append((vx - cx, vy - cy, vz - zmin))
            tri.append(ni)
        compact_f.append((tri[0], tri[1], tri[2]))
    flush()
    return chunks


def render_webgl_guide(
    input_path: Path,
    out_html: Path,
    title: Optional[str] = None,
    manifest_path: Optional[Path] = None,
    max_total_faces: Optional[int] = None,
    reviewed_steps: Optional[List[dict]] = None,
) -> Dict[str, Any]:
    """Generate a zero-dependency offline 60fps WebGL2 interactive 3D guide from a .3mf/.stl/.npz."""
    in_path = Path(input_path).resolve()
    if reviewed_steps is None:
        reviewed_steps = inspect_steps(in_path, manifest_path=manifest_path)["steps"]
    manifest: Dict[str, Any] = {}
    if manifest_path is not None and Path(manifest_path).is_file():
        manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))

    scene = bcp._load_scene(in_path)
    settings, _ = _extract_3mf_settings_and_pauses(in_path)
    slot_hexes = settings.get("filament_colour") or []
    palette = [_hex_to_rgb(hx, DEFAULT_SLOT_COLORS[i % len(DEFAULT_SLOT_COLORS)]) for i, hx in enumerate(slot_hexes)]
    if not palette:
        palette = list(DEFAULT_SLOT_COLORS)

    # Compute global scene bounds so we center around origin
    xs: List[float] = []
    ys: List[float] = []
    zs: List[float] = []
    for obj in scene.get("objects") or []:
        for p in obj.get("parts") or []:
            for vx, vy, vz in p.get("verts") or []:
                xs.append(vx)
                ys.append(vy)
                zs.append(vz)
    if not xs:
        raise ValueError(f"No geometry found in {in_path}")

    cx = 0.5 * (min(xs) + max(xs))
    cy = 0.5 * (min(ys) + max(ys))
    zmin = min(zs)
    span = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - zmin, 20.0)
    # Scale quantized Int16 so coordinates stay safely within [-30000, 30000]
    quant_scale = min(20.0, 28000.0 / max(span, 1.0))

    all_parts_count = sum(len(obj.get("parts") or []) for obj in (scene.get("objects") or []))
    per_part_budget = max(400, max_total_faces // max(1, all_parts_count)) if max_total_faces else None

    explicit_offsets: Dict[str, List[float]] = dict(manifest.get("assembly_offsets") or {})
    has_explicit_assembly = bool(explicit_offsets)

    packed_objects: List[Dict[str, Any]] = []
    for oi, obj in enumerate(scene.get("objects") or []):
        obj_name = str(obj.get("name") or f"Part {oi + 1}")
        parts_out: List[Dict[str, Any]] = []
        for p in obj.get("parts") or []:
            verts = p.get("verts") or []
            faces = p.get("faces") or []
            if not verts or not faces:
                continue
            tri_slots = list(p.get("tri_slots") or [])
            if len(tri_slots) != len(faces):
                fallback_slot = int(tri_slots[0]) if tri_slots else 1
                tri_slots = [fallback_slot] * len(faces)
            if per_part_budget is not None and len(faces) > per_part_budget:
                verts, faces, tri_slots = _cluster_reduce_mesh(verts, faces, tri_slots, per_part_budget)

            # Group triangles by exact AMS filament slot (1-based) so single- and multi-color painted parts match real colors
            by_slot: Dict[int, List[Tuple[int, int, int]]] = {}
            for fi, face in enumerate(faces):
                slot = int(tri_slots[fi]) if fi < len(tri_slots) and int(tri_slots[fi]) >= 1 else 1
                by_slot.setdefault(slot, []).append(face)

            for slot, slot_faces in sorted(by_slot.items()):
                if slot_hexes and not 1 <= slot <= len(palette):
                    raise ValueError(
                        f"Object {obj_name!r} references filament slot {slot}, outside project filament_colour count ({len(palette)})."
                    )
                col = palette[(slot - 1) % len(palette)]
                parts_out.extend(_pack_slot_chunks(verts, slot_faces, cx, cy, zmin, quant_scale, col))

        if parts_out:
            raw_off = explicit_offsets.get(obj_name)
            if raw_off and len(raw_off) == 3:
                move_vec = [float(raw_off[0]), float(raw_off[1]), float(raw_off[2])]
            elif has_explicit_assembly:
                # In explicit assembly mode, objects omitted from assembly_offsets stay stationary at [0, 0, 0]
                move_vec = [0.0, 0.0, 0.0]
            else:
                # Plate viewer separation mode lifts objects cleanly apart vertically for inspection
                move_vec = [0.0, 0.0, 0.0 if oi == 0 else min(90.0, 22.0 + oi * 18.0)]
            packed_objects.append({
                "name": obj_name,
                "moveVec": move_vec,
                "parts": parts_out,
            })

    guide_title = title or f"{in_path.stem} - 3D Plate & Steps Guide"
    steps = reviewed_steps or [{
        "title": "Inspect printed geometry",
        "do": "Let the build plate cool below 30 C before flexing the PEI sheet to release the part cleanly.",
        "avoid": "Do not pry flat PLA parts off a hot 55 C build plate.",
    }]
    slider_label = "ASSEMBLE" if has_explicit_assembly else "SEPARATE"
    subtitle = (
        "Interactive 60fps WebGL2 assembly guide from 3MF geometry - drag to orbit 360 deg"
        if has_explicit_assembly
        else "Interactive 60fps WebGL2 plate viewer from 3MF geometry (bed layout) - drag to orbit 360 deg"
    )
    payload_json = _safe_json_for_script({
        "quantScale": quant_scale,
        "span": span,
        "hasExplicitAssembly": has_explicit_assembly,
        "objects": packed_objects,
        "steps": steps,
    })

    html_doc = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>{html_lib.escape(guide_title)}</title>
<style>
  :root {{ color-scheme: light dark; }}
  * {{ box-sizing: border-box; }}
  html, body {{
    margin: 0; padding: 0; background: transparent;
    color: var(--foreground, #0f172a);
    font-family: var(--font-sans, -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", sans-serif);
  }}
  .wrap {{ width: 100%; max-width: 728px; margin: 0 auto; display: flex; flex-direction: column; gap: 10px; }}
  .card {{
    background: var(--card, rgba(255,255,255,0.04));
    border: 1px solid var(--border, rgba(148,163,184,0.24));
    border-radius: var(--radius, 12px);
    padding: 16px;
  }}
  .head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }}
  .title {{ margin: 0; font-size: 14px; font-weight: 700; }}
  .sub {{ margin: 2px 0 0 0; font-size: 12px; color: var(--muted-foreground, #64748b); }}
  .badge {{ font-family: var(--font-mono, ui-monospace, monospace); font-size: 11px; padding: 3px 9px; border-radius: 999px; background: var(--secondary, rgba(148,163,184,0.16)); }}
  .step-row {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }}
  .step-btn {{
    border: 1px solid var(--border, rgba(148,163,184,0.28)); background: transparent;
    color: var(--muted-foreground, #64748b); font-family: inherit; font-size: 12px; font-weight: 500;
    padding: 5px 10px; border-radius: 999px; cursor: pointer;
  }}
  .step-btn.active {{ background: var(--accent, #2563eb); color: var(--accent-foreground, #ffffff); border-color: transparent; }}
  .stage {{
    position: relative; width: 100%; height: 350px; border-radius: 10px; overflow: hidden;
    background: radial-gradient(circle at 50% 30%, #172033 0%, #0b1120 78%, #070b14 100%);
    border: 1px solid rgba(56,189,248,0.28);
  }}
  .stage canvas {{ width: 100%; height: 100%; display: block; cursor: grab; }}
  .stage canvas:active {{ cursor: grabbing; }}
  .hud-tr {{ position: absolute; top: 10px; right: 10px; display: flex; gap: 6px; }}
  .hud-btn {{
    border: 1px solid rgba(148,163,184,0.35); background: rgba(10,15,28,0.78); color: #e2e8f0;
    font-size: 11px; padding: 4px 9px; border-radius: 6px; cursor: pointer;
  }}
  .hud-bl {{
    position: absolute; bottom: 10px; left: 10px; right: 10px;
    display: flex; align-items: center; gap: 8px; padding: 6px 10px; border-radius: 8px;
    background: rgba(10,15,28,0.75); border: 1px solid rgba(148,163,184,0.22);
    color: #94a3b8; font-family: var(--font-mono, ui-monospace, monospace); font-size: 10.5px;
  }}
  .hud-bl input {{ flex: 1; accent-color: #38bdf8; }}
  .callouts {{ display: grid; grid-template-columns: 1fr 1fr; gap: 8px; margin-top: 10px; }}
  .do-box {{ padding: 9px 11px; border-radius: 8px; font-size: 12px; line-height: 1.4; background: rgba(34,197,94,0.11); border: 1px solid rgba(34,197,94,0.34); }}
  .dont-box {{ padding: 9px 11px; border-radius: 8px; font-size: 12px; line-height: 1.4; background: var(--destructive-surface, rgba(239,68,68,0.11)); border: 1px solid rgba(239,68,68,0.34); }}
  .tag {{ font-family: var(--font-mono, ui-monospace, monospace); font-size: 10px; font-weight: 700; display: block; margin-bottom: 3px; }}
  .tag.do {{ color: var(--success, #16a34a); }}
  .tag.dont {{ color: var(--destructive, #dc2626); }}
  .nav-row {{ display: flex; justify-content: space-between; align-items: center; margin-top: 10px; }}
  .nav-btn {{ border: 1px solid var(--border, rgba(148,163,184,0.3)); background: var(--secondary, rgba(148,163,184,0.14)); color: var(--foreground, #0f172a); font-size: 12px; padding: 5px 12px; border-radius: 6px; cursor: pointer; }}
  @media (max-width: 560px) {{ .callouts {{ grid-template-columns: 1fr; }} }}
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <div class="head">
      <div>
        <p class="title">{html_lib.escape(guide_title)}</p>
        <p class="sub">{html_lib.escape(subtitle)}</p>
      </div>
      <span class="badge" id="stepCounter">Step 1 / {len(steps)}</span>
    </div>
    <div class="step-row" id="stepTabs"></div>
    <div class="stage">
      <canvas id="gl"></canvas>
      <div class="hud-tr">
        <button class="hud-btn" id="playBtn">Pause</button>
        <button class="hud-btn" id="resetBtn">Reset</button>
      </div>
      <div class="hud-bl">
        <span>{slider_label}</span>
        <input type="range" id="scrub" min="0" max="100" value="0" />
        <span>Drag to orbit</span>
      </div>
    </div>
    <div class="callouts">
      <div class="do-box"><span class="tag do">DO THIS</span><span id="doTxt"></span></div>
      <div class="dont-box"><span class="tag dont">AVOID</span><span id="dontTxt"></span></div>
    </div>
    <div class="nav-row" id="stepNav">
      <button class="nav-btn" id="prevStep">Prev</button>
      <span class="sub" id="stepTitle"></span>
      <button class="nav-btn" id="nextStep">Next</button>
    </div>
  </div>
</div>
<script>
const DATA = {payload_json};
let curStep = 0;
const stepTabs = document.getElementById("stepTabs");
function showStep(idx) {{
  curStep = ((idx % DATA.steps.length) + DATA.steps.length) % DATA.steps.length;
  const s = DATA.steps[curStep];
  document.getElementById("stepCounter").textContent = "Step " + (curStep + 1) + " / " + DATA.steps.length;
  document.getElementById("stepTitle").textContent = s.title || "";
  document.getElementById("doTxt").textContent = s.do || "";
  document.getElementById("dontTxt").textContent = s.avoid || "";
  stepTabs.querySelectorAll(".step-btn").forEach((b, k) => b.classList.toggle("active", k === curStep));
}}
DATA.steps.forEach((s, i) => {{
  const b = document.createElement("button");
  b.className = "step-btn" + (i === 0 ? " active" : "");
  b.textContent = (i + 1) + ". " + (s.title || "Step " + (i + 1));
  b.onclick = () => showStep(i);
  stepTabs.appendChild(b);
}});
document.getElementById("prevStep").onclick = () => showStep(curStep - 1);
document.getElementById("nextStep").onclick = () => showStep(curStep + 1);
if (DATA.steps.length <= 1) {{
  stepTabs.style.display = "none";
  document.getElementById("stepNav").style.display = "none";
}}
showStep(0);

const canvas = document.getElementById("gl");
const gl = canvas.getContext("webgl2", {{ antialias: true, alpha: true }});
if (gl) {{
  const vs = `#version 300 es
  layout(location=0) in vec3 aPos;
  layout(location=1) in vec3 aNorm;
  uniform mat4 uMVP, uModel;
  out vec3 vN, vW;
  void main() {{
    vec4 wp = uModel * vec4(aPos, 1.0);
    vW = wp.xyz;
    vN = normalize(mat3(uModel) * aNorm);
    gl_Position = uMVP * wp;
  }}`;
  const fs = `#version 300 es
  precision highp float;
  in vec3 vN, vW;
  uniform vec3 uCol, uEye;
  out vec4 oCol;
  void main() {{
    vec3 N = normalize(vN); if (!gl_FrontFacing) N = -N;
    vec3 V = normalize(uEye - vW);
    vec3 L1 = normalize(vec3(0.45, -0.55, 0.72));
    vec3 L2 = normalize(vec3(-0.6, 0.35, 0.45));
    float d1 = max(dot(N, L1), 0.0), d2 = max(dot(N, L2), 0.0);
    float spec = pow(max(dot(N, normalize(L1 + V)), 0.0), 32.0) * 0.35;
    float rim = pow(1.0 - max(dot(N, V), 0.0), 3.0) * 0.22;
    oCol = vec4(clamp(uCol * (0.32 + 0.58 * d1 + 0.18 * d2) + vec3(spec) + vec3(0.22, 0.68, 1.0) * rim, 0.0, 1.0), 1.0);
  }}`;
  const mkS = (t, s) => {{ const sh = gl.createShader(t); gl.shaderSource(sh, s); gl.compileShader(sh); return sh; }};
  const prog = gl.createProgram();
  gl.attachShader(prog, mkS(gl.VERTEX_SHADER, vs));
  gl.attachShader(prog, mkS(gl.FRAGMENT_SHADER, fs));
  gl.linkProgram(prog);
  gl.useProgram(prog);
  const uMVP = gl.getUniformLocation(prog, "uMVP");
  const uModel = gl.getUniformLocation(prog, "uModel");
  const uCol = gl.getUniformLocation(prog, "uCol");
  const uEye = gl.getUniformLocation(prog, "uEye");

  const dec = (b64, T) => {{
    const bin = atob(b64), arr = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    return new T(arr.buffer);
  }};

  const objects = DATA.objects.map(o => ({{
    moveVec: o.moveVec || [0, 0, 0],
    parts: o.parts.map(p => {{
      const vq = dec(p.v, Int16Array), fq = dec(p.f, Uint16Array);
      const nf = fq.length / 3;
      const pos = new Float32Array(nf * 9), nrm = new Float32Array(nf * 9);
      const inv = 1.0 / DATA.quantScale;
      for (let i = 0; i < nf; i++) {{
        const i0 = fq[i*3], i1 = fq[i*3+1], i2 = fq[i*3+2];
        const x0 = vq[i0*3]*inv, y0 = vq[i0*3+1]*inv, z0 = vq[i0*3+2]*inv;
        const x1 = vq[i1*3]*inv, y1 = vq[i1*3+1]*inv, z1 = vq[i1*3+2]*inv;
        const x2 = vq[i2*3]*inv, y2 = vq[i2*3+1]*inv, z2 = vq[i2*3+2]*inv;
        const ux = x1-x0, uy = y1-y0, uz = z1-z0, vx = x2-x0, vy = y2-y0, vz = z2-z0;
        let nx = uy*vz - uz*vy, ny = uz*vx - ux*vz, nz = ux*vy - uy*vx;
        const nl = Math.hypot(nx, ny, nz) || 1; nx /= nl; ny /= nl; nz /= nl;
        const k = i * 9;
        pos[k]=x0; pos[k+1]=y0; pos[k+2]=z0; pos[k+3]=x1; pos[k+4]=y1; pos[k+5]=z1; pos[k+6]=x2; pos[k+7]=y2; pos[k+8]=z2;
        for (let m = 0; m < 3; m++) {{ nrm[k+m*3]=nx; nrm[k+m*3+1]=ny; nrm[k+m*3+2]=nz; }}
      }}
      const vao = gl.createVertexArray(); gl.bindVertexArray(vao);
      const b0 = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b0); gl.bufferData(gl.ARRAY_BUFFER, pos, gl.STATIC_DRAW);
      gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 0, 0);
      const b1 = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, b1); gl.bufferData(gl.ARRAY_BUFFER, nrm, gl.STATIC_DRAW);
      gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 3, gl.FLOAT, false, 0, 0);
      return {{ vao, count: nf * 3, col: [p.c[0]/255, p.c[1]/255, p.c[2]/255] }};
    }})
  }}));

  let yaw = 0.45, pitch = 0.55, dist = Math.max(90, DATA.span * 2.1), playing = true, simT = 0;
  let drag = false, lx = 0, ly = 0;
  canvas.addEventListener("pointerdown", e => {{ drag = true; lx = e.clientX; ly = e.clientY; canvas.setPointerCapture(e.pointerId); }});
  canvas.addEventListener("pointermove", e => {{ if (!drag) return; yaw -= (e.clientX - lx)*0.009; pitch = Math.max(0.1, Math.min(1.45, pitch + (e.clientY - ly)*0.008)); lx = e.clientX; ly = e.clientY; }});
  canvas.addEventListener("pointerup", () => drag = false);
  const scrub = document.getElementById("scrub");
  document.getElementById("playBtn").onclick = () => {{ playing = !playing; document.getElementById("playBtn").textContent = playing ? "Pause" : "Play"; }};
  document.getElementById("resetBtn").onclick = () => {{ yaw = 0.45; pitch = 0.55; dist = Math.max(90, DATA.span * 2.1); }};
  scrub.oninput = () => {{ playing = false; document.getElementById("playBtn").textContent = "Play"; simT = parseFloat(scrub.value)/100; }};

  const m4Mul = (a, b) => {{ const o = new Float32Array(16); for (let c=0;c<4;c++) for (let r=0;r<4;r++) o[c*4+r]=a[r]*b[c*4]+a[4+r]*b[c*4+1]+a[8+r]*b[c*4+2]+a[12+r]*b[c*4+3]; return o; }};
  const m4Persp = (fov, asp, n, f) => {{ const t=1/Math.tan(fov/2), nf=1/(n-f); return new Float32Array([t/asp,0,0,0, 0,t,0,0, 0,0,(f+n)*nf,-1, 0,0,2*f*n*nf,0]); }};
  const m4Look = (e, c, u) => {{
    let zx=e[0]-c[0], zy=e[1]-c[1], zz=e[2]-c[2], zl=Math.hypot(zx,zy,zz)||1; zx/=zl; zy/=zl; zz/=zl;
    let xx=u[1]*zz-u[2]*zy, xy=u[2]*zx-u[0]*zz, xz=u[0]*zy-u[1]*zx, xl=Math.hypot(xx,xy,xz)||1; xx/=xl; xy/=xl; xz/=xl;
    let yx=zy*xz-zz*xy, yy=zz*xx-zx*xz, yz=zx*xy-zy*xx;
    return new Float32Array([xx,yx,zx,0, xy,yy,zy,0, xz,yz,zz,0, -(xx*e[0]+xy*e[1]+xz*e[2]), -(yx*e[0]+yy*e[1]+yz*e[2]), -(zx*e[0]+zy*e[1]+zz*e[2]), 1]);
  }};
  const resize = () => {{
    const dpr = Math.min(window.devicePixelRatio || 1, 2), r = canvas.getBoundingClientRect();
    if (r.width < 10) return;
    canvas.width = Math.round(r.width * dpr); canvas.height = Math.round(r.height * dpr);
    gl.viewport(0, 0, canvas.width, canvas.height);
  }};
  window.addEventListener("resize", resize); resize();
  let last = performance.now();
  function frame(ts) {{
    const dt = Math.min(0.05, (ts - last) / 1000); last = ts;
    if (playing) {{ simT = (simT + dt * 0.28) % 1.0; scrub.value = String(Math.round(simT * 100)); }}
    gl.enable(gl.DEPTH_TEST); gl.clearColor(0,0,0,0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    const ctr = [0, 0, DATA.span * 0.22];
    const eye = [ctr[0] + dist*Math.cos(pitch)*Math.sin(yaw), ctr[1] - dist*Math.cos(pitch)*Math.cos(yaw), ctr[2] + dist*Math.sin(pitch)];
    const vp = m4Mul(m4Persp(0.62, canvas.width / Math.max(1, canvas.height), 1, 4000), m4Look(eye, ctr, [0,0,1]));
    gl.uniform3fv(uEye, eye); gl.uniformMatrix4fv(uMVP, false, vp);
    const sm = t => {{ t = Math.max(0, Math.min(1, t)); return t*t*(3 - 2*t); }};
    const u = simT < 0.15 ? 0 : (simT < 0.72 ? sm((simT - 0.15) / 0.57) : (simT < 0.88 ? 1 : sm(1 - (simT - 0.88) / 0.12)));
    for (const o of objects) {{
      const k = DATA.hasExplicitAssembly ? u : (1 - u);
      const dx = k * o.moveVec[0], dy = k * o.moveVec[1], dz = k * o.moveVec[2];
      gl.uniformMatrix4fv(uModel, false, new Float32Array([1,0,0,0, 0,1,0,0, 0,0,1,0, dx,dy,dz,1]));
      for (const p of o.parts) {{
        gl.uniform3fv(uCol, p.col); gl.bindVertexArray(p.vao); gl.drawArrays(gl.TRIANGLES, 0, p.count);
      }}
    }}
    requestAnimationFrame(frame);
  }}
  requestAnimationFrame(frame);
}}
</script>
</body>
</html>
"""
    out_path = Path(out_html).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html_doc, encoding="utf-8")
    return {
        "verdict": "OK",
        "out_html": str(out_path),
        "object_count": len(packed_objects),
        "step_count": len(steps),
        "has_explicit_assembly": has_explicit_assembly,
        "bytes": out_path.stat().st_size,
    }


_STUDIO_ANIMATOR_WORKER = r'''
import json, math, pathlib, subprocess, sys, tempfile
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage

cfg = json.loads(sys.argv[1])
src_path = pathlib.Path(cfg["image"])
out_gif = pathlib.Path(cfg["output"])
mode = cfg["mode"]
fps = int(cfg["fps"])
width = int(cfg["width"])
spec = cfg.get("spec") or {}

def ease_out(t):
    t = max(0.0, min(1.0, t))
    return 1.0 - (1.0 - t) ** 3

def ease_io(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3.0 - 2.0 * t)

def load_font(sz):
    for fp in (
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ):
        if pathlib.Path(fp).exists():
            try:
                return ImageFont.truetype(fp, sz)
            except Exception:
                pass
    return ImageFont.load_default()

def fit_bg(arr, sample):
    h, w, _ = arr.shape
    yy, xx = np.mgrid[0:h, 0:w]
    xn = (xx / w) - 0.5
    yn = (yy / h) - 0.5
    feats = np.stack([np.ones_like(xn), xn, yn, xn*xn, xn*yn, yn*yn], axis=-1)
    A = feats[sample]
    bg = np.zeros_like(arr)
    for c in range(3):
        coef, *_ = np.linalg.lstsq(A, arr[sample, c], rcond=None)
        bg[:, :, c] = np.clip(np.tensordot(feats, coef, axes=([2], [0])), 0, 255)
    return bg

def extract_rgba(arr, mask, feather=1.0):
    alpha = ndimage.gaussian_filter(mask.astype(np.float32), sigma=feather)
    alpha = np.clip((alpha - 0.12) / 0.78, 0.0, 1.0)
    return Image.fromarray(np.dstack([arr.astype(np.uint8), (alpha * 255).astype(np.uint8)]), mode="RGBA")

def draw_arrow(draw, x0, y0, x1, y1, col, glow, w_px=6, forbidden=False):
    dx, dy = x1 - x0, y1 - y0
    dist = math.hypot(dx, dy)
    if dist < 6:
        return
    ux, uy = dx / dist, dy / dist
    px, py = -uy, ux
    hl, hw = 16.0, 10.0
    sx, sy = x1 - ux * (hl * 0.7), y1 - uy * (hl * 0.7)
    for extra, al in ((8, 55), (4, 110)):
        draw.line([(x0, y0), (sx, sy)], fill=glow + (al,), width=w_px + extra)
    draw.line([(x0, y0), (sx, sy)], fill=col + (255,), width=w_px)
    draw.polygon([(x1, y1), (x1 - ux*hl + px*hw, y1 - uy*hl + py*hw), (x1 - ux*hl - px*hw, y1 - uy*hl - py*hw)], fill=col + (255,))
    if forbidden:
        mx, my = 0.5*(x0 + x1), 0.5*(y0 + y1)
        r = 14
        draw.ellipse([mx-r-3, my-r-3, mx+r+3, my+r+3], fill=(255, 220, 220, 180))
        draw.ellipse([mx-r, my-r, mx+r, my+r], fill=(220, 38, 38, 255))
        d = 6
        draw.line([(mx-d, my-d), (mx+d, my+d)], fill=(255, 255, 255, 255), width=4)
        draw.line([(mx-d, my+d), (mx+d, my-d)], fill=(255, 255, 255, 255), width=4)

def draw_hud(img, text, accent, progress):
    dr = ImageDraw.Draw(img, "RGBA")
    W, H = img.size
    font = load_font(17)
    bb = dr.textbbox((0, 0), text, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    x0, y0 = 14, 12
    x1, y1 = x0 + tw + 40, y0 + th + 16
    dr.rounded_rectangle([x0, y0, x1, y1], radius=16, fill=(8, 13, 24, 210), outline=accent + (180,), width=2)
    cy = 0.5 * (y0 + y1)
    dr.ellipse([x0 + 10, cy - 5, x0 + 20, cy + 5], fill=accent + (255,))
    dr.text((x0 + 26, y0 + 6), text, font=font, fill=(248, 250, 252, 255))
    dr.rectangle([0, H - 5, W, H], fill=(15, 23, 42, 200))
    dr.rectangle([0, H - 5, int(W * max(0.0, min(1.0, progress))), H], fill=accent + (255,))

im = Image.open(src_path).convert("RGB")
w, h = im.size
arr = np.asarray(im, dtype=np.float32)
yy, xx = np.mgrid[0:h, 0:w]

out_h = max(160, int(round(width * h / float(w))))
if out_h % 2 == 1:
    out_h += 1

with tempfile.TemporaryDirectory() as td:
    tdir = pathlib.Path(td)
    if mode == "disconnect-supports":
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        left_x = int(w * float(spec.get("left_max_x_frac", 0.40)))
        right_x = int(w * float(spec.get("right_min_x_frac", 0.56)))
        amber = (r - b > 26) & (g - b > 12) & (r - g < 92) & ((xx < left_x) | (xx > right_x))
        amber = ndimage.binary_fill_holes(ndimage.binary_closing(amber, iterations=3))
        lbl, n = ndimage.label(amber)
        l_mask = np.zeros((h, w), dtype=bool)
        r_mask = np.zeros((h, w), dtype=bool)
        for k in range(1, n + 1):
            m = lbl == k
            if m.sum() < max(400, int(w * h * 0.001)):
                continue
            if np.nonzero(m)[1].mean() < w * 0.5:
                l_mask |= m
            else:
                r_mask |= m
        base_arr = arr.copy()
        for m, c0, c1 in [(l_mask, int(w*0.08), int(w*0.22)), (r_mask, int(w*0.78), int(w*0.92))]:
            if np.any(m):
                row_bg = np.median(arr[:, c0:c1, :], axis=1)
                al = ndimage.gaussian_filter(ndimage.binary_dilation(m, iterations=4).astype(np.float32), sigma=2.2)
                for c in range(3):
                    base_arr[:, :, c] = base_arr[:, :, c] * (1.0 - al) + row_bg[:, None, c] * al
        base_img = Image.fromarray(np.clip(base_arr, 0, 255).astype(np.uint8), mode="RGB").convert("RGBA")
        def crop_spr(m):
            if not np.any(m):
                return None, (0, 0)
            ys, xs = np.nonzero(m)
            x0, y0 = max(0, int(xs.min()) - 8), max(0, int(ys.min()) - 8)
            x1, y1 = min(w, int(xs.max()) + 8), min(h, int(ys.max()) + 8)
            return extract_rgba(arr, m).crop((x0, y0, x1, y1)), (x0, y0)
        cl, pl = crop_spr(l_mask)
        cr, pr = crop_spr(r_mask)
        total = max(24, int(fps * 3.5))
        for fi in range(total):
            t = fi / float(total)
            if t < 0.14:
                u, lbl_txt, acc = 0.0, "STANDING SUPPORTS  HOLD BODY STEADY", (245, 158, 11)
            elif t < 0.64:
                u, lbl_txt, acc = ease_out((t - 0.14) / 0.50), "DISCONNECT  FOLD & PEEL OUTWARD", (34, 197, 94)
            elif t < 0.84:
                u, lbl_txt, acc = 1.0, "CLEAN BREAK  ZERO DAMAGE TO THIN PARTS", (34, 197, 94)
            else:
                u, lbl_txt, acc = 1.0 - ease_io((t - 0.84) / 0.16), "STANDING SUPPORTS  HOLD BODY STEADY", (245, 158, 11)
            can = base_img.copy()
            for spr, pos, sign in [(cl, pl, -1.0), (cr, pr, 1.0)]:
                if spr is None:
                    continue
                rot = spr.rotate(-sign * 22.0 * u, resample=Image.Resampling.BICUBIC, expand=True)
                px_ = int(pos[0] + sign * (w * 0.12) * u - (rot.width - spr.width) * 0.5)
                py_ = int(pos[1] - (h * 0.04) * u - (rot.height - spr.height) * 0.5)
                if u > 0.78:
                    fd = max(0.0, 1.0 - (u - 0.78) / 0.22)
                    rot.putalpha(rot.split()[3].point(lambda v: int(v * fd)))
                can.alpha_composite(rot, (px_, py_))
            ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            dr = ImageDraw.Draw(ov, "RGBA")
            if u < 0.85:
                sh = w * 0.03 * u
                draw_arrow(dr, w*0.28 - sh, h*0.52, w*0.16 - sh, h*0.54, (52, 211, 153), (16, 185, 129), w_px=max(4, w//180))
                draw_arrow(dr, w*0.72 + sh, h*0.52, w*0.84 + sh, h*0.54, (52, 211, 153), (16, 185, 129), w_px=max(4, w//180))
            draw_arrow(dr, w*0.58, h*0.19, w*0.70, h*0.14, (239, 68, 68), (220, 38, 38), w_px=max(4, w//190), forbidden=True)
            can.alpha_composite(ov)
            fr = can.convert("RGB").resize((width, out_h), Image.Resampling.LANCZOS)
            draw_hud(fr, lbl_txt, acc, t)
            fr.save(tdir / f"frame_{fi:04d}.png")
    else:
        bg_sample = (xx < int(w * 0.18)) | (xx > int(w * 0.82)) | (yy < int(h * 0.06))
        bg_fit = fit_bg(arr, bg_sample)
        diff = np.linalg.norm(arr - bg_fit, axis=2)
        chroma = arr.max(axis=2) - arr.min(axis=2)
        fg = (diff > 24.0) | ((diff > 14.0) & (chroma > 16.0))
        fg = ndimage.binary_closing(ndimage.binary_opening(fg, iterations=1), iterations=2)
        lbl, n = ndimage.label(fg)
        comps = []
        min_area = max(400, int(w * h * 0.002))
        for k in range(1, n + 1):
            m = lbl == k
            area = int(m.sum())
            if area < min_area:
                continue
            ys, xs = np.nonzero(m)
            comps.append({"mask": m, "cy": float(ys.mean()), "cx": float(xs.mean()), "y_max": int(ys.max()), "area": area})
        comps.sort(key=lambda c: c["cy"], reverse=True)
        base_comp = comps[0] if comps else None
        floating = comps[1:] if len(comps) > 1 else []
        base_arr = arr.copy()
        if floating:
            clr = np.zeros((h, w), dtype=bool)
            for fc in floating:
                clr |= fc["mask"]
            al = ndimage.gaussian_filter(ndimage.binary_dilation(clr, iterations=4).astype(np.float32), sigma=2.5)
            for c in range(3):
                base_arr[:, :, c] = base_arr[:, :, c] * (1.0 - al) + bg_fit[:, :, c] * al
        base_img = Image.fromarray(np.clip(base_arr, 0, 255).astype(np.uint8), mode="RGB").convert("RGBA")
        sprites = []
        target_y = base_comp["cy"] - h * 0.05 if base_comp else h * 0.65
        target_x = base_comp["cx"] if base_comp else w * 0.5
        for fc in floating:
            sprites.append({
                "img": extract_rgba(arr, fc["mask"]),
                "dx": (target_x - fc["cx"]) * 0.25,
                "dy": max(0.0, target_y - fc["cy"]),
                "cx": fc["cx"],
                "cy": fc["cy"],
            })
        total = max(24, int(fps * 4.0))
        n_sp = max(1, len(sprites))
        for fi in range(total):
            t = fi / float(total)
            can = base_img.copy()
            ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            dr = ImageDraw.Draw(ov, "RGBA")
            if t < 0.10:
                lbl_txt, acc = "EXPLODED VIEW  PARTS IN ORDER", (56, 189, 248)
                us = [0.0] * len(sprites)
            elif t < 0.86:
                prog = (t - 0.10) / 0.76
                us = []
                active_idx = min(n_sp - 1, int(prog * n_sp))
                for idx in range(len(sprites)):
                    s0 = idx / float(n_sp)
                    s1 = (idx + 1) / float(n_sp)
                    us.append(ease_out((prog - s0) / max(1e-4, s1 - s0)))
                lbl_txt = f"STEP {active_idx + 1} / {n_sp}  SEAT PART STRAIGHT DOWN"
                acc = (34, 197, 94)
                if sprites and us[active_idx] < 0.92:
                    sp = sprites[active_idx]
                    ay = sp["cy"] + sp["dy"] * us[active_idx] * 0.5
                    draw_arrow(dr, sp["cx"] + w*0.10, ay - h*0.06, sp["cx"] + w*0.10, ay + h*0.07, (52, 211, 153), (16, 185, 129), w_px=max(4, w//180))
            else:
                ur = 1.0 - ease_io((t - 0.86) / 0.14)
                us = [ur] * len(sprites)
                lbl_txt, acc = "ASSEMBLED  READY TO USE", (56, 189, 248)
            for sp, u in zip(sprites, us):
                can.alpha_composite(sp["img"], (int(round(sp["dx"] * u)), int(round(sp["dy"] * u))))
            can.alpha_composite(ov)
            fr = can.convert("RGB").resize((width, out_h), Image.Resampling.LANCZOS)
            draw_hud(fr, lbl_txt, acc, t)
            fr.save(tdir / f"frame_{fi:04d}.png")

    palette = tdir / "palette.png"
    pat = str(tdir / "frame_%04d.png")
    vf_pal = f"fps={fps},scale={width}:-1:flags=lanczos,palettegen=max_colors=256:stats_mode=diff"
    vf_use = f"fps={fps},scale={width}:-1:flags=lanczos[x];[x][1:v]paletteuse=dither=sierra2_4a:diff_mode=rectangle"
    ffmpeg_cmd = cfg["ffmpeg"]
    subprocess.run([ffmpeg_cmd, "-y", "-loglevel", "error", "-framerate", str(fps), "-i", pat, "-vf", vf_pal, str(palette)], check=True)
    subprocess.run([ffmpeg_cmd, "-y", "-loglevel", "error", "-framerate", str(fps), "-i", pat, "-i", str(palette), "-lavfi", vf_use, "-loop", "0", str(out_gif)], check=True)
print(json.dumps({"verdict": "OK", "output": str(out_gif), "bytes": out_gif.stat().st_size, "fps": fps, "width": width}))
'''


def animate_studio(
    image_path: Path,
    output_gif: Path,
    mode: str = "exploded-assembly",
    fps: int = 24,
    width: int = 680,
    spec_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Turn a dark-backdrop photorealistic studio render into a 24fps looping HD GIF."""
    img = Path(image_path).resolve()
    if not img.is_file():
        raise FileNotFoundError(f"Studio render image not found: {img}")
    out = Path(output_gif).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {
            "verdict": "FALLBACK_WEBGL",
            "reason": "ffmpeg not found on PATH; use render-webgl for offline 60fps 3D HTML guides.",
        }

    spec: Dict[str, Any] = {}
    if spec_path is not None:
        sp = Path(spec_path).resolve()
        if not sp.is_file():
            raise FileNotFoundError(f"Motion spec not found: {sp}")
        spec = json.loads(sp.read_text(encoding="utf-8"))

    has_local_stack = all(importlib.util.find_spec(m) is not None for m in ("numpy", "PIL", "scipy"))
    uv_bin = shutil.which("uv")
    if has_local_stack:
        cmd_prefix = [sys.executable]
    elif uv_bin:
        cmd_prefix = [uv_bin, "run", "--with", "numpy", "--with", "pillow", "--with", "scipy", "python3"]
    else:
        return {
            "verdict": "FALLBACK_WEBGL",
            "reason": "Optional imaging stack (numpy, Pillow, scipy) or uv not found; use render-webgl offline.",
        }

    cfg = json.dumps({
        "image": str(img),
        "output": str(out),
        "mode": mode,
        "fps": max(8, min(30, int(fps))),
        "width": max(320, min(960, int(width))),
        "spec": spec,
        "ffmpeg": ffmpeg_bin,
    })

    with tempfile.TemporaryDirectory() as td:
        worker_py = Path(td) / "studio_worker.py"
        worker_py.write_text(_STUDIO_ANIMATOR_WORKER, encoding="utf-8")
        proc = subprocess.run(
            cmd_prefix + [str(worker_py), cfg],
            capture_output=True,
            text=True,
            check=False,
        )
    if proc.returncode != 0:
        raise RuntimeError(f"animate-studio worker failed ({proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


_STOPMOTION_WORKER = r'''
import json, math, pathlib, subprocess, sys, tempfile

try:
    from PIL import Image, ImageDraw, ImageFont, ImageOps
except Exception as exc:
    print(json.dumps({"verdict": "DEPENDENCY_ERROR", "error": str(exc)}))
    sys.exit(42)

cfg = json.loads(sys.argv[1])
out_mp4 = pathlib.Path(cfg["output"])
fps = int(cfg["fps"])
out_w = int(cfg["width"])
explicit_h = cfg.get("height")
caption_bar = bool(cfg.get("caption_bar", True))
shots = cfg["shots"]
ffmpeg_cmd = cfg["ffmpeg"]

def hex_rgb(hx, fb=(65, 240, 220)):
    s = str(hx or "").strip().lstrip("#")
    if len(s) == 6:
        try:
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
        except Exception:
            pass
    return fb

def load_font(sz, bold=True):
    paths = (
        ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")
        if bold
        else ("/System/Library/Fonts/Supplemental/Arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    )
    for fp in paths:
        if pathlib.Path(fp).exists():
            try:
                return ImageFont.truetype(fp, sz)
            except Exception:
                pass
    return ImageFont.load_default()

def ellipsize(draw, text, font, max_w):
    if not text or max_w <= 20:
        return ""
    if draw.textbbox((0, 0), text, font=font)[2] <= max_w:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        cand = text[:mid].rstrip() + "..."
        if draw.textbbox((0, 0), cand, font=font)[2] <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + "..." if lo > 0 else ""

# Load and EXIF-orient every unique input photo once so corrupt files fail cleanly as INPUT_ERROR
img_cache = {}
first_size = None
for sh in shots:
    for fr in sh["frames"]:
        fp = fr["path"]
        if fp not in img_cache:
            try:
                with Image.open(fp) as raw_im:
                    im = ImageOps.exif_transpose(raw_im).convert("RGB")
            except Exception as exc:
                print(json.dumps({"verdict": "INPUT_ERROR", "error": f"Failed to decode image {fp}: {exc}"}))
                sys.exit(43)
            img_cache[fp] = im
            if first_size is None:
                first_size = im.size

if explicit_h is not None:
    photo_h = max(160, min(1920, int(explicit_h)))
    photo_h -= photo_h % 2
else:
    fw, fh = first_size
    photo_h = max(160, min(1920, int(round(out_w * fh / float(max(1, fw))))))
    if photo_h % 2 == 1:
        photo_h += 1

bar_h = 56 if caption_bar else 0
canvas_h = photo_h + bar_h
target_ar = out_w / float(photo_h)

def cover_slider_crop(im, zoom, pan_x, pan_y):
    iw, ih = im.size
    src_ar = iw / float(max(1, ih))
    if src_ar >= target_ar:
        base_h = float(ih)
        base_w = base_h * target_ar
    else:
        base_w = float(iw)
        base_h = base_w / target_ar
    z = max(1.0, float(zoom))
    cw = base_w / z
    ch = base_h / z
    cx = iw * 0.5 + pan_x * iw
    cy = ih * 0.5 + pan_y * ih
    x0 = max(0.0, min(iw - cw, cx - cw * 0.5))
    y0 = max(0.0, min(ih - ch, cy - ch * 0.5))
    cropped = im.crop((x0, y0, x0 + cw, y0 + ch))
    return cropped.resize((out_w, photo_h), Image.Resampling.LANCZOS)

font_t = load_font(16 if out_w >= 640 else 13, bold=True)
font_s = load_font(12 if out_w >= 640 else 10, bold=False)

def compose_frame(photo_im, shot_idx, n_shots, title, subtitle, accent_rgb, overall_prog):
    if not caption_bar:
        return photo_im
    can = Image.new("RGB", (out_w, canvas_h), (13, 18, 29))
    can.paste(photo_im, (0, 0))
    dr = ImageDraw.Draw(can)
    dr.rectangle([0, photo_h, out_w, photo_h + 2], fill=accent_rgb)
    # Right-side step dots or compact counter
    if n_shots <= 14:
        dot_span = n_shots * 11
        right_pad = dot_span + 22
        dx0 = out_w - right_pad + 8
        dy = photo_h + 24
        for k in range(n_shots):
            col = accent_rgb if k == shot_idx else ((120, 140, 165) if k < shot_idx else (52, 65, 84))
            r = 4 if k == shot_idx else 3
            cx = dx0 + k * 11
            dr.ellipse([cx - r, dy - r, cx + r, dy + r], fill=col)
    else:
        ctr = f"{shot_idx + 1}/{n_shots}"
        right_pad = 64
        dr.text((out_w - 52, photo_h + 17), ctr, font=font_s, fill=accent_rgb)
    max_txt_w = max(80, out_w - right_pad - 20)
    t_txt = ellipsize(dr, title, font_t, max_txt_w)
    s_txt = ellipsize(dr, subtitle, font_s, max_txt_w)
    dr.text((14, photo_h + 9), t_txt, font=font_t, fill=(241, 245, 249))
    if s_txt:
        dr.text((14, photo_h + 31), s_txt, font=font_s, fill=(148, 163, 184))
    dr.rectangle([0, canvas_h - 3, out_w, canvas_h], fill=(30, 41, 59))
    dr.rectangle([0, canvas_h - 3, int(round(out_w * max(0.0, min(1.0, overall_prog)))), canvas_h], fill=accent_rgb)
    return can

total_frames = 0
for sh in shots:
    frs = sh["frames"]
    bf = int(sh["blend_frames"])
    total_frames += sum(int(f["hold_frames"]) for f in frs) + max(0, len(frs) - 1) * bf

n_shots = len(shots)
chapters = []
frame_idx = 0

with tempfile.TemporaryDirectory() as td:
    tdir = pathlib.Path(td)
    for si, sh in enumerate(shots):
        frs = sh["frames"]
        bf = int(sh["blend_frames"])
        shot_total = sum(int(f["hold_frames"]) for f in frs) + max(0, len(frs) - 1) * bf
        z0 = float(sh["zoom_start"])
        z1 = float(sh["zoom_end"])
        px = float(sh["pan_x"])
        py = float(sh["pan_y"])
        acc_hex = sh["accent"]
        acc_rgb = hex_rgb(acc_hex)
        title = sh["title"]
        subtitle = sh["subtitle"]
        chapters.append({
            "time": round(frame_idx / float(fps), 3),
            "frame": frame_idx,
            "label": sh["chapter"],
            "title": title,
            "subtitle": subtitle,
            "accent": acc_hex,
        })
        local_i = 0
        for fi, fr in enumerate(frs):
            im_cur = img_cache[fr["path"]]
            hold = int(fr["hold_frames"])
            for _ in range(hold):
                u = local_i / float(max(1, shot_total - 1))
                z = z0 + (z1 - z0) * u
                photo = cover_slider_crop(im_cur, z, px * (u - 0.5), py * (u - 0.5))
                prog = frame_idx / float(max(1, total_frames - 1))
                out_im = compose_frame(photo, si, n_shots, title, subtitle, acc_rgb, prog)
                out_im.save(tdir / f"seq_{frame_idx:05d}.png")
                frame_idx += 1
                local_i += 1
            if fi < len(frs) - 1 and bf > 0:
                im_nxt = img_cache[frs[fi + 1]["path"]]
                for bi in range(bf):
                    alpha = (bi + 1) / float(bf + 1)
                    u = local_i / float(max(1, shot_total - 1))
                    z = z0 + (z1 - z0) * u
                    p0 = cover_slider_crop(im_cur, z, px * (u - 0.5), py * (u - 0.5))
                    p1 = cover_slider_crop(im_nxt, z, px * (u - 0.5), py * (u - 0.5))
                    blended = Image.blend(p0, p1, alpha)
                    prog = frame_idx / float(max(1, total_frames - 1))
                    out_im = compose_frame(blended, si, n_shots, title, subtitle, acc_rgb, prog)
                    out_im.save(tdir / f"seq_{frame_idx:05d}.png")
                    frame_idx += 1
                    local_i += 1

    pat = str(tdir / "seq_%05d.png")
    subprocess.run(
        [
            ffmpeg_cmd, "-y", "-loglevel", "error",
            "-framerate", str(fps),
            "-i", pat,
            "-c:v", "libx264",
            "-preset", "medium",
            "-crf", "20",
            "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
            str(out_mp4),
        ],
        check=True,
    )

print(json.dumps({
    "verdict": "OK",
    "output": str(out_mp4),
    "bytes": out_mp4.stat().st_size,
    "fps": fps,
    "width": out_w,
    "height": canvas_h,
    "frame_count": frame_idx,
    "duration_sec": round(frame_idx / float(fps), 2),
    "unique_photos": len(img_cache),
    "encoder": "pillow-ffmpeg",
    "degraded": [],
    "chapters": chapters,
}))
'''


def _require_strict_int(val: Any, name: str, lo: int, hi: int) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{name} must be an integer between {lo} and {hi}, got {val!r}")
    if val < lo or val > hi:
        raise ValueError(f"{name} must be between {lo} and {hi}, got {val}")
    return val


def _require_finite_float(val: Any, name: str, lo: float, hi: float) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise ValueError(f"{name} must be a number between {lo} and {hi}, got {val!r}")
    f = float(val)
    if not math.isfinite(f) or f < lo or f > hi:
        raise ValueError(f"{name} must be finite and between {lo} and {hi}, got {val!r}")
    return f


def _validate_stopmotion_spec(
    spec: Dict[str, Any],
    output_mp4: Path,
    output_gif: Optional[Path] = None,
    fps: Optional[int] = None,
    width: Optional[int] = None,
    height: Optional[int] = None,
    encoder: str = "auto",
    base_dir: Optional[Path] = None,
    allow_slideshow: bool = False,
) -> Dict[str, Any]:
    """Validate and normalize a stop-motion storyboard spec before running any encoder."""
    if not isinstance(spec, dict):
        raise ValueError("Stop-motion storyboard spec must be a JSON object")
    if encoder not in ("auto", "pillow", "ffmpeg"):
        raise ValueError(f"encoder must be 'auto', 'pillow', or 'ffmpeg', got {encoder!r}")

    out_mp4 = Path(output_mp4).resolve()
    out_gif = Path(output_gif).resolve() if output_gif is not None else None
    if out_gif is not None and out_gif == out_mp4:
        raise ValueError("output_gif path must not match output_mp4 path")

    fps_val = _require_strict_int(spec.get("fps", 24) if fps is None else fps, "fps", 8, 60)
    raw_w = spec.get("width", 960) if width is None else width
    width_val = _require_strict_int(raw_w, "width", 320, 1920)
    width_val -= width_val % 2

    raw_h = spec.get("height") if height is None else height
    height_val: Optional[int] = None
    if raw_h is not None:
        height_val = _require_strict_int(raw_h, "height", 160, 1920)
        height_val -= height_val % 2

    raw_shots = spec.get("shots")
    if not isinstance(raw_shots, list) or not raw_shots:
        raise ValueError("Storyboard spec must contain a non-empty 'shots' list")

    norm_shots: List[Dict[str, Any]] = []
    unique_paths: List[str] = []
    seen_paths = set()
    for si, sh in enumerate(raw_shots):
        if not isinstance(sh, dict):
            raise ValueError(f"shots[{si}] must be a JSON object")
        raw_frames = sh.get("frames")
        if not isinstance(raw_frames, list) or not raw_frames:
            raise ValueError(f"shots[{si}].frames must be a non-empty list")

        blend_frames = _require_strict_int(sh.get("blend_frames", 1), f"shots[{si}].blend_frames", 0, 6)
        zoom_start = _require_finite_float(sh.get("zoom_start", 1.0), f"shots[{si}].zoom_start", 1.0, 1.5)
        zoom_end = _require_finite_float(sh.get("zoom_end", 1.03), f"shots[{si}].zoom_end", 1.0, 1.5)
        pan_x = _require_finite_float(sh.get("pan_x", 0.0), f"shots[{si}].pan_x", -0.25, 0.25)
        pan_y = _require_finite_float(sh.get("pan_y", 0.0), f"shots[{si}].pan_y", -0.25, 0.25)

        norm_frames: List[Dict[str, Any]] = []
        for fi, fr in enumerate(raw_frames):
            if isinstance(fr, str):
                raw_fp = fr
                hold = 6
            elif isinstance(fr, dict):
                raw_fp = str(fr.get("path") or "").strip()
                hold = _require_strict_int(fr.get("hold_frames", 6), f"shots[{si}].frames[{fi}].hold_frames", 1, 600)
            else:
                raise ValueError(f"shots[{si}].frames[{fi}] must be a frame object or path string")
            if not raw_fp:
                raise ValueError(f"shots[{si}].frames[{fi}] is missing a valid 'path'")
            p = Path(raw_fp)
            if not p.is_absolute() and base_dir is not None:
                p = (Path(base_dir) / p).resolve()
            else:
                p = p.resolve()
            if not p.is_file():
                raise FileNotFoundError(f"Stop-motion frame image not found: {p}")
            if p == out_mp4 or (out_gif is not None and p == out_gif):
                raise ValueError(f"Input frame path collides with output path: {p}")
            p_str = str(p)
            if p_str not in seen_paths:
                seen_paths.add(p_str)
                unique_paths.append(p_str)
            norm_frames.append({"path": p_str, "hold_frames": hold})

        chapter_lbl = str(sh.get("chapter") or sh.get("id") or f"Step {si + 1}").strip()
        title_txt = str(sh.get("title") or chapter_lbl).strip()
        sub_txt = str(sh.get("subtitle") or "").strip()
        norm_shots.append({
            "id": str(sh.get("id") or f"shot_{si + 1}"),
            "chapter": chapter_lbl,
            "title": title_txt,
            "subtitle": sub_txt,
            "accent": _safe_hex_color(sh.get("accent"), fallback="#41f0dc"),
            "blend_frames": blend_frames,
            "zoom_start": zoom_start,
            "zoom_end": zoom_end,
            "pan_x": pan_x,
            "pan_y": pan_y,
            "frames": norm_frames,
        })

    per_shot_unique = [len({f["path"] for f in sh["frames"]}) for sh in norm_shots]
    multi_frame_shots = sum(1 for n in per_shot_unique if n >= 2)
    if not allow_slideshow and len(norm_shots) >= 2 and multi_frame_shots == 0:
        raise ValueError(
            "Stop-motion storyboard has only 1 unique photo per shot (slideshow). "
            "Generate locked-camera multi-frame motion sequences (3-6 sequential photos per action shot) "
            "or pass --allow-slideshow to override."
        )

    static_bookend_kinds = frozenset({"flatlay", "parts_flatlay", "intro", "finished_hero"})
    static_bookend_ids = frozenset({"parts_flatlay", "parts", "flatlay", "intro", "finished_hero", "hero"})
    warnings: List[str] = []
    if len(norm_shots) >= 2:
        sparse_shots = []
        for idx, count in enumerate(per_shot_unique):
            if count >= 3:
                continue
            raw_kind = str(raw_shots[idx].get("kind") or "").strip().lower()
            shot_id = str(norm_shots[idx]["id"]).strip().lower()
            if raw_kind in static_bookend_kinds or shot_id in static_bookend_ids:
                continue
            sparse_shots.append(norm_shots[idx]["chapter"])
        if sparse_shots:
            warnings.append(
                "Low stop-motion frame density (<3 unique photos) in shots: "
                + ", ".join(sparse_shots)
                + ". Aim for 4-6 pixel-locked sequential frames per action shot."
            )

    motion_density = {
        "total_shots": len(norm_shots),
        "multi_frame_shots": multi_frame_shots,
        "unique_photos": len(unique_paths),
        "avg_photos_per_shot": round(sum(per_shot_unique) / float(len(norm_shots)), 2),
    }

    return {
        "out_mp4": out_mp4,
        "out_gif": out_gif,
        "fps": fps_val,
        "width": width_val,
        "height": height_val,
        "shots": norm_shots,
        "unique_paths": unique_paths,
        "motion_density": motion_density,
        "warnings": warnings,
    }


def _probe_image_size_ffprobe(image_path: str) -> Optional[Tuple[int, int]]:
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        return None
    proc = subprocess.run(
        [
            ffprobe_bin, "-v", "error",
            "-select_streams", "v:0",
            "-show_entries", "stream=width,height",
            "-of", "csv=s=x:p=0",
            image_path,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return None
    line = (proc.stdout or "").strip().splitlines()
    if not line or "x" not in line[0]:
        return None
    try:
        w_s, h_s = line[0].split("x", 1)
        w, h = int(w_s), int(h_s)
        if w > 0 and h > 0:
            return (w, h)
    except ValueError:
        pass
    return None


def _link_or_copy(src: Path, dst: Path) -> None:
    try:
        os.symlink(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _build_stopmotion_ffmpeg_fallback(
    validated: Dict[str, Any],
    ffmpeg_bin: str,
) -> Dict[str, Any]:
    """Pure-ffmpeg encoder with fixed even-canvas normalization and deterministic numbered frame schedule."""
    out_mp4: Path = validated["out_mp4"]
    fps: int = validated["fps"]
    out_w: int = validated["width"]
    explicit_h: Optional[int] = validated["height"]
    shots: List[Dict[str, Any]] = validated["shots"]
    unique_paths: List[str] = validated["unique_paths"]

    if explicit_h is not None:
        out_h = explicit_h
    else:
        dims = _probe_image_size_ffprobe(unique_paths[0])
        if dims is not None:
            out_h = max(160, min(1920, int(round(out_w * dims[1] / float(dims[0])))))
        else:
            out_h = max(160, min(1920, int(round(out_w * 2.0 / 3.0))))
        if out_h % 2 == 1:
            out_h += 1

    scale_crop_vf = f"scale={out_w}:{out_h}:force_original_aspect_ratio=increase:flags=lanczos,crop={out_w}:{out_h},setsar=1"

    with tempfile.TemporaryDirectory() as td:
        tdir = Path(td)
        norm_map: Dict[str, Path] = {}
        for idx, src_path in enumerate(unique_paths):
            norm_png = tdir / f"norm_{idx:04d}.png"
            proc = subprocess.run(
                [
                    ffmpeg_bin, "-y", "-loglevel", "error",
                    "-i", src_path,
                    "-vf", scale_crop_vf,
                    "-frames:v", "1",
                    str(norm_png),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if proc.returncode != 0 or not norm_png.is_file():
                raise ValueError(f"Failed to decode image {src_path}: {proc.stderr.strip() or 'ffmpeg decode error'}")
            norm_map[src_path] = norm_png

        chapters: List[Dict[str, Any]] = []
        frame_idx = 0
        blend_cache: Dict[Tuple[str, str, int, int], Path] = {}
        blend_counter = 0

        for sh in shots:
            chapters.append({
                "time": round(frame_idx / float(fps), 3),
                "frame": frame_idx,
                "label": sh["chapter"],
                "title": sh["title"],
                "subtitle": sh["subtitle"],
                "accent": sh["accent"],
            })
            frs = sh["frames"]
            bf = int(sh["blend_frames"])
            for fi, fr in enumerate(frs):
                src_norm = norm_map[fr["path"]]
                for _ in range(int(fr["hold_frames"])):
                    _link_or_copy(src_norm, tdir / f"seq_{frame_idx:05d}.png")
                    frame_idx += 1
                if fi < len(frs) - 1 and bf > 0:
                    nxt_norm = norm_map[frs[fi + 1]["path"]]
                    for bi in range(bf):
                        key = (fr["path"], frs[fi + 1]["path"], bi, bf)
                        b_png = blend_cache.get(key)
                        if b_png is None:
                            alpha = (bi + 1) / float(bf + 1)
                            b_png = tdir / f"blend_{blend_counter:04d}.png"
                            blend_counter += 1
                            expr = f"A*{1.0 - alpha:.6f}+B*{alpha:.6f}"
                            b_proc = subprocess.run(
                                [
                                    ffmpeg_bin, "-y", "-loglevel", "error",
                                    "-i", str(src_norm),
                                    "-i", str(nxt_norm),
                                    "-filter_complex", f"[0:v]format=rgb24[a];[1:v]format=rgb24[b];[a][b]blend=all_expr='{expr}'",
                                    "-frames:v", "1",
                                    str(b_png),
                                ],
                                capture_output=True,
                                text=True,
                                check=False,
                            )
                            if b_proc.returncode != 0 or not b_png.is_file():
                                raise RuntimeError(f"ffmpeg blend failed: {b_proc.stderr.strip()}")
                            blend_cache[key] = b_png
                        _link_or_copy(b_png, tdir / f"seq_{frame_idx:05d}.png")
                        frame_idx += 1

        pat = str(tdir / "seq_%05d.png")
        enc = subprocess.run(
            [
                ffmpeg_bin, "-y", "-loglevel", "error",
                "-framerate", str(fps),
                "-i", pat,
                "-c:v", "libx264",
                "-preset", "medium",
                "-crf", "20",
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
                str(out_mp4),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if enc.returncode != 0 or not out_mp4.is_file():
            raise RuntimeError(f"ffmpeg stop-motion encode failed: {enc.stderr.strip()}")

    return {
        "verdict": "OK",
        "output": str(out_mp4),
        "bytes": out_mp4.stat().st_size,
        "fps": fps,
        "width": out_w,
        "height": out_h,
        "frame_count": frame_idx,
        "duration_sec": round(frame_idx / float(fps), 2),
        "unique_photos": len(unique_paths),
        "encoder": "ffmpeg-fallback",
        "degraded": ["slider_zoom", "caption_bar"],
        "chapters": chapters,
    }


def _render_gif_from_mp4(mp4_path: Path, gif_path: Path, ffmpeg_bin: str, fps: int, width: int) -> None:
    gif_fps = max(8, min(12, fps))
    gif_w = min(680, width)
    with tempfile.TemporaryDirectory() as td:
        pal = Path(td) / "palette.png"
        vf_pal = f"fps={gif_fps},scale={gif_w}:-1:flags=lanczos,palettegen=max_colors=192:stats_mode=diff"
        vf_use = f"fps={gif_fps},scale={gif_w}:-1:flags=lanczos[x];[x][1:v]paletteuse=dither=sierra2_4a:diff_mode=rectangle"
        p1 = subprocess.run(
            [ffmpeg_bin, "-y", "-loglevel", "error", "-i", str(mp4_path), "-vf", vf_pal, str(pal)],
            capture_output=True,
            text=True,
            check=False,
        )
        if p1.returncode != 0:
            raise RuntimeError(f"GIF palettegen failed: {p1.stderr.strip()}")
        p2 = subprocess.run(
            [ffmpeg_bin, "-y", "-loglevel", "error", "-i", str(mp4_path), "-i", str(pal), "-lavfi", vf_use, "-loop", "0", str(gif_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if p2.returncode != 0:
            raise RuntimeError(f"GIF encode failed: {p2.stderr.strip()}")


def build_stopmotion(
    spec: Dict[str, Any],
    output_mp4: Path,
    output_gif: Optional[Path] = None,
    fps: Optional[int] = None,
    width: Optional[int] = None,
    height: Optional[int] = None,
    caption_bar: bool = True,
    encoder: str = "auto",
    base_dir: Optional[Path] = None,
    allow_slideshow: bool = False,
) -> Dict[str, Any]:
    """Compile locked-camera real-life stop-motion photos into a 24fps H.264 MP4 (and optional GIF)."""
    validated = _validate_stopmotion_spec(
        spec,
        output_mp4=output_mp4,
        output_gif=output_gif,
        fps=fps,
        width=width,
        height=height,
        encoder=encoder,
        base_dir=base_dir,
        allow_slideshow=allow_slideshow,
    )
    out_mp4: Path = validated["out_mp4"]
    out_gif: Optional[Path] = validated["out_gif"]

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return {
            "verdict": "FALLBACK_WEBGL",
            "reason": "ffmpeg not found on PATH; use render-webgl for offline 60fps 3D HTML guides.",
        }

    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    if out_gif is not None:
        out_gif.parent.mkdir(parents=True, exist_ok=True)

    result: Optional[Dict[str, Any]] = None
    if encoder in ("auto", "pillow"):
        has_pil = importlib.util.find_spec("PIL") is not None
        uv_bin = shutil.which("uv")
        cmd_prefix: Optional[List[str]] = None
        if has_pil:
            cmd_prefix = [sys.executable]
        elif uv_bin:
            cmd_prefix = [uv_bin, "run", "--with", "pillow", "python3"]

        if cmd_prefix is None:
            if encoder == "pillow":
                return {
                    "verdict": "FALLBACK_WEBGL",
                    "reason": "Pillow or uv not found for pillow encoder; retry with --encoder auto or use render-webgl.",
                }
        else:
            cfg = json.dumps({
                "output": str(out_mp4),
                "fps": validated["fps"],
                "width": validated["width"],
                "height": validated["height"],
                "caption_bar": bool(caption_bar),
                "shots": validated["shots"],
                "ffmpeg": ffmpeg_bin,
            })
            with tempfile.TemporaryDirectory() as td:
                worker_py = Path(td) / "stopmotion_worker.py"
                worker_py.write_text(_STOPMOTION_WORKER, encoding="utf-8")
                proc = subprocess.run(
                    cmd_prefix + [str(worker_py), cfg],
                    capture_output=True,
                    text=True,
                    check=False,
                )
            if proc.returncode == 0:
                lines = [ln for ln in proc.stdout.strip().splitlines() if ln.strip()]
                if not lines:
                    raise RuntimeError("build-stopmotion worker succeeded without JSON output")
                result = json.loads(lines[-1])
            else:
                parsed_err: Optional[Dict[str, Any]] = None
                for ln in reversed(proc.stdout.strip().splitlines()):
                    try:
                        cand = json.loads(ln)
                        if isinstance(cand, dict) and cand.get("verdict"):
                            parsed_err = cand
                            break
                    except json.JSONDecodeError:
                        continue
                if parsed_err and parsed_err.get("verdict") == "INPUT_ERROR":
                    raise ValueError(str(parsed_err.get("error") or "Invalid input image"))
                is_dep_err = (
                    proc.returncode == 42
                    or (parsed_err is not None and parsed_err.get("verdict") == "DEPENDENCY_ERROR")
                    or (cmd_prefix[0] == uv_bin and parsed_err is None)
                )
                if is_dep_err and encoder == "auto":
                    result = None
                elif is_dep_err and encoder == "pillow":
                    return {
                        "verdict": "FALLBACK_WEBGL",
                        "reason": f"Pillow worker dependency failed: {(parsed_err or {}).get('error') or proc.stderr.strip()}",
                    }
                else:
                    raise RuntimeError(
                        f"build-stopmotion worker failed ({proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}"
                    )

    if result is None:
        result = _build_stopmotion_ffmpeg_fallback(validated, ffmpeg_bin)

    if out_gif is not None:
        _render_gif_from_mp4(out_mp4, out_gif, ffmpeg_bin, int(result["fps"]), int(result["width"]))
        result["gif"] = str(out_gif)
        result["gif_bytes"] = out_gif.stat().st_size

    result["motion_density"] = validated["motion_density"]
    if validated["warnings"]:
        result["warnings"] = list(validated["warnings"])
    return result


def _plate_steps(job: dict, plate: dict) -> List[dict]:
    """Only the selected slice and explicit maker instructions can imply operations."""
    steps = []
    for z in plate["pauses_mm"]:
        inserts = [f"{op['count']} × {op['name']} in {op['part']} ({op['instance_id']})"
                   for op in plate["inserts"] if round(op.get("pause_mm", -1), 3) == z]
        steps.append(dict(kind="pause_insert", title=f"Pause at Z = {z:g} mm",
                          do=f"At the {z:g} mm pause, seat " + "; ".join(inserts) + ". Check orientation and clearance.",
                          avoid="Do not resume if any insert is missing or protrudes into the nozzle path."))
    support = str(plate["supports"]).lower()
    if support not in ("0", "false"):
        title = "Remove supports" if support in ("1", "true") else "Check for supports in Studio"
        steps.append(dict(kind="disconnect_supports", title=title,
                          do="After cooling, brace the part at the seam and snip away only confirmed support material.",
                          avoid="Do not lever against thin walls or tabs."))
    brim = plate["brim_type"]
    if brim != "no_brim":
        width = plate.get("brim_width")
        label = f"{width} mm " if width is not None else ""
        steps.append(dict(kind="disconnect_brim", title=f"Check for {label}{brim or 'unknown'} brim",
                          do="After cooling, peel any brim along the edge and trim the remaining lip.",
                          avoid="Do not tear upward against the wall."))
    for op in plate["inserts"]:
        if "pause_mm" not in op:
            steps.append(dict(kind="insert", title=f"Fit hardware to {op['part']}",
                              do=f"Fit {op['count']} × {op['name']} to {op['instance_id']} after cooling.",
                              avoid="Check alignment and dimensions before applying force."))
    packed_ids = {iid for p in job["plates"] for iid in p["instance_ids"]}
    for step in job["settings"].get("assembly_steps", []):
        iid = step["instance_id"]
        targets = set(step.get("piece_ids", [iid]))
        if not targets or not targets <= packed_ids:
            raise ValueError(f"Assembly instruction for unknown instance {iid}")
        if not targets.isdisjoint(plate["instance_ids"]):
            steps.append(dict(kind="assembly", title=step.get("title", f"Assemble {iid}"),
                              do=step["do"], avoid=step.get("avoid", "Do not force a tight fit.")))
    return steps or [dict(kind="inspect", title="Inspect the parts", do="Let the plate cool before removing parts.",
                          avoid="No assembly instructions supplied. Check the design before joining parts.")]


def attempt_guide(attempt_id: str, out_html: Path, *, final_plate: Optional[Path] = None,
                  video: Optional[Path] = None, check: bool = False) -> dict:
    job, plate = bambu_log.attempt_plate(attempt_id, final_plate)
    if final_plate:
        history, _ = bambu_log.load_log(bambu_log.default_log_path())
        for entry in history["entries"]:
            if entry.get("attempt_id") == attempt_id and entry["archive_sha256"] != plate["sliced_sha256"]:
                raise ValueError("This is not the final slice linked to the operator's job.")
    steps = _plate_steps(job, plate)
    evidence = dict(attempt_id=attempt_id, plate_id=plate["plate_id"], sliced_sha256=plate["sliced_sha256"],
                    state=job["state"], steps=steps)
    stamp = hashlib.sha256(json.dumps(evidence, sort_keys=True).encode())
    marker = b"<!-- panda-guide "
    if check:
        body, _, receipt = out_html.read_bytes().rpartition(marker)
        stamp.update(body)
        if receipt != stamp.hexdigest().encode() + b" -->":
            raise ValueError("Expired or changed guide. Regenerate for the final slice.")
        return dict(evidence, verdict="OK")

    status = {"manual": "operator slice · delivery unverified · original layout", "running": "matched running job"}
    title = (f"Plate {plate['plate_id']} · {status.get(job['state'], 'review only')} · "
             f"slice {plate['sliced_sha256'][:12]} · expires on re-slice")
    if video:
        tips = [{"title": s["title"], "body": f"{s['do']} {s['avoid']}"} for s in steps]
        result = render_html_guide(dict(title=title, subtitle="Operator video · verify against final preview",
                                        video=str(video), tips=tips), out_html, embed_base64=True)
    else:
        result = render_webgl_guide(Path(plate["packed"]), out_html, title=title, reviewed_steps=steps)
    stamp.update(out_html.read_bytes())
    with out_html.open("ab") as stream:
        stream.write(marker + stamp.hexdigest().encode() + b" -->")
    return dict(result, **evidence, bytes=out_html.stat().st_size)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Post-print animated assembly and disconnect guide generator (pure Python stdlib)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    attempt = sub.add_parser("attempt", help="Render the selected reviewed plate; no printing or device reads.")
    attempt.add_argument("attempt_id")
    attempt.add_argument("--out-html", required=True, type=Path)
    attempt.add_argument("--final-plate", type=Path, help="Required after Studio handoff: final .gcode.3mf.")
    mode = attempt.add_mutually_exclusive_group()
    mode.add_argument("--video", type=Path, help="Embed a matching operator video instead of the packed mesh.")
    mode.add_argument("--check", action="store_true", help="Check the existing HTML against this slice without replacing it.")

    p_ins = sub.add_parser("inspect-steps", help="Inspect a .3mf for assembly, support, brim, or pause-z steps.")
    p_ins.add_argument("--input", required=True, help="Path to .3mf, .stl, or .npz model.")
    p_ins.add_argument("--manifest", default=None, help="Optional plate_manifest.json path.")

    p_html = sub.add_parser("render-html", help="Wrap looping MP4 video(s) and/or GIF(s) and callouts in T3-native HTML.")
    p_html.add_argument("--spec", required=True, help="JSON guide bundle with title and video or tabs[].")
    p_html.add_argument("--out-html", required=True, help="Destination .html path.")
    p_html.add_argument("--embed-base64", action="store_true", help="Inline MP4/WebM/GIF media as base64 data URIs for standalone sharing.")
    p_html.add_argument(
        "--max-embed-bytes",
        type=int,
        default=None,
        help=f"Maximum complete UTF-8 HTML byte budget when --embed-base64 is used (default {DEFAULT_MAX_EMBED_BYTES}; <= 0 disables auto-transcoding).",
    )

    p_sm = sub.add_parser("build-stopmotion", help="Compile locked-camera real-life stop-motion photos into a 24fps H.264 MP4.")
    p_sm.add_argument("--spec", required=True, help="Storyboard JSON with shots[] and locked-camera frames[].")
    p_sm.add_argument("--output", required=True, help="Destination .mp4 path.")
    p_sm.add_argument("--out-gif", default=None, help="Optional companion palette-optimized GIF89a path.")
    p_sm.add_argument("--fps", type=int, default=None, help="Override storyboard FPS (8-60, default 24).")
    p_sm.add_argument("--width", type=int, default=None, help="Override output width in pixels (320-1920, even).")
    p_sm.add_argument("--height", type=int, default=None, help="Optional fixed photo height in pixels (160-1920, even).")
    p_sm.add_argument("--no-caption-bar", action="store_true", help="Omit the bottom step caption bar on Pillow-encoded MP4s.")
    p_sm.add_argument(
        "--encoder",
        choices=["auto", "pillow", "ffmpeg"],
        default="auto",
        help="Encoder backend: auto (Pillow + ffmpeg with pure-ffmpeg fallback), pillow, or ffmpeg.",
    )
    p_sm.add_argument(
        "--allow-slideshow",
        action="store_true",
        help="Allow multi-shot storyboards with only 1 unique photo per shot (otherwise rejected to enforce real multi-frame stop-motion).",
    )

    p_gl = sub.add_parser("render-webgl", help="Generate offline zero-dep 60fps WebGL2 3D HTML guide from a .3mf.")
    p_gl.add_argument("--input", required=True, help="Path to .3mf, .stl, or .npz model.")
    p_gl.add_argument("--out-html", required=True, help="Destination .html path.")
    p_gl.add_argument("--title", default=None, help="Optional guide title.")
    p_gl.add_argument("--manifest", default=None, help="Optional plate_manifest.json path.")
    p_gl.add_argument("--max-faces", type=int, default=None, help="Optional surface-preserving vertex-clustering face budget.")

    p_anim = sub.add_parser("animate-studio", help="Animate a dark-backdrop studio render into a 24fps looping HD GIF.")
    p_anim.add_argument("--image", required=True, help="Path to studio render .jpg or .png.")
    p_anim.add_argument("--output", required=True, help="Destination .gif path.")
    p_anim.add_argument(
        "--mode",
        choices=["exploded-assembly", "disconnect-supports"],
        default="exploded-assembly",
        help="Animation preset mode.",
    )
    p_anim.add_argument("--fps", type=int, default=24, help="Frames per second (default 24).")
    p_anim.add_argument("--width", type=int, default=680, help="Output GIF width in pixels (default 680).")
    p_anim.add_argument("--spec", default=None, help="Optional motion tuning JSON.")

    args = parser.parse_args(argv)
    try:
        if args.command == "attempt":
            res = attempt_guide(args.attempt_id, args.out_html, final_plate=args.final_plate,
                                video=args.video, check=args.check)
            print(json.dumps(res, indent=2))
            return 0
        if args.command == "inspect-steps":
            res = inspect_steps(Path(args.input), manifest_path=Path(args.manifest) if args.manifest else None)
            print(json.dumps(res, indent=2))
            return 0
        if args.command == "render-html":
            spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
            res = render_html_guide(
                spec,
                Path(args.out_html),
                embed_base64=bool(args.embed_base64),
                max_embed_bytes=args.max_embed_bytes,
            )
            print(json.dumps(res, indent=2))
            return 0
        if args.command == "build-stopmotion":
            sp_path = Path(args.spec).resolve()
            spec = json.loads(sp_path.read_text(encoding="utf-8"))
            res = build_stopmotion(
                spec,
                Path(args.output),
                output_gif=Path(args.out_gif) if args.out_gif else None,
                fps=args.fps,
                width=args.width,
                height=args.height,
                caption_bar=not bool(args.no_caption_bar),
                encoder=args.encoder,
                base_dir=sp_path.parent,
                allow_slideshow=bool(args.allow_slideshow),
            )
            print(json.dumps(res, indent=2))
            return 0 if res.get("verdict") == "OK" else 1
        if args.command == "render-webgl":
            res = render_webgl_guide(
                Path(args.input),
                Path(args.out_html),
                title=args.title,
                manifest_path=Path(args.manifest) if args.manifest else None,
                max_total_faces=args.max_faces,
            )
            print(json.dumps(res, indent=2))
            return 0
        if args.command == "animate-studio":
            res = animate_studio(
                Path(args.image),
                Path(args.output),
                mode=args.mode,
                fps=args.fps,
                width=args.width,
                spec_path=Path(args.spec) if args.spec else None,
            )
            print(json.dumps(res, indent=2))
            return 0 if res.get("verdict") == "OK" else 1
    except Exception as exc:
        print(json.dumps({"verdict": "ERROR", "error": str(exc)}, indent=2))
        return 2
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
