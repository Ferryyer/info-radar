# AGENTS.md

## Overview

`info-radar` (`radar.py`) is a zero-dependency, zero-paid-API RSS 2.0 / RSS 1.0 (RDF) / Atom digest generator written purely with the Python 3.10+ standard library and SQLite, bundled with an Agent Skill (`skills/info-radar/SKILL.md`).

## Commands

- **Run briefing**: `python3 radar.py` (or `python3 radar.py --config <path>`)
- **Run offline unit tests**: `python3 -m unittest discover -s . -p 'test_*.py' -v`
- **Validate Agent Skill**: `npx skills add . --list`

## Hard Invariants

- **Zero external dependencies**: Keep `radar.py` strictly on the Python 3.10+ standard library.
- **Feed safety**: Preserve HTTP(S) scheme validation, timeout limits, HTML tag stripping, and the 2 MB `MAX_FEED_BYTES` ceiling.
- **Privacy**: Never track `state/` or `reports/` in Git.
