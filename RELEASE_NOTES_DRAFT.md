# Release notes draft

## Features
- Select instruction-only project or global skills, preview them, and scaffold project templates where safe directory access is available.
- Run `!doctor` for read-only environment, provider endpoint, Git and configuration diagnostics.

## Fixes
- Bound request and free-model fallback attempts and report actionable failures without replaying native tool calls.
- Sanitize provider failure details before terminal display.

## Improvements
- Keep selected skill instructions in lower-trust context; tool metadata remains unsupported and mode is advisory.
- Document skills, diagnostics and ready-to-copy examples.

## Cleanup
- Extract assistant helpers and command handlers while retaining compatibility with existing patch targets.
- Remove unused imports and constants and consolidate CI documentation.

## Breaking changes
No breaking changes
