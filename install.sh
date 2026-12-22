#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PPP_HOME="${PPP_HOME:-$HOME/.panda-panda-panda}"

echo "Installing Panda Panda Panda runtime to $PPP_HOME ..."
mkdir -p "$PPP_HOME/scripts" "$PPP_HOME/data" "$PPP_HOME/runs" "$PPP_HOME/cad_lib"

cp "$REPO_ROOT/scripts/"*.py "$PPP_HOME/scripts/"
chmod +x "$PPP_HOME/scripts/"*.py
cp "$REPO_ROOT/cad_lib/"*.py "$PPP_HOME/cad_lib/"
mkdir -p "$PPP_HOME/builds/"{web,service,analysis} "$PPP_HOME/examples"
cp "$REPO_ROOT/builds/"*.py "$PPP_HOME/builds/"
cp "$REPO_ROOT/builds/service/"*.py "$PPP_HOME/builds/service/"
cp "$REPO_ROOT/builds/analysis/"*.py "$PPP_HOME/builds/analysis/"
cp "$REPO_ROOT/builds/web/"*.{html,css,js} "$PPP_HOME/builds/web/"
cp "$REPO_ROOT/examples/"{organizer,hinged,shelf,beam}.json "$PPP_HOME/examples/"
cp "$REPO_ROOT/requirements-"{cad,builds,service,analysis}.txt "$PPP_HOME/"
cp "$REPO_ROOT/data/"bambu_*_project_settings_template.json "$PPP_HOME/data/"
cp "$REPO_ROOT/data/BambuStudio-LICENSE.txt" "$REPO_ROOT/data/BambuStudio-NOTICE.md" "$PPP_HOME/data/"

# Install agent skill for Claude Code
CLAUDE_SKILLS_DIR="${HOME}/.claude/skills"
mkdir -p "$CLAUDE_SKILLS_DIR/panda-panda-panda/references"
cp "$REPO_ROOT/skills/panda-panda-panda/SKILL.md" "$CLAUDE_SKILLS_DIR/panda-panda-panda/"
cp "$REPO_ROOT/skills/panda-panda-panda/references/"*.md "$CLAUDE_SKILLS_DIR/panda-panda-panda/references/"
echo "Installed Claude Code skill: $CLAUDE_SKILLS_DIR/panda-panda-panda"

# Install agent skill for Codex if ~/.codex exists
if [ -d "${HOME}/.codex" ]; then
  CODEX_SKILLS_DIR="${HOME}/.codex/skills"
  mkdir -p "$CODEX_SKILLS_DIR/panda-panda-panda/references"
  cp "$REPO_ROOT/skills/panda-panda-panda/SKILL.md" "$CODEX_SKILLS_DIR/panda-panda-panda/"
  cp "$REPO_ROOT/skills/panda-panda-panda/references/"*.md "$CODEX_SKILLS_DIR/panda-panda-panda/references/"
  echo "Installed Codex skill: $CODEX_SKILLS_DIR/panda-panda-panda"
fi

echo ""
echo "Running environment doctor..."
python3 "$PPP_HOME/scripts/bambu_preflight.py" doctor || true
