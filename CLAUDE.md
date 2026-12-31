# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Knowledge Index

Index of the project's knowledge base (architecture, technical debt, development plan, etc.), which Claude must keep up to date as development progresses. See `.claude/docs/knowledge-index.md`.

## Mods

Mods are made in `workspace/`, not in any other folder. **Before creating or editing a mod** (not when developing the tool), use the `s4modder` skill (`.claude/skills/s4modder/SKILL.md`).

The knowledge base and the skill record what has been learned about the game and the tool **without mentioning workspace mods**. A mod's own documentation (design, pending tests, notes) goes in `workspace/mods/{mod}/README.md`.

## Rules

- **Do not use Claude's memory outside the project** (`~/.claude/.../memory/`): parked ideas, hypotheses and decisions go in `.claude/docs/knowledge/knowledge-memory.md`, which is **archive only** (not applied to rules or production unless the user asks).
